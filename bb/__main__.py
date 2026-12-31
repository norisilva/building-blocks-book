"""Unified Golden Path CLI entrypoint - python -m bb <command>."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import traceback
from pathlib import Path

from bb.product import GENERATED_PARTS, init_product
from bb.scaffold import SHAPES, scaffold_block
from bb.tfcheck import find_terraform, run_tf_check

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCALES = ("en", "pt-BR")
USAGE_ERROR_EXIT_CODE = 2
INTERNAL_ERROR_EXIT_CODE = 70
DEBUG_ENV_VAR = "BB_DEBUG"
EXPECT_BLOCKS_FLAG = "--expect-blocks"


class UsageError(Exception):
    """Bad input from the person at the terminal; reported in one line, without a traceback."""


def _cmd_verify(args: argparse.Namespace) -> int:
    env = dict(os.environ, PYTHONPATH=str(REPO_ROOT / "tools/verifier"))
    verifier = [sys.executable, "-m", "verifier"]
    verifier_help = ""
    if args.expect_blocks is not None:
        verifier_help = subprocess.run(
            [*verifier, "--help"], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace"
        ).stdout
    blocks_dir = str(Path(args.blocks_dir).resolve())
    cmd = verifier + build_verify_args(blocks_dir, args.as_json, args.expect_blocks, verifier_help)
    return subprocess.run(cmd, env=env).returncode


def build_verify_args(blocks_dir: str, as_json: bool, expect_blocks: int | None, verifier_help: str) -> list[str]:
    """An expected count the verifier cannot check is an error: dropping it would pass with blocks missing."""
    cmd = ["--blocks-dir", blocks_dir]
    if as_json:
        cmd.append("--json")
    if expect_blocks is not None:
        if EXPECT_BLOCKS_FLAG not in verifier_help:
            raise UsageError(f"this verifier does not support {EXPECT_BLOCKS_FLAG}")
        cmd.extend([EXPECT_BLOCKS_FLAG, str(expect_blocks)])
    return cmd


def _cmd_discover(args: argparse.Namespace) -> int:
    env = dict(os.environ, PYTHONPATH=str(REPO_ROOT / "blocks/catalog"))
    script = (
        "import json, sys; from pathlib import Path;"
        "sys.stdout.reconfigure(encoding='utf-8');"
        "from catalog.config.loader import validate_config;"
        "from catalog.bootstrap import build_service;"
        "cfg = validate_config({'roots': [sys.argv[1]]});"
        "svc = build_service(cfg);"
        "print(json.dumps(svc.search(sys.argv[2], sys.argv[3] or None, sys.argv[4]), indent=2, ensure_ascii=False))"
    )
    return subprocess.run(
        [sys.executable, "-c", script, str(REPO_ROOT / "blocks"), args.query, args.shape or "", args.locale],
        env=env,
    ).returncode


def _cmd_scaffold(args: argparse.Namespace) -> int:
    blocks_dir = Path(args.blocks_dir).resolve()
    if not blocks_dir.is_dir():
        raise UsageError(f"blocks directory does not exist: {blocks_dir}")
    try:
        created = scaffold_block(args.name, args.shape, blocks_dir)
    except (ValueError, FileExistsError) as exc:
        raise UsageError(str(exc)) from exc
    print(f"Scaffolded building block at {created}")
    return 0


def _cmd_init_product(args: argparse.Namespace) -> int:
    target = Path(args.dir).resolve()
    try:
        created = init_product(target, args.name, force=args.force)
    except (ValueError, FileExistsError) as exc:
        raise UsageError(str(exc)) from exc
    except OSError as exc:
        raise UsageError(f"cannot write the product to {target}: {exc}") from exc
    print(f"Initialized product Golden Path at {created}")
    print(f'Next: python -m bb validate "{created / "config"}" then python -m bb up --dir "{created}" --free-ports')
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    cfg_dir = Path(args.config_dir).resolve()
    checks = [
        ("idempotency", "idempotency.json", "from idempotency.config.loader import load_config; load_config(sys.argv[1], {})"),
        ("catalog", "catalog.json", "from catalog.config.loader import load_config; load_config(sys.argv[1], {})"),
        ("ingestion", "ingestion.json", "from ingestion.config.loader import load_config; load_config(sys.argv[1], {})"),
        ("distributor", "distributor.json", "from distributor.config.loader import load_config; load_config(sys.argv[1], {})"),
        ("communication", "communication.json", "from communication.config.loader import load_config_and_templates; load_config_and_templates(sys.argv[1], {})"),
    ]
    if not cfg_dir.is_dir():
        raise UsageError(f"configuration directory does not exist: {cfg_dir}")
    present = [check for check in checks if (cfg_dir / check[1]).is_file()]
    if not present:
        expected = ", ".join(fname for _block, fname, _snippet in checks)
        raise UsageError(f"no block configuration found in {cfg_dir} (expected any of {expected})")
    rc = 0
    for block, fname, snippet in present:
        env = dict(os.environ, PYTHONPATH=str(REPO_ROOT / "blocks" / block))
        res = subprocess.run(
            [sys.executable, "-c", f"import sys; {snippet}", str(cfg_dir / fname)],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if res.returncode == 0:
            print(f"{fname} valid")
        else:
            print(f"{fname} invalid: {_last_line(res.stderr)}")
            rc = 1
    return rc


def _last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else "unknown error"


def _cmd_up(args: argparse.Namespace) -> int:
    """Runs the stack in this process: an intermediate process would survive a kill of `bb up`."""
    from runtime import up
    from runtime.environment import EnvironmentError as StackError

    if args.decision and not Path(args.decision).is_file():
        raise UsageError(f"decision file does not exist: {Path(args.decision).resolve()}")
    try:
        return up.main(build_up_args(args.dir, args.decision, args.free_ports, args.transport_url))
    except StackError as exc:
        raise UsageError(str(exc)) from exc
    except OSError as exc:
        raise UsageError(f"cannot start the stack: {exc}") from exc


def build_up_args(
    product_dir: str | None, decision: str | None, free_ports: bool, transport_url: str | None
) -> list[str]:
    cmd: list[str] = []
    if product_dir:
        cmd.extend(["--dir", str(_product_dir(product_dir))])
    if decision:
        cmd.extend(["--decision", decision])
    if free_ports:
        cmd.append("--free-ports")
    if transport_url:
        cmd.extend(["--transport-url", transport_url])
    return cmd


def _product_dir(raw: str) -> Path:
    resolved = Path(raw).resolve()
    missing = [part for part in GENERATED_PARTS if not (resolved / part).is_dir()]
    if missing:
        raise UsageError(f"not a product directory: {resolved} (missing {', '.join(missing)})")
    return resolved


def _cmd_test(_args: argparse.Namespace) -> int:
    return subprocess.run([sys.executable, str(REPO_ROOT / "run_tests.py")], cwd=REPO_ROOT).returncode


def _cmd_tf_check(_args: argparse.Namespace) -> int:
    tf_bin = find_terraform(os.environ)
    if not tf_bin:
        print("bb: error: terraform binary not found (install it, put it on PATH or set TF_CMD)", file=sys.stderr)
        return 1
    return run_tf_check(REPO_ROOT, tf_bin)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bb", description="Building Blocks Golden Path CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_verify = sub.add_parser("verify", help="Run all 16 Architectural Fitness Functions")
    p_verify.add_argument("--blocks-dir", default=str(REPO_ROOT / "blocks"))
    p_verify.add_argument("--json", action="store_true", dest="as_json")
    p_verify.add_argument(
        EXPECT_BLOCKS_FLAG, type=int, default=None, metavar="N", help="Fail unless exactly N blocks are verified"
    )
    p_verify.set_defaults(func=_cmd_verify)

    p_disc = sub.add_parser("discover", help="Search building blocks in EN or PT-BR")
    p_disc.add_argument("--query", default="")
    p_disc.add_argument("--shape", choices=SHAPES, default=None)
    p_disc.add_argument("--locale", choices=LOCALES, default="en")
    p_disc.set_defaults(func=_cmd_discover)

    p_scaf = sub.add_parser("scaffold", help="Generate a new verifier-compliant building block")
    p_scaf.add_argument("name")
    p_scaf.add_argument("--shape", choices=SHAPES, default="event-driven-capability")
    p_scaf.add_argument("--blocks-dir", default=str(REPO_ROOT / "blocks"))
    p_scaf.set_defaults(func=_cmd_scaffold)

    p_init = sub.add_parser("init-product", help="Generate a runnable product wired to the blocks")
    p_init.add_argument("name")
    p_init.add_argument("--dir", required=True)
    p_init.add_argument("--force", action="store_true", help="Regenerate product/ and config/ if they exist")
    p_init.set_defaults(func=_cmd_init_product)

    p_val = sub.add_parser("validate", help="Validate product JSON configurations against block schemas")
    p_val.add_argument("config_dir")
    p_val.set_defaults(func=_cmd_validate)

    p_up = sub.add_parser("up", help="Start full local building blocks stack")
    p_up.add_argument("--dir", default=None, help="Product directory with product/ and config/ (default: challenge)")
    p_up.add_argument("--decision", default=None, help="Path of the decision file to run instead of the product's own")
    p_up.add_argument("--free-ports", action="store_true", help="Pick free local ports instead of the fixed ones")
    p_up.add_argument("--transport-url", default=None, help="Use an already running transport instead of starting one")
    p_up.set_defaults(func=_cmd_up)

    p_test = sub.add_parser("test", help="Run all repository test suites")
    p_test.set_defaults(func=_cmd_test)

    p_tf = sub.add_parser("tf-check", help="Run terraform fmt, validate and test on every module and example (binary: TF_CMD or PATH)")
    p_tf.set_defaults(func=_cmd_tf_check)

    parsed = parser.parse_args(argv)
    try:
        return parsed.func(parsed)
    except UsageError as exc:
        print(f"bb: error: {exc}", file=sys.stderr)
        return USAGE_ERROR_EXIT_CODE
    except Exception as exc:  # last-resort net: a defect must not reach the terminal as a traceback
        if os.environ.get(DEBUG_ENV_VAR):
            traceback.print_exc()
        print(f"bb: internal error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return INTERNAL_ERROR_EXIT_CODE


if __name__ == "__main__":
    sys.exit(main())
