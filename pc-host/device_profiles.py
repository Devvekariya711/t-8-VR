"""Phase 12 Multi-Phone Device Profiles (`pc-host/profiles/*.json`)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

PROFILES_DIR = Path(__file__).resolve().with_name("profiles")

DEFAULT_PROFILE: dict[str, Any] = {
    "id": "generic_cardboard",
    "manufacturer": "generic",
    "model": "generic",
    "displayName": "Generic Android VR Phone",
    "nativeWidth": 2340,
    "nativeHeight": 1080,
    "recommendedWidth": 3840,
    "recommendedHeight": 1776,
    "preferredHz": 60,
    "supportedHz": [60],
    "usbBitrateMbps": 30.0,
    "wifiBitrateMbps": 16.0,
    "screenIpdMm": 70.0,
    "camIpdMm": 64.0,
    "zoom": 0.88,
    "k1": 0.45,
    "k2": -0.02,
    "caOffset": 0.01,
    "thermalWarnSkinC": 39.0,
    "imuHz": 250,
    "lowLatencyDecoderSupported": False,
    "av1Hardware": False,
}


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(text or "").strip())


def list_profiles(profiles_dir: Path = PROFILES_DIR) -> list[dict[str, Any]]:
    if not profiles_dir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for p in sorted(profiles_dir.glob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                out.append(data)
        except Exception:
            continue
    return out


def resolve_device_profile(
    model: str = "",
    manufacturer: str = "",
    profiles_dir: Path = PROFILES_DIR,
) -> dict[str, Any]:
    """Match connected phone `manufacturer`/`model` to a tuned JSON profile cleanly."""
    clean_model = _slug(model).casefold()
    clean_mfg = _slug(manufacturer).casefold()
    profiles = list_profiles(profiles_dir)

    for prof in profiles:
        pm = _slug(str(prof.get("model", ""))).casefold()
        pmfg = _slug(str(prof.get("manufacturer", ""))).casefold()
        if clean_model and pm == clean_model and (not clean_mfg or not pmfg or pmfg == clean_mfg):
            merged = dict(DEFAULT_PROFILE)
            merged.update(prof)
            return merged

    for prof in profiles:
        pm = _slug(str(prof.get("model", ""))).casefold()
        if clean_model and pm and (pm in clean_model or clean_model in pm):
            merged = dict(DEFAULT_PROFILE)
            merged.update(prof)
            return merged

    return dict(DEFAULT_PROFILE)
