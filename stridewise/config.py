"""Paths, settings, and secrets.

Everything that belongs to one person (the database, the settings file, the reports, the Garmin
token) lives under DATA_DIR. In Docker that's the mounted ./data volume; locally it's ./data.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

from .units import LB_PER_KG

ROOT = Path(__file__).resolve().parent.parent
PACKAGE_DIR = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

DATA_DIR = Path(os.environ.get("STRIDEWISE_DATA_DIR", ROOT / "data")).resolve()
FIT_DIR = DATA_DIR / "fit"
DB_PATH = DATA_DIR / "garmin.db"
TOKEN_CACHE = DATA_DIR / ".token.json"
REPORTS_DIR = DATA_DIR / "reports"
CONFIG_PATH = DATA_DIR / "config.yaml"
DEFAULT_CONFIG = PACKAGE_DIR / "config.default.yaml"


@dataclass
class Settings:
    raw: dict[str, Any]

    def __getitem__(self, key: str) -> Any:
        return self.raw[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.raw.get(key, default)


def ensure_config() -> Path:
    """Create data/config.yaml from the bundled defaults the first time the app runs."""
    ensure_dirs()
    if not CONFIG_PATH.exists():
        shutil.copy(DEFAULT_CONFIG, CONFIG_PATH)
    return CONFIG_PATH


def load_settings() -> Settings:
    with open(ensure_config(), encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    if not raw.get("timezone"):
        raw["timezone"] = os.environ.get("TZ") or "UTC"
    return Settings(upgrade(raw))


def upgrade(raw: dict[str, Any]) -> dict[str, Any]:
    """Accept settings files written by older versions."""
    sch = raw.setdefault("schedule", {})
    if "club_days" in sch:                          # renamed to group_days
        sch.setdefault("group_days", sch.pop("club_days"))
    goals = raw.setdefault("goals", {})
    if "weight_lb" in goals:                        # goals are now stored in the display unit
        lb = goals.pop("weight_lb")
        rate = goals.pop("weight_loss_lb_per_week", None)
        raw.setdefault("units", "imperial")
        if raw["units"] == "metric":
            lb = lb / LB_PER_KG if lb else lb
            rate = rate / LB_PER_KG if rate else rate
        goals.setdefault("weight", lb)
        goals.setdefault("weight_loss_per_week", rate)
    raw.setdefault("units", "metric")
    return raw


def save_settings(raw: dict[str, Any]) -> None:
    ensure_dirs()
    tmp = CONFIG_PATH.with_suffix(".yaml.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("# Stridewise settings. Edit them on the Goals page, or here by hand.\n")
        yaml.safe_dump(raw, f, sort_keys=False, default_flow_style=None)
    tmp.replace(CONFIG_PATH)


def garmin_key_present() -> bool:
    return bool(os.environ.get("GARMIN_API_KEY", "").strip())


def api_key() -> str:
    key = os.environ.get("GARMIN_API_KEY", "").strip()
    if not key:
        raise SystemExit("GARMIN_API_KEY is missing. Copy .env.example to .env and add your key.")
    return key


def ensure_dirs() -> None:
    for d in (DATA_DIR, FIT_DIR, REPORTS_DIR):
        d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(DATA_DIR, 0o700)
    except PermissionError:
        pass
