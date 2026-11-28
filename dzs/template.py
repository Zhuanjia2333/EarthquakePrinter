# -*- coding: utf-8 -*-
"""模块化小票模板引擎。

模板 = 一组积木块（banner / magnitude / kv / text / divider / level_bar /
qrcode / barcode / feed / cut / beep ...），每块有自己的可编辑参数，
支持 {{变量}} 占位符。模板以 JSON 文件保存，可直接编辑与分享。
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta

from .escpos import Doc, Item, units
from .sources import source_meta

SIZES = {
    "normal": (1, 1), "small": (1, 1),
    "wide2": (2, 1), "tall2": (1, 2), "double": (2, 2),
    "triple": (3, 3), "quad": (4, 4),
}

BLOCK_SPECS = {
    "banner": {
        "label": "大标题块",
        "fields": [
            ("text", "内容", "str", "{{headline}}"),
            ("align", "对齐", "choice", ["left", "center", "right"], "center"),
            ("size", "字号", "choice", ["normal", "wide2", "tall2", "double", "triple", "quad"], "double"),
            ("bold", "加粗", "bool", True),
            ("invert", "反白", "bool", False),
        ],
    },
    "magnitude": {
        "label": "震级块",
        "fields": [
            ("prefix", "前缀", "str", "M"),
            ("align", "对齐", "choice", ["left", "center", "right"], "center"),
            ("size", "字号", "choice", ["normal", "wide2", "tall2", "double", "triple", "quad"], "quad"),
            ("show_label", "显示强弱标签", "bool", True),
            ("show_bar", "显示震级刻度条", "bool", False),
            ("bar_cells", "刻度格数", "int", 16),
            ("invert", "反白", "bool", False),
        ],
    },
    "kv": {
        "label": "字段块",
        "fields": [
            ("items", "字段（每行 标签|值）", "multiline",
             "发震时刻|{{time}}\n参考位置|{{place}}\n震源深度|{{depth}}"),
            ("label_width", "标签宽度(半角字数)", "int", 9),
            ("align", "值对齐", "choice", ["left", "right"], "left"),
            ("size", "字号", "choice", ["normal", "tall2", "double"], "normal"),
        ],
    },
    "text": {
        "label": "文本块",
        "fields": [
            ("text", "内容", "multiline", ""),
            ("align", "对齐", "choice", ["left", "center", "right"], "left"),
            ("size", "字号", "choice", ["normal", "wide2", "tall2", "double"], "normal"),
            ("bold", "加粗", "bool", False),
            ("invert", "反白", "bool", False),
        ],
    },
    "divider": {
        "label": "分隔线块",
        "fields": [
            ("style", "样式", "choice", ["dashed", "solid", "thin", "star"], "dashed"),
            ("chars", "长度(0=整行)", "int", 0),
        ],
    },
    "level_bar": {
        "label": "震级刻度块",
        "fields": [
            ("cells", "格数", "int", 20),
            ("align", "对齐", "choice", ["left", "center"], "left"),
            ("show_value", "显示刻度值", "bool", True),
        ],
    },
    "qrcode": {
        "label": "二维码块",
        "fields": [
            ("data", "内容", "str", "{{url}}"),
            ("caption", "说明文字", "str", ""),
            ("align", "对齐", "choice", ["left", "center", "right"], "center"),
        ],
    },
    "barcode": {
        "label": "条形码块",
        "fields": [
            ("data", "内容(仅ASCII)", "str", "{{mag}}"),
            ("height", "高度(点)", "int", 60),
        ],
    },
    "feed": {"label": "走纸块", "fields": [("lines", "走纸行数", "int", 2)]},
    "cut": {"label": "切纸块", "fields": []},
    "beep": {"label": "蜂鸣块", "fields": []},
}

BLOCK_ORDER = ["banner", "magnitude", "kv", "text", "level_bar", "divider",
               "qrcode", "barcode", "feed", "beep", "cut"]


# ---------------------------------------------------------------- 变量


def build_vars(ev, cfg: dict, seq: int = 0) -> dict:
    off = float(cfg.get("display_utc_offset", 8))
    lt = ev.local_time(off)
    src = source_meta(ev.source)
    kind_text = "地震预警 / 紧急地震速报" if ev.kind == "eew" else "地震测定信息"
    headline = "【地震预警】" if ev.kind == "eew" else "【地震速报】"
    try:
        mag_v = float(ev.mag) if ev.mag is not None else 0.0
    except Exception:
        mag_v = 0.0
    stars = "★" * max(0, min(10, int(round(mag_v))))
    extra = ev.extra or {}
    intensity = extra.get("max_intensity") or extra.get("scale_text") or extra.get("mmi") or "-"
    tsunami = extra.get("tsunami")
    tsunami_text = "-"
    if isinstance(tsunami, str) and tsunami:
        tsunami_text = tsunami
    elif tsunami in (1, True):
        tsunami_text = "有海啸可能"
    elif tsunami in (0, False):
        tsunami_text = "无海啸"
    return {
        "headline": headline,
        "kind_text": kind_text,
        "mag": ev.mag_str(1),
        "mag2": ev.mag_str(2),
        "mag_label": ev.mag_label(),
        "stars": stars,
        "bar": ev.mag_bar(20),
        "place": ev.place or "-",
        "place_en": ev.place_en or ev.place or "-",
        "region": ev.region_name or "-",
        "country": ev.region_name or "-",
        "depth": ev.depth_str(),
        "lat": f"{ev.lat:.2f}",
        "lon": f"{ev.lon:.2f}",
        "coord": ev.coord_str(),
        "time": lt.strftime("%Y-%m-%d %H:%M:%S"),
        "hm": lt.strftime("%H:%M"),
        "date": lt.strftime("%Y-%m-%d"),
        "md": lt.strftime("%m-%d"),
        "weekday": "周" + "一二三四五六日"[lt.weekday()],
        "time_utc": ev.dt_utc.strftime("%Y-%m-%d %H:%M:%S"),
        "source": src.get("name", ev.source),
        "source_short": src.get("country", ""),
        "cat": extra.get("cat") or src.get("name", ev.source),
        "intensity": str(intensity),
        "tsunami": tsunami_text,
        "url": extra.get("url") or "",
        "print_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "seq": str(seq),
        "rev": ev.rev or "",
        "uid": ev.uid,
    }


VAR_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")


def fill(text: str, vars_: dict) -> str:
    def rep(m):
        key = m.group(1)
        return str(vars_.get(key, ""))
    return VAR_RE.sub(rep, text or "")


# ---------------------------------------------------------------- 渲染


def _add(doc: Doc, kind: str, p: dict, vars_: dict):
    size = SIZES.get(p.get("size", "normal"), (1, 1))
    align = p.get("align", "left")

    if kind == "banner":
        doc.add_text(fill(p.get("text", ""), vars_), align=align,
                     w=size[0], h=size[1],
                     bold=bool(p.get("bold", True)), invert=bool(p.get("invert", False)))

    elif kind == "magnitude":
        prefix = p.get("prefix", "M")
        line = f"{prefix} {vars_.get('mag', '-')}"
        doc.add_text(line, align=align, w=size[0], h=size[1],
                     bold=True, invert=bool(p.get("invert", False)))
        if p.get("show_label", True):
            label = f"{vars_.get('mag_label', '')} {vars_.get('stars', '')}".strip()
            doc.add_text(label, align=align, w=1, h=1)
        if p.get("show_bar", False):
            cells = int(p.get("bar_cells", 16) or 16)
            m = vars_.get("mag", "0")
            try:
                mv = float(m)
            except Exception:
                mv = 0.0
            f = max(0, min(cells, int(round(mv / 9.0 * cells))))
            doc.add_text("█" * f + "░" * (cells - f), align=align, w=1, h=1)

    elif kind == "kv":
        label_w = int(p.get("label_width", 9) or 9)
        sz = SIZES.get(p.get("size", "normal"), (1, 1))
        for raw in str(p.get("items", "")).splitlines():
            if not raw.strip():
                continue
            if "|" in raw:
                lab, val = raw.split("|", 1)
            else:
                lab, val = raw, ""
            lab = fill(lab.strip(), vars_)
            val = fill(val.strip(), vars_)
            lab_u = units(lab) + 1
            pad = max(0, label_w - lab_u)
            text = lab + " " * pad + " " + val
            doc.add_text(text, align=p.get("align", "left"),
                         w=sz[0], h=sz[1])

    elif kind == "text":
        t = fill(p.get("text", ""), vars_)
        if t:
            doc.add_text(t, align=align, w=size[0], h=size[1],
                         bold=bool(p.get("bold", False)), invert=bool(p.get("invert", False)))

    elif kind == "divider":
        doc.add_divider(p.get("style", "dashed"), int(p.get("chars", 0) or 0))

    elif kind == "level_bar":
        cells = int(p.get("cells", 20) or 20)
        try:
            mv = float(vars_.get("mag", "0"))
        except Exception:
            mv = 0.0
        f = max(0, min(cells, int(round(mv / 9.0 * cells))))
        doc.add_text("█" * f + "░" * (cells - f), align=p.get("align", "left"))
        if p.get("show_value", True):
            doc.add_text("0 ───── 3 ───── 6 ───── 9", align=p.get("align", "left"))

    elif kind == "qrcode":
        data = fill(p.get("data", ""), vars_)
        if data:
            doc.add_op("qrcode", value=data)
            cap = fill(p.get("caption", ""), vars_)
            if cap:
                doc.add_text(cap, align=p.get("align", "center"))

    elif kind == "barcode":
        data = fill(p.get("data", ""), vars_)
        if data.isascii():
            doc.add_op("barcode", value=data, arg=int(p.get("height", 60) or 60))

    elif kind == "feed":
        doc.add_op("feed", arg=int(p.get("lines", 2) or 2))

    elif kind == "cut":
        doc.add_op("cut")

    elif kind == "beep":
        doc.add_op("beep")


def render(template: dict, ev, cfg: dict, seq: int = 0) -> Doc:
    vars_ = build_vars(ev, cfg, seq)
    doc = Doc()
    for blk in template.get("blocks", []):
        kind = blk.get("type")
        if kind not in BLOCK_SPECS:
            continue
        _add(doc, kind, blk, vars_)
    return doc


# ---------------------------------------------------------------- 模板库


DEFAULT_TEMPLATES = {
    "standard": {
        "name": "标准地震播报",
        "desc": "适合日常：标题+震级+关键字段+详情二维码",
        "blocks": [
            {"type": "text", "text": "{{cat}}", "align": "center", "size": "normal"},
            {"type": "divider", "style": "solid"},
            {"type": "banner", "text": "{{headline}}", "align": "center",
             "size": "double", "bold": True},
            {"type": "magnitude", "prefix": "M", "align": "center", "size": "quad",
             "show_label": True, "show_bar": False},
            {"type": "divider", "style": "dashed"},
            {"type": "kv", "items": "发震时刻|{{time}}\n参考位置|{{place}}\n所属地区|{{region}}\n震源深度|{{depth}}",
             "label_width": 9, "align": "left"},
            {"type": "divider", "style": "dashed"},
            {"type": "kv", "items": "数据来源|{{source}}\n经纬度|{{coord}}\n打印时间|{{print_time}}",
             "label_width": 9, "align": "left"},
            {"type": "qrcode", "data": "{{url}}", "caption": "", "align": "center"},
            {"type": "text", "text": "— 地震信息自动播报 —", "align": "center"},
            {"type": "cut"},
        ],
    },
    "eew": {
        "name": "预警速报（醒目版）",
        "desc": "预警/紧急地震速报专用：反白大标题+超大震级+震度",
        "blocks": [
            {"type": "beep"},
            {"type": "banner", "text": "地震预警", "align": "center",
             "size": "double", "bold": True, "invert": True},
            {"type": "magnitude", "prefix": "M", "align": "center", "size": "quad",
             "show_label": True, "show_bar": True, "bar_cells": 16},
            {"type": "divider", "style": "solid"},
            {"type": "kv", "items": "震中|{{place}}\n时刻|{{time}}\n深度|{{depth}}",
             "label_width": 7, "align": "left", "size": "tall2"},
            {"type": "kv", "items": "最大震度|{{intensity}}\n海啸|{{tsunami}}",
             "label_width": 9, "align": "left"},
            {"type": "divider", "style": "dashed"},
            {"type": "text", "text": "注意避险 · 远离玻璃与吊物", "align": "center",
             "size": "tall2", "bold": True},
            {"type": "text", "text": "{{cat}} / {{print_time}}", "align": "center"},
            {"type": "feed", "lines": 3},
            {"type": "cut"},
        ],
    },
    "compact": {
        "name": "极简一条",
        "desc": "省纸模式：两行搞定",
        "blocks": [
            {"type": "text", "text": "{{headline}} M{{mag}} {{mag_label}}", "align": "left",
             "size": "double", "bold": True},
            {"type": "text", "text": "{{time}} {{place}}", "align": "left"},
            {"type": "text", "text": "深{{depth}} {{coord}} {{source_short}}", "align": "left"},
            {"type": "feed", "lines": 1},
            {"type": "cut"},
        ],
    },
    "cn_daily": {
        "name": "中国台网播报",
        "desc": "中文地名优先，含省内定位信息",
        "blocks": [
            {"type": "banner", "text": "中国地震台网", "align": "center",
             "size": "normal", "bold": True},
            {"type": "divider", "style": "dashed"},
            {"type": "magnitude", "prefix": "M", "align": "center", "size": "triple",
             "show_label": True, "show_bar": True, "bar_cells": 20},
            {"type": "text", "text": "{{place}}", "align": "center", "size": "tall2",
             "bold": True},
            {"type": "divider", "style": "dashed"},
            {"type": "kv", "items": "发震时刻|{{time}}\n震中位置|{{coord}}\n震源深度|{{depth}}\n所属地区|{{region}}",
             "label_width": 9, "align": "left"},
            {"type": "text", "text": "数据来源：{{cat}}", "align": "center"},
            {"type": "cut"},
        ],
    },
}


class TemplateStore:
    """模板文件管理：templates/*.json。"""

    def __init__(self, folder: str):
        self.folder = folder
        os.makedirs(folder, exist_ok=True)
        self._ensure_defaults()

    def _ensure_defaults(self):
        for key, tpl in DEFAULT_TEMPLATES.items():
            path = os.path.join(self.folder, f"{key}.json")
            if not os.path.exists(path):
                self.save(key, tpl)

    def paths(self) -> list[str]:
        return sorted(f[:-5] for f in os.listdir(self.folder) if f.endswith(".json"))

    def load_all(self) -> dict[str, dict]:
        out = {}
        for key in self.paths():
            try:
                with open(os.path.join(self.folder, f"{key}.json"), "r", encoding="utf-8") as f:
                    t = json.load(f)
                t.setdefault("name", key)
                out[key] = t
            except Exception:
                continue
        return out

    def load(self, key: str) -> dict:
        path = os.path.join(self.folder, f"{key}.json")
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    def save(self, key: str, tpl: dict):
        os.makedirs(self.folder, exist_ok=True)
        path = os.path.join(self.folder, f"{key}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(tpl, f, ensure_ascii=False, indent=2)

    def delete(self, key: str):
        path = os.path.join(self.folder, f"{key}.json")
        if os.path.exists(path):
            os.remove(path)
