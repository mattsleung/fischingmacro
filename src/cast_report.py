"""Read local visual cast history without controlling the game."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from pathlib import Path


def summarize(records: list[dict]) -> dict:
    counts = Counter(record.get("result", "unconfirmed") for record in records)
    first_by_day: dict[str, str] = {}
    for record in records:
        try:
            day = datetime.fromisoformat(record["at_utc"]).astimezone().date().isoformat()
        except (KeyError, TypeError, ValueError):
            continue
        first_by_day.setdefault(day, record.get("result", "unconfirmed"))
    streak = 0
    for record in reversed(records):
        if record.get("result") != "Perfect":
            break
        streak += 1
    return {"total": len(records), "counts": counts,
            "first_days": len(first_by_day),
            "perfect_first_days": sum(result == "Perfect"
                                      for result in first_by_day.values()),
            "perfect_streak": streak}


def main() -> None:
    path = Path(__file__).resolve().parents[1] / "cast_history.jsonl"
    if not path.exists():
        print(f"No cast history yet: {path}")
        return
    records = []
    with path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                print(f"Skipped unreadable history line {line_number}.")
                continue
            if isinstance(record, dict):
                records.append(record)
    report = summarize(records)
    print(f"Visual casts: {report['total']}")
    print("Results: " + ", ".join(f"{name} {count}" for name, count in
                                sorted(report["counts"].items())))
    print(f"Perfect first casts of the day: {report['perfect_first_days']} "
          f"of {report['first_days']}")
    print(f"Current Perfect streak: {report['perfect_streak']}")
    if records:
        latest = records[-1]
        print(f"Latest: {latest.get('result', 'unconfirmed')}; "
              f"hold {latest.get('hold_ms', '?')} ms; "
              f"lead {latest.get('lead_ms', '?')} ms")


if __name__ == "__main__":
    main()
