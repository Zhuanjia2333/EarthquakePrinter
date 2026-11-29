# -*- coding: utf-8 -*-
"""多国官方地震数据源适配器。

所有源统一输出 Event 列表；每个源都有独立的轮询间隔与错误隔离，
任何单源故障不影响其它源。
"""
from __future__ import annotations

import gzip
import http.client
import json
import re
import socket
import time
import urllib.request
import urllib.error
from datetime import datetime, timedelta

from .model import Event, parse_iso, to_utc, epoch_ms_to_utc

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) EarthquakePrinter/1.0"

# ---------------------------------------------------------------- IPv4 优先
# 本机常拿到 AAAA 记录但 IPv6 实际不通，urllib 会先连 IPv6 再超时回退，
# 单次抓取被拖慢到 20~340 秒。这里强制 IPv4 优先（取不到再退回原生解析）。
_orig_getaddrinfo = socket.getaddrinfo


def _getaddrinfo_v4first(host, port, family=0, type=0, proto=0, flags=0):
    if family in (0, socket.AF_UNSPEC):
        try:
            res = _orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)
            if res:
                return res
        except socket.gaierror:
            pass
    return _orig_getaddrinfo(host, port, family, type, proto, flags)


if getattr(socket.getaddrinfo, "__name__", "") != "_getaddrinfo_v4first":
    socket.getaddrinfo = _getaddrinfo_v4first


# ---------------------------------------------------------------- HTTP


def http_get(url: str, timeout: float = 15.0, retries: int = 2) -> bytes:
    """带重试的 GET。官方站点偶发 RST（WinError 10054）不该直接判定为故障。"""
    last = None
    for attempt in range(retries + 1):
        try:
            return _http_get_once(url, timeout)
        except (urllib.error.URLError, OSError, socket.timeout,
                ConnectionError, http.client.HTTPException) as e:
            last = e
            reason = getattr(e, "reason", None)
            if isinstance(reason, socket.timeout) or isinstance(e, socket.timeout):
                pass  # 超时也重试一次，但不再追加等待
            elif attempt < retries:
                time.sleep(0.5 + attempt * 0.7)
            continue
    raise last


def _http_get_once(url: str, timeout: float) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "*/*",
        "Accept-Encoding": "gzip, deflate",
        "Cache-Control": "no-cache",
        "Connection": "close",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        enc = (resp.headers.get("Content-Encoding") or "").lower()
    if "gzip" in enc:
        try:
            raw = gzip.decompress(raw)
        except OSError:
            pass
    elif "deflate" in enc:
        import zlib
        try:
            raw = zlib.decompress(raw)
        except zlib.error:
            try:
                raw = zlib.decompress(raw, -zlib.MAX_WBITS)
            except zlib.error:
                pass
    return raw


def http_json(url: str, timeout: float = 15.0):
    raw = http_get(url, timeout)
    txt = raw.decode("utf-8", "replace")
    return json.loads(txt)


# ---------------------------------------------------------------- 工具


def _num(v):
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


JST = 9.0


def _jma_cod(cod: str):
    """解析 JMA cod 字符串，如 +34.2+135.2-10000/  (最后一行为深度，单位米)。"""
    if not cod:
        return None, None, None
    m = re.match(r"([+-]\d{1,2}\.\d+)([+-]\d{2,3}\.\d+)([+-]\d+)/", cod)
    if not m:
        return None, None, None
    lat = float(m.group(1))
    lon = float(m.group(2))
    depth = abs(float(m.group(3))) / 1000.0
    return lat, lon, depth


def _fdsn_text(raw: bytes) -> list[dict]:
    """解析 FDSN 的 format=text 管道分隔格式（INGV / GFZ 通用）。"""
    lines = raw.decode("utf-8", "replace").splitlines()
    rows = []
    header = None
    for ln in lines:
        if not ln.strip():
            continue
        if ln.startswith("#"):
            header = [h.strip() for h in ln.lstrip("#").split("|")]
            continue
        if header is None:
            continue
        parts = [p.strip() for p in ln.split("|")]
        if len(parts) < len(header):
            parts += [""] * (len(header) - len(parts))
        rows.append(dict(zip(header, parts)))
    return rows


# ---------------------------------------------------------------- 各源实现


def fetch_cenc(cfg: dict) -> list[Event]:
    """中国地震台网中心（CEIC / CENC）官方地震目录。时间：北京时间。"""
    data = http_json("https://www.ceic.ac.cn/data/data.json", float(cfg.get("timeout", 20)))
    out = []
    for r in data or []:
        loc = (r.get("location") or "").strip()
        mag = _num(r.get("magnitude"))
        # 与官网一致：过滤北京地区 M<2 的微震
        if loc.startswith("北京") and mag is not None and mag < 2:
            continue
        dt = None
        try:
            dt = datetime.strptime(r.get("time", ""), "%Y-%m-%d %H:%M:%S") - timedelta(hours=8)
        except Exception:
            dt = None
        if dt is None or _num(r.get("latitude")) is None:
            continue
        out.append(Event(
            uid="cenc:%s" % r.get("id", f"{r.get('time')}-{loc}"),
            source="cenc", kind="quake", dt_utc=dt,
            lat=_num(r.get("latitude")), lon=_num(r.get("longitude")),
            depth=_num(r.get("depth")), mag=mag, place=loc,
            extra={"url": "https://www.ceic.ac.cn/", "cat": "中国地震台网"},
        ))
    return out


def fetch_usgs(cfg: dict) -> list[Event]:
    """美国地质调查局 USGS 实时地震源（默认走 HTTP 以规避 TLS 抖动）。"""
    feed = cfg.get("feed") or "all_day"
    url = "http://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/%s.geojson" % feed
    data = http_json(url, float(cfg.get("timeout", 20)))
    out = []
    for f in data.get("features", []):
        p = f.get("properties") or {}
        g = (f.get("geometry") or {}).get("coordinates") or [None, None, None]
        if not p.get("time"):
            continue
        out.append(Event(
            uid="usgs:%s" % p.get("code", f.get("id")),
            source="usgs", kind="quake",
            dt_utc=epoch_ms_to_utc(p["time"]),
            lat=_num(g[1]), lon=_num(g[0]),
            depth=_num(g[2]) if len(g) > 2 else None,
            mag=_num(p.get("mag")), place=p.get("place") or "",
            place_en=p.get("place") or "",
            extra={"url": p.get("url") or "", "tsunami": p.get("tsunami"),
                   "sig": p.get("sig"), "type": p.get("type"),
                   "cat": "USGS"},
        ))
    return out


def fetch_emsc(cfg: dict) -> list[Event]:
    """欧洲-地中海地震中心 EMSC（全球共享目录）。"""
    minmag = cfg.get("minmag", 2.5)
    limit = int(cfg.get("limit", 100))
    url = ("https://www.seismicportal.eu/fdsnws/event/1/query?format=json"
           f"&limit={limit}&orderby=time&minmag={minmag}")
    data = http_json(url, float(cfg.get("timeout", 25)))
    out = []
    for f in data.get("features", []):
        p = f.get("properties") or {}
        g = (f.get("geometry") or {}).get("coordinates") or [None, None, None]
        dt = to_utc(parse_iso(p.get("time")))
        if dt is None:
            continue
        region = p.get("flynn_region") or ""
        out.append(Event(
            uid="emsc:%s" % (p.get("unid") or p.get("source_id") or dt),
            source="emsc", kind="quake", dt_utc=dt,
            lat=_num(g[1]), lon=_num(g[0]),
            depth=_num(p.get("depth")) if p.get("depth") is not None else _num(g[2]),
            mag=_num(p.get("mag")), place=region, place_en=region,
            extra={"url": "https://www.emsc-csem.org/", "flynn": region,
                   "auth": p.get("auth"), "cat": "EMSC"},
        ))
    return out


def fetch_jma(cfg: dict) -> list[Event]:
    """日本气象厅 JMA 地震情报（震源·震度）。"""
    data = http_json("https://www.jma.go.jp/bosai/quake/data/list.json",
                     float(cfg.get("timeout", 20)))
    out = []
    for r in data or []:
        lat, lon, depth = _jma_cod(r.get("cod", ""))
        dt = to_utc(parse_iso(r.get("at") or r.get("rdt")))
        if dt is None or lat is None:
            continue
        mag = _num(r.get("mag"))
        out.append(Event(
            uid="jma:%s" % r.get("eid"),
            source="jma", kind="quake", dt_utc=dt, lat=lat, lon=lon,
            depth=depth, mag=mag, place=r.get("anm") or "",
            place_en=r.get("en_anm") or "",
            rev=str(r.get("ser") or ""),
            extra={"max_intensity": r.get("maxi"), "title": r.get("ttl"),
                   "url": "https://www.jma.go.jp/bosai/quake/",
                   "cat": "JMA 気象庁"},
        ))
    return out


def fetch_bmkg(cfg: dict) -> list[Event]:
    """印度尼西亚气象气候与地球物理局 BMKG。"""
    data = http_json("https://data.bmkg.go.id/DataMKG/TEWS/gempaterkini.json",
                     float(cfg.get("timeout", 20)))
    out = []
    for r in (data.get("Infogempa") or {}).get("gempa", []) or []:
        coords = (r.get("Coordinates") or "").split(",")
        if len(coords) != 2:
            continue
        dt = to_utc(parse_iso(r.get("DateTime")))
        if dt is None:
            continue
        dep = re.sub(r"[^0-9.]", "", r.get("Kedalaman") or "")
        out.append(Event(
            uid="bmkg:%s:%s" % (r.get("DateTime"), r.get("Coordinates")),
            source="bmkg", kind="quake", dt_utc=dt,
            lat=_num(coords[0]), lon=_num(coords[1]),
            depth=_num(dep), mag=_num(r.get("Magnitude")),
            place=r.get("Wilayah") or "", place_en=r.get("Wilayah") or "",
            extra={"tsunami": r.get("Potensi"), "url": "https://www.bmkg.go.id/gempabumi/",
                   "cat": "BMKG"},
        ))
    return out


def fetch_geonet(cfg: dict) -> list[Event]:
    """新西兰 GeoNet。"""
    data = http_json("https://api.geonet.org.nz/quake?MMI=%s" % cfg.get("mmi", -1),
                     float(cfg.get("timeout", 20)))
    out = []
    for f in data.get("features", []):
        p = f.get("properties") or {}
        g = (f.get("geometry") or {}).get("coordinates") or [None, None]
        dt = to_utc(parse_iso(p.get("time")))
        if dt is None:
            continue
        out.append(Event(
            uid="geonet:%s" % p.get("publicID", dt),
            source="geonet", kind="quake", dt_utc=dt,
            lat=_num(g[1]), lon=_num(g[0]),
            depth=_num(p.get("depth")), mag=_num(p.get("magnitude")),
            place=p.get("locality") or "", place_en=p.get("locality") or "",
            extra={"mmi": p.get("mmi"), "quality": p.get("quality"),
                   "url": "https://www.geonet.org.nz/earthquake",
                   "cat": "GeoNet"},
        ))
    return out


def fetch_afad(cfg: dict) -> list[Event]:
    """土耳其灾害与应急管理署 AFAD。"""
    now = datetime.utcnow() + timedelta(hours=3)
    start = (now - timedelta(days=int(cfg.get("days", 1)))).strftime("%Y-%m-%d")
    end = now.strftime("%Y-%m-%d")
    url = ("https://deprem.afad.gov.tr/apiv2/event/filter"
           f"?start={start}&end={end}&minlimit=100&orderby=timedesc")
    data = http_json(url, float(cfg.get("timeout", 25)))
    out = []
    for r in data or []:
        raw = r.get("date") or r.get("time") or ""
        if raw and len(raw) == 10 and r.get("time"):
            raw = f"{raw}T{r.get('time')}"
        dt = to_utc(parse_iso(raw)) or to_utc(parse_iso(raw.replace(" ", "T")))
        if dt is None:
            continue
        out.append(Event(
            uid="afad:%s" % r.get("eventID", raw),
            source="afad", kind="quake", dt_utc=dt,
            lat=_num(r.get("latitude")), lon=_num(r.get("longitude")),
            depth=_num(r.get("depth")), mag=_num(r.get("mag")),
            place=r.get("location") or "", place_en=r.get("location") or "",
            extra={"url": "https://deprem.afad.gov.tr/last-earthquakes.html",
                   "cat": "AFAD"},
        ))
    return out


def fetch_ingv(cfg: dict) -> list[Event]:
    """意大利国家地球物理与火山学研究所 INGV。"""
    url = ("https://webservices.ingv.it/fdsnws/event/1/query?format=text"
           f"&limit={int(cfg.get('limit', 50))}&orderby=time")
    rows = _fdsn_text(http_get(url, float(cfg.get("timeout", 25))))
    return _events_from_fdsn(rows, "ingv", "INGV", "https://terremoti.ingv.it/")


def fetch_gfz(cfg: dict) -> list[Event]:
    """德国地球科学研究中心 GFZ / GEOFON。"""
    url = ("https://geofon.gfz-potsdam.de/fdsnws/event/1/query?format=text"
           f"&limit={int(cfg.get('limit', 50))}")
    rows = _fdsn_text(http_get(url, float(cfg.get("timeout", 25))))
    return _events_from_fdsn(rows, "gfz", "GFZ GEOFON", "https://geofon.gfz-potsdam.de/")


def _events_from_fdsn(rows: list[dict], source: str, cat: str, url: str) -> list[Event]:
    out = []
    for r in rows:
        dt = to_utc(parse_iso((r.get("Time") or "").replace(" ", "T")))
        if dt is None:
            continue
        lat = _num(r.get("Latitude"))
        lon = _num(r.get("Longitude"))
        if lat is None or lon is None:
            continue
        out.append(Event(
            uid="%s:%s" % (source, r.get("EventID", dt)),
            source=source, kind="quake", dt_utc=dt,
            lat=lat, lon=lon,
            depth=_num(r.get("Depth/Km")), mag=_num(r.get("Magnitude")),
            place=r.get("EventLocationName") or "", place_en=r.get("EventLocationName") or "",
            extra={"url": url, "cat": cat, "magtype": r.get("MagType")},
        ))
    return out


def fetch_p2pquake_eew(cfg: dict) -> list[Event]:
    """日本气象厅 紧急地震速报（EEW）转播源（P2PQuake，XML 解析后聚合）。"""
    limit = int(cfg.get("limit", 20))
    data = http_json("https://api.p2pquake.net/v2/history?codes=551&limit=%d" % limit,
                     float(cfg.get("timeout", 12)))
    out = []
    for r in data or []:
        # 上游偶发的畸形记录（r 不是对象、hypocenter 为空或缺 name）不能让整批解析失败，
        # 否则整个源会返回 0 条。
        if not isinstance(r, dict):
            continue
        eq = r.get("earthquake")
        if not isinstance(eq, dict):
            continue
        hc = eq.get("hypocenter")
        if not isinstance(hc, dict):
            hc = {}
        issue = r.get("issue")
        if not isinstance(issue, dict):
            issue = {}
        # P2PQuake 的 earthquake.time 为日本标准时间（UTC+9），不带时区后缀
        dt = None
        raw_t = eq.get("time") or ""
        try:
            dt = datetime.strptime(str(raw_t), "%Y/%m/%d %H:%M:%S") - timedelta(hours=9)
        except Exception:
            try:
                dt = to_utc(parse_iso(str(raw_t)))
            except Exception:
                dt = None
        if dt is None:
            continue
        scale = eq.get("maxScale")
        lat = _num(hc.get("latitude"))
        lon = _num(hc.get("longitude"))
        # P2PQuake 约定：纬经度未知填 -200、深度/震级未知填 -1。
        # 「震度速报」(ScalePrompt) 常常只有震度没有震源，这类记录没有位置也没有震级，
        # 打出来毫无意义，且会和同一次地震的定位报生成不同 uid 造成重复播报，直接跳过。
        if lat is None or lon is None:
            continue
        if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lon <= 180.0):
            continue
        depth = _num(hc.get("depth"))
        if depth is not None and depth < 0:
            depth = None
        mag = _num(hc.get("magnitude"))
        if mag is not None and mag < 0:
            mag = None
        # 震中名可能缺失，此时回退到纬度/经度做稳定标识。这些值可能是数字，
        # 必须先转字符串再截断，直接对 int/float 切片会抛 TypeError。
        hc_name = hc.get("name")
        hc_name = "" if hc_name is None else str(hc_name).strip()
        if not hc_name:
            hc_name = "北纬%.2f 东经%.2f" % (lat, lon)
        # 同一地震会连发多报（第1报/第2报/最终报），用「发震时刻+震中」作稳定 uid，
        # 避免每一条速报都当成新事件各打一张；报次差异体现在 rev 上。
        eqid = "%s|%s" % (dt.strftime("%Y%m%d%H%M"), hc_name[:14])
        out.append(Event(
            uid="eew_jma:%s" % eqid,
            source="p2pquake_eew", kind="eew", dt_utc=dt,
            lat=lat, lon=lon,
            depth=depth, mag=mag,
            place=hc_name, place_en=hc_name,
            rev="%s/%s" % (issue.get("time") or "", issue.get("type") or ""),
            extra={"max_scale": scale, "scale_text": _scale_text(scale),
                   "serial": issue.get("type"), "correct": issue.get("correct"),
                   "report_time": issue.get("time"), "url": "https://www.p2pquake.net/",
                   "cat": "気象庁 緊急地震速報"},
        ))
    return out


_SCALE = {10: "震度1", 20: "震度2", 30: "震度3", 40: "震度4", 45: "震度5弱",
          50: "震度5強", 55: "震度6弱", 60: "震度6強", 70: "震度7"}


def _scale_text(v) -> str:
    try:
        return _SCALE.get(int(v), "")
    except (TypeError, ValueError):
        return ""


# ---------------------------------------------------------------- 自定义源


def _dig(obj, path):
    """按 'a.b[0].c' 这样的路径取值，支持嵌套字典与数组下标。"""
    cur = obj
    for part in str(path or "").split("."):
        part = part.strip()
        if not part:
            continue
        idx = None
        m = re.search(r"\[(\d+)\]$", part)
        if m:
            idx = int(m.group(1))
            part = part[:m.start()]
        if part:
            if isinstance(cur, dict):
                cur = cur.get(part)
            elif isinstance(cur, list) and part.isdigit():
                cur = cur[int(part)] if int(part) < len(cur) else None
            else:
                return None
        if idx is not None:
            if isinstance(cur, list) and idx < len(cur):
                cur = cur[idx]
            else:
                return None
    return cur


def fetch_custom(cfg: dict) -> list[Event]:
    """通用自定义源：URL + 列表路径 + 字段映射，支持 a.b[0] 这类嵌套路径。"""
    url = cfg.get("url")
    if not url:
        return []
    data = http_json(url, float(cfg.get("timeout", 20)))
    list_path = cfg.get("list_path") or ""
    if list_path:
        data = _dig(data, list_path)
    mp = cfg.get("map") or {}
    out = []
    for r in data if isinstance(data, list) else []:
        def get(path, default=""):
            v = _dig(r, path)
            return default if v is None else v
        raw_t = get(mp.get("time", "time"))
        dt = None
        if isinstance(raw_t, (int, float)):
            dt = epoch_ms_to_utc(raw_t * (1000 if raw_t < 1e11 else 1))
        else:
            dt = to_utc(parse_iso(str(raw_t)))
        if dt is None:
            continue
        lat_v = _num(get(mp.get("lat", "lat")))
        lon_v = _num(get(mp.get("lon", "lon")))
        if lat_v is None or lon_v is None:
            continue  # 没有有效坐标的条目直接丢弃，避免落到 (0,0)
        out.append(Event(
            uid="%s:%s" % (cfg.get("key", "custom"), get(mp.get("id", "id")) or dt),
            source=cfg.get("key", "custom"), kind=cfg.get("kind", "quake"),
            dt_utc=dt,
            lat=lat_v,
            lon=lon_v,
            depth=_num(get(mp.get("depth", "depth"))),
            mag=_num(get(mp.get("mag", "mag"))),
            place=str(get(mp.get("place", "place")) or ""),
            place_en=str(get(mp.get("place", "place")) or ""),
            rev=str(get(mp.get("rev", "rev")) or ""),
            extra={"url": url, "cat": cfg.get("name", "自定义源")},
        ))
    return out


# ---------------------------------------------------------------- 源注册表

SOURCES = [
    {"key": "cenc", "name": "中国地震台网 CENC", "country": "中国", "kind": "quake",
     "default_interval": 60, "fetch": fetch_cenc,
     "doc": "中国地震台网中心官方地震目录（data.json），北京时间，含国内及全球测定。"},
    {"key": "usgs", "name": "美国 USGS", "country": "美国/全球", "kind": "quake",
     "default_interval": 60, "fetch": fetch_usgs,
     "doc": "USGS 实时 GeoJSON 源，全球覆盖，默认 24h 内全部事件（可切换 2.5/4.5 级档）。"},
    {"key": "emsc", "name": "欧洲 EMSC", "country": "欧洲/全球", "kind": "quake",
     "default_interval": 60, "fetch": fetch_emsc,
     "doc": "欧洲-地中海地震中心，全球共享目录，对国际事件响应快，含 flynn 区域名便于地区匹配。"},
    {"key": "jma", "name": "日本气象厅 JMA", "country": "日本", "kind": "quake",
     "default_interval": 60, "fetch": fetch_jma,
     "doc": "JMA 震源·震度情报，含最大震度与日文/英文地名。"},
    {"key": "bmkg", "name": "印尼 BMKG", "country": "印度尼西亚", "kind": "quake",
     "default_interval": 120, "fetch": fetch_bmkg,
     "doc": "BMKG 最新地震（含海啸潜势）。"},
    {"key": "geonet", "name": "新西兰 GeoNet", "country": "新西兰", "kind": "quake",
     "default_interval": 120, "fetch": fetch_geonet,
     "doc": "GeoNet 地震源，含 MMI 与 locality。"},
    {"key": "afad", "name": "土耳其 AFAD", "country": "土耳其", "kind": "quake",
     "default_interval": 120, "fetch": fetch_afad,
     "doc": "AFAD apiv2 事件过滤接口，近 1 天全部事件。"},
    {"key": "ingv", "name": "意大利 INGV", "country": "意大利", "kind": "quake",
     "default_interval": 120, "fetch": fetch_ingv,
     "doc": "INGV FDSN 事件服务（同时收录全球大事件）。"},
    {"key": "gfz", "name": "德国 GFZ GEOFON", "country": "德国/全球", "kind": "quake",
     "default_interval": 120, "fetch": fetch_gfz,
     "doc": "GFZ GEOFON 事件目录。"},
    {"key": "p2pquake_eew", "name": "日本紧急地震速报 EEW（转播）", "country": "日本", "kind": "eew",
     "default_interval": 8, "fetch": fetch_p2pquake_eew,
     "doc": "气象厅緊急地震速報的公开转播（P2PQuake），用于秒级预警；每报独立版本。"},
    {"key": "custom", "name": "自定义接口源", "country": "自定义", "kind": "quake",
     "default_interval": 60, "fetch": fetch_custom,
     "doc": "在配置中填写 url / list_path / map 即可接入其它官方或授权接口。"},
]

SOURCE_BY_KEY = {s["key"]: s for s in SOURCES}

CUSTOM_BASE = "custom"


def is_custom_key(key: str) -> bool:
    return key == CUSTOM_BASE or key.startswith(CUSTOM_BASE + "_")


def custom_meta(key: str, sc: dict | None = None) -> dict:
    """把 config.sources 里的自定义源配置变成一个源描述。"""
    sc = sc or {}
    idx = ""
    if key.startswith(CUSTOM_BASE + "_"):
        idx = " " + key.split("_", 1)[1]
    return {
        "key": key,
        "name": sc.get("name") or ("自定义接口源" + idx),
        "country": sc.get("country") or "自定义",
        "kind": sc.get("kind") or "quake",
        "default_interval": int(sc.get("interval") or 60),
        "fetch": fetch_custom,
        "doc": "URL + 列表路径 + 字段映射，可接任意公开官方接口。",
        "custom": True,
    }


def get_source(key: str, sources_cfg: dict | None = None) -> dict:
    sc = (sources_cfg or {}).get(key) or {}
    if is_custom_key(key):
        return custom_meta(key, sc)
    meta = SOURCE_BY_KEY.get(key)
    if meta:
        return meta
    return {"key": key, "name": sc.get("name") or key, "country": "自定义",
            "kind": "quake", "default_interval": 60, "fetch": fetch_custom}


def iter_source_keys(sources_cfg: dict | None = None) -> list[str]:
    """内置源 + 所有已登记的自定义源（custom / custom_2 / custom_3 …）。"""
    keys = list(SOURCE_BY_KEY)
    for k in (sources_cfg or {}):
        if is_custom_key(k) and k not in keys:
            keys.append(k)
    return keys


def source_meta(key: str, sources_cfg: dict | None = None) -> dict:
    return get_source(key, sources_cfg)


def source_label(key: str, sources_cfg: dict | None = None) -> str:
    return get_source(key, sources_cfg).get("name") or key


def fetch_source(key: str, cfg: dict) -> list[Event]:
    meta = get_source(key)
    try:
        return meta["fetch"](cfg or {})
    except Exception:
        raise
