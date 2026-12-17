"""Classroom clock, notebook ownership, overflow, navigation and access scopes."""

from __future__ import annotations

import base64
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from driver_platform.config import Settings
from driver_platform.main import create_app
from driver_platform.plugins.pho_note.store import Store
from driver_platform.security.keys import parse_api_keys

ROOT = "/notes/api"


@pytest.fixture()
def api(tmp_path: Path) -> Iterator[TestClient]:
    settings = Settings(
        plugins=("pho_note",),
        notes_dir=str(tmp_path / "notes"),
        notes_ui=True,
        auth_mode="required",
        api_keys=parse_api_keys("ro:notes_read,rw:notes_read|notes_write"),
    )
    with TestClient(create_app(settings), headers={"X-API-Key": "rw"}) as client:
        yield client


def note(api: TestClient, title: str = "第 2 讲") -> str:
    return str(
        api.post(ROOT + "/nodes", json={"kind": "note", "name": title, "body_md": "推导"}).json()[
            "id"
        ]
    )


def start(api: TestClient, node: str) -> str:
    response = api.post(f"{ROOT}/notes/{node}/lectures")
    assert response.status_code == 201, response.text
    return f"{ROOT}/lectures/" + response.json()["id"]


def upload(api: TestClient, n: int) -> str:
    png = b"\x89PNG\r\n\x1a\n" + bytes([n])
    data = {"image_b64": base64.b64encode(png).decode(), "keep_original": True}
    return str(api.post(ROOT + "/captures", json=data).json()["capture_id"])


def test_pause_resume_skip_breaks_keep_history_and_forbid_parallel_classes(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = note(api)
    current = ROOT + "/lectures/active"
    assert api.get(current).status_code == 200
    assert api.get(current).json() is None
    now = 1_800_000_000_000
    monkeypatch.setattr("driver_platform.plugins.pho_note.lectures.clock_ms", lambda: now)
    url = start(api, node)
    assert api.get(current).json()["note_id"] == node
    assert api.post(f"{ROOT}/notes/{node}/lectures").status_code == 409
    now += 18_000
    assert api.post(url + "/checkpoint").json()["elapsed_ms"] == 18_000
    now += 4500
    assert api.post(url + "/pause").json()["elapsed_ms"] == 22_500
    now += 6_000_000
    assert api.get(current).json()["status"] == "paused"
    assert api.post(url + "/events", json={"kind": "mark", "label": "休息"}).status_code == 409
    assert api.post(url + "/resume").json()["elapsed_ms"] == 22_500
    now += 7500
    event = api.post(url + "/events", json={"kind": "mark", "label": "通分"}).json()
    assert event["offset_ms"] == 30_000
    now += 2000
    final = api.post(url + "/end").json()
    assert final["elapsed_ms"] == 32_000 and final["status"] == "ended"
    assert api.post(url + "/resume").status_code == 409
    assert api.get(current).json() is None
    assert api.get(url).json()["events"][0]["label"] == "通分"
    new = start(api, node)
    assert new != url
    assert len(api.get(f"{ROOT}/notes/{node}/lectures").json()) == 2
    assert api.delete(f"{ROOT}/nodes/{node}").status_code == 409
    api.post(new + "/end")
    assert api.delete(f"{ROOT}/nodes/{node}").status_code == 200
    assert api.get(url).status_code == 404


def test_clock_discontinuity_does_not_turn_a_crash_into_hours_of_study(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = note(api)
    assert api.get(f"{ROOT}/notes/{node}/lectures").status_code == 200
    now = 1_800_000_000_000
    monkeypatch.setattr("driver_platform.plugins.pho_note.lectures.clock_ms", lambda: now)
    url = start(api, node)
    now += 20_000
    api.post(url + "/checkpoint")
    now += 3_600_000
    interrupted = api.get(url).json()
    assert interrupted["status"] == "paused" and interrupted["elapsed_ms"] == 20_000
    assert api.post(url + "/resume").status_code == 200
    now -= 30_000
    assert api.get(url).json()["status"] == "paused"
    assert api.post(url + "/end").json()["elapsed_ms"] == 20_000


def test_timeline_preserves_capture_positions_and_links_only_its_own_annotations_and_replies(
    api: TestClient,
) -> None:
    node, other = note(api), note(api, "其他笔记")
    url = start(api, node)
    events = url + "/events"
    cap = upload(api, 3)
    missing = api.post(events, json={"kind": "capture", "capture_id": "missing"})
    assert missing.status_code == 422
    assert api.get(url).json()["events"] == []
    assert api.post(events, json={"kind": "capture", "capture_id": cap}).json()["attached"]
    assert api.post(events, json={"kind": "capture", "capture_id": cap}).json()["attached"]
    assert api.get(ROOT + "/captures").json() == []
    question = api.post(events, json={"kind": "question", "label": "  为什么？ "}).json()
    assert question["capture_id"] == cap
    path = f"{ROOT}/notes/{node}"
    api.post(f"{ROOT}/notes/{other}/annotations", json={"body_md": "另一篇"})
    annotation = api.post(
        path + "/annotations",
        json={
            "kind": "image",
            "anchor": {"type": "rect", "capture_id": cap, "rect": [0, 0, 1, 1]},
            "body_md": "切点",
        },
    ).json()
    api.post(path + "/messages", json={"body": "斜率为 2"})
    saved = api.get(path).json()
    assert len(saved["images"]) == 1 and saved["body_md"] == "推导"
    assert api.get(ROOT + "/lectures/active").json()["note_id"] == node
    api.post(url + "/end")
    api.post(path + "/annotations", json={"body_md": "课后批注"})
    timeline = api.get(url).json()["events"]
    assert [entry["kind"] for entry in timeline] == [
        "capture",
        "capture",
        "question",
        "annotation",
        "reply",
    ]
    assert timeline[3]["annotation_id"] == annotation["annotation_id"]
    assert timeline[3]["capture_id"] == cap
    assert timeline[4]["label"] == "斜率为 2"
    q = events + "/" + question["id"]
    assert api.patch(q, json={"label": "差商", "resolved": True}).json()["resolved"] is True
    assert api.patch(q, json={"label": "   "}).status_code == 422
    assert api.delete(events + "/" + timeline[0]["id"]).status_code == 422
    assert api.delete(q).status_code == 200
    api.delete(ROOT + "/annotations/" + annotation["annotation_id"])
    assert [e["kind"] for e in api.get(url).json()["events"]] == ["capture", "capture", "reply"]


def test_question_keeps_the_start_of_typing_without_rewinding_the_clock(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 1_800_000_000_000
    monkeypatch.setattr("driver_platform.plugins.pho_note.lectures.clock_ms", lambda: now)
    url = start(api, note(api))
    events = url + "/events"
    first, second = upload(api, 1), upload(api, 2)
    now += 3_000
    board = api.post(events, json={"kind": "capture", "capture_id": first}).json()
    anchor = {"offset_ms": 8_000, "capture_event_id": board["id"]}
    now += 14_000
    api.post(events, json={"kind": "capture", "capture_id": second})
    ask = {"kind": "question", "label": "原来那一页", "anchor": anchor}
    api.post(url + "/pause")
    assert api.post(events, json=ask).status_code == 409
    api.post(url + "/resume")
    response = api.post(events, json=ask)
    assert response.status_code == 201, response.text
    assert response.json()["offset_ms"] == 8_000
    assert response.json()["capture_id"] == first
    now += 1_000
    ordinary = api.post(events, json={"kind": "question", "label": "现在这一页"}).json()
    assert ordinary["capture_id"] == second
    assert ordinary["offset_ms"] == 18_000
    before = {
        "kind": "question",
        "label": "尚未截图",
        "anchor": {"offset_ms": 0, "capture_event_id": None},
    }
    assert api.post(events, json=before).json()["capture_id"] is None
    detail = api.get(url).json()
    assert detail["elapsed_ms"] == 18_000
    assert [e["offset_ms"] for e in detail["events"]] == [0, 3000, 8000, 17000, 18000]


def test_question_anchor_rejects_wrong_class_non_board_and_invalid_time(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 1_800_000_000_000
    monkeypatch.setattr("driver_platform.plugins.pho_note.lectures.clock_ms", lambda: now)
    node = note(api)
    old = start(api, node)
    frame = {"kind": "capture", "capture_id": upload(api, 1)}
    previous = api.post(old + "/events", json=frame).json()
    api.post(old + "/end")
    url = start(api, node)
    events = url + "/events"
    now += 400
    board = api.post(events, json=frame).json()
    mark = api.post(events, json={"kind": "mark"}).json()
    for offset, event_id in [
        (400, previous["id"]),
        (400, mark["id"]),
        (400, frame["capture_id"]),
        (399, board["id"]),
        (401, board["id"]),
        (-1, None),
        (True, None),
    ]:
        anchor = {"offset_ms": offset, "capture_event_id": event_id}
        body = {"kind": "question", "label": "不应写入", "anchor": anchor}
        assert api.post(events, json=body).status_code == 422
    valid = {"offset_ms": 400, "capture_event_id": board["id"]}
    for payload in [
        frame,
        {"kind": "mark"},
        {"kind": "question", "label": "冲突", "capture_id": frame["capture_id"]},
    ]:
        assert api.post(events, json={**payload, "anchor": valid}).status_code == 422
    assert len(api.get(url).json()["events"]) == 2
    assert api.get(url).json()["can_anchor_questions"] is True


def test_excess_slides_remain_in_staging_and_are_still_replayable(api: TestClient) -> None:
    captures = [upload(api, i) for i in range(51)]
    node = api.post(ROOT + "/notes", json={"title": "长课", "capture_ids": captures[:50]}).json()[
        "id"
    ]
    url = start(api, node)
    overflow = api.post(url + "/events", json={"kind": "capture", "capture_id": captures[50]})
    assert overflow.json()["attached"] is False
    assert api.get(url).json()["events"][0]["capture_id"] == captures[50]
    assert len(api.get(f"{ROOT}/notes/{node}").json()["images"]) == 50
    assert [c["capture_id"] for c in api.get(ROOT + "/captures").json()] == [captures[50]]


def test_recap_reports_last_finished_lesson_without_sending_event_bodies(api: TestClient) -> None:
    recap = ROOT + "/lectures/recap"
    reader = {"X-API-Key": "ro"}
    assert api.get(recap, headers=reader).json() is None
    node = note(api)
    url = start(api, node)
    api.post(url + "/events", json={"kind": "capture", "capture_id": upload(api, 7)})
    question = api.post(url + "/events", json={"kind": "question", "label": "不应出现在摘要里"})
    assert api.get(recap).json() is None
    ended = api.post(url + "/end").json()
    summary = api.get(recap, headers=reader).json()
    assert summary == {**ended, "capture_count": 1, "pending_questions": 1}
    preview = api.get(recap + "?include_question=true", headers=reader).json()
    assert preview["question"] == {
        key: question.json()[key] for key in ("id", "offset_ms", "label", "capture_id")
    }
    api.patch(url + "/events/" + question.json()["id"], json={"resolved": True})
    assert api.get(recap).json()["pending_questions"] == 0
    assert api.get(recap + "?include_question=1").json()["question"] is None
    other = note(api, "另一门课")
    latest = start(api, other)
    assert api.get(recap).json()["note_id"] == node
    api.post(latest + "/end")
    assert api.get(recap).json()["note_id"] == other
    assert api.delete(ROOT + "/nodes/" + other).status_code == 200
    assert api.get(recap).json()["id"] == ended["id"]


def test_read_only_clients_can_review_but_cannot_record_or_modify_a_class(api: TestClient) -> None:
    node = note(api)
    reader = {"X-API-Key": "ro"}
    path = f"{ROOT}/notes/{node}/lectures"
    assert api.post(path, headers=reader).status_code == 403
    url = start(api, node)
    assert api.get(url, headers=reader).status_code == 200
    assert api.post(url + "/end", headers=reader).status_code == 403
    assert api.post(url + "/events", json={"kind": "mark"}, headers=reader).status_code == 403
    assert api.post(url + "/events", json={"kind": "question", "label": " "}).status_code == 422
    assert api.post(url + "/events", json={"kind": "capture"}).status_code == 422
    assert api.post(url + "/events", json={"kind": "reply"}).status_code == 422


def test_old_db_gains_timeline_and_backup_includes_events_without_rewriting_notes(
    tmp_path: Path,
) -> None:
    root = tmp_path / "class"
    old = Store(root)
    node = old.create_node(parent_id=None, kind="note", name="旧课", body_md="原笔记")["id"]
    old.close()
    with sqlite3.connect(root / "phonote.db") as db:
        db.executescript(
            "DROP TABLE IF EXISTS lecture_events; DROP TABLE IF EXISTS lectures; PRAGMA user_version = 3;"
        )
    db.close()
    store = Store(root)
    try:
        assert store.get_note(node)["body_md"] == "原笔记"
        lecture = store.lectures.start(node)
        store.lectures.record(lecture["id"], kind="question", label="为什么要约分？")
        backup = store.backup_db()
        with sqlite3.connect(backup) as snapshot:
            assert (
                snapshot.execute("SELECT label FROM lecture_events").fetchone()[0]
                == "为什么要约分？"
            )
        snapshot.close()
    finally:
        store.close()


def test_event_review_is_owned_by_the_lecture_and_does_not_change_source(api: TestClient) -> None:
    node = note(api)
    first = start(api, node)
    passage = {"offset": 0, "quote": "推导", "prefix": "", "suffix": ""}
    created = api.post(first + "/events", json={"kind": "mark", "passage": passage})
    assert created.status_code == 201
    event = created.json()
    assert event["review"] == {"revision": 1, "passage": passage, "thought": ""}
    api.post(first + "/end")
    second = start(api, node)
    api.post(second + "/events", json={"kind": "mark"})
    api.post(second + "/end")
    suffix = f"/events/{event['id']}/review"
    change = {"expected_revision": 1, "passage": passage, "thought": "先判断 $h$ 是否为零。"}
    assert api.put(second + suffix, json=change).status_code == 404
    readonly = {"X-API-Key": "ro"}
    assert api.put(first + suffix, json=change, headers=readonly).status_code == 403
    updated = api.put(first + suffix, json=change)
    assert updated.status_code == 200
    assert updated.json()["revision"] == 2
    assert api.put(first + suffix, json=change).status_code == 409
    details = api.get(first, headers=readonly).json()
    assert details["can_review_passages"] is True
    assert details["events"][0]["review"] == updated.json()
    assert api.get(second).json()["events"][0]["review"] is None
    assert api.get(f"{ROOT}/notes/{node}").json()["body_md"] == "推导"
    assert api.get(f"{ROOT}/notes/{node}/revisions").json() == []
    assert "thought" not in api.get(ROOT + "/lectures/recap?include_question=true").text
    unlink = {**change, "expected_revision": 2, "passage": None}
    assert api.put(first + suffix, json=unlink).json()["thought"] == change["thought"]
    assert api.delete(first + "/events/" + event["id"]).status_code == 200
    assert api.put(first + suffix, json=unlink).status_code == 404


def test_review_on_a_legacy_event_rejects_bad_fields(api: TestClient) -> None:
    url = start(api, note(api))
    request = {"kind": "question", "label": "哪一步？"}
    event = api.post(url + "/events", json=request).json()
    review = url + f"/events/{event['id']}/review"
    for passage in [
        {"offset": -1, "quote": "无效"},
        {"offset": False, "quote": "无效"},
        {"offset": 0, "quote": ""},
        {"offset": 0, "quote": "超" * 257},
        {"offset": 0, "quote": "推导", "lecture_id": "伪造"},
    ]:
        assert api.post(url + "/events", json={**request, "passage": passage}).status_code == 422
    payload = {"expected_revision": 0, "passage": None, "thought": "只有思路"}
    assert api.put(review, json={**payload, "thought": "超" * 20001}).status_code == 422
    assert api.put(review, json=payload).json()["revision"] == 1
    updated = api.patch(url + "/events/" + event["id"], json={"resolved": True})
    assert updated.json()["review"]["thought"] == "只有思路"
    assert len(api.get(url).json()["events"]) == 1


def test_review_migration_and_backup_preserve_old_and_new_data(tmp_path: Path) -> None:
    root = tmp_path / "old"
    old = Store(root)
    node = old.create_node(parent_id=None, kind="note", name="旧课", body_md="原文")["id"]
    lecture = old.lectures.start(node)["id"]
    event = old.lectures.record(lecture, kind="mark")["id"]
    old.close()
    with sqlite3.connect(root / "phonote.db") as db:
        db.executescript("DROP TABLE IF EXISTS lecture_reviews; PRAGMA user_version = 4;")
    db.close()
    store = Store(root)
    try:
        assert store.lectures.detail(lecture)["events"][0]["review"] is None
        store.lectures.review(lecture, event, expected_revision=0, thought="补写", passage=None)
        with sqlite3.connect(store.backup_db()) as snapshot:
            assert snapshot.execute("SELECT thought FROM lecture_reviews").fetchone()[0] == "补写"
        snapshot.close()
        store.lectures.edit(lecture, event, delete=True)
        assert store.get_note(node)["body_md"] == "原文"
        assert store._connection.execute("SELECT count(*) FROM lecture_reviews").fetchone()[0] == 0
    finally:
        store.close()
