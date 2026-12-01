"""Capture customer lifecycle/risk scores daily; the primary key makes reruns safe."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

from app.analytics import capture_behavior_snapshot

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("segment-scheduler")


def main() -> None:
    while True:
        try:
            result = capture_behavior_snapshot()
            logger.info("Daily lifecycle snapshot stored: %s", result)
        except Exception:
            logger.exception("Daily lifecycle snapshot failed; will retry next cycle")
        now = datetime.now(timezone.utc)
        next_run = (now + timedelta(days=1)).replace(hour=0, minute=10, second=0, microsecond=0)
        time.sleep(max(60, (next_run-now).total_seconds()))


if __name__ == "__main__":
    main()
