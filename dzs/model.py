# -*- coding: utf-8 -*-
"""数据模型：地震事件、地区匹配。"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone

UTC = timezone.utc


# ---------------------------------------------------------------- 时间工具


def parse_iso(s: str) -> datetime | None:
    """解析 ISO 时间，返回带时区的 datetime。"""
    if not s:
        return None
    s = str(s).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        # 兼容 2026/11/28 21:28:00 这类格式
        for fmt in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y%m%d%H%M%S"):
            try:
                dt = datetime.strptime(s, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def to_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.astimezone(UTC).replace(tzinfo=None)


def epoch_ms_to_utc(v) -> datetime | None:
    try:
        return datetime.fromtimestamp(float(v) / 1000.0, UTC).replace(tzinfo=None)
    except Exception:
        return None


# ---------------------------------------------------------------- 事件


@dataclass
class Event:
    uid: str                 # 全局唯一：source:native_id
    source: str              # 数据源 key
    kind: str                # quake（测定） / eew（预警·速报）
    dt_utc: datetime         # 发震时刻（UTC，naive）
    lat: float
    lon: float
    depth: float | None
    mag: float | None
    place: str               # 地名（源语言或中文）
    place_en: str = ""
    rev: str = ""            # 版本标识（EEW 每一报不同）
    region_key: str = ""
    region_name: str = ""
    extra: dict = field(default_factory=dict)

    def __post_init__(self):
        # 各源精度不一（GeoNet 会给 4.4521736…），统一收敛到 1 位小数
        for name, digits in (("mag", 1), ("depth", 1), ("lat", 4), ("lon", 4)):
            v = getattr(self, name)
            if v is None:
                continue
            try:
                setattr(self, name, round(float(v), digits))
            except (TypeError, ValueError):
                setattr(self, name, None if name in ("mag", "depth") else 0.0)

    # ---- 展示辅助
    def local_time(self, offset_hours: float = 8.0) -> datetime:
        return self.dt_utc + timedelta(hours=offset_hours)

    def mag_str(self, digits: int = 1) -> str:
        if self.mag is None:
            return "-"
        return f"{self.mag:.{digits}f}"

    def mag_label(self) -> str:
        m = self.mag
        if m is None:
            return "未定"
        if m < 1:
            return "极微"
        if m < 2:
            return "微震"
        if m < 3:
            return "小震"
        if m < 4:
            return "轻微"
        if m < 5:
            return "有感"
        if m < 6:
            return "中强"
        if m < 7:
            return "强震"
        if m < 8:
            return "大震"
        return "巨大"

    def mag_bar(self, cells: int = 20) -> str:
        m = self.mag or 0
        filled = max(0, min(cells, int(round(m / 9.0 * cells))))
        return "█" * filled + "░" * (cells - filled)

    def depth_str(self) -> str:
        if self.depth is None:
            return "-"
        return f"{self.depth:.0f} km"

    def coord_str(self) -> str:
        return f"{self.lat:.2f}, {self.lon:.2f}"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["dt_utc"] = self.dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
        return d

    @staticmethod
    def from_row(row: dict) -> "Event":
        dt = parse_iso(row.get("dt_utc", "")) or datetime.utcnow()
        return Event(
            uid=row["uid"], source=row["source"], kind=row.get("kind", "quake"),
            dt_utc=to_utc(dt), lat=float(row.get("lat", 0)), lon=float(row.get("lon", 0)),
            depth=_f(row.get("depth")), mag=_f(row.get("mag")),
            place=row.get("place", ""), place_en=row.get("place_en", ""),
            rev=row.get("rev", ""), region_key=row.get("region_key", ""),
            region_name=row.get("region_name", ""),
            extra=row.get("extra") or {},
        )


def _f(v):
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- 地区


@dataclass
class Region:
    key: str
    zh: str
    en: str
    boxes: list[tuple[float, float, float, float]]  # (lat_min, lat_max, lon_min, lon_max)
    keywords: list[str] = field(default_factory=list)
    global_region: bool = False

    @property
    def area(self) -> float:
        a = 0.0
        for la0, la1, lo0, lo1 in self.boxes:
            a += abs(la1 - la0) * abs(lo1 - lo0)
        return a

    def contains(self, lat: float, lon: float) -> bool:
        for la0, la1, lo0, lo1 in self.boxes:
            if not (la0 <= lat <= la1):
                continue
            if lo0 <= lo1:
                if lo0 <= lon <= lo1:
                    return True
            else:  # 跨越 180 度经线
                if lon >= lo0 or lon <= lo1:
                    return True
        return False


class RegionBook:
    """地区库：负责把事件落到某个国家/地区。"""

    def __init__(self, regions: list[Region]):
        self.regions = regions
        self.by_key = {r.key: r for r in regions}

    # ---------- 构建
    @staticmethod
    def build(data) -> "RegionBook":
        regions: list[Region] = []
        for rec in data:
            key, zh, en, boxes, extra_kw = rec
            kws = _auto_keywords(zh, en)
            kws.extend(extra_kw or [])
            regions.append(Region(key=key, zh=zh, en=en, boxes=list(boxes),
                                  keywords=[k for k in kws if k],
                                  global_region=(key == "global")))
        return RegionBook(regions)

    def get(self, key: str) -> Region | None:
        return self.by_key.get(key)

    # ---------- 匹配
    def match(self, lat: float, lon: float, texts: list[str]) -> list[Region]:
        """返回所有可能命中的地区，按优先级排序（关键词命中 > 面积小的框）。"""
        hay = " ".join([t for t in texts if t]).lower()
        kw_hits, box_hits = [], []
        for r in self.regions:
            if r.global_region:
                continue
            hit_kw = False
            for k in r.keywords:
                if k and k.lower() in hay:
                    hit_kw = True
                    break
            if hit_kw:
                kw_hits.append(r)
            elif r.contains(lat, lon):
                box_hits.append(r)
        kw_hits.sort(key=lambda r: r.area)
        box_hits.sort(key=lambda r: r.area)
        return kw_hits + box_hits

    def resolve(self, ev: Event, book_hint: dict | None = None) -> Region | None:
        """取最合适的地区。"""
        texts = [ev.place, ev.place_en]
        for k in ("flynn", "region_text", "area_name"):
            if ev.extra.get(k):
                texts.append(str(ev.extra[k]))
        cands = self.match(ev.lat, ev.lon, texts)
        return cands[0] if cands else None


def _auto_keywords(zh: str, en: str) -> list[str]:
    suffixes = ("维吾尔自治区", "壮族自治区", "回族自治区", "自治区", "特别行政区",
                "省", "市", "地区", "群岛", "岛", "共和国", "联邦", "王国", "斯坦")
    base = zh
    for s in suffixes:
        if base.endswith(s):
            base = base[: -len(s)]
            break
    kws = [zh]
    if base != zh and len(base) >= 2:
        kws.append(base)
    if en:
        kws.append(en)
        # 英文多词地名取前两词
        parts = en.split()
        if len(parts) > 1:
            kws.append(" ".join(parts[:2]))
    return kws
