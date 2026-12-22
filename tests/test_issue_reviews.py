"""解析检查展示与留痕：纯函数边界及显式隔离MySQL，禁止业务库夹具写入。"""
from __future__ import annotations

import copy
import os
import uuid
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.issue_reviews import (display_status, issue_fingerprint,
                               issue_json, parse_summary)
from app.models import (FieldDefinition, FieldValue, Issue, IssueReview, Record, Report,
                        Source, Task)


def example():
    report = SimpleNamespace(file_hash="original-file-hash", status="partial")
    issue = Issue(id=1, report_id="report", code="incomplete_composition", message="合计90%，另有少量。",
                  source_id="p1", record_id="record", payload={"code": "incomplete_composition", "record_id": "local"})
    source = Source(report_id="report", id="p1", kind="paragraph", text="夹具原文：56% + 33% + 1%，铁质少量。",
                    payload={"text": "夹具原文：56% + 33% + 1%，铁质少量。", "location": {"paragraph": 1}})
    record = Record(id="record", report_id="report", local_id="r1", sample_no="S-1", testing_no="T-1",
                    payload={"source_ids": ["p1"]})
    return report, issue, source, record


def test_fingerprint_survives_only_incidental_issue_or_database_record_ids():
    report, issue, source, record = example()
    fingerprint = issue_fingerprint(report, issue, source, record)
    issue.id = 103
    issue.record_id = "regenerated-db-record-id"
    record.id = "regenerated-db-record-id"
    issue.payload = {**issue.payload, "record_id": "regenerated-local-id"}
    assert issue_fingerprint(report, issue, source, record) == fingerprint


@pytest.mark.parametrize("changed", ["file", "text", "source_location", "scope", "code", "message", "payload"])
def test_changed_evidence_invalidates_confirmation(changed):
    report, issue, source, record = example()
    fingerprint = issue_fingerprint(report, issue, source, record)
    if changed == "file":
        report.file_hash = "changed-file"
    elif changed == "text":
        source.text += "原文变化"
    elif changed == "source_location":
        source.payload = {**source.payload, "location": {"paragraph": 2}}
    elif changed == "scope":
        record.sample_no = "S-2"
    elif changed == "code":
        issue.code = "metadata_difference"
    elif changed == "message":
        issue.message += "变化"
    else:
        issue.payload = {**issue.payload, "range_min": 1}
    assert issue_fingerprint(report, issue, source, record) != fingerprint
    event = SimpleNamespace(fingerprint=fingerprint, decision="original_confirmed", created_at=datetime(2025, 1, 1))
    assert issue_json(report, issue, source, record, [event])["review"]["decision"] == "pending"


def test_notice_pending_confirmed_counts_do_not_change_public_completion_status():
    report, issue, source, record = example()
    notice = issue_json(report, issue, source, record)
    assert notice["category"] == "notice" and notice["can_confirm"]
    other = copy.copy(issue)
    other.code = "reader_warning"
    review = issue_json(report, other, source, record)
    assert review["category"] == "review" and not review["can_confirm"]
    event = SimpleNamespace(fingerprint=notice["fingerprint"], decision="original_confirmed", created_at=datetime(2025, 1, 1))
    confirmed = issue_json(report, issue, source, record, [event])
    summary = parse_summary([notice, review, confirmed])
    assert summary == {"notice_count": 1, "pending_count": 1, "acknowledged_count": 1, "total": 3}
    assert display_status("partial", summary) == "success"
    assert display_status("partial", parse_summary([notice])) == "success"
    assert display_status("partial", parse_summary([confirmed])) == "success"
    assert display_status("partial", parse_summary([])) == "success"
    for status in ("uploaded", "queued", "failed", "interrupted", "unknown", None):
        assert display_status(status, summary) == "uploaded"
    assert display_status("processing", summary) == "processing"


@pytest.mark.parametrize("status, expected", [("uploaded", "uploaded"), ("queued", "uploaded"),
    ("processing", "processing"), ("failed", "uploaded"), ("interrupted", "uploaded"),
    ("success", "success"), ("partial", "success"), ("completed", "success"), ("legacy_state", "uploaded")])
def test_public_status_does_not_depend_on_missing_or_unconfirmed_issue_summary(status, expected):
    assert display_status(status, {}) == expected
    assert display_status(status, {"pending_count": 999, "notice_count": 999}) == expected


def test_missing_source_or_record_cannot_be_confirmed():
    report, issue, source, record = example()
    assert not issue_json(report, issue, None, record)["can_confirm"]
    assert not issue_json(report, issue, source, None)["can_confirm"]


@pytest.fixture
def stored(monkeypatch):
    database = os.environ.get("ROCK_REPORT_QA_DATABASE", "")
    if not database.startswith("rock_report_numeric_qa_"):
        pytest.skip("此写库测试要求显式ROCK_REPORT_QA_DATABASE隔离库，未触碰业务库。")
    from app import api
    from app.db import check_database, session_scope
    if not check_database()["connected"]:
        pytest.skip("指定的真实MySQL隔离库不可用。")
    # Read APIs in this fixture must not recover unrelated queues or rebuild
    # unrelated projections. The new review table and all assertions use MySQL.
    monkeypatch.setattr(api, "recover_tasks", lambda: None)
    monkeypatch.setattr(api, "ensure_projection", lambda session: False)
    prefix = "qa_issue_" + uuid.uuid4().hex
    statuses = {"notice": "partial", "review": "partial", "retired": "partial", "active": "processing",
                "failed": "failed", "uploaded": "uploaded", "queued": "queued", "interrupted": "interrupted",
                "completed": "completed", "success": "success", "unknown": "legacy_state"}
    ids = {name: str(uuid.uuid4()) for name in statuses}
    record_id, task_id = str(uuid.uuid4()), str(uuid.uuid4())
    with session_scope() as session:
        for name, report_id in ids.items():
            session.add(Report(id=report_id, file_name=f"{prefix}_{name}_非业务夹具.docx",
                               file_hash=uuid.uuid4().hex + uuid.uuid4().hex, format="docx",
                               stored_path="", report_type=prefix,
                               status=statuses[name], error="合成夹具读取错误" if name == "failed" else None))
        session.flush()
        session.add(Record(id=record_id, report_id=ids["notice"], local_id="r1", sample_no="夹具-S1",
                           testing_no="夹具-T1", payload={"source_ids": ["p1"]}))
        session.add(Task(id=task_id, report_id=ids["notice"], status="partial", stage="夹具已解析"))
        session.add(Source(report_id=ids["notice"], id="p1", kind="paragraph", text="夹具：组分56%、33%、1%，铁质少量。",
                           payload={"text": "夹具：组分56%、33%、1%，铁质少量。", "location": {"paragraph": 1}}))
        for name, code in (("notice", "incomplete_composition"), ("review", "reader_warning"),
                           ("retired", "generic_extraction_review"), ("active", "reader_warning"),
                           ("failed", "reader_warning")):
            session.add(Issue(report_id=ids[name], code=code, message="明确标识的合成检查夹具",
                              source_id="p1" if name == "notice" else None,
                              record_id=record_id if name == "notice" else None, payload={"code": code}))
        session.add(FieldDefinition(key=prefix, label="夹具原值", value_type="range"))
        session.flush()
        session.add(FieldValue(record_id=record_id, field_key=prefix, raw_value="8~3", text_value="8~3",
                               value_type="range", range_min=8, range_max=3, review_required=True))
    try:
        yield {"client": TestClient(api.app), "ids": ids, "prefix": prefix, "record_id": record_id,
               "task_id": task_id, "statuses": statuses}
    finally:
        with session_scope() as session:
            session.execute(delete(FieldValue).where(FieldValue.record_id == record_id))
            for model in (IssueReview, Issue, Source, Record, Task):
                session.execute(delete(model).where(model.report_id.in_(list(ids.values()))))
            session.execute(delete(Report).where(Report.id.in_(list(ids.values()))))
            session.execute(delete(FieldDefinition).where(FieldDefinition.key == prefix))


def detail(stored, name="notice"):
    response = stored["client"].get(f"/api/reports/{stored['ids'][name]}")
    assert response.status_code == 200, response.text
    return response.json()


def review(stored, item, decision="original_confirmed", report_id=None):
    return stored["client"].post(f"/api/reports/{report_id or stored['ids']['notice']}/issues/{item['id']}/review",
                                 json={"decision": decision, "fingerprint": item["fingerprint"]})


@pytest.mark.mysql
def test_mysql_list_detail_filter_and_pagination_share_current_state(stored):
    client = stored["client"]
    listed = client.get("/api/reports", params={"report_type": stored["prefix"], "page_size": 100}).json()
    completed = ["notice", "review", "retired", "completed", "success"]
    pending = ["failed", "uploaded", "queued", "interrupted", "unknown"]
    expected = {**dict.fromkeys(completed, "success"), **dict.fromkeys(pending, "uploaded"), "active": "processing"}
    assert listed["total"] == len(expected)
    for name, status in expected.items():
        row = next(row for row in listed["items"] if row["id"] == stored["ids"][name])
        current = detail(stored, name)
        assert row["display_status"] == current["report"]["display_status"] == status
        assert row["parse_summary"] == current["report"]["parse_summary"]
        assert row["status"] == current["report"]["status"] == stored["statuses"][name]
    assert detail(stored, "failed")["report"]["error"] == "合成夹具读取错误"
    assert detail(stored, "retired")["issues"] == []
    for status, names in (("uploaded", pending), ("processing", ["active"]), ("success", completed),
                          ("notices", completed), ("review_required", completed), ("partial", completed)):
        found = []
        for page in range(1, len(names) + 1):
            data = client.get("/api/reports", params={"report_type": stored["prefix"], "status": status,
                                                     "page_size": 1, "page": page}).json()
            assert data["total"] == len(names)
            found.extend(row["id"] for row in data["items"])
        assert len(found) == len(set(found))
        assert set(found) == {stored["ids"][name] for name in names}
        past_end = client.get("/api/reports", params={"report_type": stored["prefix"], "status": status,
                                                     "page_size": 1, "page": len(names) + 1}).json()
        assert past_end["total"] == len(names) and past_end["items"] == []


@pytest.mark.mysql
def test_mysql_confirm_withdraw_and_history_never_change_business_values(stored):
    from app.db import session_scope
    item = detail(stored)["issues"][0]
    confirmed = review(stored, item)
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["issue"]["review"]["decision"] == "original_confirmed"
    assert body["report"]["display_status"] == "success"
    assert body["report"]["status"] == "partial"
    assert body["report"]["parse_summary"]["acknowledged_count"] == 1
    assert detail(stored)["issues"][0]["review"]["decision"] == "original_confirmed"
    assert review(stored, item).status_code == 200  # idempotent
    withdrawn = review(stored, item, "pending")
    assert withdrawn.status_code == 200
    assert withdrawn.json()["report"]["display_status"] == "success"
    assert [event["decision"] for event in withdrawn.json()["issue"]["review"]["history"]] == ["original_confirmed", "pending"]
    with session_scope() as session:
        events = list(session.scalars(select(IssueReview).where(IssueReview.report_id == stored["ids"]["notice"])))
        assert len(events) == 2
        report = session.get(Report, stored["ids"]["notice"])
        assert report.status == "partial"
        source = session.get(Source, {"report_id": report.id, "id": "p1"})
        assert all(event.snapshot["file_hash"] == report.file_hash and event.snapshot["source_text"] == source.text
                   and event.snapshot["record_identity"]["sample_no"] == "夹具-S1" for event in events)
        assert session.get(Task, stored["task_id"]).status == "partial"
        value = session.scalar(select(FieldValue).where(FieldValue.record_id == stored["record_id"]))
        assert (value.raw_value, value.range_min, value.range_max, value.review_required) == ("8~3", 8, 3, True)
        assert session.get(Issue, item["id"]).message == item["message"]


@pytest.mark.mysql
def test_mysql_unchanged_reparse_reuses_confirmation_changed_source_rejects_stale_request(stored):
    from app.db import session_scope
    item = detail(stored)["issues"][0]
    assert review(stored, item).status_code == 200
    with session_scope() as session:
        old = session.get(Issue, item["id"])
        replacement = Issue(report_id=old.report_id, code=old.code, message=old.message,
                            source_id=old.source_id, record_id=old.record_id, payload=old.payload)
        session.delete(old)
        session.flush()
        session.add(replacement)
    changed_id = detail(stored)["issues"][0]
    assert changed_id["id"] != item["id"]
    assert changed_id["fingerprint"] == item["fingerprint"]
    assert changed_id["review"]["decision"] == "original_confirmed"
    with session_scope() as session:
        source = session.get(Source, {"report_id": stored["ids"]["notice"], "id": "p1"})
        source.text += "（合成原文已变化）"
    assert review(stored, changed_id).status_code == 409
    new = detail(stored)["issues"][0]
    assert new["review"]["decision"] == "pending" and new["review"]["history"] == []
    assert new["fingerprint"] != changed_id["fingerprint"]


@pytest.mark.mysql
def test_mysql_forbidden_cross_report_missing_source_and_invalid_fingerprint(stored):
    from app.db import session_scope
    item = detail(stored)["issues"][0]
    assert review(stored, item, report_id=stored["ids"]["review"]).status_code == 404
    blocked = detail(stored, "review")["issues"][0]
    assert review(stored, blocked, report_id=stored["ids"]["review"]).status_code == 422
    assert review(stored, {**item, "fingerprint": "invalid"}).status_code == 422
    with session_scope() as session:
        session.delete(session.get(Source, {"report_id": stored["ids"]["notice"], "id": "p1"}))
    missing = detail(stored)["issues"][0]
    assert not missing["can_confirm"] and not missing["source_available"]
    assert review(stored, missing).status_code == 422


@pytest.mark.parametrize("status", ["queued", "processing", "failed", "interrupted"])
@pytest.mark.mysql
def test_mysql_old_issue_cannot_be_confirmed_during_or_after_failed_reparse(stored, status):
    from app.db import session_scope
    item = detail(stored)["issues"][0]
    with session_scope() as session:
        session.get(Report, stored["ids"]["notice"]).status = status
    assert review(stored, item).status_code == 409
    current = detail(stored)["issues"][0]
    assert current["review"]["decision"] == "pending" and not current["can_confirm"]
