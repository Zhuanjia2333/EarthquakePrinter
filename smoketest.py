# -*- coding: utf-8 -*-
"""后端与 Web 接口冒烟测试（不启动浏览器，自动退出）。"""
import json
import os
import sys
import threading
import time
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

from dzs.engine import Engine
from dzs.model import Event
from datetime import datetime


def test_print_to_file():
    eng = Engine(BASE)
    eng.cfg.printer["mode"] = "file"
    eng.printer = type(eng.printer)(eng.cfg.printer, os.path.join(BASE, "printouts"))
    ev = Event(uid="smoke:1", source="cenc", kind="quake", dt_utc=datetime.now(),
               lat=28.87, lon=105.44, depth=10.0, mag=5.2,
               place="四川泸州市泸县", place_en="Luxian, Sichuan",
               region_key="cn_sc", region_name="四川",
               extra={"url": "https://www.ceic.ac.cn/", "cat": "中国地震台网"})
    for tpl in ("standard", "eew", "compact", "cn_daily"):
        ok, msg = eng.print_event(ev, template_key=tpl)
        print(("[OK] " if ok else "[ERR] ") + tpl + " -> " + msg)
    eng.cfg.load()
    eng.cfg.save()


def test_http(port=8899):
    from dzs.webui import ApiHandler, Hub
    from http.server import ThreadingHTTPServer

    eng = Engine(BASE)
    hub = Hub(eng)
    ApiHandler.eng = eng
    ApiHandler.hub = hub
    ApiHandler.web_dir = os.path.join(BASE, "web")
    httpd = ThreadingHTTPServer(("127.0.0.1", port), ApiHandler)
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    time.sleep(0.4)

    def get(path):
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as r:
            return r.read().decode("utf-8")

    def post(path, body):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                     data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.read().decode("utf-8")

    ok = 0
    for path in ("/", "/static/style.css", "/static/app.js", "/api/state",
                 "/api/schema", "/api/templates", "/api/events?limit=5",
                 "/api/printers", "/api/template/standard", "/api/pulse?since=0"):
        body = get(path)
        print(f"[GET ] {path:<32} {len(body):>7} B")
        ok += 1
    pv = json.loads(post("/api/preview", {"key": "standard", "kind": "quake"}))
    print("[POST] /api/preview             items=%d width=%s" % (len(pv["items"]), pv.get("width")))
    assert pv["ok"]
    pr = json.loads(post("/api/print/test", {"template": "compact"}))
    print("[POST] /api/print/test ->", pr)
    httpd.shutdown()
    print(f"[OK] Web 接口全部通过（{ok} 个 GET）")


if __name__ == "__main__":
    test_print_to_file()
    test_http()
