# -*- coding: utf-8 -*-
"""本地 Web 控制台：Python 后台服务 + 浏览器界面（无第三方依赖）。"""
from __future__ import annotations

import json
import mimetypes
import os
import threading
import time
import traceback
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .engine import Engine
from .escpos import chars_per_line, wrap
from .model import Event, parse_iso, to_utc
from .printer import list_printers, probe_tcp
from .sources import (SOURCES, fetch_custom, get_source, iter_source_keys,
                      is_custom_key, source_label)
from .template import BLOCK_SPECS, TemplateStore, render

LOG_MAX = 300

CATS = [
    ("中国", lambda k: k.startswith("cn_")),
    ("日本", lambda k: k.startswith("jp_")),
    ("亚洲 / 大洋洲", lambda k: k in {"id", "ph", "my", "sg", "th", "vn", "la", "kh", "mm",
                                    "bn", "kr", "kp", "mn", "in", "pk", "np", "bt", "bd",
                                    "lk", "af", "tj", "kg", "uz", "tm", "kz", "ir", "tr",
                                    "ge", "am", "az", "sy", "lb", "il", "sa", "ae", "om",
                                    "ru_kam", "ru_kur", "ru_sib", "nz", "au", "pg", "sb",
                                    "vu", "fj", "to", "ws", "nc", "gu"}),
    ("欧洲 / 非洲", lambda k: k in {"it", "gr", "al", "ro", "bg", "hr", "rs", "ba", "me",
                                  "mk", "si", "es", "pt", "fr", "de", "ch", "at", "is",
                                  "no", "se", "fi", "gb", "ie", "nl", "be", "pl", "cz",
                                  "sk", "hu", "ua", "eg", "ma", "dz", "tn", "ly", "et",
                                  "ke", "tz", "za", "cd"}),
    ("美洲", lambda k: k in {"us", "us_ca", "us_ak", "us_hi", "us_wn", "us_ok", "mx", "gt",
                            "sv", "cr", "ni", "hn", "pa", "co", "ve", "ec", "pe", "cl",
                            "ar", "bo", "br", "py", "uy", "cu", "do", "ht", "pr", "jm"}),
    ("全球兜底", lambda k: k == "global"),
]


class Hub:
    """把引擎的队列转成 Web 可读的日志缓冲 + 事件推送。"""

    def __init__(self, eng: Engine):
        self.eng = eng
        self.logs: list[dict] = []
        self.total = 0
        self.lock = threading.Lock()
        self._preload()
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _preload(self):
        """把最近的打印记录铺进日志框，避免一打开页面是空白的。"""
        try:
            rows = self.eng.store.logs(40)
        except Exception:
            return
        for r in reversed(rows):
            ts = (r.get("ts") or "")[11:19] or datetime.now().strftime("%H:%M:%S")
            head = "✔ " if r.get("ok") else "✘ "
            msg = ((r.get("title") or "") + " " + (r.get("message") or "")).strip()
            self._push(head + msg, "ok" if r.get("ok") else "err", ts)

    def _push(self, msg: str, level: str = "info", ts: str | None = None):
        with self.lock:
            self.total += 1
            self.logs.append({"n": self.total,
                              "t": ts or datetime.now().strftime("%H:%M:%S"),
                              "m": msg, "lv": level})
            if len(self.logs) > LOG_MAX:
                self.logs = self.logs[-LOG_MAX:]

    def _loop(self):
        while True:
            try:
                kind, payload = self.eng.ui_queue.get(timeout=0.5)
            except Exception:
                continue
            try:
                if kind == "printed":
                    ev, ok, msg, _doc = payload
                    self._push(("✔ " if ok else "✘ ") + msg, "ok" if ok else "err")
                elif kind == "queued":
                    ev, reprint = payload
                    self._push(("【更新】" if reprint else "【入队】") +
                               "%s M%s %s" % (ev.region_name, ev.mag_str(), ev.place), "event")
                elif kind == "log":
                    self._push(str(payload), "log")
            except Exception:
                self._push("日志处理异常：" + traceback.format_exc(limit=2), "err")

    def since(self, n: int) -> list[dict]:
        with self.lock:
            return [x for x in self.logs if x["n"] > n]


def doc_to_items(doc, paper_mm: float) -> list[dict]:
    """把渲染好的 Doc 转成前端可绘制的结构。"""
    width = chars_per_line(paper_mm)
    out = []
    for it in doc.items:
        if it.kind == "text":
            eff = max(1, width // max(1, it.w))
            lines = wrap(it.text, eff) if it.text else [""]
            out.append({"t": "text", "lines": lines, "align": it.align, "w": it.w,
                        "h": it.h, "bold": it.bold, "inv": it.invert, "u": it.underline})
        elif it.op == "divider":
            out.append({"t": "div", "style": it.value, "n": it.arg or width})
        elif it.op == "feed":
            out.append({"t": "feed", "n": it.arg or 1})
        elif it.op == "qrcode":
            out.append({"t": "qr", "v": it.value})
        elif it.op == "barcode":
            out.append({"t": "bar", "v": it.value})
        elif it.op == "cut":
            out.append({"t": "cut"})
    return out


def demo_event(kind: str = "quake") -> Event:
    if kind == "eew":
        return Event(uid="demo:eew", source="p2pquake_eew", kind="eew",
                     dt_utc=datetime.utcnow(), lat=35.68, lon=139.76, depth=10.0,
                     mag=6.4, place="千葉県東方沖（示例）", place_en="East of Chiba",
                     region_key="jp_knt", region_name="日本-关东",
                     extra={"max_scale": 50, "scale_text": "震度5強", "tsunami": "None",
                            "url": "https://www.p2pquake.net/", "cat": "気象庁 緊急地震速報"})
    return Event(uid="demo:1", source="cenc", kind="quake", dt_utc=datetime.utcnow(),
                 lat=28.87, lon=105.44, depth=10.0, mag=4.6,
                 place="四川泸州市泸县（示例）", place_en="Luxian, Sichuan",
                 region_key="cn_sc", region_name="四川",
                 extra={"url": "https://www.ceic.ac.cn/", "cat": "中国地震台网"})


class ApiHandler(BaseHTTPRequestHandler):
    hub: Hub = None
    eng: Engine = None
    web_dir: str = ""

    # ------------------------------------------------ 基础
    def log_message(self, fmt, *args):
        pass

    def _send(self, code: int, body: bytes, ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"))

    def _body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b"{}"
            return json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            return {}

    # ------------------------------------------------ GET
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        try:
            if path == "/" or path == "/index.html":
                return self._static("index.html")
            if path.startswith("/static/"):
                return self._static(os.path.basename(path))
            if path == "/favicon.ico":
                return self._send(204, b"", "image/x-icon")
            if path == "/api/state":
                return self._json(self.state())
            if path == "/api/pulse":
                n = int(qs.get("since", ["0"])[0] or 0)
                try:
                    ev_n, ev_p = self.eng.store.counts()
                except Exception:
                    ev_n, ev_p = 0, 0
                return self._json({"running": self.eng.running,
                                   "today": self.eng.store.printed_today(),
                                   "printer": self.eng.printer.status(),
                                   "sources": self.eng.source_state,
                                   "logs": self.hub.since(n),
                                   "total": self.hub.total,
                                   "ev_total": ev_n,
                                   "ev_printed": ev_p})
            if path == "/api/templates":
                return self._json({"items": self.eng.tstore.load_all(),
                                   "current": self.eng.cfg.templates})
            if path.startswith("/api/template/"):
                key = urllib.parse.unquote(path[len("/api/template/"):])
                return self._json(self.eng.tstore.load(key))
            if path == "/api/board":
                try:
                    hours = float(qs.get("hours", ["24"])[0] or 24)
                except ValueError:
                    hours = 24.0
                try:
                    minmag = float(qs.get("minmag", ["0"])[0] or 0)
                except ValueError:
                    minmag = 0.0
                if qs.get("refresh", ["0"])[0] in ("1", "true", "yes"):
                    self.eng.board_refresh()
                return self._json(self.board(hours, minmag))
            if path == "/api/events":
                limit = int(qs.get("limit", ["300"])[0])
                return self._json({"items": self.events(limit)})
            if path == "/api/printers":
                return self._json({"items": list_printers()})
            if path == "/api/schema":
                return self._json({"blocks": BLOCK_SPECS})
            return self._json({"error": "not found"}, 404)
        except Exception:
            return self._json({"error": traceback.format_exc(limit=3)}, 500)

    def _static(self, name: str):
        path = os.path.join(self.web_dir, name)
        if not os.path.isfile(path):
            return self._json({"error": "missing " + name}, 404)
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if ctype.startswith("text/"):
            ctype += "; charset=utf-8"
        with open(path, "rb") as f:
            self._send(200, f.read(), ctype)

    # ------------------------------------------------ POST
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        body = self._body()
        try:
            if path == "/api/monitor":
                if body.get("action") == "start":
                    self.eng.start()
                else:
                    self.eng.stop()
                return self._json({"running": self.eng.running})

            if path == "/api/monitor/config":
                mon = self.eng.cfg.monitor
                body2 = dict(body or {})
                autostart = body2.pop("_autostart", None)
                for k, v in body2.items():
                    mon[k] = v
                if autostart is not None:
                    self.eng.cfg.data.setdefault("ui", {})["autostart"] = bool(autostart)
                self.eng.cfg.save()
                if self.eng.running:
                    self.eng.restart()
                return self._json({"ok": True, "monitor": mon})

            if path == "/api/sources":
                src = self.eng.cfg.sources
                act = (body or {}).get("_action") or "update"
                if act == "add":
                    n = 2
                    while ("custom_%d" % n) in src:
                        n += 1
                    key = "custom_%d" % n
                    cfg2 = dict(body.get("config") or {})
                    cfg2.setdefault("enabled", True)
                    cfg2.setdefault("interval", 60)
                    cfg2.setdefault("kind", "quake")
                    cfg2.setdefault("list_path", "")
                    cfg2.setdefault("map", {"id": "id", "time": "time", "lat": "lat",
                                            "lon": "lon", "depth": "depth", "mag": "mag",
                                            "place": "place", "rev": "rev"})
                    src[key] = cfg2
                    self.eng._ensure_source(key)
                    self.eng.cfg.save()
                    if self.eng.running:
                        self.eng.restart()
                    return self._json({"ok": True, "key": key})
                if act == "del":
                    key = body.get("key") or ""
                    if is_custom_key(key) and key in src:
                        src.pop(key, None)
                        self.eng.source_state.pop(key, None)
                        self.eng.cfg.save()
                        if self.eng.running:
                            self.eng.restart()
                        return self._json({"ok": True})
                    return self._json({"ok": False, "error": "只能删除自定义源"})
                for key, val in (body or {}).items():
                    if key.startswith("_"):
                        continue
                    if key not in src:
                        continue
                    if isinstance(val, dict):
                        src[key].update(val)
                self.eng.cfg.save()
                if self.eng.running:
                    self.eng.restart()
                return self._json({"ok": True, "sources": src})

            if path == "/api/sources/test":
                cfg2 = dict(body.get("config") or {})
                if not cfg2.get("url") and body.get("key"):
                    cfg2 = dict(self.eng.cfg.sources.get(body["key"]) or {})
                cfg2.setdefault("key", "custom_test")
                t0 = time.time()
                try:
                    evs = fetch_custom(cfg2)
                except Exception as e:
                    return self._json({"ok": False,
                                       "error": "%s: %s" % (type(e).__name__, e)})
                sample = [{"time": e.dt_utc.strftime("%Y-%m-%d %H:%M UTC"),
                           "mag": e.mag, "place": e.place,
                           "lat": e.lat, "lon": e.lon} for e in evs[:6]]
                return self._json({"ok": True, "count": len(evs),
                                   "ms": int((time.time() - t0) * 1000),
                                   "sample": sample})

            if path == "/api/regions":
                self.eng.cfg.regions["selected"] = list(body.get("selected") or [])
                self.eng.cfg.regions["key"] = list(body.get("key") or [])
                self.eng.cfg.save()
                if self.eng.running:
                    self.eng.restart()
                return self._json({"ok": True})

            if path == "/api/printer/config":
                p = self.eng.cfg.printer
                nb = dict(body or {})
                # 驱动模式下打印机名是必需项：空值会把原本可用的配置冲掉，
                # 表现就是顶栏「未找到（）」，一张都打不出来。
                if (nb.get("mode") or p.get("mode")) == "windows" and not (nb.get("name") or "").strip():
                    return self._json({"ok": False,
                                       "err": "Windows 驱动模式必须选择打印机名，本次未保存"}, 400)
                p.update(nb)
                self.eng.cfg.save()
                self.eng.printer = type(self.eng.printer)(p, os.path.join(self.eng.base_dir, "printouts"))
                return self._json({"ok": True, "printer": p, "status": self.eng.printer.status()})

            if path == "/api/printer/probe":
                p = self.eng.cfg.printer
                if (p.get("mode") or "tcp") == "tcp":
                    ok = probe_tcp(p.get("ip", ""), int(p.get("port", 9100) or 9100))
                    return self._json({"ok": ok, "msg": ("端口 %s:%s 可达" % (p.get("ip"), p.get("port"))
                                                        if ok else "端口不可达：打印机未开机 / 不在同一网段 / 端口不是 9100")})
                return self._json({"ok": True, "msg": self.eng.printer.status()})

            if path == "/api/print/test":
                key = body.get("template") or self.eng.cfg.templates.get("main")
                ok, msg = self.eng.print_test(key)
                if ok:
                    self.hub._push("测试打印：" + msg, "ok")
                return self._json({"ok": ok, "msg": msg})

            if path == "/api/templates/default":
                self.eng.cfg.templates["main"] = body.get("main") or self.eng.cfg.templates.get("main")
                self.eng.cfg.templates["eew"] = body.get("eew") or self.eng.cfg.templates.get("eew")
                self.eng.cfg.save()
                return self._json({"ok": True, "current": self.eng.cfg.templates})

            if path == "/api/template/save":
                key = body.get("key") or ""
                tpl = body.get("template") or {}
                if not key:
                    return self._json({"ok": False, "msg": "缺少模板标识"}, 400)
                self.eng.tstore.save(key, tpl)
                return self._json({"ok": True, "key": key})

            if path == "/api/template/delete":
                key = body.get("key") or ""
                if len(self.eng.tstore.paths()) <= 1:
                    return self._json({"ok": False, "msg": "至少保留一个模板"}, 400)
                self.eng.tstore.delete(key)
                return self._json({"ok": True})

            if path == "/api/preview":
                tpl = body.get("template")
                kind = body.get("kind") or "quake"
                ev = demo_event(kind)
                if not tpl:
                    key = body.get("key")
                    tpl = self.eng.tstore.load(key) if key else None
                if not tpl:
                    return self._json({"ok": False}, 400)
                paper = float(self.eng.cfg.printer.get("paper_mm", 80))
                doc = render(tpl, ev, self.eng.cfg.data)
                return self._json({"ok": True, "items": doc_to_items(doc, paper),
                                   "paper_mm": paper,
                                   "width": chars_per_line(paper),
                                   "plain": doc.plain(paper)})

            if path.startswith("/api/events/") and path.endswith("/print"):
                uid = urllib.parse.unquote(path[len("/api/events/"):-len("/print")]).strip("/")
                row = self.eng.store.get(uid)
                if not row:
                    return self._json({"ok": False, "msg": "事件不存在"}, 404)
                row["extra"] = json.loads(row.get("extra") or "{}")
                ev = Event.from_row(row)
                ok, msg = self.eng.print_event(ev)
                return self._json({"ok": ok, "msg": msg})

            return self._json({"error": "not found"}, 404)
        except Exception:
            return self._json({"error": traceback.format_exc(limit=4)}, 500)

    # ------------------------------------------------ 数据组装
    def events(self, limit: int) -> list[dict]:
        rows = self.eng.store.recent(limit)
        off = float(self.eng.cfg.data.get("display_utc_offset", 8))
        out = []
        for r in rows:
            try:
                lt = (to_utc(parse_iso(r["dt_utc"]))).strftime("%Y-%m-%d %H:%M:%S")
                lt = (datetime.strptime(lt, "%Y-%m-%d %H:%M:%S") +
                      __import__("datetime").timedelta(hours=off)).strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                lt = r.get("dt_utc") or ""
            out.append({
                "uid": r["uid"], "time": lt, "mag": r.get("mag"),
                "region": r.get("region_name") or "", "place": r.get("place") or "",
                "source": source_label(r.get("source") or "", self.eng.cfg.sources),
                "kind": r.get("kind"), "printed": bool(r.get("printed")),
            })
        return out

    def board(self, hours: float, minmag: float) -> dict:
        off = float(self.eng.cfg.data.get("display_utc_offset", 8))
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        items, seen = [], set()

        def push(uid, kind, dt, lat, lon, mag, place, region, source, printed, rev=""):
            if not uid or uid in seen or lat is None or lon is None:
                return
            try:
                dt = to_utc(dt)
            except Exception:
                return
            if dt is None:
                return
            if dt.tzinfo is not None:
                dt = dt.replace(tzinfo=None)
            age = (now - dt).total_seconds()
            span = hours * 3600 if hours else 7 * 86400
            if age < -600 or age > span:
                return
            try:
                magv = None if mag is None else float(mag)
            except (TypeError, ValueError):
                magv = None
            if magv is not None and magv < minmag:
                return
            seen.add(uid)
            loc = dt + timedelta(hours=off)
            items.append({
                "uid": uid, "kind": kind,
                "mag": round(magv, 1) if magv is not None else None,
                "lat": round(float(lat), 3), "lon": round(float(lon), 3),
                "place": place or "", "region": region or "", "source": source or "",
                "printed": bool(printed), "rev": rev or "",
                "local": loc.strftime("%Y-%m-%d %H:%M"), "hm": loc.strftime("%H:%M"),
                "age": int(max(0, age)),
            })

        for r in self.eng.store.recent(2000):
            try:
                dt = parse_iso(r.get("dt_utc"))
            except Exception:
                continue
            push(r.get("uid"), r.get("kind") or "quake", dt, r.get("lat"), r.get("lon"),
                 r.get("mag"), r.get("place"), r.get("region_name"),
                 source_label(r.get("source") or "", self.eng.cfg.sources),
                 r.get("printed"), r.get("rev"))

        with self.eng._board_lock:
            cache = list(self.eng.board_cache)
        for e in cache:
            push(e.uid, e.kind, e.dt_utc, e.lat, e.lon, e.mag, e.place, e.region_name,
                 source_label(e.source, self.eng.cfg.sources), False, e.rev)

        items.sort(key=lambda x: x["local"], reverse=True)
        items = items[:1500]
        maxmag = max([i["mag"] for i in items if i["mag"] is not None], default=0)
        bysrc, byreg = {}, {}
        for i in items:
            bysrc[i["source"]] = bysrc.get(i["source"], 0) + 1
            if i["region"]:
                byreg[i["region"]] = byreg.get(i["region"], 0) + 1
        return {
            "ok": True, "hours": hours, "minmag": minmag, "count": len(items),
            "items": items,
            "stats": {
                "max_mag": maxmag,
                "eew": sum(1 for i in items if i["kind"] == "eew"),
                "printed": sum(1 for i in items if i["printed"]),
                "by_source": sorted(bysrc.items(), key=lambda x: -x[1])[:8],
                "by_region": sorted(byreg.items(), key=lambda x: -x[1])[:8],
            },
            "refreshing": self.eng._board_busy,
            "board_age": (int(time.time() - self.eng.board_at) if self.eng.board_at else None),
            "fetched_at": (datetime.fromtimestamp(self.eng.board_at).strftime("%H:%M:%S")
                           if self.eng.board_at else ""),
            "err": self.eng.board_last_err,
        }

    def state(self) -> dict:
        cfg = self.eng.cfg
        regs = []
        from .regions import REGIONS
        rd = {r[0]: r for r in REGIONS}
        sel = set(cfg.regions.get("selected") or [])
        keyr = set(cfg.regions.get("key") or [])
        for title, pred in CATS:
            for k in rd:
                if not pred(k):
                    continue
                rec = rd[k]
                regs.append({"key": rec[0], "zh": rec[1], "en": rec[2], "cat": title,
                             "sel": rec[0] in sel, "star": rec[0] in keyr,
                             "global": rec[0] == "global"})
        srcs = []
        for key in iter_source_keys(cfg.sources):
            meta = get_source(key, cfg.sources)
            sc = cfg.sources.get(key) or {}
            st = self.eng.source_state.get(key, {})
            srcs.append({"key": key, "name": meta["name"], "country": meta["country"],
                         "kind": meta["kind"], "doc": meta["doc"],
                         "custom": bool(meta.get("custom")),
                         "enabled": bool(sc.get("enabled")),
                         "interval": sc.get("interval", meta["default_interval"]),
                         "last_ok": st.get("last_ok"), "count": st.get("count", 0),
                         "err": st.get("last_err") or "",
                         "url": sc.get("url", ""), "list_path": sc.get("list_path", ""),
                         "map": sc.get("map") or {}})
        return {
            "running": self.eng.running,
            "today": self.eng.store.printed_today(),
            "printer_status": self.eng.printer.status(),
            "monitor": cfg.monitor,
            "printer": cfg.printer,
            "templates": cfg.templates,
            "sources": srcs,
            "regions": regs,
            "tpl_list": {k: v.get("name", k) for k, v in self.eng.tstore.load_all().items()},
            "web": {"autostart": bool(cfg.data.get("ui", {}).get("autostart")),
                    "base": self.eng.base_dir},
        }


def serve(base_dir: str, host: str | None = None, port: int | None = None, browser: bool = True):
    eng = Engine(base_dir)
    web = eng.cfg.data.get("web") or {}
    host = host or os.environ.get("EP_HOST") or web.get("host") or "127.0.0.1"
    port = int(port or os.environ.get("EP_PORT") or web.get("port") or 8848)
    hub = Hub(eng)
    ApiHandler.eng = eng
    ApiHandler.hub = hub
    ApiHandler.web_dir = os.path.join(base_dir, "web")

    for attempt in range(12):
        try:
            httpd = ThreadingHTTPServer((host, port), ApiHandler)
            break
        except OSError:
            port += 1
    else:
        raise RuntimeError("没有可用端口")

    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '') else host}:{port}/"
    print("=" * 56)
    print(" 地震实时播报小票系统 · 控制台已启动")
    print(" 打开浏览器访问：" + url)
    print(" 关闭此窗口即停止服务。")
    print("=" * 56)

    if eng.cfg.data.get("ui", {}).get("autostart"):
        eng.start()

    if browser:
        open_browser(url)

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        eng.stop()
        httpd.server_close()

    return url


def open_browser(url: str, delay: float = 1.2):
    def _go():
        time.sleep(delay)
        try:
            os.startfile(url)
        except Exception:
            pass
    threading.Thread(target=_go, daemon=True).start()
