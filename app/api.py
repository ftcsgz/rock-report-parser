"""同源 FastAPI API；所有筛选、排序、计数在真实 MySQL 中完成。"""
from __future__ import annotations

import asyncio
import hashlib
import mimetypes
import re
import uuid
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, File, HTTPException, Query, UploadFile, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, exists, func, literal, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import defer

from app.config import DATA_DIR, ROOT, get_settings
from app.comparison_export import ComparisonExport, ComparisonLimit, WORKBOOK_MIME, comparison_workbook
from app.csv_export import csv_download, write_records
from app.field_catalog import make_catalog, query_values, unit_only_depth_sql
from app.db import DatabaseUnavailable, check_database, safe_db_error, session_scope
from app.jobs import enqueue, recover_tasks
from app.issue_reviews import (COMPLETED_STATUSES, display_status, issue_views,
                              report_parse_state, set_issue_review)
from app.models import Asset, FieldDefinition, FieldValue, Issue, Record, Report, Source, Task, QueryFieldValue
from app.field_quality import projection_catalog, ensure_projection, decorate_projection,annotate_raw_fields, query_text_expression
from app.field_units import UNITS, unit_info
from app.numeric_quality import eligible_sql,exclusions,MISSING
from app import jobs as parser_workers
from app.runtime_lifecycle import runtime
from app.report_deletion import ArchiveError, ReportBusyError, delete_report
from app.query_cache import dataset_snapshot, get_catalogue, put_catalogue
from app import record_corrections as corrections
from app.query_visibility import hide_record_fields, visible_field

FORMATS = ["docx", "pdf", "doc"]
COMMON = {"sample_no": "样品编号", "well": "井号", "stratum": "层位", "depth": "深度", "testing_no": "检测编号", "record_type": "检测类型"}
TEXT_SEARCH = {"original_text": "报告原文（报告级）", "caption": "图片图注（未归属图片按报告匹配）"}
CONVERTIBLE_DIMENSIONS = {dimension for dimension, _, scale in UNITS.values() if scale != 1}


@asynccontextmanager
async def lifespan(app):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    parser_workers.prepare_workers()
    try:
        recover_tasks()
        yield
    finally:
        runtime.begin_shutdown()
        begin_runtime_shutdown()
        await asyncio.to_thread(parser_workers.shutdown_workers)


app = FastAPI(title="岩心报告智能解析系统", version="1.2.0", lifespan=lifespan,
              docs_url=None, redoc_url=None)
app.add_middleware(ComparisonLimit)


def begin_runtime_shutdown():
    """Called before Uvicorn stops accepting requests; active work can save safely."""
    parser_workers.begin_shutdown()


@app.middleware("http")
async def draining_requests(request: Request, call_next):
    readonly_posts = {"/api/query", "/api/query/quality", "/api/query/problems", "/api/export", "/api/export/comparison",
                      "/api/runtime/heartbeat", "/api/runtime/release"}
    if (runtime.draining and request.method in {"POST", "PUT", "PATCH", "DELETE"}
            and request.url.path not in readonly_posts):
        return JSONResponse(status_code=503, content={"detail": "网站正在退出，暂不接受新的处理或修改。"})
    return await call_next(request)


@app.exception_handler(parser_workers.QueueStopping)
async def queue_stopping_handler(request, exc):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


def require_runtime_origin(request: Request):
    """Runtime tokens belong only to the exact loopback origin of this run."""
    parsed = urlsplit(runtime.origin)
    if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}
            or request.headers.get("host", "").lower() != parsed.netloc.lower()
            or (request.headers.get("origin") and request.headers["origin"] != runtime.origin)
            or request.headers.get("sec-fetch-site", "") == "cross-site"):
        raise HTTPException(403, "运行会话仅允许本机同源页面访问。")


class RuntimeHeartbeat(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    token: str = Field(min_length=1, max_length=128)
    client_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    sequence: int = Field(default=0, ge=0, le=2**53-1, strict=True)


@app.get("/api/runtime")
def get_runtime(request: Request):
    if not runtime.enabled:
        return {"enabled": False}
    require_runtime_origin(request)
    return JSONResponse(runtime.snapshot(), headers={"Cache-Control": "no-store"})


def update_runtime(request: Request, payload: RuntimeHeartbeat, *, released=False):
    if not runtime.enabled:
        raise HTTPException(409, "当前服务未启用网页窗口管理。")
    require_runtime_origin(request)
    callback = runtime.release if released else runtime.heartbeat
    if not callback(payload.session_id, payload.token, payload.client_id, sequence=payload.sequence):
        raise HTTPException(403, "运行会话已过期或凭证无效，请从本次启动窗口打开网站。")
    return {"ok": True, "draining": runtime.draining}


@app.post("/api/runtime/heartbeat")
def heartbeat_runtime(request: Request, payload: RuntimeHeartbeat):
    return update_runtime(request, payload)


@app.post("/api/runtime/release")
def release_runtime(request: Request, payload: RuntimeHeartbeat):
    return update_runtime(request, payload, released=True)


@app.exception_handler(DatabaseUnavailable)
async def unavailable_handler(request, exc):
    return JSONResponse(status_code=503, content={"detail": safe_db_error(exc)})


@app.exception_handler(SQLAlchemyError)
async def sql_handler(request, exc):
    return JSONResponse(status_code=503, content={"detail": safe_db_error(exc)})


def require_database():
    status = check_database()
    if not status["connected"]:
        raise DatabaseUnavailable(status["message"])


def iso(value):
    return value.isoformat(timespec="seconds") + "Z" if value else None


def latest_task(session, report_id):
    return session.scalar(select(Task).where(Task.report_id == report_id).order_by(Task.created_at.desc(), Task.id.desc()))


def task_json(task):
    return {key: getattr(task, key) for key in ("id", "report_id", "status", "stage", "message", "error")} | {
        "created_at": iso(task.created_at), "updated_at": iso(task.updated_at)}


def report_json(report, task=None, parse_state=None):
    return {key: getattr(report, key) for key in ("id", "file_name", "format", "report_type", "status", "record_count", "asset_count", "error")} | {
        "created_at": iso(report.created_at), "updated_at": iso(report.updated_at), "task_id": task.id if task else None} | (parse_state or {})


def lightweight_reports(statement):
    """报告正文 JSON 可达数 MB，列表 SQL 不携带它参与 filesort。"""
    return statement.options(defer(Report.document), defer(Report.summaries))


def load_record_rows(session, record_ids):
    if not record_ids:
        return []
    statement = lightweight_reports(select(Record, Report).join(Report, Report.id == Record.report_id).where(Record.id.in_(record_ids)))
    rows = {record.id: (record, report) for record, report in session.execute(statement)}
    return [rows[record_id] for record_id in record_ids if record_id in rows]


def decorated_records(session, record_ids):
    return [record_json(record, report) for record, report in load_record_rows(session, record_ids)]


def asset_json(asset):
    payload = {key: value for key, value in (asset.payload or {}).items() if key not in ("path", "stored_path")}
    if Path(asset.stored_path or "").suffix.lower() in (".emf", ".wmf", ".tif", ".tiff"):
        payload["preview_url"] = f"/api/reports/{asset.report_id}/assets/{quote(asset.id, safe='')}?preview=1"
    return payload | {"id": asset.id, "kind": asset.kind, "caption": asset.caption, "source_id": asset.source_id,
                      "url": f"/api/reports/{asset.report_id}/assets/{quote(asset.id, safe='')}"}


def record_json(record, report=None):
    data = dict(record.payload or {})
    data.update({key: getattr(record, key) for key in ("id", "report_id", "sample_no", "well", "stratum", "depth", "testing_no", "record_type")})
    values = {key: getattr(record, key) for key in COMMON}
    for field in data.get("fields") or []:
        values[field["key"]] = field.get("value")
    for detail in data.get("details") or []:
        for field in detail.get("fields") or []:
            key = field.get("key")
            if key and key not in values:
                values[key] = [item.get("value") for row in data.get("details", []) for item in row.get("fields", []) if item.get("key") == key]
    data["values"] = values
    if report:
        data.update(file_name=report.file_name, report_type=report.report_type)
    return data


@app.get("/api/health")
def health():
    database = check_database()
    counts = {"reports": None, "records": None, "assets": None}
    if database["connected"]:
        with session_scope() as session:
            record_count = select(func.count()).select_from(Record)
            if corrections.installed(session):
                record_count = record_count.where(corrections.not_hidden())
            counts = {"reports": session.scalar(select(func.count()).select_from(Report)),
                      "records": session.scalar(record_count),
                      "assets": session.scalar(select(func.count()).select_from(Asset))}
    return {"app": "rock_report_app", "status": "ok" if database["connected"] else "configuration_required",
            "database": database, "counts": counts, "formats": FORMATS, "version": app.version}


@app.get("/api/reports")
def list_reports(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                 search: str = Query("", max_length=255), status: str = "", report_type: str = ""):
    require_database()
    with session_scope() as session:
        conditions = []
        if search:
            conditions.append(Report.file_name.contains(search, autoescape=True))
        # The public filter shares display_status's three groups. Preserve
        # historical task results and issue/review records in the database.
        if status in {"success", "completed", "notices", "review_required", "partial"}:
            conditions.append(Report.status.in_(COMPLETED_STATUSES))
        elif status == "uploaded":
            conditions.append(Report.status.not_in(COMPLETED_STATUSES | {"processing"}))
        elif status:
            conditions.append(Report.status == status)
        if report_type:
            conditions.append(Report.report_type == report_type)
        total = session.scalar(select(func.count()).select_from(Report).where(*conditions))
        page_ids = list(session.scalars(select(Report.id).where(*conditions).order_by(Report.created_at.desc(), Report.id).offset((page - 1) * page_size).limit(page_size)))
        report_map = {row.id: row for row in session.scalars(lightweight_reports(select(Report).where(Report.id.in_(page_ids))))}
        rows = [report_map[item] for item in page_ids]
        current_issues = issue_views(session, rows)
        items = [report_json(report, latest_task(session, report.id),
                             report_parse_state(report, current_issues[report.id])) for report in rows]
        return {"items": items, "total": total,
                "page": page, "page_size": page_size,
                "report_types": list(session.scalars(select(Report.report_type).distinct().order_by(Report.report_type)))}


def validate_file(path: Path, suffix: str):
    with path.open("rb") as handle:
        header = handle.read(16)
    valid = {"docx": header.startswith(b"PK"), "xlsx": header.startswith(b"PK"),
             "doc": header.startswith(bytes.fromhex("D0CF11E0")), "xls": header.startswith(bytes.fromhex("D0CF11E0")),
             "pdf": header.startswith(b"%PDF"), "png": header.startswith(b"\x89PNG"),
             "jpg": header.startswith(b"\xff\xd8"), "jpeg": header.startswith(b"\xff\xd8"),
             "tif": header[:4] in (b"II*\x00", b"MM\x00*"), "tiff": header[:4] in (b"II*\x00", b"MM\x00*")}
    if not valid.get(suffix):
        raise HTTPException(400, "文件内容与扩展名不符，或文件已损坏。")
    if suffix in ("docx", "xlsx"):
        try:
            with zipfile.ZipFile(path) as archive:
                entries = archive.infolist()
                if len(entries) > 10000 or sum(entry.file_size for entry in entries) > 2048 * 1024 * 1024:
                    raise HTTPException(400, "压缩文档展开内容过大，已拒绝处理。")
                if "[Content_Types].xml" not in archive.namelist():
                    raise HTTPException(400, "该文件不是有效的 Office 文档。")
        except zipfile.BadZipFile:
            raise HTTPException(400, "Office 文档压缩结构已损坏。")


@app.post("/api/reports")
async def upload_report(file: UploadFile = File(...)):
    require_database()
    name = re.split(r"[/\\]", file.filename or "")[-1].strip()
    if not name or len(name) > 255:
        raise HTTPException(400, "文件名不能为空且不能超过 255 个字符。")
    suffix = Path(name).suffix.lower().lstrip(".")
    if suffix not in FORMATS:
        raise HTTPException(400, "不支持该文件格式。支持：" + "、".join(FORMATS))
    upload_dir = DATA_DIR / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    report_id = str(uuid.uuid4())
    path = upload_dir / (report_id + "." + suffix)
    digest, total = hashlib.sha256(), 0
    try:
        with path.open("wb") as target:
            while chunk := await file.read(1024 * 1024):
                total += len(chunk)
                if total > get_settings()["max_upload_mb"] * 1024 * 1024:
                    raise HTTPException(413, f"单个文件不能超过 {get_settings()['max_upload_mb']} MiB。")
                digest.update(chunk)
                target.write(chunk)
        if not total:
            raise HTTPException(400, "文件为空，无法解析。")
        validate_file(path, suffix)
        with session_scope() as session:
            old_id = session.scalar(select(Report.id).where(Report.file_hash == digest.hexdigest()))
            # Lock only an existing row. Locking an absent hash would take a
            # MySQL gap lock and increase contention between fresh uploads.
            old = session.scalar(select(Report).where(Report.id == old_id,
                Report.file_hash == digest.hexdigest()).with_for_update()) if old_id else None
            if old:
                path.unlink(missing_ok=True)
                return {"report": report_json(old, latest_task(session, old.id)), "duplicate": True, "message": "此文件内容已上传，已返回已有报告。"}
            report = Report(id=report_id, file_name=name, file_hash=digest.hexdigest(), format=suffix,
                            stored_path=str(path.resolve()), status="uploaded")
            session.add(report)
            session.flush()
            data = report_json(report)
        return {"report": data, "duplicate": False, "message": "上传成功，可开始解析。"}
    except IntegrityError:
        with session_scope() as session:
            old = session.scalar(select(Report).where(Report.file_hash == digest.hexdigest()).with_for_update())
            if old:
                path.unlink(missing_ok=True)
                return {"report": report_json(old, latest_task(session, old.id)), "duplicate": True, "message": "检测到同时上传的重复内容，已返回已有报告。"}
        path.unlink(missing_ok=True)
        raise HTTPException(409, "报告数据已变化，请重新上传文件。")
    except Exception:
        path.unlink(missing_ok=True)
        raise
    finally:
        await file.close()


def require_report(session, report_id, *, lock=False):
    report = (session.scalar(select(Report).where(Report.id == report_id).with_for_update())
              if lock else session.get(Report, report_id))
    if report is None:
        raise HTTPException(404, "未找到该报告。")
    return report


@app.delete("/api/reports/{report_id}")
def remove_report(report_id: str):
    require_database()
    try:
        return delete_report(report_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ReportBusyError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ArchiveError as exc:
        raise HTTPException(503, str(exc)) from exc


@app.post("/api/reports/{report_id}/parse")
def parse_report(report_id: str):
    require_database()
    with session_scope() as session:
        require_report(session, report_id)
    try:
        task_id, created = enqueue(report_id)
    except LookupError as exc:
        raise HTTPException(404, "未找到该报告，可能已经删除。") from exc
    return {"task_id": task_id, "status": "queued" if created else "processing", "message": "解析任务已排队。" if created else "该报告已有进行中的解析任务。"}


@app.get("/api/tasks/{task_id}")
def get_task(task_id: str):
    require_database()
    with session_scope() as session:
        task = session.get(Task, task_id)
        if task is None:
            raise HTTPException(404, "未找到该任务。")
        return task_json(task)


@app.get("/api/reports/{report_id}")
def get_report(report_id: str):
    require_database()
    with session_scope() as session:
        report = require_report(session, report_id)
        task = latest_task(session, report_id)
        assets = [asset_json(asset) for asset in session.scalars(select(Asset).where(Asset.report_id == report_id))]
        record_ids = list(session.scalars(select(Record.id).where(Record.report_id == report_id).order_by(Record.local_id)))
        records = decorated_records(session, record_ids)
        if ensure_projection(session):records=annotate_raw_fields(session,records)
        records = corrections.overlay(records, corrections.read_changes(session, record_ids))
        for record in records:
            record["assets"] = [asset for asset in assets if record["id"] in asset.get("record_ids", [])]
        issues = issue_views(session, [report])[report_id]
        return {"report": report_json(report, task, report_parse_state(report, issues)), "records": records, "assets": assets,
                "issues": issues,
                "summaries": report.summaries or [], "document": report.document or {},
                "content_groups": (report.document or {}).get('content_groups') or [],
                "task": task_json(task) if task else None}


class IssueReviewRequest(BaseModel):
    decision: Literal["original_confirmed", "pending"]
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")


@app.post("/api/reports/{report_id}/issues/{issue_id}/review")
def put_issue_review(report_id: str, issue_id: int, request: IssueReviewRequest):
    require_database()
    with session_scope() as session:
        try:
            report, issues = set_issue_review(session, report_id, issue_id, request.fingerprint, request.decision)
        except KeyError as exc:
            raise HTTPException(404, str(exc.args[0])) from exc
        except LookupError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"issue": next(item for item in issues if item["id"] == issue_id),
                "report": report_json(report, latest_task(session, report_id), report_parse_state(report, issues))}


def safe_data_file(stored_path: str | None) -> Path:
    if not stored_path:
        raise HTTPException(404, "该资源没有可下载文件。")
    path = Path(stored_path).resolve()
    if not path.is_relative_to(DATA_DIR.resolve()) or not path.is_file():
        raise HTTPException(404, "资源文件不存在或已移出项目数据目录。")
    return path


@app.get("/api/reports/{report_id}/original")
def original(report_id: str):
    require_database()
    with session_scope() as session:
        report = require_report(session, report_id)
        path, name = safe_data_file(report.stored_path), report.file_name
    return FileResponse(path, filename=name, media_type=mimetypes.guess_type(name)[0] or "application/octet-stream")


@app.get("/api/reports/{report_id}/assets/{asset_id}")
def get_asset(report_id: str, asset_id: str, preview: bool = False):
    require_database()
    with session_scope() as session:
        asset = session.get(Asset, {"report_id": report_id, "id": asset_id})
        if asset is None:
            raise HTTPException(404, "未找到该图片或图表。")
        path = safe_data_file(asset.stored_path)
    if preview:
        from app.media import prepare_preview
        preview_path = prepare_preview(path)
        if preview_path is None:
            raise HTTPException(422, "此图片格式暂时无法生成浏览器预览，请下载原图查看。")
        path = safe_data_file(str(preview_path))
    return FileResponse(path, media_type=mimetypes.guess_type(str(path))[0] or "application/octet-stream",
                        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'"})


@app.get("/api/reports/{report_id}/sources/{source_id}")
def get_source(report_id: str, source_id: str):
    require_database()
    with session_scope() as session:
        source = session.get(Source, {"report_id": report_id, "id": source_id})
        if source is None:
            raise HTTPException(404, "未找到该来源，请重新解析报告后再试。")
        from app.query_quality import original_available
        report=require_report(session,report_id)
        available=original_available(report)
        return dict(source.payload or {},id=source.id,text=source.text,file_name=report.file_name,
            original_available=available,original_status='原文件可用' if available else '原文件当前不可用；以下为已保存的原文片段')


def field_definitions(session, report_type: str = ""):
    statement = select(FieldDefinition, Report.report_type).join(FieldValue, FieldValue.field_key == FieldDefinition.key).join(Record, Record.id == FieldValue.record_id).join(Report, Report.id == Record.report_id)
    statement = statement.where(visible_field(Record.report_id, FieldValue.field_key))
    if report_type:
        statement = statement.where(Report.report_type == report_type)
    rows = session.execute(statement.distinct()).all()
    result = {key: {"key": key, "label": label, "value_type": "number" if key == "depth" else "text", "unit": "m" if key == "depth" else None, "report_types": []} for key, label in COMMON.items()}
    for definition, report_kind in rows:
        if definition.key not in result:
            result[definition.key] = {"key": definition.key, "label": definition.label, "value_type": definition.value_type, "unit": definition.unit, "report_types": []}
        if report_kind not in result[definition.key]["report_types"]:
            result[definition.key]["report_types"].append(report_kind)
    for key, label in TEXT_SEARCH.items():
        result[key] = {"key": key, "label": label, "value_type": "text", "unit": None, "report_types": [], "search_only": True}
    return list(result.values())


def legacy_catalog(session, report_type):
    raw = field_definitions(session, report_type)
    # Only aggregate small columns; never sort report/document JSON.
    statement = select(FieldValue.field_key, FieldValue.unit).join(Record, Record.id == FieldValue.record_id).join(Report, Report.id == Record.report_id)
    statement = statement.where(visible_field(Record.report_id, FieldValue.field_key))
    if report_type:
        statement = statement.where(Report.report_type == report_type)
    units = {}
    for key, unit in session.execute(statement.distinct()):
        if unit:
            normalized = str(unit).replace("μ", "µ").replace("g/cm3", "g/cm³")
            units.setdefault(key, set()).add(normalized)
    enriched = []
    for item in raw:
        observed = sorted(units.get(item["key"], []))
        # The global definition may have been created by a different report type.
        # Display the actual scoped unit, never label mm values as cm.
        enriched.append(item | {"observed_units": observed, "unit": observed[0] if len(observed) == 1 else None if observed else item["unit"]})
    return make_catalog(enriched)


def query_catalog(session, report_type="", *, projected=None):
    if projected is None:
        projected = ensure_projection(session)
    if projected:
        catalog = projection_catalog(session, report_type, validated=True)
        for key,label in TEXT_SEARCH.items():
            catalog.append({'key':key,'label':label,'value_type':'text','unit':None,'report_types':[],
                'storage_keys':[key],'aliases':[],'observed_units':[],'review_reasons':[],'catalog_status':'regular',
                'field_status':'canonical','category':'search','group':'search','context':'全文检索',
                'search_only':True,'supported_ops':['eq','contains','is_empty']})
    else:
        catalog = legacy_catalog(session, report_type)
    # The source filename already has a dedicated result and export column.
    catalog.insert(1, {
        'key': 'file_name', 'label': '报告名称', 'value_type': 'text', 'unit': None, 'report_types': [],
        'storage_keys': [], 'aliases': ['报告名', '文件名', '来源报告'], 'observed_units': [], 'review_reasons': [],
        'catalog_status': 'regular', 'field_status': 'canonical', 'category': 'search', 'group': 'common',
        'context': '通用信息', 'common_priority': True, 'search_only': True, 'supported_ops': ['contains', 'eq'],
    })
    return catalog


class QueryReadContext:
    """One projection validation and immutable catalogue snapshot per read request."""
    def __init__(self, session, *, prefetch=False):
        self.session = session
        self.projected = ensure_projection(session, rebuild=False) if prefetch else ensure_projection(session)
        if prefetch and not self.projected:
            raise HTTPException(409, "字段目录正在更新，请稍后查询。")
        self.database, self.version, self.members = dataset_snapshot(session, projected=self.projected)
        self.catalogues = {}
        self.text_expressions = {}

    def text_value(self, field):
        if not self.projected:
            return FieldValue.text_value
        units = field.get('observed_units') or [field.get('unit')]
        if not any(unit_info(unit)[0] in CONVERTIBLE_DIMENSIONS for unit in units):
            return QueryFieldValue.text_value
        key = field['key']
        if key not in self.text_expressions:
            self.text_expressions[key] = query_text_expression(self.session, key)
        return self.text_expressions[key]

    def catalog(self, report_type=''):
        if report_type not in self.catalogues:
            if not self.projected:
                self.catalogues[report_type] = query_catalog(self.session, report_type, projected=False)
                return self.catalogues[report_type]
            key = (self.database, self.version, self.projected, report_type)
            catalog = get_catalogue(key)
            if catalog is None:
                catalog = query_catalog(self.session, report_type, projected=self.projected)
                put_catalogue(key, catalog)
            self.catalogues[report_type] = catalog
        return self.catalogues[report_type]

    @property
    def report_types(self):
        # Keep the database's DISTINCT/collation/order contract, including
        # report type names that differ only under case-insensitive collation.
        return list(self.session.scalars(select(Report.report_type).where(
            Report.record_count > 0).distinct().order_by(Report.report_type)))


def compact_column(field):
    names = ('key', 'label', 'unit', 'value_type', 'catalog_status', 'search_only',
             'supported_ops', 'storage_keys', 'aliases', 'report_types', 'group',
             'context', 'common_priority', 'observed_units')
    return {name: field[name] for name in names if name in field}


def compact_fields(context, catalog, report_type):
    """Keep picker grouping without calculating hidden numeric-quality statistics."""
    from app.parsing.fields import DEFINITIONS
    details = {}
    if context.projected:
        statement = select(QueryFieldValue.field_key, func.count(),
                           func.sum(case((QueryFieldValue.detail_id.is_not(None), 1), else_=0)))
        statement = statement.join(Record, Record.id == QueryFieldValue.record_id).join(Report, Report.id == Record.report_id)
        if report_type:statement = statement.where(Report.report_type == report_type)
        details = {key: (count, count_details) for key, count, count_details in context.session.execute(statement.group_by(QueryFieldValue.field_key))}
    result = []
    for field in catalog:
        if field['catalog_status'] != 'regular':continue
        item = compact_column(field)
        count, count_details = details.get(item['key'], (0, 0))
        item['group'] = (field.get('group', 'search') if item.get('search_only') else 'common' if item['key'] in COMMON
                         else 'conditions' if item['key'] in ('acid_condition', 'injection_pv')
                         else 'details' if count and count == count_details
                         else 'metrics' if item['key'] in DEFINITIONS else 'other')
        item['common_priority'] = item['group'] == 'common' or item['key'] in ('true_density', 'apparent_density', 'gas_permeability', 'lithology')
        result.append(item)
    return result


@app.get("/api/fields")
def get_fields(report_type: str = "", compact: bool = False,
               known_version: str = Query('', max_length=128), prefetch: bool = False):
    if prefetch and (not compact or report_type):
        raise HTTPException(400, "仅支持预加载全部报告的精简字段目录。")
    require_database()
    with session_scope() as session:
        context = QueryReadContext(session, prefetch=prefetch)
        if compact and context.projected and known_version == context.version:
            return {'version': context.version, 'not_modified': True}
        catalog = context.catalog(report_type)
        if compact:
            return {'items': compact_fields(context, catalog, report_type),
                    'report_types': context.report_types, 'version': context.version,
                    'not_modified': False}
        if not context.projected:
            regular = [field for field in catalog if field['catalog_status']=='regular']
            candidates = [field for field in catalog if field['catalog_status']!='regular']
            return {'items':regular,'review_items':candidates,'report_types':context.report_types,
                    'statistics':None,'catalog_summary':{'regular_fields':len(regular),
                    'candidate_fields':len(candidates),'search_entries':sum(bool(f.get('search_only')) for f in regular),
                    'merged_aliases':sum(len(f['aliases']) for f in catalog if not f.get('search_only')),'field_status_counts':{}}}
        from app.catalog_stats import statistics,enrich_catalog
        stats=statistics(session,catalog,report_type)
        enrich_catalog(catalog,stats)
        regular = [item for item in catalog if item["catalog_status"] == "regular"]
        candidates = [item for item in catalog if item["catalog_status"] == "candidate"]
        return {"items": regular, "review_items": candidates,
                "catalog_summary": {"regular_fields": stats['catalog']['default_options'],
                                    "search_entries": stats['catalog']['search_entries'],
                                    "candidate_fields": stats['catalog']['candidate_options'],
                                    "merged_aliases": stats['catalog']['alias_entries'],
                                    "field_status_counts": stats['catalog']['field_status_counts']},
                "statistics":{k:v for k,v in stats.items() if k not in ('field_counts','legacy_mapping','supplemental_mapping')},
                "report_types": list(session.scalars(select(Report.report_type).where(Report.record_count > 0).distinct().order_by(Report.report_type)))}


class Filter(BaseModel):
    field: str = Field(min_length=1, max_length=120)
    op: Literal["eq", "contains", "gt", "lt", "between", "is_empty"]
    value: Any = None


class QueryRequest(BaseModel):
    report_type: str = Field(default="", max_length=255)
    filters: list[Filter] = Field(default_factory=list, max_length=20)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)
    sort_by: str = Field(default="sample_no", max_length=120)
    sort_order: Literal["asc", "desc"] = "asc"
    compact: bool = False

class QualityRequest(BaseModel):
    report_type: str = Field(default='',max_length=255)
    fields: list[str] = Field(default_factory=list,max_length=40)

class ProblemRequest(QualityRequest):
    scope: Literal['global','type_fields','matched_records']='type_fields'
    query: QueryRequest | None = None
    page: int = Field(default=1,ge=1)
    page_size: int = Field(default=15,ge=1,le=100)


def numeric_input(value) -> float:
    from app.jobs import finite_number
    result = finite_number(value)
    if result is None:
        raise HTTPException(422, "数值条件必须填写有效的有限数字。")
    return result


def numeric_condition(condition: Filter, Value=FieldValue):
    if Value is QueryFieldValue:
        from sqlalchemy import Double

        # The projection keeps normalized numbers in round-trip text, including
        # both JSON range bounds. Comparing MySQL FLOATs directly to a Python
        # double can make an exact value such as 2.4 fail its own filter.
        def bound(path):
            return case(
                (and_(Value.value_type == "number", Value.numeric_value.is_not(None)), Value.text_value),
                (and_(Value.value_type == "range", func.json_valid(Value.text_value)),
                 func.json_unquote(func.json_extract(Value.text_value, path))),
            ).cast(Double)

        low, high = bound("$.min"), bound("$.max")
    else:
        low = func.coalesce(Value.range_min, Value.numeric_value)
        high = func.coalesce(Value.range_max, Value.numeric_value)
    if condition.op == "between":
        if not isinstance(condition.value, list) or len(condition.value) != 2:
            raise HTTPException(422, "区间条件必须提供 [下限, 上限]。")
        start, end = [numeric_input(item) for item in condition.value]
        if start > end:
            raise HTTPException(422, "区间下限不能大于上限。")
        return and_(high >= start, low <= end)
    value = numeric_input(condition.value)
    if condition.op == "gt":
        return low > value
    if condition.op == "lt":
        return high < value
    return and_(low == value, high == value)


def build_query(session, request: QueryRequest, *, context=None):
    context = context or QueryReadContext(session)
    columns = context.catalog(request.report_type)
    projected=context.projected
    Value=QueryFieldValue if projected else FieldValue
    definitions = {item["key"]: item for item in columns}
    # Older saved requests may still refer to a bilingual heading's storage key.
    legacy_targets={}
    for item in columns:
        for storage_key in item["storage_keys"]:
            legacy_targets.setdefault(storage_key,[]).append(item)
    for storage_key,targets in legacy_targets.items():
        if len(targets)==1:definitions.setdefault(storage_key,targets[0])
    statement = select(Record.id).join(Report, Report.id == Record.report_id)
    has_changes = corrections.installed(session)
    if has_changes:
        statement = statement.where(corrections.not_hidden())
    if request.report_type:
        statement = statement.where(Report.report_type == request.report_type)
    for condition in request.filters:
        key, op, value = condition.field, condition.op, condition.value
        if key not in definitions:
            if key in legacy_targets:raise HTTPException(422,'该旧字段键涉及多个实验上下文，请选择报告类型和对应的规范字段。')
            raise HTTPException(422, "未知查询字段：" + key)
        definition = definitions[key]
        key = definition["key"]
        if definition.get('supported_ops') and op not in definition['supported_ops']:
            raise HTTPException(422,'该字段当前不支持此运算符，请查看字段疑点或使用可用操作。')
        key_predicate=Value.field_key==key if projected else Value.field_key.in_(definition['storage_keys'])
        if isinstance(value, str) and len(value) > 2000:
            raise HTTPException(422, "筛选值过长。")
        if key == "file_name":
            if not isinstance(value, str) or not value.strip():
                raise HTTPException(422, "报告名称条件需要填写文件名或关键词。")
            # Exact selection distinguishes filenames differing in case or accents.
            match = Report.file_name.collate('utf8mb4_bin') == value if op == 'eq' else Report.file_name.contains(value, autoescape=True)
            statement = statement.where(match)
            continue
        if key in TEXT_SEARCH:
            if op not in ("eq", "contains", "is_empty"):
                raise HTTPException(422, "原文及图注只能使用文本匹配或为空条件。")
            if key == "original_text":
                text_column = Source.text
                lookup = select(Source.id).where(Source.report_id == Record.report_id)
            else:
                text_column = Asset.caption
                association = or_(func.json_contains(Asset.payload["record_ids"], func.json_quote(Record.id)) == 1,
                                  func.json_length(Asset.payload["record_ids"]) == 0)
                lookup = select(Asset.id).where(Asset.report_id == Record.report_id, association)
            if op == "is_empty":
                statement = statement.where(~exists(lookup.where(text_column.is_not(None), func.trim(text_column) != "")))
            else:
                predicate = text_column == str(value or "") if op == "eq" else text_column.contains(str(value or ""), autoescape=True)
                statement = statement.where(exists(lookup.where(predicate)))
            continue
        if key in COMMON and key != "depth":
            column = getattr(Record, key)
            alias_lookup = select(Value.id).where(Value.record_id == Record.id,key_predicate)
            if projected:alias_lookup=alias_lookup.where(Value.value_status!='header_as_value')
            if op == "is_empty":
                predicate = and_(or_(column.is_(None), func.trim(column) == ""),
                    ~exists(alias_lookup.where(Value.text_value.is_not(None), func.trim(Value.text_value) != "")))
            elif op == "eq":
                predicate = or_(column == str(value if value is not None else ""),
                    exists(alias_lookup.where(Value.text_value == str(value if value is not None else ""))))
            elif op == "contains":
                predicate = or_(column.contains(str(value if value is not None else ""), autoescape=True),
                    exists(alias_lookup.where(Value.text_value.contains(str(value if value is not None else ""), autoescape=True))))
            else:
                raise HTTPException(422, f"字段 {definitions[key]['label']} 是文本，不能使用数值比较。")
            if has_changes:
                predicate = corrections.corrected_predicate(key,op,value,predicate,False)
            statement = statement.where(predicate)
            continue
        visible = visible_field(Record.report_id, literal(key))
        lookup = select(Value.id).where(Value.record_id == Record.id,key_predicate,
                                        visible_field(Record.report_id, Value.field_key))
        if key == 'depth':
            lookup = lookup.where(~unit_only_depth_sql(Value))
        if projected:lookup=lookup.where(Value.value_status!='header_as_value')
        if op == "is_empty":
            lookup = lookup.where(~Value.value_status.in_(MISSING)) if projected else lookup.where(or_(and_(Value.text_value.is_not(None), func.trim(Value.text_value) != ""), Value.numeric_value.is_not(None), Value.range_min.is_not(None)))
            predicate = ~exists(lookup)
            if has_changes:
                predicate = corrections.corrected_predicate(key,op,value,predicate,False)
            statement = statement.where(or_(~visible, predicate))
        else:
            numeric = op in ("gt", "lt", "between") or (op == "eq" and definitions[key]["value_type"] in ("number", "numeric", "range", "float", "integer"))
            if numeric:
                if len(definition.get("observed_units", [])) > 1:
                    raise HTTPException(422, "该字段存在多种单位，暂不支持数值比较；请选择单位一致的报告类型并核对原文。")
                if projected:lookup=lookup.where(eligible_sql(Value))
                predicate = numeric_condition(condition,Value)
            elif op == "contains":
                predicate = context.text_value(definition).contains(str(value if value is not None else ""), autoescape=True)
            else:
                predicate = context.text_value(definition) == str(value if value is not None else "")
            predicate = exists(lookup.where(predicate))
            if has_changes:
                predicate = corrections.corrected_predicate(key,op,value,predicate,numeric)
            statement = statement.where(visible, predicate)
    sort_key = request.sort_by
    if sort_key in definitions:
        sort_key = definitions[sort_key]["key"]
    if sort_key in ("file_name", "report_type"):
        sort_expression = getattr(Report, sort_key)
    elif sort_key in COMMON and sort_key != "depth":
        keys=Value.field_key==sort_key if projected else Value.field_key.in_(definitions[sort_key]['storage_keys'])
        alternate = select(func.min(Value.text_value)).where(Value.record_id == Record.id,
            keys, func.trim(Value.text_value) != "").correlate(Record).scalar_subquery()
        sort_expression = func.coalesce(func.nullif(func.trim(getattr(Record, sort_key)), ""), alternate)
        if has_changes:
            sort_expression = corrections.corrected_sort(sort_key,sort_expression)
    elif sort_key in definitions and sort_key not in TEXT_SEARCH:
        numeric = definitions[sort_key]["value_type"] in ("number", "numeric", "range", "float", "integer")
        if numeric and len(definitions[sort_key].get("observed_units", [])) > 1:
            raise HTTPException(422, "该字段存在多种单位，暂不支持数值排序；请选择单位一致的报告类型并核对原文。")
        value = func.coalesce(Value.numeric_value, Value.range_min) if numeric else context.text_value(definitions[sort_key])
        sort_lookup=select(func.min(value)).where(Value.record_id == Record.id, Value.field_key == sort_key,
                                                   visible_field(Record.report_id, Value.field_key))
        if sort_key == 'depth' and not numeric:
            sort_lookup = sort_lookup.where(~unit_only_depth_sql(Value))
        if projected:sort_lookup=sort_lookup.where(eligible_sql(Value) if numeric else Value.value_status=='valid')
        sort_expression = sort_lookup.correlate(Record).scalar_subquery()
        if has_changes:
            sort_expression = corrections.corrected_sort(sort_key,sort_expression,numeric)
        sort_expression = case((visible_field(Record.report_id, literal(sort_key)), sort_expression))
    else:
        raise HTTPException(422, "未知排序字段。")
    statement = statement.order_by(case((sort_expression.is_(None), 1), else_=0), sort_expression.desc() if request.sort_order == "desc" else sort_expression.asc(), Record.id)
    requested = {definitions[item.field]["key"] for item in request.filters}
    if request.sort_by in definitions:
        requested.add(definitions[request.sort_by]["key"])
    return statement, [item for item in columns if not item.get("search_only") and
                       (item["catalog_status"] == "regular" or item["key"] in requested)]


def quality_fields(session,report_type,keys,*,context=None):
    context = context or QueryReadContext(session)
    catalog=context.catalog(report_type);result=[]
    for key in dict.fromkeys(keys):
        direct=[f for f in catalog if f['key']==key]
        targets=direct or [f for f in catalog if key in f['storage_keys']]
        if len(targets)!=1:raise HTTPException(422,'质量范围中的字段无效或旧键涉及多个含义，请重新选择字段。')
        if not targets[0].get('search_only') and targets[0]['key'] not in {f['key'] for f in result}:result.append(targets[0])
    return result

@app.post('/api/query/quality')
def selected_quality(request: QualityRequest):
    require_database()
    from app.query_quality import summary
    with session_scope() as session:
        context=QueryReadContext(session)
        if not context.projected:
            raise HTTPException(409,'该旧版数据库尚无规范字段质量统计。')
        fields=quality_fields(session,request.report_type,request.fields,context=context)
        return {'scope':'type_fields','scope_label':'当前报告类型与所选字段；未应用任何查询条件',
                'summary':summary(session,request.report_type,fields)}

@app.post('/api/query/problems')
def query_problems(request: ProblemRequest):
    require_database()
    from app.query_quality import problem_values
    with session_scope() as session:
        context=QueryReadContext(session)
        if not context.projected:
            raise HTTPException(409,'该旧版数据库尚无规范字段质量统计。')
        record_query=None
        if request.scope=='global':
            if request.report_type or request.fields or request.query:raise HTTPException(422,'全库范围不接受字段、类型或查询条件。')
            keys=None
        else:
            if not request.fields:raise HTTPException(422,'请明确选择问题值的字段范围。')
            keys=[f['key'] for f in quality_fields(session,request.report_type,request.fields,context=context)]
        if request.scope=='matched_records':
            if not request.query or request.query.report_type!=request.report_type:raise HTTPException(422,'完整命中结果范围必须带有类型一致的已执行查询。')
            record_query,_=build_query(session,request.query,context=context)
        elif request.query:raise HTTPException(422,'类型与字段范围不应用查询条件。')
        result=problem_values(session,request.report_type,keys,record_query,request.page,request.page_size)
        return result|{'scope':request.scope,'report_type':request.report_type,'field_keys':keys,
            'scope_label':{'global':'全库全部字段','type_fields':'当前报告类型与所选字段；查询条件应用前','matched_records':'已执行查询的完整命中记录中的所选字段；不限当前页'}[request.scope]}

@app.get('/api/records/{record_id}')
def get_record(record_id: str):
    require_database()
    with session_scope() as session:
        records=decorated_records(session,[record_id])
        if ensure_projection(session):
            annotate_raw_fields(session,records)
        records = corrections.overlay(records, corrections.read_changes(session, [record_id]))
        if not records:raise HTTPException(404,'该检测记录不存在或已被更新，请刷新查询结果。')
        return hide_record_fields(records[0])


class RecordEditVersion(BaseModel):
    version: str = Field(min_length=1, max_length=128)


class RecordEdits(RecordEditVersion):
    changes: dict[str, Any]


def record_edit_request(record_id, version=None, changes=None, *, restore=False):
    require_database()
    with session_scope() as session:
        if version is not None:
            corrections.ensure_table(session)
        # Projection maintenance may commit. Complete it before taking the parent lock;
        # end its read snapshot so concurrent writers see the latest committed revision.
        projected = ensure_projection(session)
        parent_id = session.scalar(select(Record.report_id).where(Record.id == record_id))
        session.commit()
        lookup = select(Report).where(Report.id == parent_id)
        report = session.scalar(lookup.with_for_update() if version is not None else lookup)
        record = session.get(Record,record_id)
        if report is None or record is None:
            raise HTTPException(404,'未找到检测记录，请刷新查询结果。')
        saved = corrections.read_changes(session,[record_id])[record_id]
        if restore:
            return corrections.restore(session,record,report,projected,saved,version)
        if corrections.HIDDEN in saved:
            raise HTTPException(404,'该检测记录已删除。')
        if version is None:
            return corrections.form(session,record,report,projected,saved)
        return corrections.mutate(session,record,report,projected,saved,version,changes)


@app.get('/api/records/{record_id}/edit')
def get_record_edit(record_id: str):
    return record_edit_request(record_id)


@app.patch('/api/records/{record_id}')
def edit_record(record_id: str, request: RecordEdits):
    return record_edit_request(record_id,request.version,request.changes)


@app.delete('/api/records/{record_id}')
def remove_record(record_id: str,version: str = Query(min_length=1,max_length=128)):
    return record_edit_request(record_id,version)


@app.post('/api/records/{record_id}/restore')
def restore_record(record_id: str, request: RecordEditVersion):
    return record_edit_request(record_id,request.version,restore=True)


def compact_records(session,record_ids,columns,projected):
    if projected:
        # Avoid Record.payload and accepted-field evidence: the list consumes
        # only current page identifiers, metadata and qualified projected values.
        statement=select(Record.id,Record.report_id,Record.sample_no,Record.well,
            Record.stratum,Record.depth,Record.testing_no,Record.record_type,
            Report.file_name,Report.report_type).join(Report,Report.id==Record.report_id)
        rows={row.id:dict(row) for row in session.execute(statement.where(Record.id.in_(record_ids))).mappings()}
        data=[rows[record_id] for record_id in record_ids if record_id in rows]
        for item in data:item['values']={key:item.get(key) for key in COMMON}
        return decorate_projection(session,data,columns,include_quality=False)
    # Preserve the existing fallback's value semantics for older DB layouts.
    data=[query_values(item,columns) for item in decorated_records(session,record_ids)]
    names=('id','report_id','sample_no','well','stratum','depth','testing_no',
           'record_type','file_name','report_type','values')
    return [{key:item.get(key) for key in names} for item in data]


@app.post("/api/query")
def query_records(request: QueryRequest):
    require_database()
    with session_scope() as session:
        context=QueryReadContext(session)
        statement, columns = build_query(session, request, context=context)
        total = session.scalar(select(func.count()).select_from(statement.order_by(None).subquery()))
        record_ids = list(session.scalars(statement.offset((request.page - 1) * request.page_size).limit(request.page_size)))
        if request.compact:
            data=compact_records(session,record_ids,columns,context.projected)
            data=[hide_record_fields(item) for item in corrections.overlay(data,corrections.read_changes(session,record_ids),columns)]
            return {'items':data,'total':total,'page':request.page,'page_size':request.page_size,
                    'columns':[compact_column(column) for column in columns],
                    'version':context.version}
        requested={item.field for item in request.filters}
        candidate_notes = [f"字段“{item['label']}”：{'；'.join(item['review_reasons'])}。" for item in columns if item["catalog_status"] == "candidate" or item['key'] in requested and item.get('value_issues')]
        data=decorated_records(session,record_ids)
        data=decorate_projection(session,data,columns) if context.projected else [query_values(item,columns) for item in data]
        data=[hide_record_fields(item) for item in corrections.overlay(data,corrections.read_changes(session,record_ids),columns)]
        if not context.projected:
            return {'items':data,'total':total,'numeric_quality':None,'quality_scopes':None,
                    'page':request.page,'page_size':request.page_size,'columns':columns,
                    'match_notes':candidate_notes + ['该旧版数据布局尚无规范数值质量统计。']}
        quality=exclusions(session,request,columns)
        from app.query_quality import summary
        selected=quality_fields(session,request.report_type,[f.field for f in request.filters]+([request.sort_by] if request.sort_by not in ('file_name','report_type') else []),context=context)
        before=summary(session,request.report_type,selected)
        matched=summary(session,request.report_type,selected,statement)
        by_key={f['field_key']:f for f in before['fields']}
        conditions=[]
        for index,condition in enumerate(request.filters):
            resolved=quality_fields(session,request.report_type,[condition.field],context=context)
            if not resolved:continue
            field=resolved[0]
            if condition.op in ('gt','lt','between') or condition.op=='eq' and field['value_type'] in ('number','numeric','range','integer','float'):
                conditions.append({'condition_index':index+1,'op':condition.op,'field_key':field['key'],'field_label':field['label'],'type_field_quality':by_key[field['key']]})
        quality_scopes={'query':request.model_dump(exclude={'page','page_size'}),'type_fields':before,'matched_records':matched,'matched_record_total':total,'numeric_conditions':conditions,
            'note':'类型与字段统计在条件应用前；命中范围统计仅描述完整可靠命中记录中保留的问题值。均不代表不确定值符合条件或被条件明确排除；各条件计数不可相加。'}
        if quality:candidate_notes.append(f"{quality['scope']}：{quality['value_count']} 条非数值或受限值条目不参与数值匹配和排序，涉及 {quality['record_count']} 条不同检测记录；条目数不是记录数。")
        if any(item.op=='is_empty' for item in request.filters):candidate_notes.append('为空表示当前记录未保存非空业务原文值；有异常原文但无法解析的值不算空，未保存也不等于已确认原文未填。')
        detail_note=['实验明细条件按检测记录分别匹配，可命中不同实验点；当前未限制为同一明细行。'] if len(request.filters)>1 else []
        return {"items": data, "total": total, "numeric_quality":quality,'quality_scopes':quality_scopes,
                "page": request.page, "page_size": request.page_size, "columns": columns,
                "match_notes": (["报告原文按整份报告匹配，返回该报告的检测记录；不代表该片段专属于每条记录。"] if any(item.field == "original_text" for item in request.filters) else []) + candidate_notes + detail_note}


@app.post("/api/export")
def export_records(request: QueryRequest):
    require_database()

    def prepare(output):
        with session_scope() as session:
            context = QueryReadContext(session)
            statement, columns = build_query(session, request, context=context)
            write_records(output, session, statement, columns, context.projected, decorated_records)

    return csv_download(prepare)


@app.post("/api/export/comparison")
def export_comparison(request: ComparisonExport):
    try:
        workbook = comparison_workbook(request)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return Response(content=workbook, media_type=WORKBOOK_MIME,
                    headers={"Content-Disposition": "attachment; filename=sample-comparison.xlsx"})


@app.get("/api/records/{record_id}/related")
def related_records(record_id: str):
    require_database()
    with session_scope() as session:
        record = session.get(Record, record_id)
        saved = corrections.read_changes(session,[record_id])[record_id]
        if record is None or corrections.HIDDEN in saved:
            raise HTTPException(404, "未找到检测记录。")
        def current(key):
            return saved[key].value if key in saved else getattr(record,key)
        if not current('sample_no'):
            return {"items": [], "total": 0, "message": "缺少样品编号，无法可靠关联其他报告。"}
        with_edits = corrections.installed(session)
        predicates = [corrections.not_hidden()] if with_edits else []
        matched = [key for key in ('sample_no','well','stratum') if current(key)]
        for key in matched:
            original = getattr(Record,key) == current(key)
            predicates.append(corrections.corrected_predicate(key,'eq',current(key),original,False)
                              if with_edits else original)
        record_ids = list(session.scalars(select(Record.id).join(Report, Report.id == Record.report_id).where(*predicates).order_by(Report.created_at, Record.id)))
        items = corrections.overlay(decorated_records(session,record_ids),corrections.read_changes(session,record_ids))
        for data in items:
            data["association"] = {"status": "candidate", "message": "编号与已知井层信息一致，属于待核对的关联候选；请结合深度及各报告来源确认。",
                                   "matched_on": matched,
                                   "depth_to_check": {"reference": current('depth'), "candidate": data['depth']}}
        return {"items": items, "total": len(items), "association_status": "candidate",
                "message": "这些记录保留各自报告来源，关联结果是候选关系，尚未合并或认定为同一样品。"}


static_dir = ROOT / "static"
static_dir.mkdir(exist_ok=True)
app.mount("/static", StaticFiles(directory=static_dir), name="static")


@app.get("/")
@app.get("/reports")
@app.get("/query")
@app.get("/details")
def index():
    path = static_dir / "index.html"
    if not path.exists():
        return JSONResponse({"message": "前端文件尚未就绪。", "health": "/api/health"}, status_code=503)
    return FileResponse(path)
