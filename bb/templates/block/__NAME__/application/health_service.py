"""Use case that reports the health of the block."""

from __future__ import annotations

from __NAME__.domain.health import HealthReport


class HealthService:
    def report(self) -> HealthReport:
        return HealthReport(status="ok", ready=True)
