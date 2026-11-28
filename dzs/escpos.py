# -*- coding: utf-8 -*-
"""ESC/POS 编码与 80mm 小票排版模型。

排版以"半角字符宽度单位"计算：一个汉字占 2 个单位，ASCII 占 1 个。
80mm 纸（576 dots，Font A）每行 48 个单位；58mm 纸每行 32 个单位。
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field

PAPER_PROFILES = {
    80: 48,
    76: 46,
    72: 44,
    58: 32,
    57: 32,
}


def chars_per_line(paper_mm: float) -> int:
    if int(paper_mm) in PAPER_PROFILES:
        return PAPER_PROFILES[int(paper_mm)]
    return max(16, int((paper_mm - 8.0) * 8 / 12))


def units(s: str) -> int:
    """按半角宽度单位计算字符串宽度。"""
    n = 0
    for ch in s:
        n += 2 if unicodedata.east_asian_width(ch) in ("W", "F", "A") and ord(ch) > 0x2000 else 1
    return n


def wrap(s: str, width_units: int) -> list[str]:
    """按宽度单位折行，保证不切断东亚宽字符。"""
    if width_units <= 0:
        return [s]
    out, cur, cur_u = [], "", 0
    for ch in s:
        w = 2 if unicodedata.east_asian_width(ch) in ("W", "F", "A") and ord(ch) > 0x2000 else 1
        if cur_u + w > width_units and cur:
            out.append(cur)
            cur, cur_u = "", 0
        cur += ch
        cur_u += w
    out.append(cur)
    return out


# ---------------------------------------------------------------- 文档模型


@dataclass
class Item:
    kind: str = "text"          # text / op
    text: str = ""
    align: str = "left"         # left / center / right
    w: int = 1                  # 横向放大倍数 1~8
    h: int = 1                  # 纵向放大倍数 1~8
    bold: bool = False
    invert: bool = False
    underline: bool = False
    op: str = ""                # cut / beep / feed / qrcode / barcode / raw
    value: str = ""
    arg: int = 0


@dataclass
class Doc:
    items: list[Item] = field(default_factory=list)

    def add_text(self, text, align="left", w=1, h=1, bold=False,
                 invert=False, underline=False):
        self.items.append(Item(kind="text", text=str(text), align=align, w=w, h=h,
                               bold=bold, invert=invert, underline=underline))
        return self

    def add_op(self, op, value="", arg=0):
        self.items.append(Item(kind="op", op=op, value=value, arg=arg))
        return self

    def add_divider(self, style="dashed", chars=0):
        self.items.append(Item(kind="op", op="divider", value=style, arg=chars))

    def plain(self, paper_mm=80.0) -> str:
        """生成纯文本预览（用于日志/调试）。"""
        width = chars_per_line(paper_mm)
        out = []
        for it in self.items:
            if it.kind == "op":
                if it.op == "divider":
                    ch = {"dashed": "-", "solid": "=", "star": "*"}.get(it.value, "-")
                    out.append(ch * width)
                elif it.op == "feed":
                    out.append("")
                elif it.op == "qrcode":
                    out.append("[QR] " + it.value)
                elif it.op == "barcode":
                    out.append("[BAR] " + it.value)
                elif it.op == "cut":
                    out.append("-- 切纸 --")
                continue
            for ln in wrap(it.text, width // max(1, it.w)):
                u = units(ln)
                pad = max(0, (width // max(1, it.w)) - u)
                if it.align == "center":
                    out.append(" " * (pad // 2) + ln)
                elif it.align == "right":
                    out.append(" " * pad + ln)
                else:
                    out.append(ln)
        return "\n".join(out)


# ---------------------------------------------------------------- ESC/POS


ESC = b"\x1b"
GS = b"\x1d"
FS = b"\x1c"


def _qr(data: str) -> bytes:
    """生成 QR 码指令序列（模型 2，纠错 M）。"""
    payload = data.encode("utf-8")[:1200]
    n = len(payload)
    out = b""
    # 选择模型 2
    out += GS + b"(k" + bytes([0x04, 0x00, 0x31, 0x41, 0x32, 0x00])
    # 模块大小 6
    out += GS + b"(k" + bytes([0x03, 0x00, 0x31, 0x43, 0x06])
    # 纠错等级 M (0x31)
    out += GS + b"(k" + bytes([0x03, 0x00, 0x31, 0x45, 0x31])
    # 存储数据
    out += GS + b"(k" + bytes([n + 3 & 0xFF, (n + 3) >> 8 & 0xFF, 0x31, 0x50, 0x30])
    out += payload
    # 打印
    out += GS + b"(k" + bytes([0x03, 0x00, 0x31, 0x51, 0x30])
    return out


def _barcode(data: str, height: int = 60) -> bytes:
    body = data.encode("ascii", "ignore")[:40]
    out = b""
    out += GS + b"h" + bytes([height])
    out += GS + b"w" + bytes([0x02])
    out += GS + b"H" + bytes([0x00])
    out += GS + b"k" + bytes([0x49]) + bytes([len(body)]) + body
    return out


def encode(doc: Doc, charset: str = "gb18030", paper_mm: float = 80.0,
           beep: bool = True, cut: bool = True) -> bytes:
    """把 Doc 编码为 ESC/POS 字节流。"""
    width = chars_per_line(paper_mm)
    buf = bytearray()
    buf += ESC + b"@"                          # 初始化
    buf += FS + b"&"                            # 进入汉字模式
    if beep:
        buf += ESC + b"B" + bytes([0x03, 0x02])  # 蜂鸣器

    def enc(t: str) -> bytes:
        return t.encode(charset, "replace")

    for it in doc.items:
        if it.kind == "op":
            if it.op == "divider":
                ch = {"dashed": "-", "solid": "=", "star": "*",
                      "thin": "-", "thick": "="}.get(it.value, "-")
                n = it.arg or width
                buf += ESC + b"a" + b"\x00"
                buf += ESC + b"!" + b"\x00"
                buf += enc(ch * n) + b"\n"
            elif it.op == "feed":
                buf += ESC + b"d" + bytes([max(1, it.arg or 1)])
            elif it.op == "cut":
                # 走纸留白照做；是否真下刀由「打完自动切纸」总开关决定
                buf += ESC + b"d" + b"\x04"
                if cut:
                    buf += GS + b"V" + bytes([0x42, 0x00])
            elif it.op == "qrcode":
                buf += ESC + b"a" + b"\x01"
                buf += _qr(it.value)
                buf += ESC + b"a" + b"\x00"
            elif it.op == "barcode":
                buf += ESC + b"a" + b"\x01"
                buf += _barcode(it.value, it.arg or 60)
                buf += ESC + b"a" + b"\x00"
            elif it.op == "beep":
                buf += ESC + b"B" + bytes([0x03, 0x02])
            elif it.op == "raw":
                buf += it.value.encode("utf-8", "ignore")
            continue

        text = it.text
        if text == "":
            buf += b"\n"
            continue
        size = ((max(1, min(8, it.w)) - 1) << 4) | (max(1, min(8, it.h)) - 1)
        buf += ESC + b"!" + bytes([size])
        buf += ESC + b"E" + (b"\x01" if it.bold else b"\x00")
        buf += ESC + b"-" + (b"\x01" if it.underline else b"\x00")
        buf += GS + b"B" + (b"\x01" if it.invert else b"\x00")
        buf += ESC + b"a" + b"\x00"

        eff = max(1, width // max(1, it.w))
        for ln in wrap(text, eff):
            u = units(ln)
            pad = max(0, eff - u)
            if it.align == "center":
                pad_units = pad // 2
            elif it.align == "right":
                pad_units = pad
            else:
                pad_units = 0
            spaces = " " * (pad_units // max(1, it.w))
            buf += enc(spaces + ln)
            buf += b"\n"

        # 复位
        buf += ESC + b"!" + b"\x00"
        buf += ESC + b"E" + b"\x00"
        buf += ESC + b"-" + b"\x00"
        buf += GS + b"B" + b"\x00"

    # 收尾切纸：模板里已经有「切纸块」时不再重复发，否则一次打印会切两刀
    # （第二刀切出来的就是一截空白小票）。
    has_cut_block = any(it.kind == "op" and it.op == "cut" for it in doc.items)
    if cut and not has_cut_block:
        buf += ESC + b"d" + b"\x05"
        buf += GS + b"V" + bytes([0x42, 0x00])
    return bytes(buf)


def printable(text: str, charset: str = "gb18030") -> bool:
    """检查文本能否用目标字符集编码（用于判断是否需要改用英文地名）。"""
    try:
        text.encode(charset)
        return True
    except (UnicodeEncodeError, LookupError):
        return False
