# -*- coding: utf-8 -*-
"""配置管理：config.json 的读写与默认值。"""
from __future__ import annotations

import copy
import json
import os

from .sources import SOURCES

APP_NAME = "地震实时播报小票系统"


def _default_sources() -> dict:
    out = {}
    for s in SOURCES:
        out[s["key"]] = {
            "enabled": s["key"] != "custom",
            "interval": s["default_interval"],
        }
    out["usgs"]["feed"] = "all_day"
    out["emsc"]["minmag"] = 2.5
    out["custom"].update({"url": "", "key": "custom", "list_path": "", "map": {
        "id": "id", "time": "time", "lat": "lat", "lon": "lon",
        "depth": "depth", "mag": "mag", "place": "place"}})
    return out


DEFAULT_CONFIG = {
    "monitor": {
        "min_mag": 4.0,
        "key_min_mag": 2.0,
        "global_min_mag": 6.0,
        "max_age_minutes": 180,
        "fresh_minutes": 20,
        "eew_fresh_minutes": 10,
        "batch_max": 3,
        "baseline_minutes": 10,
        "reprint_on_revision": True,
        "reprint_cooldown_minutes": 5,
        "reprint_max": 3,
        "dedup_cross_source": True,
        "max_print_per_minute": 4,
        "quiet_enabled": False,
        "quiet_start": "23:00",
        "quiet_end": "07:00",
        "eew_ignore_mag": True,
        "eew_min_scale": 30,
        "sound": False,
    },
    "sources": _default_sources(),
    "regions": {
        "selected": ["cn_sc", "cn_yn", "cn_cq", "cn_gz", "cn_xz", "cn_gs",
                     "cn_qh", "cn_xj", "cn_tw", "jp_all", "global"],
        "key": ["cn_sc", "cn_yn", "cn_cq", "cn_gz"],
    },
    "printer": {
        "mode": "tcp",
        "ip": "192.168.1.17",
        "port": 9100,
        "name": "GE801PN",
        "serial": "COM3",
        "baud": 9600,
        "paper_mm": 80,
        "charset": "gb18030",
        "cut": True,
        "beep": True,
        "timeout": 5,
    },
    "template": {"main": "standard", "eew": "eew"},
    "display_utc_offset": 8,
    "web": {"port": 8848, "host": "127.0.0.1"},
    "ui": {"autostart": False, "minimize_to_tray": False},
}


def deep_merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class Config:
    def __init__(self, path: str):
        self.path = path
        self.data = copy.deepcopy(DEFAULT_CONFIG)
        self.load()

    def load(self):
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    user = json.load(f)
                self.data = deep_merge(DEFAULT_CONFIG, user)
            except Exception:
                self.data = copy.deepcopy(DEFAULT_CONFIG)
        else:
            self.save()

    def save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)

    # 便捷访问
    @property
    def monitor(self) -> dict:
        return self.data["monitor"]

    @property
    def printer(self) -> dict:
        return self.data["printer"]

    @property
    def regions(self) -> dict:
        return self.data["regions"]

    @property
    def templates(self) -> dict:
        return self.data["template"]

    @property
    def sources(self) -> dict:
        return self.data["sources"]
