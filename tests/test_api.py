"""真实 MySQL 集成测试。测试数据明确标识且测试后只清理自身 UUID。"""
from __future__ import annotations

import json
import uuid
import io
import time
import zipfile
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.api import app
from app.config import DATA_DIR, get_settings
from app.db import check_database, session_scope
from app.jobs import persist_result
from app.models import Asset, Detail, FieldDefinition, FieldValue, Issue, Record, Report, Source, Task
from tests.fixture_sources import write_source

pytestmark = pytest.mark.mysql

client = TestClient(app)


@pytest.fixture(scope="module")
def stored():
    if not check_database()["connected"]:
        pytest.skip("真实 MySQL 尚未配置或未初始化；不使用 SQLite 替代。")
    report_id, task_id = str(uuid.uuid4()), str(uuid.uuid4())
    prefix = "qa_" + uuid.uuid4().hex[:10]
    keys = [prefix + "_density", prefix + "_notes", prefix + "_empty"]
    source_text='仅供 SQL 集成测试的明确标识夹具；测试密度: 1.3 1.45 1.6；测试描述: 含 % 与 _ 字符 其他；测试空值: / 存在'
    source_path,source_hash=write_source(report_id,source_text)
    with session_scope() as session:
        session.add(Report(id=report_id, file_name="自动化测试夹具_非业务报告.docx", file_hash=source_hash,
                           format="docx", stored_path=source_path))
        session.flush()
        session.add(Task(id=task_id, report_id=report_id, status="processing", stage="自动化测试"))
    records = []
    for index, density in enumerate((1.3, 1.45, 1.6)):
        records.append({"id": str(index), "sample_no": f"TEST-{index}", "well": "QA井", "stratum": "QA层", "record_type": "测试检测",
                        "depth": "100.0～110.0 m" if index == 1 else str(90 + index * 20),
                        "fields": [{"key": keys[0], "label": "测试密度", "value": density, "value_type": "number", "raw_value": str(density), "unit": "g/cm³", "source_id": "table-1"},
                                   {"key": keys[1], "label": "测试描述", "value": "含 % 与 _ 字符" if index == 0 else "其他", "value_type": "text", "source_id": "table-1"},
                                   {"key": keys[2], "label": "测试空值", "value": None if index < 2 else "存在", "value_type": "null" if index < 2 else "text", "source_id": "table-1"}],
                        "source_ids": ["table-1"], "details": []})
    result = {"document": {"id": report_id, "file_name": "自动化测试夹具", "blocks": [{"id": "table-1", "kind": "table", "text": source_text, "location": {"table": 1}, "rows": []}]},
              "report_type": prefix, "records": records,
              "assets": [{"id": "qa-image-associated", "kind": "image", "caption": "只属于第零条的图注", "source_id": "table-1", "record_ids": ["0"]},
                         {"id": "qa-image-unassigned", "kind": "image", "caption": "未归属图片图注", "source_id": "table-1", "record_ids": []}],
              "issues": [], "summaries": [], "status": "success"}
    persist_result(report_id, task_id, result)
    yield {"report_id": report_id, "task_id": task_id, "prefix": prefix, "keys": keys, "result": result}
    with session_scope() as session:
        record_ids = select(Record.id).where(Record.report_id == report_id)
        session.execute(delete(FieldValue).where(FieldValue.record_id.in_(record_ids)))
        session.execute(delete(Detail).where(Detail.record_id.in_(record_ids)))
        session.execute(delete(Record).where(Record.report_id == report_id))
        for model in (Asset, Source, Issue, Task):
            session.execute(delete(model).where(model.report_id == report_id))
        session.execute(delete(Report).where(Report.id == report_id))
        session.execute(delete(FieldDefinition).where(FieldDefinition.key.in_(keys)))


def query(stored, filters=None, **kwargs):
    response = client.post("/api/query", json={"report_type": stored["prefix"], "filters": filters or [], **kwargs})
    assert response.status_code == 200, response.text
    return response.json()


def test_health_is_truthful():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["app"] == "rock_report_app"
    assert isinstance(response.json()["database"]["connected"], bool)


def test_numeric_and_paginated_count(stored):
    data = query(stored, [{"field": stored["keys"][0], "op": "gt", "value": 1.4}, {"field": "well", "op": "eq", "value": "QA井"}], page_size=1,
                 sort_by=stored["keys"][0], sort_order="desc")
    assert data["total"] == 2
    assert len(data["items"]) == 1
    assert data["items"][0]["values"][stored["keys"][0]] == 1.6
    second = query(stored, [{"field": stored["keys"][0], "op": "gt", "value": 1.4}], page=2, page_size=1,
                   sort_by=stored["keys"][0], sort_order="desc")
    assert second["items"][0]["values"][stored["keys"][0]] == 1.45


def test_range_interval_and_text_literal(stored):
    data = query(stored, [{"field": "depth", "op": "between", "value": [105, 106]}])
    assert [row["sample_no"] for row in data["items"]] == ["TEST-1"]
    data = query(stored, [{"field": stored["keys"][1], "op": "contains", "value": "%"}])
    assert data["total"] == 1
    data = query(stored, [{"field": stored["keys"][2], "op": "is_empty"}])
    assert data["total"] == 2


def test_csv_exports_all_filtered_rows(stored):
    response = client.post("/api/export", json={"report_type": stored["prefix"], "page_size": 1})
    assert response.status_code == 200
    assert response.content.startswith(b"\xef\xbb\xbf")
    assert all(name in response.text for name in ("TEST-0", "TEST-1", "TEST-2"))


def test_original_and_caption_query_scope(stored):
    data = query(stored, [{"field": "original_text", "op": "contains", "value": "明确标识夹具"}])
    assert data["total"] == 3
    assert data["match_notes"]
    data = query(stored, [{"field": "caption", "op": "contains", "value": "第零条"}])
    assert [item["sample_no"] for item in data["items"]] == ["TEST-0"]
    data = query(stored, [{"field": "caption", "op": "contains", "value": "未归属"}])
    assert data["total"] == 3


def test_source_and_transactional_replace(stored):
    first = client.get(f"/api/reports/{stored['report_id']}").json()
    assert len(first["records"]) == 3
    source = client.get(f"/api/reports/{stored['report_id']}/sources/table-1")
    assert source.status_code == 200
    assert source.json()["location"] == {"table": 1}
    persist_result(stored["report_id"], stored["task_id"], stored["result"])
    replaced = client.get(f"/api/reports/{stored['report_id']}").json()
    assert [row["id"] for row in first["records"]] == [row["id"] for row in replaced["records"]]
    assert query(stored)["total"] == 3
    with pytest.raises(ValueError):
        persist_result(stored["report_id"], stored["task_id"], {"document": {}, "records": []})
    assert query(stored)["total"] == 3


def test_report_hides_only_retired_generic_issue_and_preserves_history(request):
    # Check before requesting the shared fixture: its setup writes synthetic rows.
    assert get_settings()["mysql"]["database"].startswith("rock_report_numeric_qa_")
    stored = request.getfixturevalue("stored")
    report_id = stored["report_id"]
    codes = ['generic_extraction_review', 'reversed_range', 'generic_extraction_review_extra', None]
    with session_scope() as session:
        report = session.get(Report, report_id)
        previous_status = report.status
        report.status = 'partial'
        record_id = session.scalar(select(Record.id).where(Record.report_id == report_id).order_by(Record.local_id))
        issues = [Issue(report_id=report_id, code=code, message=f'合成历史检查项 {index}',
                        source_id='table-1', record_id=record_id,
                        payload={'code': code, 'message': f'合成历史检查项 {index}'})
                  for index, code in enumerate(codes)]
        session.add_all(issues)
        session.flush()
        issue_ids = [issue.id for issue in issues]
    try:
        response = client.get(f'/api/reports/{report_id}')
        assert response.status_code == 200, response.text
        data = response.json()
        assert data['report']['status'] == 'partial'
        assert [issue.get('code') for issue in data['issues']] == codes[1:]
        assert [issue['message'] for issue in data['issues']] == [f'合成历史检查项 {index}' for index in (1, 2, 3)]
        assert all(issue['source_id'] == 'table-1' and issue['record_id'] == record_id for issue in data['issues'])
        source = client.get(f'/api/reports/{report_id}/sources/table-1')
        assert source.status_code == 200
        assert source.json()['text'] == stored['result']['document']['blocks'][0]['text']
        with session_scope() as session:
            persisted = list(session.scalars(select(Issue).where(Issue.id.in_(issue_ids)).order_by(Issue.id)))
            assert [issue.code for issue in persisted] == codes
            assert session.get(Report, report_id).status == 'partial'
    finally:
        with session_scope() as session:
            session.execute(delete(Issue).where(Issue.id.in_(issue_ids)))
            session.get(Report, report_id).status = previous_status


def test_validation_and_no_sql_injection(stored):
    invalid = client.post("/api/query", json={"filters": [{"field": "well", "op": "invalid", "value": "x"}]})
    assert invalid.status_code == 422
    assert query(stored, [{"field": "well", "op": "eq", "value": "' OR 1=1 --"}])["total"] == 0
    invalid = client.post("/api/query", json={"report_type": stored["prefix"], "filters": [{"field": stored["keys"][0], "op": "gt", "value": "NaN"}]})
    assert invalid.status_code == 422


def test_restart_interruption_persists_and_preserves_results(stored):
    from app.jobs import interrupt_stale_tasks
    with session_scope() as session:
        task = session.get(Task, stored["task_id"])
        task.status = "processing"
        interrupt_stale_tasks(session, [task])
    task = client.get(f"/api/tasks/{stored['task_id']}").json()
    assert task["status"] == "interrupted"
    assert query(stored)["total"] == 3
    persist_result(stored["report_id"], stored["task_id"], stored["result"])


def test_duplicate_hash_broken_file_and_retry(stored):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<deliberately-broken-qa-" + uuid.uuid4().hex)
    content = buffer.getvalue()
    uploaded = client.post("/api/reports", files={"file": ("QA故障重试测试.docx", content)})
    assert uploaded.status_code == 200, uploaded.text
    report_id = uploaded.json()["report"]["id"]
    try:
        duplicate = client.post("/api/reports", files={"file": ("QA改名重复文件.docx", content)})
        assert duplicate.status_code == 200
        assert duplicate.json()["duplicate"] is True
        assert duplicate.json()["report"]["id"] == report_id
        task_ids = []
        for attempt in range(2):
            parsed = client.post(f"/api/reports/{report_id}/parse")
            assert parsed.status_code == 200
            task_id = parsed.json()["task_id"]
            task_ids.append(task_id)
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                state = client.get(f"/api/tasks/{task_id}").json()
                if state["status"] in ("failed", "partial", "success", "interrupted"):
                    break
                time.sleep(0.2)
            assert state["status"] == "failed", state
        assert task_ids[0] != task_ids[1]
        assert client.get(f"/api/reports/{report_id}").json()["records"] == []
    finally:
        with session_scope() as session:
            report = session.get(Report, report_id)
            uploaded_path = Path(report.stored_path)
            session.execute(delete(Task).where(Task.report_id == report_id))
            session.execute(delete(Report).where(Report.id == report_id))
        assert uploaded_path.resolve().is_relative_to((DATA_DIR / "uploads").resolve())
        uploaded_path.unlink(missing_ok=True)
        parsed_path = (DATA_DIR / "parsed" / report_id).resolve()
        assert parsed_path.parent == (DATA_DIR / "parsed").resolve()
        if parsed_path.exists():
            shutil.rmtree(parsed_path)
