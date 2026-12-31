"""Settings, read from the environment. The API key is never logged or returned."""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str = field(default="", repr=False)
    model: str = "gemini-helium"
    fallback_model: str = "gemini-4-hydrogen"
    max_steps: int = 12  # model turns in one run
    hold_seconds: int = 900
    runs_per_visitor_per_day: int = 20
    attacks_per_visitor_per_day: int = 10
    runs_per_day: int = 500  # across all visitors
    data_dir: str = "data"  # holds the SQLite file, and results.json in the shape of api.Results


def load_settings(env: Mapping[str, str] = os.environ) -> Settings:
    base = Settings()

    def number(name: str, default: int) -> int:
        value = int(env.get(name) or default)
        if value < 1:
            raise ValueError(f"{name} must be at least 1")
        return value

    return Settings(
        gemini_api_key=env.get("GEMINI_API_KEY", ""),
        model=env.get("KINSIGN_MODEL") or base.model,
        fallback_model=env.get("KINSIGN_FALLBACK_MODEL") or base.fallback_model,
        max_steps=number("KINSIGN_MAX_STEPS", base.max_steps),
        hold_seconds=number("KINSIGN_HOLD_SECONDS", base.hold_seconds),
        runs_per_visitor_per_day=number("KINSIGN_RUNS_PER_VISITOR", base.runs_per_visitor_per_day),
        attacks_per_visitor_per_day=number("KINSIGN_ATTACKS_PER_VISITOR", base.attacks_per_visitor_per_day),
        runs_per_day=number("KINSIGN_RUNS_PER_DAY", base.runs_per_day),
        data_dir=env.get("KINSIGN_DATA_DIR") or base.data_dir,
    )
