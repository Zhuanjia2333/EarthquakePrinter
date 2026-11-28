# -*- coding: utf-8 -*-
"""本地存储：事件去重、打印日志、当日计数（sqlite3）。"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timedelta

SCHEMA = """
CREATE TABLE IF NOT EXISTS events(
  uid TEXT PRIMARY KEY,
  source TEXT, kind TEXT, dt_utc TEXT,
  lat REAL, lon REAL, depth REAL, mag REAL,
  place TEXT, place_en TEXT, rev TEXT,
  region_key TEXT, region_name TEXT, extra TEXT,
  first_seen TEXT, last_seen TEXT,
  printed INTEGER DEFAULT 0, printed_at TEXT, print_count INTEGER DEFAULT 0,
  attempts INTEGER DEFAULT 0, attempt_at TEXT,
  payload TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_dt ON events(dt_utc);
CREATE TABLE IF NOT EXISTS printlog(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT, uid TEXT, title TEXT, ok INTEGER, message TEXT, nbytes INTEGER, paper TEXT
);
CREATE INDEX IF NOT EXISTS idx_log_ts ON printlog(ts);
"""


class Store:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.lock = threading.Lock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.executescript(SCHEMA)
            self.conn.commit()
            cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(events)")}
            for name, ddl in (("attempts", "INTEGER DEFAULT 0"),
                              ("attempt_at", "TEXT")):
                if name not in cols:
                    try:
                        self.conn.execute(f"ALTER TABLE events ADD COLUMN {name} {ddl}")
                    except sqlite3.OperationalError:
                        pass
            self.conn.commit()

    # ------------------------------------------------------ 事件
    def get(self, uid: str) -> dict | None:
        with self.lock:
            cur = self.conn.execute("SELECT * FROM events WHERE uid=?", (uid,))
            row = cur.fetchone()
            return dict(row) if row else None

    def upsert(self, ev, rev: str = "", printed: bool = False, mark_only: bool = False):
        now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
        payload = json.dumps(ev.to_dict(), ensure_ascii=False)
        with self.lock:
            cur = self.conn.execute("SELECT uid, printed, print_count FROM events WHERE uid=?",
                                    (ev.uid,))
            row = cur.fetchone()
            if row is None:
                self.conn.execute(
                    "INSERT INTO events(uid,source,kind,dt_utc,lat,lon,depth,mag,place,place_en,"
                    "rev,region_key,region_name,extra,first_seen,last_seen,printed,printed_at,"
                    "print_count,payload) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (ev.uid, ev.source, ev.kind, ev.dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                     ev.lat, ev.lon, ev.depth, ev.mag, ev.place, ev.place_en, rev,
                     ev.region_key, ev.region_name, json.dumps(ev.extra or {}, ensure_ascii=False),
                     now, now, 1 if printed else 0,
                     now if printed else None, 1 if printed else 0, payload))
            else:
                self.conn.execute(
                    "UPDATE events SET last_seen=?, rev=?, region_key=?, region_name=?, extra=?,"
                    " mag=?, depth=?, place=?, payload=?,"
                    " printed=CASE WHEN ? THEN 1 ELSE printed END,"
                    " printed_at=CASE WHEN ? THEN ? ELSE printed_at END,"
                    " print_count=print_count + CASE WHEN ? THEN 1 ELSE 0 END WHERE uid=?",
                    (now, rev or ev.rev, ev.region_key, ev.region_name,
                     json.dumps(ev.extra or {}, ensure_ascii=False), ev.mag, ev.depth, ev.place,
                     payload, 1 if printed else 0, 1 if printed else 0, now,
                     1 if printed else 0, ev.uid))
            self.conn.commit()

    def bump_attempt(self, uid: str):
        now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.lock:
            self.conn.execute(
                "UPDATE events SET attempts=IFNULL(attempts,0)+1, attempt_at=? WHERE uid=?",
                (now, uid))
            self.conn.commit()

    def mark_baseline(self, ev):
        self.upsert(ev, rev=ev.rev, printed=False, mark_only=True)

    def recent(self, limit: int = 300) -> list[dict]:
        with self.lock:
            cur = self.conn.execute(
                "SELECT * FROM events ORDER BY dt_utc DESC LIMIT ?", (limit,))
            return [dict(r) for r in cur.fetchall()]

    # ------------------------------------------------------ 日志
    def log_print(self, uid: str, title: str, ok: bool, message: str,
                  nbytes: int = 0, paper: str = ""):
        with self.lock:
            self.conn.execute(
                "INSERT INTO printlog(ts,uid,title,ok,message,nbytes,paper) VALUES(?,?,?,?,?,?,?)",
                (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), uid, title,
                 1 if ok else 0, message, nbytes, paper))
            self.conn.commit()

    def logs(self, limit: int = 200) -> list[dict]:
        with self.lock:
            cur = self.conn.execute(
                "SELECT * FROM printlog ORDER BY id DESC LIMIT ?", (limit,))
            return [dict(r) for r in cur.fetchall()]

    def printed_today(self) -> int:
        since = datetime.now().strftime("%Y-%m-%d 00:00:00")
        with self.lock:
            cur = self.conn.execute(
                "SELECT COUNT(*) AS c FROM printlog WHERE ts>=? AND ok=1", (since,))
            return cur.fetchone()["c"]

    def printed_in_last_minute(self) -> int:
        since = (datetime.now() - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")
        with self.lock:
            cur = self.conn.execute(
                "SELECT COUNT(*) AS c FROM printlog WHERE ts>=? AND ok=1", (since,))
            return cur.fetchone()["c"]

    def clear_events(self):
        with self.lock:
            self.conn.execute("DELETE FROM events")
            self.conn.commit()

    # ------------------------------------------------------ 防重打印辅助
    def last_print_seconds(self, uid: str) -> float | None:
        """该事件最近一次成功出票距今多少秒；没有记录返回 None。"""
        with self.lock:
            cur = self.conn.execute(
                "SELECT ts FROM printlog WHERE uid=? AND ok=1 ORDER BY id DESC LIMIT 1", (uid,))
            row = cur.fetchone()
        if not row:
            return None
        try:
            return (datetime.now() - datetime.strptime(row["ts"], "%Y-%m-%d %H:%M:%S")).total_seconds()
        except (ValueError, TypeError):
            return None

    def printed_recent(self, minutes: float = 60, limit: int = 80) -> list[dict]:
        """最近一段时间内已成功出票的事件（用于跨源同震抑制）。"""
        since = (datetime.utcnow() - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.lock:
            cur = self.conn.execute(
                "SELECT * FROM events WHERE printed=1 AND printed_at>=? "
                "ORDER BY printed_at DESC LIMIT ?", (since, limit))
            return [dict(r) for r in cur.fetchall()]

    def counts(self) -> tuple[int, int]:
        """(事件总数, 已出票数) —— 给前端做"有没有变化"的轻量指纹。"""
        with self.lock:
            cur = self.conn.execute(
                "SELECT COUNT(*) AS n, SUM(printed) AS p FROM events")
            row = cur.fetchone()
        return int(row["n"] or 0), int(row["p"] or 0)
