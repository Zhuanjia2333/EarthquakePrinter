# -*- coding: utf-8 -*-
"""自检脚本：拉取所有数据源、渲染示例小票、导出 ESC/POS 字节流。

用法：python selftest.py
"""
from __future__ import annotations

import os
import sys
import traceback
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dzs.engine import Engine
from dzs.escpos import encode
from dzs.sources import SOURCE_BY_KEY, fetch_source
from dzs.template import render


def main():
    base = os.path.dirname(os.path.abspath(__file__))
    eng = Engine(base)
    print("=" * 60)
    print("数据源连通性")
    print("=" * 60)
    total = 0
    for key, meta in SOURCE_BY_KEY.items():
        if key == "custom":
            continue
        sc = eng.cfg.sources.get(key) or {}
        try:
            evs = fetch_source(key, sc)
            total += len(evs)
            sample = evs[0] if evs else None
            print(f"[OK ] {meta['name']:<26} {len(evs):>3} 条", end="")
            if sample:
                print(f"  最新 M{sample.mag_str()} {sample.place}  {sample.local_time():%m-%d %H:%M} {sample.kind}")
            else:
                print()
        except Exception as e:
            print(f"[ERR] {meta['name']:<26} {type(e).__name__}: {e}")
    print(f"\n共取得 {total} 条事件")

    print("=" * 60)
    print("地区匹配抽样")
    print("=" * 60)
    try:
        evs = fetch_source("cenc", eng.cfg.sources.get("cenc") or {})
        for ev in evs[:8]:
            r = eng.book.resolve(ev)
            print(f"  {ev.place:<24} -> {r.zh if r else '(未匹配)'}")
    except Exception:
        traceback.print_exc()

    print("=" * 60)
    print("模板渲染预览（standard）")
    print("=" * 60)
    from dzs.model import Event
    demo = Event(uid="demo:1", source="cenc", kind="quake", dt_utc=datetime.utcnow(),
                 lat=28.87, lon=105.44, depth=10.0, mag=4.6,
                 place="四川泸州市泸县", place_en="Luxian, Sichuan",
                 region_key="cn_sc", region_name="四川",
                 extra={"url": "https://www.ceic.ac.cn/", "cat": "中国地震台网"})
    tpls = eng.tstore.load_all()
    for key in ("standard", "eew", "compact", "cn_daily"):
        if key not in tpls:
            continue
        doc = render(tpls[key], demo, eng.cfg.data)
        print(f"\n----- {tpls[key].get('name')} -----")
        print(doc.plain(80.0))
        data = encode(doc, "gb18030", 80.0, beep=True, cut=True)
        out = os.path.join(base, "printouts", f"selftest_{key}.bin")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "wb") as f:
            f.write(data)
        print(f"[字节流 {len(data)} B -> {out}]")

    print("\n打印机：" + eng.printer.status())
    print("自检完成。")


if __name__ == "__main__":
    main()
