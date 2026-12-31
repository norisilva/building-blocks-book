"""Starts and stops the full stack as independent OS processes without importing block code."""

from __future__ import annotations

import http.client
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from runtime.process_guard import ChildGuard

REPO_ROOT = Path(__file__).resolve().parents[1]
STARTUP_TIMEOUT_SECONDS = 60
PORT_BUSY_EXIT = 3
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class EnvironmentError(Exception):
    """Raised when the local runtime stack fails to start or is misused."""


@dataclass(frozen=True)
class ProcessSpec:
    name: str
    module: str
    env_prefix: str
    workdir: Path | None = None
    has_config: bool = False


PROCESS_SPECS = {
    spec.name: spec
    for spec in (
        ProcessSpec("local-transport", "local_transport", "TRANSPORT", REPO_ROOT / "tools/local-transport"),
        ProcessSpec("idempotency", "idempotency", "IDEMPOTENCY", REPO_ROOT / "blocks/idempotency"),
        ProcessSpec("catalog", "catalog", "CATALOG", REPO_ROOT / "blocks/catalog"),
        ProcessSpec("distributor", "distributor", "DISTRIBUTOR", REPO_ROOT / "blocks/distributor", True),
        ProcessSpec("communication", "communication", "COMMUNICATION", REPO_ROOT / "blocks/communication", True),
        ProcessSpec("product", "product", "PRODUCT"),
        ProcessSpec("ingestion", "ingestion", "INGESTION", REPO_ROOT / "blocks/ingestion", True),
    )
}
PROCESS_ORDER = tuple(PROCESS_SPECS)


def http_json(method: str, url: str, body: Any = None, content_type: str = "application/json") -> Any:
    payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": content_type}, method=method)
    try:
        with _OPENER.open(req, timeout=10) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else None
    except http.client.HTTPException as exc:
        raise urllib.error.URLError(exc) from exc


def deep_merge(base: Any, override: Any) -> Any:
    if not (isinstance(base, dict) and isinstance(override, dict)):
        return override
    return base | {k: deep_merge(base.get(k), v) for k, v in override.items()}


class ManagedProcess:
    def __init__(
        self, spec: ProcessSpec, args: list[str], cwd: Path, env: dict[str, str], guard: ChildGuard, on_log=None
    ) -> None:
        self._name = spec.name
        self._on_log = on_log
        self._announced: queue.Queue[int | None] = queue.Queue()
        self.recent_lines: deque[str] = deque(maxlen=30)
        self._popen = subprocess.Popen(
            [sys.executable, "-m", spec.module, *args],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            **guard.popen_options(),
        )
        guard.adopt(self._popen)
        self._reader = threading.Thread(target=self._drain_stderr, daemon=True)
        self._reader.start()

    def _drain_stderr(self) -> None:
        assert self._popen.stderr is not None
        for line in self._popen.stderr:
            cleaned = line.rstrip()
            self.recent_lines.append(cleaned)
            port = _extract_listening_port(cleaned)
            if port is not None:
                self._announced.put(port)
            if self._on_log:
                self._on_log(self._name, cleaned)
        self._announced.put(None)

    def wait_for_port(self, timeout_seconds: float) -> int | None:
        try:
            return self._announced.get(timeout=max(0.0, timeout_seconds))
        except queue.Empty:
            return None

    def exit_code(self) -> int | None:
        return self._popen.poll()

    def stop(self) -> None:
        self._popen.kill()
        self._popen.wait()
        self._reader.join()
        if self._popen.stderr:
            self._popen.stderr.close()


def _extract_listening_port(line: str) -> int | None:
    try:
        parsed = json.loads(line)
    except ValueError:
        return None
    if not isinstance(parsed, dict) or parsed.get("message") != "listening":
        return None
    port = parsed.get("port")
    return port if isinstance(port, int) and not isinstance(port, bool) else None


class LocalEnvironment:
    """Context manager orchestrating all building blocks and the challenge product."""

    def __init__(
        self,
        challenge_dir: Path,
        decision_file: Path | None = None,
        free_ports: bool = True,
        transport_url: str | None = None,
        overrides: dict[str, dict[str, Any]] | None = None,
        on_log=None,
        deferred: tuple[str, ...] = (),
    ) -> None:
        self._overrides = overrides or {}
        for name in self._overrides:
            if not _get_spec(name).has_config:
                raise EnvironmentError(f"Process {name} does not use a JSON config file")
        self._challenge_dir = Path(challenge_dir)
        self._decision_file = decision_file
        self._free_ports = free_ports
        self._external_transport = transport_url is not None
        self._on_log = on_log
        self._deferred = deferred
        self._processes: dict[str, ManagedProcess] = {}
        self._tmp: tempfile.TemporaryDirectory[str] | None = None
        self._guard = ChildGuard()
        self.workdir: Path | None = None
        self.urls: dict[str, str] = {}
        if self._external_transport and transport_url:
            self.urls["local-transport"] = transport_url.rstrip("/")

    def __enter__(self) -> LocalEnvironment:
        try:
            self._stage_challenge()
            if not self._external_transport:
                self.start("local-transport")
            self._subscribe_outputs()
            for name in PROCESS_ORDER[1:]:
                if name not in self._deferred:
                    self.start(name)
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def start(self, name: str) -> None:
        spec = self._own_spec(name)
        if name in self._processes:
            raise EnvironmentError(f"Process {name} is already running")
        deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
        restarting = name in self.urls
        while True:
            proc = self._spawn(spec)
            self._processes[name] = proc
            port = proc.wait_for_port(deadline - time.monotonic())
            if port is not None:
                break
            self.stop(name)
            busy = proc.exit_code() == PORT_BUSY_EXIT
            if not (restarting and busy) or time.monotonic() > deadline:
                reason = "port already in use - retry with --free-ports" if busy else "failed to announce port"
                raise _startup_error(name, reason, proc)
            time.sleep(0.2)
        self.urls[name] = f"http://127.0.0.1:{port}"
        self._wait_ready(name, proc, deadline)

    def stop(self, name: str) -> None:
        self._own_spec(name)
        proc = self._processes.pop(name, None)
        if proc:
            proc.stop()

    def crashed(self) -> list[str]:
        return [name for name, proc in self._processes.items() if proc.exit_code() is not None]

    def close(self) -> None:
        for name in reversed(list(self._processes)):
            self.stop(name)
        self._guard.close()
        if self._tmp:
            self._tmp.cleanup()
            self._tmp = None

    def _own_spec(self, name: str) -> ProcessSpec:
        spec = _get_spec(name)
        if name == "local-transport" and self._external_transport:
            raise EnvironmentError("External transport is not managed by this environment")
        return spec

    def _stage_challenge(self) -> None:
        missing = [part for part in ("product", "config") if not (self._challenge_dir / part).is_dir()]
        if missing:
            raise EnvironmentError(f"{self._challenge_dir} is not a product directory (missing {', '.join(missing)})")
        if self._decision_file and not self._decision_file.is_file():
            raise EnvironmentError(f"decision file does not exist: {self._decision_file}")
        self._tmp = tempfile.TemporaryDirectory(prefix="bb-stack-", ignore_cleanup_errors=True)
        self.workdir = Path(self._tmp.name)
        for part in ("product", "config"):
            shutil.copytree(
                self._challenge_dir / part,
                self.workdir / part,
                ignore=shutil.ignore_patterns("__pycache__"),
            )
        if self._decision_file:
            shutil.copyfile(self._decision_file, self.workdir / "product/decision.py")

    def _subscribe_outputs(self) -> None:
        transport = self.urls["local-transport"]
        assert self.workdir is not None
        for topic in output_topics(self.workdir / "config"):
            try:
                http_json("PUT", f"{transport}/v1/topics/{topic}/subscriptions/audit", {})
            except urllib.error.HTTPError as err:
                with err:
                    raise EnvironmentError(f"transport at {transport} refused the subscription to {topic} (HTTP {err.code})") from err
            except OSError as err:
                raise EnvironmentError(f"transport at {transport} is unreachable ({err})") from err

    def _spawn(self, spec: ProcessSpec) -> ManagedProcess:
        assert self.workdir is not None
        args = ["--config", str(self._prepare_config(spec.name))] if spec.has_config else []
        return ManagedProcess(spec, args, spec.workdir or self.workdir, self._build_env(spec), self._guard, self._on_log)

    def _build_env(self, spec: ProcessSpec) -> dict[str, str]:
        assert self.workdir is not None
        env = dict(os.environ)
        env[f"{spec.env_prefix}_HOST"] = "127.0.0.1"
        env[f"{spec.env_prefix}_DATA"] = str(self.workdir / "data" / spec.name)
        env["CATALOG_ROOTS"] = str(REPO_ROOT / "blocks")
        if spec.name in self.urls:
            env[f"{spec.env_prefix}_PORT"] = str(urlsplit(self.urls[spec.name]).port)
        elif self._free_ports:
            env[f"{spec.env_prefix}_PORT"] = "0"
        if spec.has_config:
            env["TRANSPORT_URL"] = self.urls["local-transport"]
        return env

    def _prepare_config(self, name: str) -> Path:
        assert self.workdir is not None
        cfg_path = self.workdir / "config" / f"{name}.json"
        cfg = _read_json(cfg_path)
        cfg = deep_merge(cfg, {"transport": {"url": self.urls["local-transport"]}})
        if "idempotency" in cfg and "idempotency" in self.urls:
            cfg["idempotency"]["url"] = self.urls["idempotency"]
        if "destination" in cfg and "product" in self.urls:
            for key in ("url", "health_url"):
                if key in cfg["destination"]:
                    path = urlsplit(cfg["destination"][key]).path
                    cfg["destination"][key] = self.urls["product"] + path
        cfg = deep_merge(cfg, self._overrides.get(name, {}))
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        return cfg_path

    def _wait_ready(self, name: str, proc: ManagedProcess, deadline: float) -> None:
        while time.monotonic() < deadline and proc.exit_code() is None:
            if _is_ready(self.urls[name]):
                return
            time.sleep(0.05)
        raise _startup_error(name, "did not become ready", proc)


def output_topics(config_dir: Path) -> tuple[str, ...]:
    """Topics the product publishes to outward, read from its distributor and communication configs."""
    distributor = _read_json(config_dir / "distributor.json")
    communication = _read_json(config_dir / "communication.json")
    topics = [target["topic"] for target in distributor.get("targets", []) if "topic" in target]
    if "topic" in communication.get("output", {}):
        topics.append(communication["output"]["topic"])
    return tuple(dict.fromkeys(topics))


def _read_json(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as err:
        raise EnvironmentError(f"cannot read the configuration {path.name}: {err}") from err
    if not isinstance(document, dict):
        raise EnvironmentError(f"the configuration {path.name} must be a JSON object")
    return document


def _get_spec(name: str) -> ProcessSpec:
    if name not in PROCESS_SPECS:
        raise EnvironmentError(f"Unknown process {name}")
    return PROCESS_SPECS[name]


def _is_ready(url: str) -> bool:
    try:
        health = http_json("GET", f"{url}/health")
    except urllib.error.HTTPError as err:
        with err:
            try:
                health = json.loads(err.read())
            except ValueError:
                health = {}
    except (OSError, ValueError):
        return False
    return isinstance(health, dict) and health.get("ready") is True


def _startup_error(name: str, reason: str, proc: ManagedProcess) -> EnvironmentError:
    tail = "\n".join(proc.recent_lines) or "no log output"
    return EnvironmentError(f"{name} {reason}\n{tail}")
