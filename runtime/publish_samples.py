"""Publishes sample challenge events into the local transport."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from runtime.environment import REPO_ROOT, http_json


def publish_samples(samples_dir: Path, transport_url: str) -> dict[str, int]:
    base = transport_url.rstrip("/")
    counts: dict[str, int] = {}
    for file_path in sorted(samples_dir.glob("*.json")):
        topic = file_path.stem.replace("-", ".", 1)
        events = json.loads(file_path.read_text(encoding="utf-8-sig"))
        for event in events:
            http_json("POST", f"{base}/v1/topics/{topic}/messages", event, "application/cloudevents+json")
        counts[topic] = len(events)
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Publish sample events to local transport.")
    parser.add_argument("--samples", default=str(REPO_ROOT / "challenge/samples"))
    parser.add_argument("--transport-url", default="http://127.0.0.1:8090")
    args = parser.parse_args(argv)
    counts = publish_samples(Path(args.samples), args.transport_url)
    for topic, count in counts.items():
        print(f"{topic} {count} events published")
    return 0


if __name__ == "__main__":
    sys.exit(main())
