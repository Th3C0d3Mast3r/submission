"""Load and validate config/rules.toml into a typed, immutable object."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from .parsers import ACTIVITY_TYPES

TEAMS = ("Inside Sales", "Enterprise Sales", "Customer Success (Onboarding)", "Service", "Renewals",
         "Win-back", "Account Management", "Marketing Nurture", "Reactivation")
_DYNAMIC_TEAMS = ("by_size", "by_cooloff")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Stage:
    key: str
    name: str
    team: str


@dataclass(frozen=True)
class Rules:
    version: str
    half_life_days: float
    lookback_days: int
    score_cap: float
    points: Mapping[str, float]
    t: Mapping[str, float]                  # thresholds
    precedence: tuple[str, ...]
    stages: Mapping[str, Stage]
    quality: Mapping[str, float]

    def threshold(self, name: str) -> float:
        return self.t[name]


REQUIRED_THRESHOLDS = ("sql_score", "mql_score", "new_lead_days", "enterprise_company_size", "enterprise_deal_amount",
                       "renewal_window_days", "onboarding_days", "dormant_after_days", "lost_cooloff_days",
                       "high_value_customer")


def load_rules(path: Path) -> Rules:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot read rules from {path}: {exc}") from exc

    points = raw["score"]["points"]
    if set(points) != set(ACTIVITY_TYPES.values()):
        raise ConfigError(f"score.points must define exactly {sorted(ACTIVITY_TYPES.values())}")
    thresholds = raw["thresholds"]
    if missing := [k for k in REQUIRED_THRESHOLDS if k not in thresholds]:
        raise ConfigError(f"thresholds missing {missing}")
    if thresholds["mql_score"] >= thresholds["sql_score"]:
        raise ConfigError("mql_score must be below sql_score")

    stages = {}
    for key, s in raw["stages"].items():
        if s["team"] not in TEAMS + _DYNAMIC_TEAMS:
            raise ConfigError(f"stage {key}: unknown team {s['team']!r}")
        stages[key] = Stage(key, s["name"], s["team"])
    precedence = tuple(raw["lifecycle"]["precedence"])
    if set(precedence) != set(stages):
        raise ConfigError("lifecycle.precedence must list every stage exactly once")
    if len(precedence) != len(set(precedence)):
        raise ConfigError("lifecycle.precedence has duplicates")

    return Rules(
        version=str(raw["version"]),
        half_life_days=float(raw["score"]["half_life_days"]),
        lookback_days=int(raw["score"]["lookback_days"]),
        score_cap=float(raw["score"]["cap"]),
        points=MappingProxyType(dict(points)),
        t=MappingProxyType(dict(thresholds)),
        precedence=precedence,
        stages=MappingProxyType(stages),
        quality=MappingProxyType(dict(raw["quality"])),
    )
