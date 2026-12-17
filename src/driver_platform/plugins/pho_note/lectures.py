"""One live class per library. Its bookmarks and the note share a SQLite transaction."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from driver_platform.errors import InvalidArgumentsError, NoteChangedError, NoteNotFoundError

if TYPE_CHECKING:
    from driver_platform.plugins.pho_note.store import Store


LECTURE_SCHEMA = """
CREATE TABLE IF NOT EXISTS lectures (
    id TEXT PRIMARY KEY,
    note_id TEXT NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running', 'paused', 'ended')),
    elapsed_ms INTEGER NOT NULL DEFAULT 0 CHECK (elapsed_ms >= 0),
    sampled_ms INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_lecture_active ON lectures(1) WHERE status != 'ended';
CREATE INDEX IF NOT EXISTS idx_lectures_note ON lectures(note_id);

CREATE TABLE IF NOT EXISTS lecture_events (
    id TEXT PRIMARY KEY,
    lecture_id TEXT NOT NULL REFERENCES lectures(id) ON DELETE CASCADE,
    offset_ms INTEGER NOT NULL CHECK (offset_ms >= 0),
    kind TEXT NOT NULL CHECK (kind IN ('capture','mark','question','annotation','reply')),
    label TEXT NOT NULL DEFAULT '',
    resolved INTEGER NOT NULL DEFAULT 0,
    capture_id TEXT REFERENCES captures(id) ON DELETE SET NULL,
    annotation_id TEXT REFERENCES annotations(id) ON DELETE CASCADE,
    message_id TEXT REFERENCES messages(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_lecture_events ON lecture_events(lecture_id, offset_ms);

CREATE TABLE IF NOT EXISTS lecture_reviews (
    event_id TEXT PRIMARY KEY REFERENCES lecture_events(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK (revision > 0),
    passage TEXT,
    thought TEXT NOT NULL
);
"""

# The app checkpoints every 20 s. Stale clocks are paused at the last
# acknowledged sample instead of counting sleep, crashes or wall-clock jumps.
MAX_SAMPLE_GAP = 90_000
_SUMMARY = "SELECT l.*, n.name AS note_name FROM lectures l JOIN nodes n ON n.id = l.note_id"
_EVENT = """
SELECT e.id, e.offset_ms, e.kind, e.resolved, e.capture_id, e.annotation_id, e.message_id,
       r.revision, r.passage, r.thought,
       COALESCE(substr(a.body_md, 1, 240), substr(m.body, 1, 240), e.label) AS label
FROM lecture_events e
LEFT JOIN annotations a ON a.id = e.annotation_id
LEFT JOIN messages m ON m.id = e.message_id
LEFT JOIN lecture_reviews r ON r.event_id = e.id
"""


def clock_ms() -> int:
    return time.time_ns() // 1_000_000


def _sample(row: sqlite3.Row, now: int) -> dict[str, Any]:
    data = dict(row)
    gap = now - data.pop("sampled_ms")
    if data["status"] == "running":
        if 0 <= gap <= MAX_SAMPLE_GAP:
            data["elapsed_ms"] += gap
        else:
            data["status"] = "paused"
    return data


def _event(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    revision, passage, thought = data.pop("revision"), data.pop("passage"), data.pop("thought")
    review = None
    if revision is not None:
        review = {
            "revision": revision,
            "passage": json.loads(passage) if passage else None,
            "thought": thought,
        }
    return {**data, "resolved": bool(row["resolved"]), "review": review}


def _write_review(
    db: sqlite3.Connection,
    event_id: str,
    revision: int,
    passage: dict[str, Any] | None,
    thought: str,
) -> dict[str, Any]:
    db.execute(
        "INSERT INTO lecture_reviews(event_id, revision, passage, thought) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(event_id) DO UPDATE SET revision=excluded.revision, "
        "passage=excluded.passage, thought=excluded.thought",
        (event_id, revision, json.dumps(passage, ensure_ascii=False) if passage else None, thought),
    )
    return {"revision": revision, "passage": passage, "thought": thought}


def _by_id(db: sqlite3.Connection, lecture_id: str, now: int) -> dict[str, Any]:
    row = db.execute(_SUMMARY + " WHERE l.id = ?", (lecture_id,)).fetchone()
    if row is None:
        raise NoteNotFoundError("找不到这节课")
    return _sample(row, now)


def _save_clock(db: sqlite3.Connection, lesson: dict[str, Any], now: int) -> None:
    db.execute(
        "UPDATE lectures SET status = ?, elapsed_ms = ?, sampled_ms = ? WHERE id = ?",
        (lesson["status"], lesson["elapsed_ms"], now, lesson["id"]),
    )


def _add_event(
    db: sqlite3.Connection,
    lesson: dict[str, Any],
    now: int,
    kind: str,
    label: str = "",
    capture_id: str | None = None,
    annotation_id: str | None = None,
    message_id: str | None = None,
    *,
    offset_ms: int | None = None,
    passage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    # A question may refer to an earlier instant. Checkpoint the real clock, not that instant.
    _save_clock(db, lesson, now)
    event_id = "evt_" + uuid.uuid4().hex[:16]
    db.execute(
        "INSERT INTO lecture_events"
        " (id, lecture_id, offset_ms, kind, label, capture_id, annotation_id, message_id)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            event_id,
            lesson["id"],
            lesson["elapsed_ms"] if offset_ms is None else offset_ms,
            kind,
            label,
            capture_id,
            annotation_id,
            message_id,
        ),
    )
    if passage is not None:
        _write_review(db, event_id, 1, passage, "")
    return _event(db.execute(_EVENT + " WHERE e.id = ?", (event_id,)).fetchone())


class LectureJournal:
    def __init__(self, store: Store, image_limit: int) -> None:
        self.store = store
        self.image_limit = image_limit

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self.store._lock, self.store._transaction(self.store._connection) as db:
            yield db

    def active(self) -> dict[str, Any] | None:
        with self.store._lock:
            current = self.store._connection.execute(
                _SUMMARY + " WHERE l.status != 'ended'"
            ).fetchone()
            return _sample(current, clock_ms()) if current else None

    def recap(self, *, include_question: bool = False) -> dict[str, Any] | None:
        """Return a small home-screen summary even for a class with many slides."""
        with self.store._lock:
            db = self.store._connection
            row = db.execute(
                _SUMMARY + " WHERE l.status = 'ended' ORDER BY l.rowid DESC LIMIT 1"
            ).fetchone()
            if not row:
                return None
            counts = db.execute(
                "SELECT count(*) FILTER (WHERE kind='capture') AS capture_count,"
                " count(*) FILTER (WHERE kind='question' AND resolved=0) AS pending_questions"
                " FROM lecture_events WHERE lecture_id=?",
                (row["id"],),
            ).fetchone()
            result = {**_sample(row, clock_ms()), **dict(counts)}
            if include_question:
                question = db.execute(
                    "SELECT id, offset_ms, label, capture_id FROM lecture_events"
                    " WHERE lecture_id=? AND kind='question' AND resolved=0"
                    " ORDER BY offset_ms, rowid LIMIT 1",
                    (row["id"],),
                ).fetchone()
                result["question"] = dict(question) if question else None
            return result

    def history(self, note_id: str) -> list[dict[str, Any]]:
        with self.store._lock:
            db = self.store._connection
            self.store._node_row(db, note_id)
            rows = db.execute(_SUMMARY + " WHERE l.note_id = ? ORDER BY l.rowid DESC", (note_id,))
            now = clock_ms()
            return [_sample(row, now) for row in rows]

    def detail(self, lecture_id: str) -> dict[str, Any]:
        with self.store._lock:
            db = self.store._connection
            lesson = _by_id(db, lecture_id, clock_ms())
            rows = db.execute(
                _EVENT + " WHERE e.lecture_id = ? ORDER BY e.offset_ms, e.rowid", (lecture_id,)
            )
            lesson["events"] = [_event(row) for row in rows]
            return lesson

    def start(self, note_id: str) -> dict[str, Any]:
        with self._write() as db:
            if self.store._node_row(db, note_id)["kind"] != "note":
                raise InvalidArgumentsError("请先选择一篇笔记")
            if self.active():
                raise NoteChangedError("另一节课还未结束，请先下课")
            now = clock_ms()
            started = datetime.fromtimestamp(now / 1000, UTC).isoformat(timespec="seconds")
            lecture_id = "lec_" + uuid.uuid4().hex[:16]
            db.execute(
                "INSERT INTO lectures (id,note_id,started_at,status,sampled_ms) VALUES (?,?,?,'running',?)",
                (lecture_id, note_id, started, now),
            )
            return _by_id(db, lecture_id, now)

    def control(self, lecture_id: str, action: str) -> dict[str, Any]:
        with self._write() as db:
            now = clock_ms()
            lesson = _by_id(db, lecture_id, now)
            if lesson["status"] == "ended":
                raise NoteChangedError("这节课已经结束")
            if action == "end":
                lesson["status"] = "ended"
            elif action == "resume":
                lesson["status"] = "running"
            elif action == "pause":
                lesson["status"] = "paused"
            elif action != "checkpoint":
                raise InvalidArgumentsError("不支持的课堂操作")
            _save_clock(db, lesson, now)
            return lesson

    def _attach(self, db: sqlite3.Connection, note_id: str, capture_id: str) -> bool:
        if not db.execute("SELECT 1 FROM captures WHERE id = ?", (capture_id,)).fetchone():
            raise InvalidArgumentsError("截图已不存在")
        images = db.execute(
            "SELECT capture_id, position FROM note_images WHERE note_id = ?", (note_id,)
        ).fetchall()
        if any(image["capture_id"] == capture_id for image in images):
            return True
        if len(images) >= self.image_limit:
            return False
        position = 1 + max((image["position"] for image in images), default=-1)
        db.execute(
            "INSERT INTO note_images (note_id,capture_id,position) VALUES (?,?,?)",
            (note_id, capture_id, position),
        )
        db.execute(
            "UPDATE nodes SET updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id = ?",
            (note_id,),
        )
        return True

    def record(
        self,
        lecture_id: str,
        *,
        kind: str,
        label: str = "",
        capture_id: str | None = None,
        anchor: dict[str, Any] | None = None,
        passage: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._write() as db:
            now = clock_ms()
            lesson = _by_id(db, lecture_id, now)
            if lesson["status"] != "running":
                raise NoteChangedError("课堂未在进行，请先继续上课")
            label = label.strip()
            if anchor is not None and kind != "question":
                raise InvalidArgumentsError("只有疑问可以指定提问时的位置")
            if kind == "capture":
                if not capture_id:
                    raise InvalidArgumentsError("缺少课堂截图")
                attached = self._attach(db, lesson["note_id"], capture_id)
                event = _add_event(db, lesson, now, kind, label, capture_id, passage=passage)
                return {**event, "attached": attached}
            if kind not in {"mark", "question"} or (not label and kind == "question"):
                raise InvalidArgumentsError("请写下想回顾的内容")
            if capture_id is not None:
                raise InvalidArgumentsError("课堂标记自动关联最近一次截图")
            if anchor is not None:
                offset = anchor["offset_ms"]
                if not 0 <= offset <= lesson["elapsed_ms"]:
                    raise InvalidArgumentsError("提问时间超出课堂范围")
                if anchor["capture_event_id"] is not None:
                    board = db.execute(
                        "SELECT capture_id FROM lecture_events"
                        " WHERE id=? AND lecture_id=? AND kind='capture' AND offset_ms<=?",
                        (anchor["capture_event_id"], lecture_id, offset),
                    ).fetchone()
                    if not board or not board["capture_id"]:
                        raise InvalidArgumentsError("请重新选择提问时已有的课堂板书")
                    capture_id = board["capture_id"]
                return _add_event(
                    db, lesson, now, kind, label, capture_id, offset_ms=offset, passage=passage
                )
            latest = db.execute(
                "SELECT capture_id FROM lecture_events WHERE lecture_id = ? AND kind='capture'"
                " ORDER BY offset_ms DESC, rowid DESC LIMIT 1",
                (lecture_id,),
            ).fetchone()
            return _add_event(
                db,
                lesson,
                now,
                kind,
                label or "课堂重点",
                latest[0] if latest else None,
                passage=passage,
            )

    def review(
        self,
        lecture_id: str,
        event_id: str,
        *,
        expected_revision: int,
        passage: dict[str, Any] | None,
        thought: str,
    ) -> dict[str, Any]:
        """Keep thoughts out of the Markdown source, even for completed lessons."""
        with self._write() as db:
            saved = db.execute(
                "SELECT COALESCE(r.revision, 0) FROM lecture_events e "
                "LEFT JOIN lecture_reviews r ON r.event_id=e.id WHERE e.lecture_id=? AND e.id=?",
                (lecture_id, event_id),
            ).fetchone()
            if not saved:
                raise NoteNotFoundError("这节课中找不到该事件")
            if saved[0] != expected_revision:
                raise NoteChangedError("这条复习记录已有更新，请重新打开后再保存")
            return _write_review(db, event_id, expected_revision + 1, passage, thought)

    def link(
        self,
        db: sqlite3.Connection,
        note_id: str,
        *,
        annotation_id: str | None = None,
        capture_id: str | None = None,
        message_id: str | None = None,
    ) -> None:
        # Called within the transaction saving the annotation or assistant reply.
        # Link by ID so deleting an annotation also removes its timeline entry.
        now = clock_ms()
        row = db.execute(
            _SUMMARY + " WHERE l.note_id = ? AND l.status = 'running'", (note_id,)
        ).fetchone()
        if not row:
            return
        lesson = _sample(row, now)
        if lesson["status"] != "running":
            return
        if (
            capture_id
            and not db.execute(
                "SELECT 1 FROM note_images WHERE note_id = ? AND capture_id = ?",
                (note_id, capture_id),
            ).fetchone()
        ):
            capture_id = None
        _add_event(
            db,
            lesson,
            now,
            "annotation" if annotation_id else "reply",
            annotation_id=annotation_id,
            capture_id=capture_id,
            message_id=message_id,
        )

    def edit(
        self,
        lecture_id: str,
        event_id: str,
        *,
        label: str | None = None,
        resolved: bool | None = None,
        delete: bool = False,
    ) -> dict[str, Any]:
        with self._write() as db:
            row = db.execute(
                _EVENT + " WHERE e.lecture_id = ? AND e.id = ?", (lecture_id, event_id)
            ).fetchone()
            if not row:
                raise NoteNotFoundError("找不到这条课堂记录")
            if row["kind"] not in {"mark", "question"}:
                raise InvalidArgumentsError("只可以编辑重点和疑问")
            if delete:
                db.execute("DELETE FROM lecture_events WHERE id = ?", (event_id,))
                return {"deleted": 1}
            if label is not None and not label.strip():
                raise InvalidArgumentsError("内容不能为空")
            if resolved is not None and row["kind"] != "question":
                raise InvalidArgumentsError("只有疑问可以标为已解决")
            db.execute(
                "UPDATE lecture_events SET label = ?, resolved = ? WHERE id = ?",
                (
                    row["label"] if label is None else label.strip(),
                    row["resolved"] if resolved is None else resolved,
                    event_id,
                ),
            )
            return _event(db.execute(_EVENT + " WHERE e.id = ?", (event_id,)).fetchone())
