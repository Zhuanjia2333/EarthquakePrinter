# -*- coding: utf-8 -*-
"""监控调度引擎：轮询 → 去重 → 地区/震级过滤 → 模板渲染 → 小票打印。"""
from __future__ import annotations

import math
import os
import queue
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta

from .config import Config
from .escpos import encode
from .model import Event, RegionBook
from .printer import Printer
from .regions import REGIONS
from .sources import SOURCE_BY_KEY, fetch_source, get_source, iter_source_keys
from .store import Store
from .template import TemplateStore, render

PRIO = {"eew": 0, "manual": 0, "quake": 1}

_BEEP_LOCK = threading.Lock()


def alert_sound(enabled: bool) -> None:
    """收到播报时在本机响两声提示（Windows）。

    放在 daemon 线程里执行，绝不阻塞打印；Linux/容器里没有 winsound 就静默跳过。
    先走系统提示音（跟随声卡音量），再用主板蜂鸣兜底（笔记本/静音时也能听到一声）。
    """
    if not enabled:
        return

    def run():
        try:
            import winsound
        except Exception:
            return
        with _BEEP_LOCK:
            try:
                winsound.PlaySound("SystemNotification",
                                   winsound.SND_ALIAS | winsound.SND_ASYNC)
            except Exception:
                try:
                    winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                except Exception:
                    pass
            try:
                time.sleep(0.08)
                winsound.Beep(1200, 220)
                time.sleep(0.12)
                winsound.Beep(1650, 320)
            except Exception:
                pass

    threading.Thread(target=run, daemon=True).start()



def _dist_km(lat1, lon1, lat2, lon2):
    """两点球面距离（km），缺值返回 None。"""
    try:
        lat1, lon1, lat2, lon2 = float(lat1), float(lon1), float(lat2), float(lon2)
    except (TypeError, ValueError):
        return None
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(a)))


class Engine:
    def __init__(self, base_dir: str):
        self.base_dir = base_dir
        self.cfg = Config(os.path.join(base_dir, "config.json"))
        self.store = Store(os.path.join(base_dir, "data", "events.db"))
        self.book = RegionBook.build(REGIONS)
        self.tstore = TemplateStore(os.path.join(base_dir, "templates"))
        self.printer = Printer(self.cfg.printer,
                               os.path.join(base_dir, "printouts"))
        self.ui_queue: queue.Queue = queue.Queue()
        self._pq: queue.PriorityQueue = queue.PriorityQueue()
        self._seq = 0
        self._seq_lock = threading.Lock()
        self._inflight: set[str] = set()
        self._inflight_lock = threading.Lock()
        self.running = False
        self._run_id = 0
        self._threads: list[threading.Thread] = []
        # 看板实时缓存（只放内存，不写事件库，避免干扰去重与打印）
        self.board_cache: list[Event] = []
        self.board_at = 0.0
        self.board_last_err = ""
        self._board_busy = False
        self._board_lock = threading.Lock()
        self.source_state: dict[str, dict] = {
            k: {"last_ok": None, "last_err": "", "count": 0, "last_fetch": None,
                "first_done": False}
            for k in iter_source_keys(self.cfg.sources)}
        self._day = datetime.now().date()
        self._day_count = 0

    # ------------------------------------------------------------ 生命周期
    def start(self):
        if self.running:
            return
        self.running = True
        self._run_id += 1
        rid = self._run_id
        self._threads = []
        t = threading.Thread(target=self._print_loop, args=(rid,), daemon=True)
        t.start()
        self._threads.append(t)
        for key in iter_source_keys(self.cfg.sources):
            if not (self.cfg.sources.get(key) or {}).get("enabled"):
                continue
            th = threading.Thread(target=self._poll_loop, args=(key, rid), daemon=True)
            th.start()
            self._threads.append(th)
        self._emit("log", "监控已启动，%d 个数据源在线。" % max(0, len(self._threads) - 1))

    def stop(self):
        self.running = False
        self._emit("log", "监控已停止。")

    def restart(self):
        self.stop()
        time.sleep(0.2)
        # 清空未打印队列中的地震任务
        self._pq = queue.PriorityQueue()
        self.start()

    # ------------------------------------------------------------ 轮询
    def _poll_loop(self, key: str, rid: int):
        meta = get_source(key, self.cfg.sources)
        while self.running and rid == self._run_id:
            sc = self.cfg.sources.get(key) or {}
            if not sc.get("enabled"):
                time.sleep(3)
                continue
            interval = max(3, int(sc.get("interval", meta["default_interval"])))
            try:
                evs = fetch_source(key, sc)
                st = self._ensure_source(key)
                st["last_ok"] = datetime.now().strftime("%H:%M:%S")
                st["last_err"] = ""
                st["last_fetch"] = time.time()
                st["count"] = len(evs)
                st["fails"] = 0
                self._emit("status", key)
                self._handle_batch(key, evs, first=not st["first_done"])
                st["first_done"] = True
            except Exception as e:
                st = self._ensure_source(key)
                st["last_err"] = f"{type(e).__name__}: {e}"
                st["fails"] = int(st.get("fails") or 0) + 1
                self._emit("status", key)
                if st["fails"] >= 2:
                    self._emit("log", "[源] %s 连续失败 %d 次，自动拉长轮询间隔（%s）"
                               % (meta.get("name") or key, st["fails"], str(e)[:60]))
            # 失败退避：连续失败时把间隔翻倍（最长 10 分钟），避免一直撞被限流的站点
            fails_now = int(self._ensure_source(key).get("fails") or 0)
            wait = interval if fails_now == 0 else min(interval * (2 ** min(fails_now, 3)), 600)
            # 分片休眠，便于快速响应停止
            slept = 0.0
            while slept < wait and self.running and rid == self._run_id:
                time.sleep(min(1.0, wait - slept))
                slept += 1.0

    def _ensure_source(self, key: str) -> dict:
        st = self.source_state.get(key)
        if st is None:
            st = {"last_ok": None, "last_err": "", "count": 0,
                  "last_fetch": None, "first_done": False}
            self.source_state[key] = st
        return st

    def _handle_batch(self, key: str, evs: list[Event], first: bool):
        mon = self.cfg.monitor
        baseline_age = float(mon.get("baseline_minutes", 10))
        now = datetime.utcnow()
        try:
            batch_max = int(mon.get("batch_max", 3) or 0)
        except (TypeError, ValueError):
            batch_max = 3
        ctx = {"n": 0, "max": batch_max}
        # 先预警、再按震级从大到小，保证一屏小票里优先打最重要的
        order = sorted(evs, key=lambda e: (0 if e.kind == "eew" else 1,
                                           -(e.mag or 0.0), e.dt_utc))
        for ev in order:
            try:
                self.consider(ev, first=first, baseline_age=baseline_age, now=now, ctx=ctx)
            except Exception:
                self._emit("log", "处理事件异常：" + traceback.format_exc(limit=3))

    # ------------------------------------------------------------ 判定
    def consider(self, ev: Event, first: bool = False, baseline_age: float = 10,
                 now: datetime | None = None, ctx: dict | None = None):
        now = now or datetime.utcnow()
        mon = self.cfg.monitor
        max_age = float(mon.get("max_age_minutes", 180))
        age = (now - ev.dt_utc).total_seconds()
        if age > max_age * 60:
            return  # 过期事件不播报

        # 时效窗口：距发生太久的事件只登记、不出票（防止某源一次补回一批旧数据时连打一片）
        try:
            if ev.kind == "eew":
                fmin = float(mon.get("eew_fresh_minutes", 10))
            else:
                fmin = float(mon.get("fresh_minutes", 20))
                # 大震例外：M6 及以上放宽 3 倍，避免因源延迟上报而漏掉重要震情
                if (ev.mag or 0.0) >= 6.0:
                    fmin = fmin * 3
        except (TypeError, ValueError):
            fmin = 0.0
        if fmin > 0 and age > fmin * 60:
            if self.store.get(ev.uid) is None:
                try:
                    self.store.upsert(ev, printed=False)
                    self.store.log_print(ev.uid, "超时效跳过", False,
                                         "距发生 %d 分钟" % int(age // 60), 0, "")
                except Exception:
                    pass
                self._emit("log", "[时效] 跳过 %s M%s %s（%d 分钟前，超过 %d 分钟窗口）"
                           % (ev.region_name or "", ev.mag_str(), ev.place or "",
                              int(age // 60), int(fmin)))
            return

        region = self.book.resolve(ev)
        if region is not None:
            ev.region_key = region.key
            ev.region_name = region.zh

        old = self.store.get(ev.uid)

        # 首次启动的历史背板：静默登记，不打印
        if first and old is None and (now - ev.dt_utc).total_seconds() > baseline_age * 60:
            self.store.mark_baseline(ev)
            return

        # 已有记录：版本变化才重打；失败过的在冷却后有限次重试
        if old is not None:
            rev_changed = (ev.rev or "") != (old.get("rev") or "")
            if not rev_changed:
                if not old.get("printed") and self._retry_due(old):
                    self._enqueue(ev, reprint=False)
                return
            if not mon.get("reprint_on_revision", True):
                return
            # 修正重打节流：同一事件短时间内不重复出票，整场也有次数上限
            try:
                cd_min = float(mon.get("reprint_cooldown_minutes", 5))
                cap = int(mon.get("reprint_max", 3))
            except (TypeError, ValueError):
                cd_min, cap = 5.0, 3
            cnt = int(old.get("print_count") or 0)
            if cap > 0 and cnt >= cap:
                self.store.upsert(ev, rev=ev.rev, printed=False)
                self._emit("log", "[修正] 跳过 %s M%s %s（同一事件已出票 %d 次，达上限）"
                           % (ev.region_name or "", ev.mag_str(), ev.place or "", cnt))
                return
            secs = None
            try:
                secs = self.store.last_print_seconds(ev.uid)
            except Exception:
                secs = None
            if cd_min > 0 and secs is not None and secs < cd_min * 60:
                self.store.upsert(ev, rev=ev.rev, printed=False)
                self._emit("log", "[修正] 跳过 %s M%s %s（%d 分钟前刚出票，冷却 %d 分钟）"
                           % (ev.region_name or "", ev.mag_str(), ev.place or "",
                              int(secs // 60), int(cd_min)))
                return
            self._enqueue(ev, reprint=bool(old.get("printed")))
            return

        # 地区过滤
        selected = set(self.cfg.regions.get("selected") or [])
        key_regions = set(self.cfg.regions.get("key") or [])
        if not selected:
            self.store.upsert(ev, printed=False)
            return
        rk = ev.region_key or ""
        matched = rk if rk in selected else None
        if matched is None:
            for cand in self.book.match(ev.lat, ev.lon, [ev.place, ev.place_en])[:5]:
                if cand.key in selected:
                    matched = cand.key
                    ev.region_key, ev.region_name = cand.key, cand.zh
                    break
        if matched is None:
            self.store.upsert(ev, printed=False)
            return

        # 震级门槛
        if ev.kind == "eew":
            if not mon.get("eew_ignore_mag", True):
                mag = ev.mag or 0.0
                if mag < float(mon.get("min_mag", 4.0)):
                    self.store.upsert(ev, printed=False)
                    return
            # 预警震度门槛：预计震度低于门槛的速报不打印（避免远端地震刷屏）
            try:
                ms = ev.extra.get("max_scale")
                if ms is not None and int(ms) < int(mon.get("eew_min_scale", 30)):
                    self.store.upsert(ev, printed=False)
                    return
            except (TypeError, ValueError):
                pass
        else:
            mag = ev.mag
            if mag is None:
                mag = 0.0
            if matched == "global":
                need = float(mon.get("global_min_mag", 6.0))
            elif matched in key_regions:
                need = float(mon.get("key_min_mag", 2.0))
            else:
                need = float(mon.get("min_mag", 4.0))
            if mag < need:
                self.store.upsert(ev, printed=False)
                return

        # 夜间静默
        if self._in_quiet(mon):
            self.store.upsert(ev, printed=False)
            self.store.log_print(ev.uid, "静默时段跳过", False, "夜间静默", 0, "")
            self._emit("log", "[静默] %s M%s %s" % (ev.region_name, ev.mag_str(), ev.place))
            return

        # 单批张数上限：一轮抓取里命中太多时，只打最要紧的几张
        try:
            bmax = int((ctx or {}).get("max", 0) or 0)
            n_now = int((ctx or {}).get("n", 0) or 0)
        except (TypeError, ValueError):
            bmax, n_now = 0, 0
        if bmax > 0 and n_now >= bmax:
            self.store.upsert(ev, printed=False)
            try:
                self.store.log_print(ev.uid, "本批已达上限", False,
                                     "上限 %d 张/批" % bmax, 0, "")
            except Exception:
                pass
            self._emit("log", "[批量] 跳过 %s M%s %s（本批已打满 %d 张）"
                       % (ev.region_name or "", ev.mag_str(), ev.place or "", bmax))
            return

        # 跨源同震抑制：不同源报同一次地震只出一张票（防止多源同时命中刷票）
        if ev.kind != "eew" and mon.get("dedup_cross_source", True):
            dup = self._find_dup_printed(ev)
            if dup:
                self.store.upsert(ev, printed=False)
                try:
                    self.store.log_print(ev.uid, "跨源同震跳过", False, dup, 0, "")
                except Exception:
                    pass
                self._emit("log", "[去重] %s M%s %s 与 %s 已出票的同一次地震重复，跳过"
                           % (ev.region_name or "", ev.mag_str(), ev.place or "", dup))
                return

        if self._enqueue(ev, reprint=False) and ctx is not None:
            ctx["n"] = n_now + 1

    def _find_dup_printed(self, ev):
        """找最近已出票、且与之属于同一次地震的其它源事件。"""
        try:
            rows = self.store.printed_recent(minutes=45, limit=80)
        except Exception:
            return None
        for r in rows:
            if (r.get("source") or "") == (ev.source or ""):
                continue
            if (r.get("kind") or "") == "eew":
                continue
            try:
                dt = datetime.strptime(r.get("dt_utc") or "", "%Y-%m-%dT%H:%M:%SZ")
            except (ValueError, TypeError):
                continue
            gap = abs((dt - ev.dt_utc).total_seconds())
            if gap > 150:
                continue
            d = _dist_km(ev.lat, ev.lon, r.get("lat"), r.get("lon"))
            if d is None or d > 300:
                continue
            try:
                m1 = float(ev.mag) if ev.mag is not None else None
                m2 = float(r.get("mag")) if r.get("mag") is not None else None
            except (TypeError, ValueError):
                m1 = m2 = None
            if m1 is not None and m2 is not None and abs(m1 - m2) > 1.2:
                continue
            return "%s（相距 %d km / 时间差 %d 秒）" % (
                r.get("source") or "其它源", int(d), int(gap))
        return None

    def _enqueue(self, ev: Event, reprint: bool = False) -> bool:
        # 限流
        try:
            n = self.store.printed_in_last_minute()
        except Exception:
            n = 0
        if n >= int(self.cfg.monitor.get("max_print_per_minute", 4)):
            self.store.upsert(ev, printed=False)
            self._emit("log", "[限流] 跳过 %s %s（最近 1 分钟已打 %d 张）"
                       % (ev.region_name, ev.place))
            return False
        # 同一事件在打印完成前只入队一次（防止多条数据源同时报同一震情刷票）
        with self._inflight_lock:
            if ev.uid in self._inflight:
                return False
            self._inflight.add(ev.uid)
        try:
            self.store.upsert(ev, rev=ev.rev, printed=False)
            self.store.bump_attempt(ev.uid)
        except Exception:
            pass
        with self._seq_lock:
            self._seq += 1
            seq = self._seq
        if ev.kind == "eew":
            prio = PRIO["eew"]
        else:
            prio = PRIO["quake"]
        self._pq.put((prio, seq, {"event": ev, "reprint": reprint, "seq": seq}))
        self._emit("queued", (ev, reprint))
        return True

    # ------------------------------------------------------------ 打印线程
    def _print_loop(self, rid: int):
        while self.running and rid == self._run_id:
            try:
                prio, seq, job = self._pq.get(timeout=0.5)
            except queue.Empty:
                continue
            ev: Event = job["event"]
            try:
                self.print_event(ev, reprint=job.get("reprint", False), seq=job.get("seq", 0))
            except Exception:
                self._emit("log", "打印异常：" + traceback.format_exc(limit=4))

    def template_for(self, ev: Event) -> str:
        tcfg = self.cfg.templates
        if ev.kind == "eew":
            return tcfg.get("eew") or "eew"
        return tcfg.get("main") or "standard"

    def print_event(self, ev: Event, reprint: bool = False, seq: int = 0,
                    template_key: str | None = None,
                    sound: bool | None = None) -> tuple[bool, str]:
        tkey = template_key or self.template_for(ev)
        templates = self.tstore.load_all()
        if tkey not in templates:
            tkey = "standard" if "standard" in templates else next(iter(templates))
        tpl = dict(templates[tkey])
        if reprint:
            tpl = _tag_reprint(tpl)

        try:
            doc = render(tpl, ev, self.cfg.data, seq=seq)
        except Exception as e:
            msg = "渲染失败：%s: %s" % (type(e).__name__, e)
            self.store.upsert(ev, rev=ev.rev, printed=False)
            self.store.log_print(ev.uid, "%s M%s %s" % (
                ev.region_name, ev.mag_str(), ev.place), False, msg, 0, "")
            self._emit("printed", (ev, False, msg, None))
            return False, msg
        pcfg = self.cfg.printer
        try:
            data = encode(doc, charset=pcfg.get("charset", "gb18030"),
                          paper_mm=float(pcfg.get("paper_mm", 80)),
                          beep=bool(pcfg.get("beep", True)),
                          cut=bool(pcfg.get("cut", True)))
        except Exception as e:
            data = b""
            ok, msg = False, "编码失败：%s: %s" % (type(e).__name__, e)
            self.store.upsert(ev, rev=ev.rev, printed=False)
            self.store.log_print(ev.uid, "%s M%s %s" % (
                ev.region_name, ev.mag_str(), ev.place), False, msg, 0,
                str(pcfg.get("paper_mm", 80)))
            self._emit("printed", (ev, False, msg, doc))
            return ok, msg
        try:
            ok, msg = self.printer.send(data, title="%s M%s %s" % (
                ev.region_name, ev.mag_str(), ev.place))
        except Exception as e:
            # 驱动/ctypes 抛异常也要变成一条可读的失败结果，不能让整个接口 500
            ok, msg = False, "打印异常：%s: %s" % (type(e).__name__, e)
        finally:
            with self._inflight_lock:
                self._inflight.discard(ev.uid)
        self.store.upsert(ev, rev=ev.rev, printed=ok)
        self.store.log_print(ev.uid,
                             "%s M%s %s" % (ev.region_name, ev.mag_str(), ev.place),
                             ok, msg, len(data), str(pcfg.get("paper_mm", 80)))
        if ok:
            alert_sound(bool(self.cfg.monitor.get("sound", False))
                        if sound is None else sound)
        self._emit("printed", (ev, ok, msg, doc))
        return ok, msg

    def print_test(self, template_key: str | None = None) -> tuple[bool, str]:
        """用一条模拟事件打印测试小票。任何环节出错都返回可读原因，不抛异常。"""
        from .model import Event as E
        try:
            demo = E(uid="demo:sample", source="cenc", kind="quake",
                     dt_utc=datetime.utcnow(), lat=28.87, lon=105.44, depth=10.0,
                     mag=4.6, place="四川泸州市泸县（示例）", place_en="Luxian, Sichuan",
                     region_key="cn_sc", region_name="四川",
                     extra={"url": "https://www.ceic.ac.cn/", "cat": "中国地震台网"})
            return self.print_event(demo, template_key=template_key or
                                    self.cfg.templates.get("main"), sound=True)
        except Exception as e:
            return False, "测试打印异常：%s: %s" % (type(e).__name__, e)

    # ------------------------------------------------------------ 看板
    def board_refresh(self, min_gap: float = 60.0) -> bool:
        """让看板主动抓一轮全网数据。结果只进内存缓存，不落库、不打印。"""
        if self._board_busy or time.time() - self.board_at < min_gap:
            return False
        self._board_busy = True

        def run():
            res: list[Event] = []
            keys = [k for k in iter_source_keys(self.cfg.sources)
                    if (self.cfg.sources.get(k) or {}).get("enabled")]
            try:
                with ThreadPoolExecutor(max_workers=8) as ex:
                    futs = {ex.submit(fetch_source, k, self.cfg.sources.get(k) or {}): k
                            for k in keys}
                    try:
                        for fu in as_completed(futs, timeout=45):
                            k = futs[fu]
                            try:
                                res.extend(fu.result() or [])
                            except Exception as e:
                                self.board_last_err = "%s: %s" % (k, type(e).__name__)
                    except Exception:
                        self.board_last_err = "部分数据源超时"
            finally:
                with self._board_lock:
                    if res:
                        self.board_cache = res
                        self.board_last_err = ""
                    self.board_at = time.time()
                    self._board_busy = False

        threading.Thread(target=run, daemon=True).start()
        return True

    # ------------------------------------------------------------ 辅助
    def _retry_due(self, old: dict) -> bool:
        """打印失败后是否到点重试：最多 3 次，两次之间至少 120 秒。"""
        try:
            if int(old.get("attempts") or 0) >= 3:
                return False
            at = old.get("attempt_at")
            if not at:
                return True
            t = datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ")
            return (datetime.utcnow() - t).total_seconds() > 120
        except Exception:
            return False

    def _in_quiet(self, mon: dict) -> bool:
        if not mon.get("quiet_enabled"):
            return False
        try:
            now = datetime.now().strftime("%H:%M")
            s, e = mon.get("quiet_start", "23:00"), mon.get("quiet_end", "07:00")
            if s <= e:
                return s <= now < e
            return now >= s or now < e
        except Exception:
            return False

    def _emit(self, kind: str, payload=None):
        try:
            self.ui_queue.put_nowait((kind, payload))
        except Exception:
            pass

    def snapshot(self) -> dict:
        return {
            "running": self.running,
            "today": self.store.printed_today(),
            "sources": self.source_state,
            "printer": self.printer.status(),
        }


def _tag_reprint(tpl: dict) -> dict:
    """给模板打上"更新"标记（插在最前面）。"""
    tpl = dict(tpl)
    blocks = list(tpl.get("blocks") or [])
    tpl["blocks"] = [{"type": "banner", "text": "【信息更新 / 修正】", "align": "center",
                      "size": "normal", "bold": True, "invert": False}] + blocks
    return tpl
