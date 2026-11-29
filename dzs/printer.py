# -*- coding: utf-8 -*-
"""打印通道：网络(RAW 9100) / Windows 驱动(RAW) / 串口 / 导出文件。"""
from __future__ import annotations

import ctypes
import os
import socket
import sys
from ctypes import wintypes
from datetime import datetime

IS_WIN = sys.platform.startswith("win")


# ---------------------------------------------------------------- 网络

def send_tcp(host: str, port: int, data: bytes, timeout: float = 5.0) -> tuple[bool, str]:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout) as s:
            s.settimeout(timeout)
            s.sendall(data)
        return True, "已发送 %d 字节 -> %s:%s" % (len(data), host, port)
    except Exception as e:
        return False, f"网络打印失败：{e}"


def probe_tcp(host: str, port: int = 9100, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except Exception:
        return False


# ---------------------------------------------------------------- 打印后台服务

_SPOOLER_CACHE = {"t": 0.0, "v": "unknown"}


def spooler_state(ttl: float = 3.0) -> str:
    """Windows 打印后台服务（Spooler）状态：running / stopped / unknown。

    优化软件（如微软电脑管家「系统优化」）会把 Spooler 的启动类型改成"手动"，
    重启后它就不自启，表现是「打印机还在，但一张都打不出来」。这里主动探测，
    好在上层给出"是服务没开，不是打印机坏了"的明确提示。结果缓存 3 秒。
    """
    import time
    if not IS_WIN:
        return "unknown"
    if time.time() - _SPOOLER_CACHE["t"] < ttl:
        return _SPOOLER_CACHE["v"]
    state = "unknown"
    try:
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        SC_MANAGER_CONNECT = 0x0001
        SERVICE_QUERY_STATUS = 0x0004
        SERVICE_RUNNING = 0x00000004

        advapi.OpenSCManagerW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
        advapi.OpenSCManagerW.restype = wintypes.HANDLE
        advapi.OpenServiceW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD]
        advapi.OpenServiceW.restype = wintypes.HANDLE
        advapi.CloseServiceHandle.argtypes = [wintypes.HANDLE]
        advapi.CloseServiceHandle.restype = wintypes.BOOL

        class SERVICE_STATUS(ctypes.Structure):
            _fields_ = [("dwServiceType", wintypes.DWORD),
                        ("dwCurrentState", wintypes.DWORD),
                        ("dwControlsAccepted", wintypes.DWORD),
                        ("dwWin32ExitCode", wintypes.DWORD),
                        ("dwServiceSpecificExitCode", wintypes.DWORD),
                        ("dwCheckPoint", wintypes.DWORD),
                        ("dwWaitHint", wintypes.DWORD)]

        advapi.QueryServiceStatus.argtypes = [wintypes.HANDLE, ctypes.POINTER(SERVICE_STATUS)]
        advapi.QueryServiceStatus.restype = wintypes.BOOL

        scm = advapi.OpenSCManagerW(None, None, SC_MANAGER_CONNECT)
        if scm:
            h = advapi.OpenServiceW(scm, "Spooler", SERVICE_QUERY_STATUS)
            try:
                if h:
                    st = SERVICE_STATUS()
                    if advapi.QueryServiceStatus(h, ctypes.byref(st)):
                        state = "running" if st.dwCurrentState == SERVICE_RUNNING else "stopped"
            finally:
                if h:
                    advapi.CloseServiceHandle(h)
                advapi.CloseServiceHandle(scm)
    except Exception:
        state = "unknown"
    _SPOOLER_CACHE["t"] = time.time()
    _SPOOLER_CACHE["v"] = state
    return state


# ---------------------------------------------------------------- Windows 驱动

if IS_WIN:
    winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)

    class DOC_INFO_1(ctypes.Structure):
        _fields_ = [("pDocName", wintypes.LPWSTR),
                    ("pOutputFile", wintypes.LPWSTR),
                    ("pDatatype", wintypes.LPWSTR)]

    class PRINTER_INFO_4(ctypes.Structure):
        _fields_ = [("pPrinterName", wintypes.LPWSTR),
                    ("pServerName", wintypes.LPWSTR),
                    ("Attributes", wintypes.DWORD)]

    # 必须显式声明签名：64 位下不声明 restype 会被当成 c_int，
    # 打印机句柄被截断成 32 位，就会出现"有时能打、有时报句柄无效"的随机失败。
    winspool.OpenPrinterW.argtypes = [wintypes.LPWSTR, ctypes.POINTER(wintypes.HANDLE),
                                      ctypes.c_void_p]
    winspool.OpenPrinterW.restype = wintypes.BOOL
    winspool.ClosePrinter.argtypes = [wintypes.HANDLE]
    winspool.ClosePrinter.restype = wintypes.BOOL
    winspool.StartDocPrinterW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                          ctypes.POINTER(DOC_INFO_1)]
    winspool.StartDocPrinterW.restype = wintypes.DWORD
    winspool.EndDocPrinter.argtypes = [wintypes.HANDLE]
    winspool.EndDocPrinter.restype = wintypes.BOOL
    winspool.StartPagePrinter.argtypes = [wintypes.HANDLE]
    winspool.StartPagePrinter.restype = wintypes.BOOL
    winspool.EndPagePrinter.argtypes = [wintypes.HANDLE]
    winspool.EndPagePrinter.restype = wintypes.BOOL
    winspool.WritePrinter.argtypes = [wintypes.HANDLE, ctypes.c_void_p,
                                      wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    winspool.WritePrinter.restype = wintypes.BOOL


def list_printers() -> list[str]:
    if not IS_WIN:
        return []
    flags = 2 | 4  # LOCAL | CONNECTIONS
    needed, returned = wintypes.DWORD(0), wintypes.DWORD(0)
    winspool.EnumPrintersW(flags, None, 4, None, 0,
                           ctypes.byref(needed), ctypes.byref(returned))
    if needed.value == 0:
        return []
    buf = ctypes.create_string_buffer(needed.value)
    ok = winspool.EnumPrintersW(flags, None, 4, buf, needed.value,
                                ctypes.byref(needed), ctypes.byref(returned))
    if not ok:
        return []
    arr = ctypes.cast(buf, ctypes.POINTER(PRINTER_INFO_4))
    return [arr[i].pPrinterName for i in range(returned.value)]


def send_windows(printer_name: str, data: bytes, doc_name: str = "地震播报") -> tuple[bool, str]:
    if not IS_WIN:
        return False, "当前系统不是 Windows，无法使用驱动打印"
    if not printer_name:
        return False, "未选择打印机"
    h = wintypes.HANDLE()
    ctypes.set_last_error(0)
    if not winspool.OpenPrinterW(printer_name, ctypes.byref(h), None):
        code = ctypes.get_last_error()
        # 1722 = RPC 服务器不可用：九成是打印后台服务被优化软件关掉了
        if code == 1722 or spooler_state() == "stopped":
            return False, ("打印后台服务（Spooler）没有运行，所有打印机都用不了。"
                           "请双击项目里的「修复打印服务.bat」以管理员身份运行，"
                           "再在电脑管家里关掉「系统优化/服务优化」以免它又被改回去。")
        return False, f"打开打印机失败（错误码 {code}）：{printer_name}"
    if not h.value:
        return False, "打开打印机失败：返回了空句柄"
    try:
        di = DOC_INFO_1(doc_name, None, "RAW")
        ctypes.set_last_error(0)
        job = winspool.StartDocPrinterW(h, 1, ctypes.byref(di))
        if not job:
            return False, f"创建打印任务失败（错误码 {ctypes.get_last_error()}）"
        try:
            winspool.StartPagePrinter(h)
            written = wintypes.DWORD(0)
            buf = ctypes.create_string_buffer(data, len(data))
            ctypes.set_last_error(0)
            ok = winspool.WritePrinter(h, ctypes.addressof(buf), len(data),
                                       ctypes.byref(written))
            winspool.EndPagePrinter(h)
            if not ok:
                return False, f"写入打印机失败（错误码 {ctypes.get_last_error()}）"
            if written.value < len(data):
                return False, ("驱动只接收了 %d / %d 字节，可能被截断（检查驱动 RAW 设置）"
                               % (written.value, len(data)))
            return True, "已提交到驱动打印：%s（%d 字节）" % (printer_name, written.value)
        finally:
            winspool.EndDocPrinter(h)
    finally:
        winspool.ClosePrinter(h)


# ---------------------------------------------------------------- 串口

def send_serial(port: str, baud: int, data: bytes) -> tuple[bool, str]:
    try:
        import serial  # type: ignore
    except ImportError:
        return False, "未安装 pyserial，串口打印不可用（可执行 pip install pyserial）"
    try:
        with serial.Serial(port, int(baud), timeout=3, write_timeout=5) as sp:
            sp.write(data)
        return True, "已发送到串口 %s（%d 字节）" % (port, len(data))
    except Exception as e:
        return False, f"串口打印失败：{e}"


# ---------------------------------------------------------------- 统一入口


class Printer:
    def __init__(self, cfg: dict, out_dir: str):
        self.cfg = cfg or {}
        self.out_dir = out_dir
        os.makedirs(out_dir, exist_ok=True)

    def send(self, data: bytes, title: str = "地震播报") -> tuple[bool, str]:
        mode = (self.cfg.get("mode") or "tcp").lower()
        if mode == "tcp":
            return send_tcp(self.cfg.get("ip", ""), int(self.cfg.get("port", 9100) or 9100),
                            data, float(self.cfg.get("timeout", 5)))
        if mode == "windows":
            return send_windows(self.cfg.get("name", ""), data, title)
        if mode == "serial":
            return send_serial(self.cfg.get("serial", "COM3"),
                               int(self.cfg.get("baud", 9600) or 9600), data)
        # file
        fn = os.path.join(self.out_dir, datetime.now().strftime("print_%Y%m%d_%H%M%S_%f")[:-3] + ".bin")
        with open(fn, "wb") as f:
            f.write(data)
        return True, "已导出字节流：" + fn

    def status(self) -> str:
        mode = (self.cfg.get("mode") or "tcp").lower()
        if mode == "tcp":
            ok = probe_tcp(self.cfg.get("ip", ""), int(self.cfg.get("port", 9100) or 9100))
            return ("在线" if ok else "离线") + f"（{self.cfg.get('ip')}:{self.cfg.get('port', 9100)}）"
        if mode == "windows":
            if spooler_state() == "stopped":
                return "打印后台服务未运行（Spooler 已停止，运行「修复打印服务.bat」）"
            names = list_printers()
            n = self.cfg.get("name", "")
            return ("已安装" if n in names else "未找到") + f"（{n}）"
        if mode == "serial":
            return "串口：" + self.cfg.get("serial", "")
        return "导出文件模式"
