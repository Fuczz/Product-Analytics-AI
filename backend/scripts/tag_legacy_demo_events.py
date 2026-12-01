"""Safely mark the exact deterministic 100k-event legacy demo cohort.

Dry-run by default. ``--apply`` only adds provenance keys to JSONB properties;
it never changes event IDs, timestamps, payload values, or row counts.
"""
import argparse
import os
import uuid

import psycopg2
from psycopg2.extras import Json

NAMESPACE = uuid.UUID("b5094d84-c4d2-4c8f-93b4-31f26b7c87a2")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="add demo provenance metadata")
    args = parser.parse_args()
    sessions = [str(uuid.uuid5(NAMESPACE, f"session:{i}")) for i in range(200_000)]
    dsn = os.getenv("DATABASE_URL", "postgresql://analytics:analytics@localhost:5432/analytics")
    with psycopg2.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM analytics.events")
        before = cur.fetchone()[0]
        cur.execute("""SELECT count(*), count(*) FILTER (WHERE properties->>'demo_simulated'='true')
                       FROM analytics.events WHERE session_id::text=ANY(%s)""", (sessions,))
        candidate_count, already_tagged = cur.fetchone()
        print(f"events_before={before} exact_legacy_cohort_events={candidate_count} already_tagged={already_tagged}")
        if candidate_count != 100_000:
            raise RuntimeError("Expected exactly 100,000 events in deterministic legacy cohort; refusing to apply.")
        if not args.apply:
            print("DRY RUN: no database rows changed. Re-run with --apply to add provenance only.")
            return
        cur.execute("""UPDATE analytics.events
                       SET properties=coalesce(properties,'{}'::jsonb) || %s
                       WHERE session_id::text=ANY(%s)
                         AND coalesce(properties->>'demo_simulated','false')<>'true'""",
                    (Json({"demo_simulated": True, "demo_seed": "generate_events-legacy-v1"}), sessions))
        changed = cur.rowcount
        cur.execute("SELECT count(*) FROM analytics.events")
        after = cur.fetchone()[0]
        cur.execute("""SELECT count(*) FROM analytics.events
                       WHERE session_id::text=ANY(%s) AND properties->>'demo_simulated'='true'""", (sessions,))
        tagged = cur.fetchone()[0]
        if after != before or changed != 100_000 or tagged != 100_000:
            raise RuntimeError(f"Postcondition failed: before={before} after={after} changed={changed} tagged={tagged}")
        print(f"APPLIED: tagged={changed} events_after={after}; event count and original event data are preserved.")


if __name__ == "__main__":
    main()
