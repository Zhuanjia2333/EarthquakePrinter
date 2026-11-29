# -*- coding: utf-8 -*-
"""启动入口。

  python main.py             启动后台服务并自动打开浏览器控制台
  python main.py --no-browser 只启动服务
  python main.py --headless   无界面后台监控（可配合开机自启/计划任务）
  python main.py --selftest   数据源与渲染自检
"""
from __future__ import annotations

import os
import sys
import time
import traceback

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)


def log_fatal(text: str) -> None:
    """pythonw 没有控制台，把崩溃写进 data/startup.log，方便排查「点了没反应」。"""
    try:
        folder = os.path.join(BASE, "data")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "startup.log"), "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))
    except Exception:
        pass


sys.excepthook = lambda tp, val, tb: log_fatal(
    "".join(traceback.format_exception(tp, val, tb)))
try:
    import threading
    threading.excepthook = lambda a: log_fatal(
        "线程 %s 异常：%s" % (getattr(a.thread, "name", "?"),
                            "".join(traceback.format_exception(
                                a.exc_type, a.exc_value, a.exc_traceback))))
except Exception:
    pass


def main():
    args = sys.argv[1:]
    if "--selftest" in args:
        import selftest
        selftest.main()
        return
    if "--headless" in args:
        from dzs.engine import Engine
        eng = Engine(BASE)
        print("后台监控启动（Ctrl+C 退出）")
        eng.start()
        try:
            while True:
                time.sleep(1)
                while not eng.ui_queue.empty():
                    kind, payload = eng.ui_queue.get_nowait()
                    if kind == "printed":
                        ev, ok, msg, _doc = payload
                        print(("[OK] " if ok else "[FAIL] ") + msg)
                    elif kind == "log":
                        print("[LOG] " + str(payload))
        except KeyboardInterrupt:
            eng.stop()
            print("\n已退出。")
        return

    from dzs.webui import serve
    serve(BASE, browser="--no-browser" not in args)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log_fatal(traceback.format_exc())
        raise
