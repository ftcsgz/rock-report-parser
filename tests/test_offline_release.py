"""Read-only status, retired routes, local exceptions and export limits."""
import csv
import io
import json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import literal, select

from app import api, comparison_export, csv_export, query_visibility
from app.config import get_settings
from app.models import Base


def test_release_links_and_dependency_notices():
    root = Path(__file__).resolve().parents[1]
    page = (root / "static/index.html").read_text(encoding="utf-8")
    repository = "https://github.com/ftcsgz/rock-report-parser"
    assert f'href="{repository}"' in page
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        assert (root / name).is_file()
        assert f'href="{repository}/blob/main/{name}"' in page
    notices = (root / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    for pin in (root / "requirements.lock.txt").read_text(encoding="utf-8").splitlines():
        if "==" in pin:
            assert f"`{pin}`" in notices
    assert "static/vendor/axios.LICENSE.txt" in notices


def test_health_never_starts_a_worker(monkeypatch):
    monkeypatch.setattr(api, "recover_tasks", lambda: pytest.fail("worker recovery during read"))
    monkeypatch.setattr(api, "check_database", lambda: {"connected": True})
    monkeypatch.setattr(api, "session_scope", lambda: nullcontext(SimpleNamespace(scalar=lambda _: 0)))
    monkeypatch.setattr(api.corrections, "installed", lambda _: False)
    api.require_database()
    payload = api.health()
    assert payload["counts"] == dict(reports=0, records=0, assets=0)
    assert "ai" not in payload and "ai" not in get_settings()


def test_legacy_interpretation_absent(monkeypatch):
    monkeypatch.setattr(api, "require_database", lambda: pytest.fail("unexpected route"))
    assert not ({"ai_tasks", "field_reviews"} & set(Base.metadata.tables))
    assert "ai_result" not in Base.metadata.tables["reports"].c
    paths = api.app.openapi()["paths"]
    assert all("/ai" not in route and "/reviews" not in route for route in paths)
    client = TestClient(api.app)  # No lifespan, connections or workers.
    for path in ("/api/ai/status", "/api/reports/id/ai", "/api/reports/id/reviews"):
        assert client.get(path).status_code == 404
        assert client.post(path).status_code == 404


def test_private_exclusions_are_local_and_do_not_change_originals(tmp_path, monkeypatch):
    path = tmp_path / "query-hidden-fields.json"
    assert query_visibility.load_exclusions(path) == {}
    path.write_text('{"unknown": "abc"}', encoding="utf8")
    with pytest.raises(RuntimeError):
        query_visibility.load_exclusions(path)
    report = str(uuid4())
    path.write_text(json.dumps({report: ["f_bad", "cf_bad"]}), encoding="utf8")
    monkeypatch.setattr(query_visibility, "_REPORT_FIELDS", query_visibility.load_exclusions(path))
    record = {"report_id": report, "values": {"cf_bad": 1, "ok": 0},
              "details": [{"fields": [{"key": "f_bad"}]}]}
    visible = query_visibility.hide_record_fields(record)
    assert visible["values"] == {"ok": 0} and visible["details"][0]["fields"] == []
    assert len(record["values"]) == 2 and len(record["details"][0]["fields"]) == 1
    other = dict(record, report_id=str(uuid4()))
    assert query_visibility.hide_record_fields(other) == other


def test_csv_batches_and_spills_to_disk(monkeypatch):
    monkeypatch.setattr(csv_export, "SPOOL_BYTES", 64)
    monkeypatch.setattr(csv_export, "BATCH_SIZE", 2)
    monkeypatch.setattr(csv_export, "query_values", lambda record, _: record)
    monkeypatch.setattr(csv_export.corrections, "read_changes", lambda *_: {})
    monkeypatch.setattr(csv_export.corrections, "overlay", lambda records, *_: records)
    ids = [11, 7, 0, 23, 54]
    calls = []
    def read(statement):
        params = list(statement.compile().params.values())
        limit, offset = params[-2:]
        calls.append((limit, offset))
        return ids[offset:offset + limit]

    def records(session, batch):
        return [{"file_name": "@file", "report_type": "文本", "id": i,
                 "values": {"a": " =1+2", "b": -i}} for i in batch]

    app = FastAPI()
    @app.get("/")
    def download():
        return csv_export.csv_download(lambda out: csv_export.write_records(
            out, SimpleNamespace(scalars=read), select(literal(1)),
            [{"key": "a", "label": "+column"}, {"key": "b", "label": "值"}], False, records))

    response = TestClient(app).get("/")
    assert response.status_code == 200
    assert int(response.headers["content-length"]) == len(response.content)
    assert response.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert calls == [(2, 0), (2, 2), (2, 4)]
    assert [int(row[2]) for row in rows[1:]] == ids
    assert rows[0][3] == "'+column"
    assert rows[1][:5] == ["'@file", "文本", "11", "' =1+2", "-11"]


def test_comparison_budget_includes_headers_and_labels(monkeypatch):
    monkeypatch.setattr(comparison_export, "MAX_CELLS", 8)
    payload = dict(headings=["A", "B"], rows=[dict(label="值", unit="", cells=[None, None])])
    assert len(comparison_export.ComparisonExport.model_validate(payload).rows) == 1
    payload["rows"] *= 2
    with pytest.raises(ValidationError):
        comparison_export.ComparisonExport.model_validate(payload)


def test_comparison_body_limit_with_or_without_declared_length(monkeypatch):
    monkeypatch.setattr(comparison_export, "MAX_BODY_BYTES", 12)
    client = TestClient(api.app)
    route = "/api/export/comparison"
    assert client.post(route, content=b"x" * 13).status_code == 413
    assert client.post(route, content=iter([b"x" * 8, b"y" * 8])).status_code == 413


@pytest.mark.parametrize("name", ["", "test", "rock_report_numeric_qa_", "rock_report_numeric_qa_../data",
                                  "rock_report_numeric_qa_" + "z" * 48])
def test_invalid_qa_location_is_rejected(monkeypatch, name):
    from app.config import qa_database_name
    monkeypatch.setenv("ROCK_REPORT_QA_DATABASE", name)
    with pytest.raises(ValueError):
        qa_database_name()


def test_openapi_does_not_require_a_remote_viewer():
    client = TestClient(api.app)
    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404
    assert "/api/health" in client.get("/openapi.json").json()["paths"]
