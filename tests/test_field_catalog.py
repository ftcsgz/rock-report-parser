"""Catalogue screening and alias query regressions; MySQL fixtures are isolated."""
import csv
import io
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from app.api import app
from app.db import check_database, session_scope
from app.field_catalog import make_catalog, query_values, screening_reasons
from app.jobs import persist_result
from app.models import FieldDefinition, FieldValue, Record, Report, Source, Task
from tests.fixture_sources import write_source

client = TestClient(app)


def field(key, label, **kwargs):
    return dict(key=key, label=label, value_type="text", unit=None, report_types=[], **kwargs)


@pytest.mark.parametrize("label", ["0.1234", "D5=123.45", "第1组，共3组", "(长", "试样宽度，",
    "合成观察句。测试标题", "g/cm3", "工作原理", "演示样品暗棕色",
    "原生孔隙次生孔隙发光颜色", "测试压力12.500"])
def test_ambiguous_names_are_candidates(label):
    assert screening_reasons(field("example", label))


@pytest.mark.parametrize("label", ["真密度", "D50", "MgCO3", "δC(‰)", "Ka/Ki", "实验结论"])
def test_meaningful_symbols_and_text_remain_available(label):
    assert not screening_reasons(field("example", label))


def test_only_exact_unitless_bilingual_aliases_are_merged():
    raw = [field("well", "井号"), field("alias", "井号WellNo"), field("other", "井口压力")]
    catalog = make_catalog(raw)
    assert [item["key"] for item in catalog] == ["well", "other"]
    assert catalog[0]["storage_keys"] == ["well", "alias"]
    raw[1]["unit"] = "m"
    assert len(make_catalog(raw)) == 3
    raw[1]["unit"] = None
    data = {"values": {"well": "井A", "alias": "井B"}}
    assert query_values(data, catalog)["values"]["well"] == ["井A", "井B"]
    assert data["values"]["well"] == "井A"


@pytest.fixture(scope="module")
def catalog_fixture():
    if not check_database()["connected"]:
        pytest.skip("Requires real project MySQL")
    report_id, task_id = str(uuid.uuid4()), str(uuid.uuid4())
    prefix = "catalog_qa_" + uuid.uuid4().hex[:12]
    alias, noisy, empty, unit_conflict = [prefix + suffix for suffix in ("_alias", "_noisy", "_empty", "_units")]
    source_text='明确标识的字段目录回归测试夹具；井号WellNo: 别名%井 不同井；混合单位长度测试: 2cm 3mm 4mm；仅空值测试: /；0.1234: 1 2 3'
    source_path,source_hash=write_source(report_id,source_text)
    with session_scope() as session:
        session.add(Report(id=report_id, file_name="字段目录回归夹具_非业务数据.docx", file_hash=source_hash,
                           format="docx", stored_path=source_path))
        session.flush()
        session.add(Task(id=task_id, report_id=report_id, status="processing", stage="字段目录测试"))
    records = []
    for index in range(3):
        records.append({"id": str(index), "sample_no": f"CAT-{index}", "well": "规范井" if index == 1 else None,
            "fields": ([{"key": alias, "label": "井号WellNo", "value": "别名%井" if index == 0 else "不同井",
                         "raw_value": "别名%井" if index == 0 else "不同井", "value_type": "text", "source_id": "s1"}] if index < 2 else []) + [
                {"key": noisy, "label": "0.1234", "value": index + 1, "raw_value": str(index + 1), "value_type": "number", "source_id": "s1"},
                {"key": empty, "label": "仅空值测试", "value": None, "raw_value": "/", "value_type": "null", "source_id": "s1"},
                {"key": unit_conflict, "label": "混合单位长度测试", "value": index + 2, "raw_value": str(index + 2),
                 "value_type": "number", "unit": "cm" if index == 0 else "mm", "source_id": "s1"}], "details": []})
    persist_result(report_id, task_id, {"document": {"blocks": [{"id": "s1", "kind": "paragraph", "text": source_text}]},
        "records": records, "report_type": prefix, "assets": [], "issues": [], "status": "success"})
    yield dict(report_id=report_id, prefix=prefix, alias=alias, noisy=noisy, empty=empty, units=unit_conflict)
    with session_scope() as session:
        ids = select(Record.id).where(Record.report_id == report_id)
        session.execute(delete(FieldValue).where(FieldValue.record_id.in_(ids)))
        session.execute(delete(Record).where(Record.report_id == report_id))
        session.execute(delete(Source).where(Source.report_id == report_id))
        session.execute(delete(Task).where(Task.report_id == report_id))
        session.execute(delete(Report).where(Report.id == report_id))
        session.execute(delete(FieldDefinition).where(FieldDefinition.key.in_([alias, noisy, empty, unit_conflict])))


def query(fixture, filters, **kwargs):
    response = client.post("/api/query", json={"report_type": fixture["prefix"], "filters": filters, **kwargs})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.mysql
def test_catalog_excludes_candidates_without_deleting_values(catalog_fixture):
    f = catalog_fixture
    with session_scope() as session:
        before = session.scalar(select(func.count()).select_from(FieldValue).join(Record).where(Record.report_id == f["report_id"]))
    data = client.get("/api/fields", params={"report_type": f["prefix"]}).json()
    assert f["alias"] not in {item["key"] for item in data["items"]}
    assert {key for item in data["review_items"] for key in item['storage_keys']} >= {f["noisy"]}
    assert data['catalog_summary']['search_entries']==3
    assert all(item["review_reasons"] for item in data["review_items"])
    default = query(f, [])
    assert f['noisy'] not in {key for item in default['columns'] for key in item['storage_keys']}
    with session_scope() as session:
        assert before == session.scalar(select(func.count()).select_from(FieldValue).join(Record).where(Record.report_id == f["report_id"]))


@pytest.mark.mysql
def test_alias_eq_contains_empty_sort_and_conflicting_values(catalog_fixture):
    f = catalog_fixture
    data = query(f, [{"field": "well", "op": "eq", "value": "别名%井"}])
    assert [item["sample_no"] for item in data["items"]] == ["CAT-0"]
    assert data["items"][0]["values"]["well"] == "别名%井"
    assert query(f, [{"field": f["alias"], "op": "eq", "value": "别名%井"}])["total"] == 1
    assert query(f, [{"field": "well", "op": "contains", "value": "%"}])["total"] == 1
    assert [item["sample_no"] for item in query(f, [{"field": "well", "op": "is_empty"}])["items"]] == ["CAT-2"]
    conflict = query(f, [{"field": "well", "op": "eq", "value": "不同井"}])["items"][0]
    assert set(conflict["values"]["well"]) == {"规范井", "不同井"}
    sorted_rows = query(f, [], sort_by="well", page_size=1)
    assert sorted_rows["total"] == 3
    assert sorted_rows["items"][0]["sample_no"] != "CAT-2"


@pytest.mark.mysql
def test_explicit_candidate_query_and_csv_keep_evidence(catalog_fixture):
    f = catalog_fixture
    invalid=client.post('/api/query',json={'report_type':f['prefix'],'filters':[{'field':f['noisy'],'op':'gt','value':1}]})
    assert invalid.status_code==422
    filters = [{"field": f["noisy"], "op": "contains", "value": '2'}]
    data = query(f, filters)
    assert data["total"] == 1
    assert data["match_notes"]
    assert f["noisy"] in {key for item in data['columns'] for key in item['storage_keys']}
    response = client.post("/api/export", json={"report_type": f["prefix"], "filters": filters, "page_size": 1})
    rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert len(rows) == 2 and "0.1234" in rows[0]
    response = client.post("/api/export", json={"report_type": f["prefix"], "filters": [{"field": "well", "op": "eq", "value": "别名%井"}]})
    assert "别名%井" in response.text


@pytest.mark.mysql
def test_convertible_units_compare_sort_and_export_in_mm(catalog_fixture):
    f = catalog_fixture
    for options in ({"filters": [{"field": f["units"], "op": "gt", "value": 2}]},
                    {"sort_by": f["units"]}):
        response = client.post("/api/query", json={"report_type": f["prefix"], **options})
        assert response.status_code == 200,response.text
    data=query(f,[{'field':f['units'],'op':'gt','value':10}])
    assert [r['sample_no'] for r in data['items']]==['CAT-0']
    column=next(c for c in data['columns'] if f['units'] in c['storage_keys'])
    assert column['unit']=='mm' and data['items'][0]['values'][column['key']]==20
    ordered=query(f,[],sort_by=f['units'])
    assert [r['sample_no'] for r in ordered['items']]==['CAT-1','CAT-2','CAT-0']
    response=client.post('/api/export',json={'report_type':f['prefix'],'sort_by':f['units'],'page_size':1})
    assert response.status_code==200,response.text
    rows=list(csv.reader(io.StringIO(response.content.decode('utf-8-sig'))))
    position=rows[0].index(column['label']+' (mm)')
    assert len(rows)==4 and [float(row[position]) for row in rows[1:]]==[3,4,20]
