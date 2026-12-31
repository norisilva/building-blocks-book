"""Dynamic channel templates with filter pipeline, Specification rules, and dispatch builder."""

from __future__ import annotations

import json
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from communication import BLOCK_NAME
from communication.domain.errors import DispatchTooLargeError, TemplateRenderError
from communication.domain.regex_safety import MAX_REGEX_INPUT_CHARS, UnsafePatternError, ensure_safe_pattern

PATH_RE = re.compile(r"^[$@](\.[A-Za-z0-9_-]+)+$")
PLACEHOLDER_RE = re.compile(r"\{\{((?:(?!\{\{).)*?)\}\}", re.DOTALL)
TRACEPARENT_RE = re.compile(r"^00-(?!0{32})([0-9a-f]{32})-(?!0{16})[0-9a-f]{16}-([0-9a-f]{2})$")
FILTER_ARG_RE = re.compile(r"^([a-z_]+)(?:\(([^)]*)\))?$")
MISSING = object()
MAX_EVENT_BYTES = 262144
MAX_SPECIFICATION_DEPTH = 16
LEAF_OPS = {"eq", "neq", "in", "not_in", "exists", "gt", "gte", "lt", "lte", "regex"}
KNOWN_FILTERS = {"upper", "lower", "trim", "currency_cents", "default", "truncate"}


def is_valid_path(value: Any) -> bool:
    return isinstance(value, str) and PATH_RE.fullmatch(value) is not None


def extract_path(path: str, event: dict[str, Any]) -> Any:
    root, *keys = path.split(".")
    cur: Any = event.get("data", MISSING) if root == "$" else event
    for key in keys:
        if not isinstance(cur, dict) or key not in cur:
            return MISSING
        cur = cur[key]
    return cur


def json_equals(a: Any, b: Any) -> bool:
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(json_equals(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(json_equals(a[k], b[k]) for k in a)
    return a == b


def matches_specification(spec: dict[str, Any] | None, event: dict[str, Any]) -> bool:
    if spec is None:
        return True
    if "all" in spec:
        return all(matches_specification(c, event) for c in spec["all"])
    if "any" in spec:
        return any(matches_specification(c, event) for c in spec["any"])
    if "not" in spec:
        return not matches_specification(spec["not"], event)
    val = extract_path(spec["path"], event)
    if "exists" in spec:
        return (val is not MISSING) is bool(spec["exists"])
    if val is MISSING:
        return False
    if "eq" in spec:
        return json_equals(val, spec["eq"])
    if "neq" in spec:
        return not json_equals(val, spec["neq"])
    if "in" in spec:
        return any(json_equals(val, i) for i in spec["in"])
    if "not_in" in spec:
        return not any(json_equals(val, i) for i in spec["not_in"])
    if "regex" in spec:
        return isinstance(val, str) and len(val) <= MAX_REGEX_INPUT_CHARS and re.search(spec["regex"], val) is not None
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    if "gt" in spec:
        return val > spec["gt"]
    if "gte" in spec:
        return val >= spec["gte"]
    if "lt" in spec:
        return val < spec["lt"]
    if "lte" in spec:
        return val <= spec["lte"]
    return False


def validate_specification(spec: Any, prefix: str = "when") -> str | None:
    """Return the location of the first invalid node, or None when the specification is valid."""
    return None if spec is None else _validate_node(spec, prefix, MAX_SPECIFICATION_DEPTH)


def _validate_node(spec: Any, prefix: str, depth_left: int) -> str | None:
    if not isinstance(spec, dict) or not spec or depth_left <= 0:
        return prefix
    for group in ("all", "any"):
        if group in spec:
            return _validate_group(spec, group, prefix, depth_left)
    if "not" in spec:
        return _validate_node(spec["not"], f"{prefix}.not", depth_left - 1) if len(spec) == 1 else prefix
    return _validate_leaf(spec, prefix)


def _validate_group(spec: dict[str, Any], group: str, prefix: str, depth_left: int) -> str | None:
    children = spec[group]
    if len(spec) != 1 or not isinstance(children, list) or not children:
        return prefix
    for index, child in enumerate(children):
        error = _validate_node(child, f"{prefix}.{group}[{index}]", depth_left - 1)
        if error:
            return error
    return None


def _validate_leaf(spec: dict[str, Any], prefix: str) -> str | None:
    ops = set(spec) - {"path"}
    if "path" not in spec or not is_valid_path(spec["path"]) or len(ops) != 1:
        return prefix
    op = next(iter(ops))
    if op not in LEAF_OPS:
        return f"{prefix}.{op}"
    if op in {"in", "not_in"} and not isinstance(spec[op], list):
        return f"{prefix}.{op}"
    if op == "exists" and not isinstance(spec[op], bool):
        return f"{prefix}.{op}"
    if op in {"gt", "gte", "lt", "lte"} and (isinstance(spec[op], bool) or not isinstance(spec[op], (int, float))):
        return f"{prefix}.{op}"
    if op == "regex":
        if not isinstance(spec[op], str):
            return f"{prefix}.{op}"
        try:
            ensure_safe_pattern(spec[op])
        except UnsafePatternError as exc:
            return f"{prefix}.{op}: {exc}"
    return None


def validate_expression(expr: str) -> bool:
    parts = [p.strip() for p in expr.split("|")]
    if not parts or not is_valid_path(parts[0]):
        return False
    for flt in parts[1:]:
        match = FILTER_ARG_RE.fullmatch(flt)
        if not match or match.group(1) not in KNOWN_FILTERS:
            return False
    return True


def _apply_filter(value: Any, filter_expr: str, context: str) -> Any:
    match = FILTER_ARG_RE.fullmatch(filter_expr)
    if not match:
        raise TemplateRenderError(f"{context} invalid filter {filter_expr}")
    name, raw_arg = match.group(1), match.group(2)
    if name == "default":
        if value is MISSING or value is None or value == "":
            return (raw_arg or "").strip().strip('"').strip("'")
        return value
    if value is MISSING:
        return MISSING
    if name == "upper":
        return str(value).upper()
    if name == "lower":
        return str(value).lower()
    if name == "trim":
        return str(value).strip()
    if name == "currency_cents":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TemplateRenderError(f"{context} currency_cents expects number")
        return f"{float(value) / 100:.2f}"
    if name == "truncate":
        limit = int((raw_arg or "100").strip())
        return str(value)[:limit]
    raise TemplateRenderError(f"{context} unknown filter {name}")


@dataclass(frozen=True)
class MessageTemplate:
    name: str
    version: str
    channel_parts: dict[str, dict[str, str]]

    def render(self, channel: str, event: dict[str, Any], channel_cfg: dict[str, Any]) -> dict[str, str]:
        context = f"template {self.name} channel {channel}"

        def _replace(match: re.Match[str]) -> str:
            parts = [p.strip() for p in match.group(1).split("|")]
            val: Any = extract_path(parts[0], event)
            for flt in parts[1:]:
                val = _apply_filter(val, flt, context)
            if val is MISSING:
                raise TemplateRenderError(f"{context} missing field {parts[0]}")
            if isinstance(val, str):
                return val
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise TemplateRenderError(f"{context} field {parts[0]} must be string or number")
            return json.dumps(val)

        rendered = {part: PLACEHOLDER_RE.sub(_replace, raw_text) for part, raw_text in self.channel_parts[channel].items()}
        max_len = channel_cfg.get("max_length")
        if max_len is not None and len(rendered["body"]) > max_len:
            raise TemplateRenderError(f"{context} body exceeds max_length {max_len}")
        if re.search(r"[\r\n]", rendered.get("subject", "")):
            raise TemplateRenderError(f"{context} subject contains newline")
        return rendered


def deterministic_id(role: str, source_origin: str, origin_id: str, *extras: str) -> str:
    payload = json.dumps([role, source_origin, origin_id, *extras], ensure_ascii=False, separators=(",", ":"))
    return str(uuid.uuid5(uuid.NAMESPACE_URL, payload))


OPTIONAL_ATTRIBUTES: dict[str, type] = {"subject": str, "dedupverified": bool}


def continue_traceparent(raw: Any, hex_gen=secrets.token_hex) -> str:
    match = TRACEPARENT_RE.fullmatch(raw) if isinstance(raw, str) else None
    trace_id, flags = match.groups() if match else (hex_gen(16), "01")
    return f"00-{trace_id}-{hex_gen(8)}-{flags}"


def select_rules(rules: list[dict[str, Any]], event: dict[str, Any], match_strategy: str) -> list[dict[str, Any]]:
    matched = [r for r in rules if matches_specification(r.get("when"), event)]
    if match_strategy == "all_matches":
        return matched
    return matched[:1]


def build_dispatches(
    config: dict[str, Any],
    templates: dict[str, MessageTemplate],
    matched_rules: list[dict[str, Any]],
    origin: dict[str, Any],
    now: datetime,
    hex_gen=secrets.token_hex,
) -> list[dict[str, Any]]:
    if not isinstance(origin, dict) or not isinstance(origin.get("data"), dict):
        raise TemplateRenderError("event missing object data")
    for attr in ("id", "source", "type"):
        if not isinstance(origin.get(attr), str) or not origin[attr]:
            raise TemplateRenderError(f"event missing attribute {attr}")

    channels_cfg = config["channels"]
    on_missing_var = config.get("on_missing_variable", "dead_letter")
    out_cfg = config["output"]
    src_topic = config["source"]["topic"]
    src, eid = origin["source"], origin["id"]
    corr = origin.get("correlationid")
    dispatches: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()

    for rule in matched_rules:
        tpl_name = rule["template"]
        tpl = templates[tpl_name]
        for ch_name in rule["channels"]:
            if (tpl_name, ch_name) in seen_pairs:
                continue
            ch_cfg = channels_cfg[ch_name]
            recipient = extract_path(ch_cfg["recipient_path"], origin)
            if recipient is MISSING or not isinstance(recipient, str) or not recipient.strip():
                continue
            try:
                content = tpl.render(ch_name, origin, ch_cfg)
            except TemplateRenderError:
                if on_missing_var == "skip_channel":
                    continue
                raise
            seen_pairs.add((tpl_name, ch_name))
            data: dict[str, Any] = {
                "channel": ch_name,
                "recipient": recipient.strip(),
                "template": tpl_name,
                "template_version": tpl.version,
                **content,
            }
            if ch_cfg.get("metadata"):
                data["metadata"] = dict(ch_cfg["metadata"])
            envelope: dict[str, Any] = {
                "specversion": "1.0",
                "id": deterministic_id("communication", src, eid, tpl_name, ch_name),
                "source": f"urn:block:{BLOCK_NAME}:{config['subscription']}",
                "type": out_cfg["event_type"],
                "time": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "datacontenttype": "application/json",
                "correlationid": corr if isinstance(corr, str) and corr else deterministic_id("correlation", src, eid),
                "traceparent": continue_traceparent(origin.get("traceparent"), hex_gen),
                "sourcetopic": src_topic,
                "sourceid": eid,
                "data": data,
            }
            for opt, expected in OPTIONAL_ATTRIBUTES.items():
                if isinstance(origin.get(opt), expected):
                    envelope[opt] = origin[opt]
            dispatches.append(envelope)
    return dispatches


def ensure_publishable(dispatches: list[dict[str, Any]]) -> None:
    """Fail before the first publish when any dispatch cannot be serialized or is too large."""
    for dispatch in dispatches:
        try:
            size = len(json.dumps(dispatch, ensure_ascii=False, allow_nan=False).encode("utf-8"))
        except ValueError as exc:
            raise TemplateRenderError(f"dispatch is not serializable {exc}") from None
        if size > MAX_EVENT_BYTES:
            raise DispatchTooLargeError(f"dispatch has {size} bytes, limit is {MAX_EVENT_BYTES}")
