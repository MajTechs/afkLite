"""SQLite-backed event log with in-process pub/sub for SSE subscribers."""
from __future__ import annotations

import asyncio
import contextlib
import json
import sqlite3
import threading
from pathlib import Path
from typing import AsyncIterator

from .models import Event


SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       TEXT    NOT NULL,
    task_id  TEXT    NOT NULL,
    agent    TEXT,
    type     TEXT    NOT NULL,
    data     TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id);
CREATE INDEX IF NOT EXISTS idx_events_ts   ON events(ts);

CREATE TABLE IF NOT EXISTS tasks (
    id         TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    title      TEXT NOT NULL,
    status     TEXT NOT NULL,
    data       TEXT NOT NULL
);
"""


def _put_quiet(q, event) -> None:
    try:
        q.put_nowait(event)
    except asyncio.QueueFull:
        pass


class EventLog:
    """Append-only event log plus task persistence. Thread-safe, asyncio-friendly."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._subscribers: set[asyncio.Queue[Event]] = set()
        self._sub_loops: dict = {}
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        # v0.22: WAL + NORMAL — one native run appends thousands of events; the default rollback journal
        # fsynced each one on the event loop's thread. An index on type serves the NEEDS YOU / report /
        # cost scans that filter by event type.
        try:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.DatabaseError:
            pass
        self._conn.executescript(SCHEMA)
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_events_type ON events(type, id)")
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            try:
                self._conn.close()
            except Exception:
                pass

    @contextlib.contextmanager
    def _guard(self):
        """The lock, and a clean error instead of a crash for a thread that still holds the log after close()
        (v0.42: the outcome record runs in a thread after a merge)."""
        with self._lock:
            if getattr(self, "_closed", False):
                raise sqlite3.ProgrammingError("event log closed")
            yield

    # --- events ---

    def append(self, event: Event) -> Event:
        with self._guard():
            cur = self._conn.execute(
                "INSERT INTO events(ts, task_id, agent, type, data) VALUES (?, ?, ?, ?, ?)",
                (event.ts, event.task_id, event.agent, event.type.value, json.dumps(event.data)),
            )
            self._conn.commit()
            event.id = cur.lastrowid
        # Fan out to subscribers (non-blocking). v0.80.21: an event appended from a worker thread (to_thread, the merge
        # coordinator, the checks) is handed to the subscriber's own loop — asyncio.Queue is not thread-safe, and a
        # put_nowait from another thread left the live stream (SSE) asleep until the next event from the loop itself.
        try:
            here = asyncio.get_running_loop()
        except RuntimeError:
            here = None
        for q in list(self._subscribers):
            loop = self._sub_loops.get(id(q))
            try:
                if loop is not None and loop is not here and not loop.is_closed():
                    loop.call_soon_threadsafe(_put_quiet, q, event)
                else:
                    q.put_nowait(event)
            except asyncio.QueueFull:
                pass
            except RuntimeError:
                pass
        return event

    def list_events(self, task_id: str | None = None, since_id: int = 0) -> list[Event]:
        with self._guard():
            if task_id:
                rows = self._conn.execute(
                    "SELECT * FROM events WHERE task_id=? AND id>? ORDER BY id ASC",
                    (task_id, since_id),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM events WHERE id>? ORDER BY id ASC LIMIT 1000",
                    (since_id,),
                ).fetchall()
        return self._rows(rows)

    def max_event_id(self, ignore_types=()) -> int:
        ign = list(ignore_types)
        with self._guard():
            if ign:
                qs = ",".join("?" * len(ign))
                row = self._conn.execute(f"SELECT MAX(id) m FROM events WHERE type NOT IN ({qs})", ign).fetchone()
            else:
                row = self._conn.execute("SELECT MAX(id) m FROM events").fetchone()
        return int(row["m"] or 0) if row else 0

    def max_event_id_for(self, task_id: str) -> int:
        with self._guard():
            row = self._conn.execute("SELECT MAX(id) m FROM events WHERE task_id=?", (task_id,)).fetchone()
        return int(row["m"] or 0) if row else 0

    def latest_per_task(self, type_: str) -> dict[str, Event]:
        """The newest event of one type for every task (v0.22: /api/tasks/costs used list_events(),
        which returns the OLDEST 1000 events of the whole log, so costs vanished after the first runs)."""
        with self._guard():
            rows = self._conn.execute(
                "SELECT e.* FROM events e JOIN (SELECT task_id, MAX(id) mid FROM events WHERE type=? "
                "GROUP BY task_id) m ON e.id = m.mid", (type_,)).fetchall()
        return {e.task_id: e for e in self._rows(rows)}

    def events_of_type_since(self, types, since_iso: str, limit: int = 20000) -> list[Event]:
        types = list(types)
        if not types:
            return []
        qs = ",".join("?" * len(types))
        with self._guard():
            rows = self._conn.execute(
                f"SELECT * FROM events WHERE type IN ({qs}) AND ts >= ? ORDER BY id ASC LIMIT ?",
                (*types, since_iso, limit)).fetchall()
        return self._rows(rows)

    # v0.57: what an audit export needs (spend, runs, merges, gates, security, decisions) is archived before a trim
    AUDIT_PREFIXES = ("agent.turn", "agent.started", "agent.completed", "agent.failed", "merge", "gate", "security",
                      "policy", "kill", "failsafe", "brain.write", "needs_human", "decision", "review", "checks")

    def prune(self, max_events: int = 20000, max_tasks: int = 500, archive_dir: Path | None = None,
              spare: set | None = None) -> dict:
        """Keep the log bounded (one native run can log thousands of events).
        Deletes oldest events/tasks beyond the caps. Returns what was removed. With `archive_dir`, the audit-relevant
        events about to go are first appended to `<archive_dir>/events-YYYY-MM.jsonl.gz` (one gzip member per trim)."""
        removed = {"events": 0, "tasks": 0, "archived": 0}
        with self._guard():
            row = self._conn.execute("SELECT COUNT(*) c FROM events").fetchone()
            n = int(row["c"]) if row else 0
            if n > max_events:
                cut = self._conn.execute(
                    "SELECT id FROM events ORDER BY id DESC LIMIT 1 OFFSET ?",
                    (max_events - 1,)).fetchone()
                if cut:
                    if archive_dir is not None:
                        removed["archived"] = self._archive(Path(archive_dir), int(cut["id"]))
                    if spare:   # v0.80.21 the events of live runs and of tickets still open are kept (diagnosis, timing)
                        ids = list(spare)[:900]
                        cur = self._conn.execute(f"DELETE FROM events WHERE id < ? AND task_id NOT IN ({','.join('?' * len(ids))})",
                                                 (cut["id"], *ids))
                    else:
                        cur = self._conn.execute("DELETE FROM events WHERE id < ?", (cut["id"],))
                    removed["events"] = cur.rowcount
            row = self._conn.execute("SELECT COUNT(*) c FROM tasks").fetchone()
            n = int(row["c"]) if row else 0
            if n > max_tasks:
                cut = self._conn.execute(
                    "SELECT created_at FROM tasks ORDER BY created_at DESC LIMIT 1 OFFSET ?",
                    (max_tasks - 1,)).fetchone()
                if cut:
                    if spare:
                        ids = list(spare)[:900]
                        cur = self._conn.execute(f"DELETE FROM tasks WHERE created_at < ? AND id NOT IN ({','.join('?' * len(ids))})",
                                                 (cut["created_at"], *ids))
                    else:
                        cur = self._conn.execute("DELETE FROM tasks WHERE created_at < ?",
                                                 (cut["created_at"],))
                    removed["tasks"] = cur.rowcount
            self._conn.commit()
        return removed

    def _archive(self, d: Path, below_id: int) -> int:
        import gzip
        rows = self._conn.execute("SELECT * FROM events WHERE id < ? ORDER BY id ASC", (below_id,)).fetchall()
        by_month: dict[str, list[str]] = {}
        for r in rows:
            if not str(r["type"]).startswith(self.AUDIT_PREFIXES):
                continue
            by_month.setdefault(str(r["ts"])[:7] or "unknown", []).append(json.dumps(
                {"id": r["id"], "ts": r["ts"], "task_id": r["task_id"], "agent": r["agent"], "type": r["type"],
                 "data": json.loads(r["data"])}, ensure_ascii=False, default=str))
        d.mkdir(parents=True, exist_ok=True)
        n = 0
        for month, lines in by_month.items():
            with gzip.open(d / f"events-{month}.jsonl.gz", "at", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
            n += len(lines)
        return n

    def count_agent_runs_since(self, since_iso: str) -> int:
        with self._guard():
            row = self._conn.execute(
                "SELECT COUNT(*) c FROM events WHERE type='agent.started' AND ts > ?",
                (since_iso,)).fetchone()
        return int(row["c"]) if row else 0

    def list_events_of_type(self, types, limit: int = 2000) -> list[Event]:
        """Events whose type is in `types` (UPGRADES §47/§48), newest first then reversed
        to chronological. Used by the NEEDS HUMAN scanner and the run report builder."""
        types = list(types)
        if not types:
            return []
        qs = ",".join("?" * len(types))
        with self._guard():
            rows = self._conn.execute(
                f"SELECT * FROM events WHERE type IN ({qs}) ORDER BY id DESC LIMIT ?",
                (*types, limit)).fetchall()
        return self._rows(rows)[::-1]

    def events_for_task(self, task_id: str, types=None) -> list[Event]:
        """All events for one task (optionally filtered by type), chronological."""
        tset = [t.value if hasattr(t, "value") else str(t) for t in (types or [])]
        with self._guard():
            if tset:
                qs = ",".join("?" * len(tset))
                rows = self._conn.execute(f"SELECT * FROM events WHERE task_id=? AND type IN ({qs}) ORDER BY id ASC",
                                          (task_id, *tset)).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM events WHERE task_id=? ORDER BY id ASC", (task_id,)).fetchall()
        return self._rows(rows)

    def notable_events(self, limit: int = 40) -> list[Event]:
        """Escalations + rejections + failures — input for the retro agent."""
        with self._guard():
            rows = self._conn.execute(
                "SELECT * FROM events WHERE type IN "
                "('escalation.raised','escalation.answered','handoff.rejected',"
                "'agent.failed','supervisor.decision') "
                "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return self._rows(rows)[::-1]

    _BAD_TYPES: set = set()

    def _rows(self, rows) -> list[Event]:
        """v0.74.2: a row the kit can't read (a type from an older or forked kit, broken JSON) is skipped, with one log
        line per type — one bad row must not fail the whole feed (it took the daemon down)."""
        out = []
        for r in rows:
            try:
                out.append(self._row_to_event(r))
            except Exception as e:
                t = str(r["type"]) if "type" in r.keys() else "?"
                if t not in EventLog._BAD_TYPES:
                    EventLog._BAD_TYPES.add(t)
                    print(f"[events] skipping unreadable event rows of type {t!r} (first id {r['id']}): {str(e).splitlines()[0][:160]}")
        return out

    @staticmethod
    def _row_to_event(row: sqlite3.Row) -> Event:
        return Event(
            id=row["id"],
            ts=row["ts"],
            task_id=row["task_id"],
            agent=row["agent"],
            type=row["type"],
            data=json.loads(row["data"]),
        )

    async def subscribe(self) -> AsyncIterator[Event]:
        q: asyncio.Queue[Event] = asyncio.Queue(maxsize=1000)
        self._sub_loops[id(q)] = asyncio.get_running_loop()
        self._subscribers.add(q)
        try:
            while True:
                ev = await q.get()
                yield ev
        finally:
            self._subscribers.discard(q)
            self._sub_loops.pop(id(q), None)

    # --- tasks ---

    @staticmethod
    def _tasks(rows) -> list:
        from .models import Task
        out = []
        for r in rows:
            try:
                out.append(Task.model_validate_json(r["data"]))
            except Exception as e:
                print(f"[events] skipping an unreadable task row: {str(e).splitlines()[0][:160]}")
        return out

    def upsert_task(self, task) -> None:
        from .models import Task
        assert isinstance(task, Task)
        with self._guard():
            self._conn.execute(
                "INSERT OR REPLACE INTO tasks(id, created_at, title, status, data) VALUES (?, ?, ?, ?, ?)",
                (task.id, task.created_at, task.title, task.status.value, task.model_dump_json()),
            )
            self._conn.commit()

    def get_task(self, task_id: str):
        from .models import Task
        with self._guard():
            row = self._conn.execute("SELECT data FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not row:
            return None
        got = self._tasks([row])
        return got[0] if got else None

    def list_tasks(self, limit: int = 100):
        from .models import Task
        with self._guard():
            rows = self._conn.execute(
                "SELECT data FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return self._tasks(rows)

    def list_tasks_with_status(self, statuses, limit: int = 200):
        """Tasks whose status is in `statuses` (filtered in SQL, UPGRADES §39) — the
        auto-continue loop polls this every few seconds and must not parse the whole table."""
        from .models import Task
        statuses = list(statuses)
        if not statuses:
            return []
        qs = ",".join("?" * len(statuses))
        with self._guard():
            rows = self._conn.execute(
                f"SELECT data FROM tasks WHERE status IN ({qs}) ORDER BY created_at DESC LIMIT ?",
                (*statuses, limit)).fetchall()
        return self._tasks(rows)
