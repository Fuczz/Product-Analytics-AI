"""Read-only contract check for explainable customer lifecycle segments."""
from __future__ import annotations

from sqlalchemy import text

from app.analytics import BEHAVIOR_SEGMENTS, behavior_segments
from app.db import engine


def main() -> None:
    groups = behavior_segments()
    with engine.connect() as conn:
        expected = conn.execute(text("SELECT count(*) FROM commerce.customers WHERE active")).scalar_one()
    assert sum(group["customers"] for group in groups) == expected
    assert len({group["key"] for group in groups}) == len(groups)
    assert {group["key"] for group in groups} <= set(BEHAVIOR_SEGMENTS)
    assert abs(sum(group["pct"] for group in groups) - (1.0 if expected else 0.0)) <= 0.001
    for group in groups:
        assert group["description"] and group["recommended_action"]
        assert 0 <= group["pct"] <= 1
        assert all(value >= 0 for value in group["evidence"].values())
    print(f"PASS: {expected} active customer accounts assigned once across {len(groups)} explainable groups")


if __name__ == "__main__":
    main()
