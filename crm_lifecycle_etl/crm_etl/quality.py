"""Bad-run detection. Checked after transform and BEFORE anything is loaded: if a gate fails,
the warehouse and the queue files keep yesterday's good data and the run is marked failed."""
from __future__ import annotations

from collections import Counter

from .config import Rules
from .extract import RawRow
from .transform import CleanData


class QualityGateError(RuntimeError):
    """The extract looks wrong enough that loading it would do more harm than good."""


def check(raw: dict[str, list[RawRow]], data: CleanData, rules: Rules, last_good_leads: int | None) -> list[str]:
    """Raise QualityGateError listing every breached gate; return the gates that passed (for the log)."""
    q = rules.quality
    failures: list[str] = []
    passed: list[str] = []

    rejected = Counter(r.source_file for r in data.rejects)
    for file, rows in raw.items():
        if not rows:
            failures.append(f"{file} is empty")
            continue
        rate = rejected[file] / len(rows)
        line = f"{file}: {rejected[file]}/{len(rows)} rows rejected ({rate:.1%}, limit {q['max_reject_rate']:.0%})"
        (failures if rate > q["max_reject_rate"] else passed).append(line)

    if len(data.leads) < q["min_leads"]:
        failures.append(f"only {len(data.leads)} clean leads (minimum {q['min_leads']})")

    if last_good_leads:
        drop = 1 - len(data.leads) / last_good_leads
        line = (f"clean leads {len(data.leads)} vs {last_good_leads} in the last good run "
                f"({drop:+.0%} drop, limit {q['max_lead_drop_vs_last_run']:.0%})")
        (failures if drop > q["max_lead_drop_vs_last_run"] else passed).append(line)

    if failures:
        raise QualityGateError("; ".join(failures))
    return passed
