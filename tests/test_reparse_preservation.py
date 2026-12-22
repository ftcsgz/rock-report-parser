"""Synthetic Word/MySQL reparse ownership, numeric quality and original evidence."""
from __future__ import annotations

import copy
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.api import app
from app.config import get_settings
from app.db import session_scope
from app.jobs import persist_result
from app.models import (
    Asset, Detail, FieldValue, Issue, QueryFieldValue,
    Record, Report, Source, Task,
)
from app.numeric_quality import eligible
from tests.fixture_sources import write_source


pytestmark = pytest.mark.mysql

client = TestClient(app)


def _response(path, body=None):
    response = client.get(path) if body is None else client.post(path, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _field(raw, source, *, unit="g/cm³", value=None, value_type="number"):
    return {
        "key": "true_density", "label": "真密度", "raw_name": "真密度",
        "raw_value": raw, "value": float(raw) if value is None else value,
        "value_type": value_type, "unit": unit, "source_id": source, "method": "rule",
    }


@pytest.fixture
def reparse_case():
    assert get_settings()["mysql"]["database"].startswith("rock_report_numeric_qa_")
    report_id, task_id = str(uuid.uuid4()), str(uuid.uuid4())
    report_type = "qa_reparse_" + uuid.uuid4().hex[:10]
    texts = {
        "src-a": "明确合成重解析夹具：试验甲；真密度 0.00 g/cm³；单位冲突原值 9.00 MPa。",
        "src-b": "明确合成重解析夹具：试验乙；真密度 2.40 g/cm³；异常区间 8.0~3.0 g/cm³。",
        "src-method": "明确合成重解析夹具：两试验共享的方法说明，不是独立数值结果。",
    }
    source_path, source_hash = write_source(report_id, list(texts.values()))
    fields_a = [_field("0.00", "src-a"), _field("9.00", "src-a", unit="MPa")]
    detail_b = {
        "id": "row-b", "label": "乙试验合成测点", "source_id": "src-b",
        "fields": [_field("2.40", "src-b"),
                   _field("8.0~3.0", "src-b", value={"min": 8.0, "max": 3.0}, value_type="range")],
    }
    blocks = [{"id": sid, "kind": "paragraph", "text": text, "location": {}}
              for sid, text in texts.items()]
    group_a = {"id": "group-a", "role": "result", "title": "甲试验结果",
               "record_id": "experiment-a", "source_ids": ["src-a"]}
    group_b = {"id": "group-b", "role": "result", "title": "乙试验结果",
               "record_id": "experiment-b", "source_ids": ["src-b"]}
    shared = {"id": "shared-method", "role": "method", "title": "共享方法",
              "record_id": None, "source_ids": ["src-method"]}
    old_group_b = dict(group_b, record_id="experiment-a")
    old_record = {
        "id": "experiment-a", "sample_no": "SYNTHETIC-SAME-SAMPLE", "testing_no": "OLD-MERGED",
        "record_type": "合成物性试验", "source_ids": ["src-a", "src-b"],
        "fields": fields_a, "details": [detail_b], "content_groups": [group_a, old_group_b],
    }
    old = {
        "document": {"id": report_id, "blocks": blocks}, "report_type": report_type,
        "records": [old_record], "content_groups": [group_a, old_group_b, shared],
        "assets": [], "issues": [], "status": "success",
    }
    split = copy.deepcopy(old)
    split["records"] = [
        {**copy.deepcopy(old_record), "testing_no": "SYNTH-A", "source_ids": ["src-a"],
         "details": [], "content_groups": [copy.deepcopy(group_a)]},
        {"id": "experiment-b", "sample_no": "SYNTHETIC-SAME-SAMPLE", "testing_no": "SYNTH-B",
         "record_type": "合成物性试验", "source_ids": ["src-b"], "fields": [],
         "details": [copy.deepcopy(detail_b)], "content_groups": [copy.deepcopy(group_b)]},
    ]
    split["content_groups"] = [copy.deepcopy(group_a), copy.deepcopy(group_b), copy.deepcopy(shared)]
    case = {"report_id": report_id, "task_id": task_id, "report_type": report_type,
            "split": split, "texts": texts}
    try:
        with session_scope() as session:
            session.add(Report(id=report_id, file_name="合成重解析回归_非业务报告.docx",
                               file_hash=source_hash, format="docx", stored_path=source_path))
            session.flush()
            session.add(Task(id=task_id, report_id=report_id, status="processing", stage="明确合成重解析回归"))
        persist_result(report_id, task_id, old)
        first = _response(f"/api/reports/{report_id}")
        case["old_record_id"] = first["records"][0]["id"]
        yield case
    finally:
        with session_scope() as session:
            record_ids = select(Record.id).where(Record.report_id == report_id)
            for model in (QueryFieldValue, FieldValue, Detail):
                session.execute(delete(model).where(model.record_id.in_(record_ids)))
            for model in (Record, Asset, Source, Issue, Task):
                session.execute(delete(model).where(model.report_id == report_id))
            session.execute(delete(Report).where(Report.id == report_id))


def _persist(case, result=None):
    persist_result(case["report_id"], case["task_id"], result or case["split"])
    return _response(f"/api/reports/{case['report_id']}")


def _program_quality(case):
    """Capture value semantics/eligibility, excluding identities expected to move."""
    with session_scope() as session:
        rows = session.execute(
            select(FieldValue, QueryFieldValue)
            .join(QueryFieldValue, QueryFieldValue.origin_id == FieldValue.id)
            .join(Record, Record.id == FieldValue.record_id)
            .where(Record.report_id == case["report_id"], FieldValue.method == "rule")
        ).all()
        return sorted((raw.source_id, raw.raw_value, raw.unit, raw.value_type,
                       raw.numeric_value, raw.range_min, raw.range_max,
                       projected.field_key, projected.value_status, projected.field_status,
                       eligible(projected)) for raw, projected in rows)


def test_split_keeps_per_experiment_detail_ownership(reparse_case):
    case = reparse_case
    input_before = copy.deepcopy(case["split"])
    data = _persist(case)
    records = {row["testing_no"]: row for row in data["records"]}
    a, b = records["SYNTH-A"], records["SYNTH-B"]
    assert a["id"] == case["old_record_id"] and a["id"] != b["id"]
    assert not a["details"]
    assert b["details"][0]["id"] == "row-b", "Detail payload IDs remain parser-local for existing consumers."
    zero, wrong_unit = a["fields"]
    point, reversed_range = b["details"][0]["fields"]
    assert "numeric_quality" not in zero and "numeric_quality" not in point
    assert wrong_unit["numeric_quality"]["raw_value"] == "9.00"
    assert reversed_range["numeric_quality"]["raw_value"] == "8.0~3.0"
    with session_scope() as session:
        detail = session.scalar(select(Detail).where(Detail.record_id == b["id"]))
        assert detail.local_id == "row-b"
        points = session.scalars(select(FieldValue).where(FieldValue.detail_id == detail.id)).all()
        assert len(points) == 2
        assert all(point.record_id == b["id"] and point.source_id == "src-b" for point in points)
        assert reversed_range["numeric_quality"]["origin_id"] == next(p.id for p in points if p.raw_value == "8.0~3.0")
    assert case["split"] == input_before, "Persistence must not rewrite caller-owned parser payloads."


def test_repeat_reparse_keeps_stable_database_owners_without_duplicating_values(reparse_case):
    case = reparse_case
    first = _persist(case)
    original_quality = _program_quality(case)
    second = _persist(case)
    assert [row["id"] for row in first["records"]] == [row["id"] for row in second["records"]]
    assert len(original_quality) == 4 and _program_quality(case) == original_quality
    # Reparse replaces FieldValue rows (auto-increment IDs). Owner IDs,
    # evidence, measurement values and quality remain the same.
    for response in (first, second):
        for row in response["records"]:
            for detail in row["details"]:
                for field in detail["fields"]:
                    if "numeric_quality" in field:
                        field["numeric_quality"].pop("origin_id")
    assert [row["details"] for row in first["records"]] == [row["details"] for row in second["records"]]


def test_content_groups_expose_database_owners_and_keep_source_ids(reparse_case):
    case = reparse_case
    data = _persist(case)
    by_test = {record["testing_no"]: record for record in data["records"]}
    groups = {group["id"]: group for group in data["content_groups"]}
    assert data["document"]["content_groups"] == data["content_groups"]
    assert groups["group-a"]["record_id"] == by_test["SYNTH-A"]["id"]
    assert groups["group-b"]["record_id"] == by_test["SYNTH-B"]["id"]
    assert groups["shared-method"]["record_id"] is None
    assert groups["group-b"]["source_ids"] == ["src-b"]
    for record in by_test.values():
        assert all(group["record_id"] == record["id"] for group in record["content_groups"])
        single = _response(f"/api/records/{record['id']}")
        assert single["content_groups"] == record["content_groups"]
    source = _response(f"/api/reports/{case['report_id']}/sources/src-b")
    assert source["text"] == case["texts"]["src-b"] and source["original_available"] is True


def test_split_preserves_original_zero_units_and_numeric_restrictions(reparse_case):
    case = reparse_case
    before = _program_quality(case)
    assert len(before) == 4
    assert next(row for row in before if row[1] == "0.00")[-1] is True
    assert next(row for row in before if row[1] == "9.00")[-1] is False
    assert next(row for row in before if row[1] == "8.0~3.0")[-1] is False
    _persist(case)
    assert _program_quality(case) == before
    query = {"report_type": case["report_type"], "filters": [{"field": "true_density", "op": "eq", "value": 0}]}
    zero = _response("/api/query", query)
    assert zero["total"] == 1 and zero["items"][0]["testing_no"] == "SYNTH-A"
    query["filters"] = [{"field": "true_density", "op": "eq", "value": 2.4}]
    moved = _response("/api/query", query)
    assert moved["total"] == 1 and moved["items"][0]["testing_no"] == "SYNTH-B"
    for op, value, expected in [
        ("eq", 2.40000001, set()),
        ("gt", 2.4, set()),
        ("lt", 2.4, {"SYNTH-A"}),
        ("lt", 2.40000001, {"SYNTH-A", "SYNTH-B"}),
        ("between", [2.4, 2.4], {"SYNTH-B"}),
    ]:
        query["filters"] = [{"field": "true_density", "op": op, "value": value}]
        assert {row["testing_no"] for row in _response("/api/query", query)["items"]} == expected
