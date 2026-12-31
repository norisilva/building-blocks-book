"""The key pattern is judged by a static cost model on the parsed tree; a client reset is not an error."""

from __future__ import annotations

import socket
import struct
import threading
import time
import unittest

from idempotency.adapters.inbound.http_server import IdempotencyHttpServer
from idempotency.adapters.outbound.memory_store import InMemoryKeyRepository
from idempotency.application.service import IdempotencyService
from idempotency.config.loader import ConfigurationError, validate_config
from idempotency.config import regex_safety
from idempotency.config.regex_safety import MAX_MATCH_COST
from idempotency.domain.errors import InvalidKeyError
from idempotency.domain.policies import KeyPolicy, TtlPolicy

LONGEST_KEY = 1024
LOOKAHEAD_TAIL = "(?=(?:[ab][ab]){170})"

# Patterns the audits found accepted and slow, or hidden behind a comment.
AUDIT_REJECTED = (
    "^[ab]*[ab]*" + LOOKAHEAD_TAIL * 11 + "c$",
    "^[ab]*[ab]*" + LOOKAHEAD_TAIL * 3 + "c$",
    "^[ab]*[ab]*(?:[ab][ab]){170}c$",
    "^.*.*(?:..){170}c$",
    "(?#[)a*a*a*a*b]",
    "(?x)#[\na*a*a*a*b]",
    "(?#[)(a+)+b]",
    "(?#[)a*a*a*b",
    "(?#[)a",
    "(((a))){0,24}(((a))){0,24}(((a))){0,24}x",
    "((a)){0,24}((a)){0,24}((a)){0,24}x",
    "(a){0,24}(a){0,24}(a){0,24}x",
    "(?i)(a){0,24}(a){0,24}(a){0,24}x",
)
# Slow under re.search, where every start position is tried. Keys are matched whole, from one start
# position, so the cost model prices these under the budget; they must then be fast on the longest key.
AUDIT_SEARCH_ONLY = (
    ("a*(a){1365}b", "a" * LONGEST_KEY),
    ("a*(?:aa){600}b", "a" * LONGEST_KEY),
    ("a*(?:a{40}){34}b", "a" * LONGEST_KEY),
    (".*(?:[0-9a-f]{2}){32}$", "a" * (LONGEST_KEY - 1) + "!"),
    ("a*a?a{1300}b", "a" * LONGEST_KEY),
    ("\\w+(?:\\w\\w){16}@", "a" * LONGEST_KEY),
    (".*[0-9a-f]{64}$", "a" * (LONGEST_KEY - 1) + "!"),
    ("a*a{1365}b", "a" * LONGEST_KEY),
)
ORDINARY = (
    r"^[a-z0-9-]{1,64}$",
    r"^order-[0-9]{1,12}$",
    r"^(BR|US)[0-9]{5}$",
    r"^approved$",
    r"^v[0-9]{1,9}\.[0-9]{1,9}$",
    r"^[A-Z]{3}-\d{4}$",
    r"^order-.*$",
    r"^[A-Za-z0-9._:-]+$",
    r"^(?P<tenant>[a-z]{1,32}):[0-9]{1,18}$",
    r"^(?:sale|refund):[0-9a-f]{32}$",
    r"^(?i)[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$".replace("^(?i)", "(?i)^"),
)
# (pattern, adversarial key): accepted shapes that make the matcher work the most on the longest key.
WORST_ACCEPTED = (
    ("^[ab]*c$", "ab" * 512),
    ("^.*x$", "a" * LONGEST_KEY),
    ("^a{0,90}a{0,90}b$", "a" * LONGEST_KEY),
    ("^a?a?a?a?a?a?a?a?a?a?a?a?b$", "a" * LONGEST_KEY),
    ("^a*(?:(a)(a)){180}b$", "a" * LONGEST_KEY),
    ("^[ab]*(?:[ab][ab]){170}c$", "ab" * 512),
    ("^.*(?:[0-9a-f]{2}){32}$", "a" * (LONGEST_KEY - 1) + "!"),
    ("^(?:a|b)(?:a|b)(?:a|b)(?:a|b)(?:a|b)(?:a|b)(?:a|b)(?:a|b)(?:a|b)(?:a|b)(?:a|b)(?:a|b)c$", "ab" * 512),
    ("^(?:(a)|(b)){12}c$", "ab" * 512),
    ("^a{0,60}a{0,60}(?:(a)){130}b$", "a" * LONGEST_KEY),
    ("(?i)^[a-z]*[0-9]$", "A" * LONGEST_KEY),
    ("^\\w*?\\d$", "a" * LONGEST_KEY),
    ("^[^x]*+(?>a{3})$", "a" * LONGEST_KEY),
    ("^a{0,30}a{0,30}a{0,10}b$", "a" * LONGEST_KEY),
    # Shapes of the fuzz audits that stay accepted: groups at the depth limit under a fixed count,
    # {1} wrappers, a quantifier followed by a long fixed repetition and chains of optional atoms.
    ("^a{0,36}a{0,36}(?:" + "(" * 7 + "a" + ")" * 7 + "){130}b$", "a" * LONGEST_KEY),
    ("^a{0,36}a{0,36}" + "(?>" * 8 + "a{120}" + ")" * 8 + "b$", "a" * LONGEST_KEY),
    ("(?i)^a{0,36}a{0,36}(?:(a)(a)(a)(a)){70}b$", "A" * LONGEST_KEY),
    ("(?s)(?:a|)(?:(?:(?:a){1}){1}){2400}$", "a" * (LONGEST_KEY - 1) + "b"),
    ("^a?(?:(?:(?:a){1}){1}){1000}[^a-z]$", "a" * LONGEST_KEY),
    ("^a{0,36}a{0,36}a{1300}b$", "a" * LONGEST_KEY),
    ("^a{0,36}a{0,36}[^b]{1000}b$", "a" * LONGEST_KEY),
    ("^a{0,900}(?:aa){400}b$", "a" * LONGEST_KEY),
    ("^" + "a?" * 10 + "a{1000}b$", "a" * LONGEST_KEY),
    ("^" + "a?" * 10 + "(?:(a)){400}b$", "a" * LONGEST_KEY),
    ("^" + "(?:a|b)" * 10 + "(?:((a))){300}c$", "a" * LONGEST_KEY),
    # The slowest accepted patterns of the directed search and fuzzing, at the edge of the budget.
    ("(?i)^a{0,8}a{0,8}a{0,8}(?:(?:(?:a){1}){1}){906}[^a-z]", "A" * LONGEST_KEY),
    ("(?i)^a{0,36}a{0,36}(?:[0-9a-f]{2}){462}b", "A" * (LONGEST_KEY - 1) + "B"),
    ("^a{0,11}a{0,11}a{0,11}(?:(?:(?:a){1}){1}){374}b", "a" * (LONGEST_KEY - 1) + "b"),
)
# Fuzz audits (REP-01, cycle D2): a repetition of a body that can match the empty string.
ZERO_WIDTH_REPETITIONS = (
    "^(?:\\b){100000000}a$",
    "^(?:\\b){1000000000}[a-z]{1,40}$",
    "(?:^){100000000}a",
    "^(){100000000}a",
    "(?:()){1000000000}a",
    "^(^){4294967294}a",
    "^(?:(?:){60000}){60000}",
    "(?:(?:\\b\\b\\b\\b){60000}){60000}a",
    "^(\\b\\b\\b\\b){1000000000}a",
    "(?:(?:){2000}){2000}x",
    "^(?:(?:(?:){2000}){2000}){2000}$",
    "a?(?:){65535}c",
    "^a*((?:((?:(?:(?>a{0}){1}){100})){1}){64}){2}b",
    "^((?:(?>(?:(?>\\b){16}){100}){100}){2000}){64}",
    "(?:(?>(?>a{0}){64}){16}){8}$",
    "((?:(?:((){64}){8}){1})){64}\\Z",
    "^(?:\\b){2}a$",
    "^(?:$){2}",
    "^(?:a|){3}$",
    "^(?:a?){2}$",
    "^(?:a{0}){2}$",
    "^(?:(?:a{0,3}){1}){2}$",
    "^(?:(?:)|a){2}$",
    "^(?>){5}a$",
    "^(?:\\b)+a$",
    "^(?:\\b){0,5}a$",
)


def _nested(opener: str, levels: int) -> str:
    return opener * levels + "a" + ")" * levels


# Fuzz audits: group nesting the model did not price, and the {1} wrapper.
DEEP_NESTING = (
    "a{0,8}(?:" + _nested("(", 110) + "){500}b$",
    "a{0,8}(?:" + _nested("(", 30) + "){500}b$",
    "a{0,4}(?:" + _nested("(", 30) + "){500}b$",
    "^a{0,36}a{0,36}(?:" + _nested("(", 110) + "){1022}b$",
    "(?i)^a{0,36}a{0,36}(?:" + _nested("(", 110) + "){1022}b$",
    "(?:" + _nested("(", 110) + "){2000}b",
    "a{0,3}" + _nested("(", 100) + "{1200}b",
    "a{0,3}" + _nested("(", 30) + "{1200}b",
    "a{0,3}" + _nested("(", 50) + "{600}b",
    "a{0,3}" + _nested("(?>", 30) + "{780}b",
    "a{0,3}" + _nested("(?>", 16) + "{1200}b",
    "^" + _nested("(", 9) + "$",
    "^" + _nested("(?>", 9) + "$",
    "^" + _nested("(?i:", 9) + "$",
    "^" + "(?:" * 9 + "ab" + "){2}" * 9 + "$",
    "^((?>(?i:((?>(?i:((?>(?:(?:ab){2}c){2})))))))){2}$",
    "(?:a|)(?:" + "(?:" * 28 + "a" + "){1}" * 28 + "){2400}$",
)
AT_THE_DEPTH_LIMIT = (
    "^" + _nested("(", 8) + "$",
    "^" + _nested("(?>", 8) + "$",
    "^" + "(?:" * 8 + "ab" + "){2}" * 8 + "$",
    "^(?:((((((((a))))))))){3}$",
)


def _load(pattern: str, max_length: int = LONGEST_KEY):
    return validate_config({"key_policy": {"pattern": pattern, "max_length": max_length}})


def _match_seconds(pattern: str, key: str) -> float:
    policy = KeyPolicy(pattern=pattern, max_length=LONGEST_KEY)
    started = time.perf_counter()
    try:
        policy.validate_and_qualify(key)
    except InvalidKeyError:
        pass
    return time.perf_counter() - started


class TestRegexCostModel(unittest.TestCase):
    def test_audit_patterns_are_rejected_by_the_loader(self) -> None:
        for pattern in AUDIT_REJECTED:
            with self.subTest(pattern=pattern[:50]):
                with self.assertRaises(ConfigurationError):
                    _load(pattern)

    def test_audit_patterns_that_are_slow_only_under_search_are_cheap_on_a_whole_key(self) -> None:
        for pattern, key in AUDIT_SEARCH_ONLY:
            with self.subTest(pattern=pattern):
                try:
                    _load(pattern)
                except ConfigurationError:
                    continue
                self.assertLess(_match_seconds(pattern, key), 0.5)

    def test_a_repetition_of_a_body_that_can_be_empty_is_rejected(self) -> None:
        for pattern in ZERO_WIDTH_REPETITIONS:
            with self.subTest(pattern=pattern):
                with self.assertRaises(ConfigurationError) as caught:
                    _load(pattern)
                self.assertIn("match the empty string", str(caught.exception))

    def test_group_nesting_deeper_than_eight_levels_is_rejected(self) -> None:
        for pattern in DEEP_NESTING:
            with self.subTest(pattern=pattern[:50]):
                with self.assertRaises(ConfigurationError) as caught:
                    _load(pattern)
                self.assertIn("deeper than 8 levels", str(caught.exception))
        for pattern in AT_THE_DEPTH_LIMIT:
            with self.subTest(pattern=pattern):
                _load(pattern)

    def test_groups_and_iterations_are_steps_of_the_length(self) -> None:
        for pattern, cost in (
            ("^abc$", 3),
            ("^(a)$", 2),
            ("^((a)(b))$", 5),
            ("^(?>ab)$", 3),
            ("^a{3}$", 3),
            ("^(?:a){3}$", 3),
            ("^(?:ab){3}$", 9),
            ("^(a){3}$", 9),
            ("^(?:(?:a){1}){1}$", 2),
            ("^(?:(?:(?:a){1}){1}){2400}$", 7200),
            ("^(?:a|bc){2}$", 2 * 2 * 2 * 3),
        ):
            with self.subTest(pattern=pattern):
                self.assertEqual(regex_safety._cost(pattern, LONGEST_KEY), cost)

    def test_without_the_standard_parser_every_pattern_is_rejected(self) -> None:
        original = regex_safety._parser
        regex_safety._parser = None
        self.addCleanup(setattr, regex_safety, "_parser", original)
        for pattern in ("^approved$", "^[a-z0-9-]{1,64}$"):
            with self.subTest(pattern=pattern):
                with self.assertRaises(ConfigurationError) as caught:
                    _load(pattern)
                self.assertIn("re._parser", str(caught.exception))

    def test_the_module_reaches_the_parser_only_through_getattr(self) -> None:
        with open(regex_safety.__file__, encoding="utf-8") as source:
            imports = [line.strip() for line in source if line.startswith(("import ", "from "))]
        self.assertEqual(
            imports, ["from __future__ import annotations", "import re", "import warnings", "from typing import Any"]
        )

    def test_ordinary_patterns_load(self) -> None:
        for pattern in ORDINARY:
            with self.subTest(pattern=pattern):
                self.assertEqual(_load(pattern).key_policy.pattern, pattern)

    def test_rejected_constructs(self) -> None:
        for pattern in (
            r"^(a)\1$",
            r"^(a)?(?(1)b|c)$",
            r"^a(?=b)b$",
            r"^a(?!b)c$",
            r"^(?<=a)b$",
            r"^(?<!a)b$",
            r"^(?:ab)+$",
            r"^(?:ab)?c$",
            r"^(a)*$",
            r"^(?:a|bc)+$",
            r"^(?:a{2}){1,3}$",
            r"^(?:a+){2,}$",
            r"^a(?#note)$",
            r"(?x)^a$",
            r"^(?x:a)$",
        ):
            with self.subTest(pattern=pattern):
                with self.assertRaises(ConfigurationError):
                    _load(pattern)

    def test_fixed_repetition_may_wrap_groups_and_alternation(self) -> None:
        for pattern in (r"^(?:ab){3}$", r"^(?:(a)|(bc)){4}$", r"^(?:[a-z]{1,3}-){2}x$", r"^(?>ab){2}$"):
            with self.subTest(pattern=pattern):
                _load(pattern)

    def test_the_budget_is_choices_times_length(self) -> None:
        _load("^[a-z]+$")
        with self.assertRaises(ConfigurationError) as caught:
            _load("^[a-z]+:[0-9]+$")
        self.assertIn("bound each quantifier", str(caught.exception))
        _load("^[a-z]+:[0-9]+$", max_length=50)
        self.assertGreaterEqual(MAX_MATCH_COST, 1024 * 1026)

    def test_the_message_names_the_reason_and_the_rewrite(self) -> None:
        for pattern, reason in (
            ("^(?:ab)+$", "repeats more than one character"),
            ("^a(?=b)b$", "lookahead or lookbehind"),
            ("^(a)\\1$", "backreference"),
            ("^a(?#n)$", "inline comment"),
        ):
            with self.subTest(pattern=pattern):
                with self.assertRaises(ConfigurationError) as caught:
                    _load(pattern)
                self.assertIn(reason, str(caught.exception))
                self.assertIn("key_policy.pattern", str(caught.exception))

    def test_accepted_worst_cases_match_the_longest_key_in_under_half_a_second(self) -> None:
        self.assertGreaterEqual(len(WORST_ACCEPTED), 12)
        for pattern, key in WORST_ACCEPTED:
            with self.subTest(pattern=pattern):
                _load(pattern)
                self.assertEqual(len(key), LONGEST_KEY)
                self.assertLess(_match_seconds(pattern, key), 0.5)


class RecordingLogger:
    def __init__(self) -> None:
        self.entries: list[tuple[str, str, dict]] = []

    def log(self, level: str, message: str, **fields: object) -> None:
        self.entries.append((level, message, fields))


class TestClientResetDuringBody(unittest.TestCase):
    def test_a_reset_in_the_middle_of_the_body_is_logged_at_info_only(self) -> None:
        logger = RecordingLogger()
        service = IdempotencyService(InMemoryKeyRepository(), KeyPolicy(), TtlPolicy(), logger)
        server = IdempotencyHttpServer(("127.0.0.1", 0), service, logger)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        client = socket.create_connection(server.server_address, timeout=5)
        client.sendall(
            b"PUT /v1/keys/order-1 HTTP/1.1\r\nHost: test\r\nContent-Type: application/json\r\n"
            b"Content-Length: 200\r\n\r\n{\"partial\":"
        )
        time.sleep(0.2)
        client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh", 1, 0))
        client.close()  # linger zero turns the close into a reset

        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not logger.entries:
            time.sleep(0.02)
        time.sleep(0.2)
        self.assertEqual([entry for entry in logger.entries if entry[0] == "error"], [])
        self.assertIn(("info", "client disconnected"), [entry[:2] for entry in logger.entries])


if __name__ == "__main__":
    unittest.main()
