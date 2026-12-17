"""Lead score: recent, high-intent behaviour counts most.

score = min(cap, sum(points[type] * 0.5 ** (age_days / half_life)))   for activities within lookback

Why decay? A demo request yesterday and one six months ago are not the same lead. A 30-day
half-life means last month's activity counts half as much as today's.
"""
from __future__ import annotations

from datetime import date
from typing import Iterable

from .config import Rules
from .models import Activity


def lead_score(activities: Iterable[Activity], as_of: date, rules: Rules) -> float:
    total = 0.0
    for a in activities:
        age = (as_of - a.activity_date).days
        if age < 0 or age > rules.lookback_days:   # not happened yet (replay), or too old to matter
            continue
        total += rules.points[a.activity_type] * 0.5 ** (age / rules.half_life_days)
    return round(min(total, rules.score_cap), 1)
