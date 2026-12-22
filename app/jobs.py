"""持久任务与有界后台线程。仅成功完成验证后的解析结果进入事务。"""
from __future__ import annotations

import hashlib
import copy
import json
import logging
import math
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from sqlalchemy import delete, select
from app.config import DATA_DIR
from app.db import check_database, get_engine, session_scope
from app.models import Asset, Detail, FieldDefinition, FieldValue, Issue, Record, RecordCorrection, Report, Source, Task
from app.record_corrections import installed as has_record_corrections, validate_reparse

logger = logging.getLogger("rock_report.jobs")
executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="report-parser")
_scheduled: set[str] = set()
_queue_lock = threading.RLock()
_persist_lock = threading.RLock()
_recovered = False
_worker_connection = None
_poller_started = False
_poller_thread = None
_shutdown_requested = threading.Event()


class QueueStopping(RuntimeError):
    pass


def prepare_workers():
    """A new explicit application lifespan may restart previously drained workers."""
    global executor, _recovered, _poller_started, _poller_thread
    with _queue_lock:
        if _shutdown_requested.is_set():
            executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="report-parser")
            _scheduled.clear()
            _recovered, _poller_started, _poller_thread = False, False, None
            _shutdown_requested.clear()


def begin_shutdown():
    """Stop claiming queued work; an already running parser finishes its transaction."""
    with _queue_lock:
        _shutdown_requested.set()


def shutdown_workers():
    global _worker_connection, _poller_thread
    begin_shutdown()
    poller = _poller_thread
    if poller is not None and poller is not threading.current_thread():
        poller.join()
    executor.shutdown(wait=True, cancel_futures=True)
    with _queue_lock:
        _scheduled.clear()
        connection, _worker_connection = _worker_connection, None
        _poller_thread = None
        if connection is not None:
            try:
                database = get_engine().url.database
                lock_name = "rock_report_worker_" + hashlib.sha256(database.encode()).hexdigest()[:40]
                connection.exec_driver_sql("SELECT RELEASE_LOCK(%s)", (lock_name,))
            except Exception:
                connection.invalidate()
            finally:
                connection.close()


def acquire_worker_ownership() -> bool:
    """MySQL 连接级锁防止双启动/热重载把活任务误判为重启遗留。"""
    global _worker_connection
    if _shutdown_requested.is_set():
        return False
    if _worker_connection is not None:
        try:
            _worker_connection.exec_driver_sql("SELECT 1")
            return True
        except Exception:
            _worker_connection.close()
            _worker_connection = None
    connection = get_engine().connect()
    database = get_engine().url.database
    lock_name = "rock_report_worker_" + hashlib.sha256(database.encode()).hexdigest()[:40]
    acquired = connection.exec_driver_sql("SELECT GET_LOCK(%s, 0)", (lock_name,)).scalar()
    if acquired != 1:
        connection.close()
        return False
    _worker_connection = connection
    return True


def interrupt_stale_tasks(session, tasks):
    for task in tasks:
        task.status, task.stage = "interrupted", "服务重启导致中断"
        task.error = "上次处理被服务重启中断，请点击重新解析。此前已保存的结果仍保留。"
        report = session.get(Report, task.report_id)
        report.status, report.error = "interrupted", task.error


def poll_queue():
    """锁拥有者从持久队列取任务，其他请求进程只需入队。"""
    while not _shutdown_requested.is_set():
        try:
            with _queue_lock:
                if not acquire_worker_ownership():
                    return
            with session_scope() as session:
                queued = list(session.scalars(select(Task.id).where(Task.status == "queued").order_by(Task.created_at)))
            for task_id in queued:
                schedule(task_id)
        except Exception:
            logger.error("Persistent task queue check failed; will retry without exposing configuration.")
        _shutdown_requested.wait(2)


def identifier() -> str:
    return str(uuid.uuid4())


def as_text(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def finite_number(value) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def numeric_parts(field: dict) -> tuple[float | None, float | None, float | None]:
    value = field.get("value")
    if field.get("value_type") in ("range", "interval"):
        if isinstance(value, dict):
            lo, hi = value.get("min", value.get("lower")), value.get("max", value.get("upper"))
        elif isinstance(value, (list, tuple)) and len(value) == 2:
            lo, hi = value
        else:
            return None, None, None
        return None, finite_number(lo), finite_number(hi)
    if field.get("value_type") in ("number", "numeric", "integer", "float"):
        return finite_number(value), None, None
    return None, None, None


def infer_depth(depth) -> dict:
    raw = as_text(depth) or ""
    match = re.fullmatch(r"\s*([+-]?\d+(?:\.\d+)?)\s*(?:[～~—–至-]\s*([+-]?\d+(?:\.\d+)?))?\s*(?:m|米)?\s*", raw)
    value = raw
    kind = "text"
    if match:
        if match.group(2):
            value, kind = {"min": float(match.group(1)), "max": float(match.group(2))}, "range"
        else:
            value, kind = float(match.group(1)), "number"
    return {"key": "depth", "label": "深度", "raw_name": "深度", "raw_value": raw,
            "value": value, "value_type": kind, "unit": "m" if raw.endswith(('m','米')) else None, "method": "rule"}


def store_field(session, record_id: str, field: dict, detail_id: str | None = None) -> None:
    key = str(field.get("key") or "field_" + hashlib.sha256(str(field.get("label", "未命名")).encode()).hexdigest()[:16])[:120]
    value_type = str(field.get("value_type") or "text")[:24]
    definition = session.get(FieldDefinition, key)
    if definition is None:
        definition = FieldDefinition(key=key, label=str(field.get("label") or field.get("raw_name") or key)[:255],
                                     value_type=value_type, unit=as_text(field.get("unit")))
        session.add(definition)
        session.flush()
    elif definition.value_type in ("null", "text") and value_type in ("number", "range"):
        definition.value_type = value_type
    number, low, high = numeric_parts(field)
    value = FieldValue(record_id=record_id, detail_id=detail_id, field_key=key,
                       raw_name=as_text(field.get("raw_name")), raw_value=as_text(field.get("raw_value")),
                       text_value=as_text(field.get("value")), numeric_value=number, range_min=low, range_max=high,
                       value_type=value_type, unit=as_text(field.get("unit")), source_id=field.get("source_id"),
                       method=str(field.get("method", "rule"))[:80], review_required=bool(field.get("review_required", False)))
    session.add(value)
    return value


def persist_result(report_id: str, task_id: str, result: dict) -> None:
    """结果替换在同一事务中完成，失败时保留此前可用的结果。"""
    document = copy.deepcopy(result.get("document") or {})
    document['content_groups'] = copy.deepcopy(result.get('content_groups') or document.get('content_groups') or [])
    if not document.get("blocks"):
        raise ValueError("未读取到任何真实来源块，不能将空结果标记为成功。")
    with session_scope() as session:
        report = session.get(Report, report_id, with_for_update=True)
        corrections = list(session.scalars(select(RecordCorrection).where(
            RecordCorrection.report_id == report_id))) if has_record_corrections(session) else []
        record_ids = select(Record.id).where(Record.report_id == report_id)
        session.execute(delete(FieldValue).where(FieldValue.record_id.in_(record_ids)))
        session.execute(delete(Detail).where(Detail.record_id.in_(record_ids)))
        session.execute(delete(Record).where(Record.report_id == report_id))
        for model in (Asset, Source, Issue):
            session.execute(delete(model).where(model.report_id == report_id))
        local_to_db = {}
        for index, original_payload in enumerate(result.get('records') or []):
            key = str(original_payload.get('id', f'record-{index + 1}'))[:128]
            local_to_db[key] = str(uuid.uuid5(uuid.UUID(report_id), key))
        def map_groups(groups):
            mapped = copy.deepcopy(groups or [])
            for group in mapped:
                if group.get('record_id') in local_to_db:group['record_id'] = local_to_db[group['record_id']]
            return mapped
        for index, payload in enumerate(result.get("records", [])):
            payload = copy.deepcopy(payload)
            payload['content_groups'] = map_groups(payload.get('content_groups'))
            local_id = str(payload.get("id", f"record-{index + 1}"))[:128]
            record_id = str(uuid.uuid5(uuid.UUID(report_id), local_id))
            local_to_db[local_id] = record_id
            record = Record(id=record_id, report_id=report_id, local_id=local_id,
                            sample_no=as_text(payload.get("sample_no")), well=as_text(payload.get("well")),
                            stratum=as_text(payload.get("stratum")), depth=as_text(payload.get("depth")),
                            testing_no=as_text(payload.get("testing_no")), record_type=as_text(payload.get("record_type")), payload=payload)
            session.add(record)
            session.flush()
            fields = payload.get("fields") or []
            for field in fields:
                store_field(session, record_id, field)
            if record.depth and not any(field.get("key") == "depth" for field in fields):
                store_field(session, record_id, infer_depth(record.depth))
            for detail_index, detail_payload in enumerate(payload.get("details") or []):
                detail_local_id = str(detail_payload.get("id", detail_index))[:128]
                detail_id = str(uuid.uuid5(uuid.UUID(record_id), detail_local_id))
                session.add(Detail(id=detail_id, record_id=record_id, local_id=detail_local_id,
                                   label=as_text(detail_payload.get("label")), payload=detail_payload))
                session.flush()
                for field in detail_payload.get("fields") or []:
                    store_field(session, record_id, field, detail_id)
        source_ids = set()
        for index, block in enumerate(document.get("blocks") or []):
            source_id = str(block.get("id", f"block-{index + 1}"))[:128]
            if source_id not in source_ids:
                session.add(Source(report_id=report_id, id=source_id, kind=str(block.get("kind", "text"))[:40],
                                   text=as_text(block.get("text")), payload=block))
                source_ids.add(source_id)
        for index, payload in enumerate(result.get("assets") or []):
            asset_id = str(payload.get("id", f"asset-{index + 1}"))[:128]
            copied = dict(payload)
            copied["record_ids"] = [local_to_db[key] for key in payload.get("record_ids", []) if key in local_to_db]
            session.add(Asset(report_id=report_id, id=asset_id, kind=str(payload.get("kind", "image"))[:40],
                              stored_path=as_text(payload.get("path")), caption=as_text(payload.get("caption")),
                              source_id=payload.get("source_id"), payload=copied))
        for payload in result.get("issues") or []:
            session.add(Issue(report_id=report_id, code=str(payload.get("code", "review"))[:100],
                              message=as_text(payload.get("message")), source_id=payload.get("source_id"),
                              record_id=local_to_db.get(payload.get("record_id")), payload=payload))
        document['content_groups'] = map_groups(document.get('content_groups'))
        report.document = document
        report.summaries = result.get("summaries") or []
        report.report_type = as_text(result.get("report_type")) or "未分类"
        report.record_count = len(result.get("records") or [])
        report.asset_count = len(result.get("assets") or [])
        report.status = "partial" if result.get("status") == "partial" or not report.record_count else "success"
        report.error = None
        task = session.get(Task, task_id)
        task.status, task.stage = 'processing', "生成规范查询数据"
        task.error = None
        session.flush()
        validate_reparse(session, report, corrections)
        task.message = f"已保存 {report.record_count} 条检测记录、{report.asset_count} 个图像或图表。"

    # Raw commit precedes projection; the task is complete only when both exist.
    from app.field_quality import ensure_projection
    with session_scope() as session:
        if not ensure_projection(session):raise ValueError('规范查询表未初始化，请先运行项目数据库初始化。')
    with session_scope() as session:
        task=session.get(Task,task_id);report=session.get(Report,report_id)
        task.status,task.stage=report.status,'入库完成'


def set_stage(task_id: str, stage, message=None, *args, **kwargs):
    if isinstance(stage, dict):
        message = stage.get("message", message)
        stage = stage.get("stage", "正在解析")
    with session_scope() as session:
        task = session.get(Task, task_id)
        if task is not None:
            task.stage = str(stage)[:120]
            task.message = str(message) if message else None


def run_task(task_id: str):
    try:
        with _queue_lock:
            if _shutdown_requested.is_set():
                return
            with session_scope() as session:
                task = session.scalar(select(Task).where(Task.id == task_id).with_for_update())
                if not task or task.status != "queued":
                    return
                report = session.get(Report, task.report_id)
                report_id, stored_path = report.id, report.stored_path
                task.status, task.stage, report.status = "processing", "读取文件", "processing"
        from app.parsing import ReportParser
        output_dir = DATA_DIR / "parsed" / report_id / task_id
        output_dir.mkdir(parents=True, exist_ok=True)
        result = ReportParser().parse(Path(stored_path), output_dir, progress=lambda stage, message=None, *a, **kw: set_stage(task_id, stage, message))
        modules=['parsing/readers.py','parsing/extract.py','parsing/sections.py','parsing/fields.py','parsing/headings.py','field_units.py','field_quality.py','numeric_quality.py']
        revision=hashlib.sha256(b''.join((Path(__file__).parent/name).read_bytes() for name in modules)).hexdigest()
        result['document']['parser_run']={'task_id':task_id,'code_sha256':revision,'parsed_at':datetime.now().isoformat(),'entry_point':'ReportParser.parse'}
        if result.get("status") == "failed":
            raise ValueError("解析器未完成读取，请查看材料格式或重新上传。")
        set_stage(task_id, "保存数据库", "正在事务性保存字段、图片及真实来源。")
        # 读取可并行；短暂入库串行，防止新字段定义的并发创建争用。
        with _persist_lock:
            persist_result(report_id, task_id, result)
    except Exception as exc:
        # 不输出异常全文，避免驱动把连接信息混入日志；仅记录类型和任务 ID。
        logger.error("Task %s failed (%s)", task_id, type(exc).__name__)
        from app.db import safe_db_error
        error = safe_db_error(exc) if type(exc).__module__.startswith(("sqlalchemy", "pymysql")) else f"解析失败（{type(exc).__name__}）。请检查文件是否损坏、加密或需要格式转换；可重试。"
        if isinstance(exc, (ValueError, ImportError)):
            error = str(exc)[:600]
        try:
            with session_scope() as session:
                task = session.get(Task, task_id)
                if task:
                    task.status, task.stage, task.error = "failed", "处理失败", error
                    report = session.get(Report, task.report_id)
                    report.status, report.error = "failed", error
        except Exception:
            logger.error("Could not persist failure for task %s", task_id)
    finally:
        with _queue_lock:
            _scheduled.discard(task_id)


def schedule(task_id: str):
    with _queue_lock:
        if not _shutdown_requested.is_set() and task_id not in _scheduled:
            _scheduled.add(task_id)
            executor.submit(run_task, task_id)


def recover_tasks():
    global _recovered, _poller_started, _poller_thread
    with _queue_lock:
        if _shutdown_requested.is_set() or _recovered or not check_database()["connected"]:
            return
        if not acquire_worker_ownership():
            return
        with session_scope() as session:
            interrupt_stale_tasks(session, session.scalars(select(Task).where(Task.status == "processing")))
            queued = list(session.scalars(select(Task.id).where(Task.status == "queued")))
        _recovered = True
        for task_id in queued:
            schedule(task_id)
        if not _poller_started:
            _poller_started = True
            _poller_thread = threading.Thread(target=poll_queue, name="mysql-task-queue", daemon=True)
            _poller_thread.start()


def enqueue(report_id: str) -> tuple[str, bool]:
    recover_tasks()
    with _queue_lock:
        if _shutdown_requested.is_set():
            raise QueueStopping("网站正在退出，暂不接受新的解析任务。")
        with session_scope() as session:
            # Serialize enqueue with report deletion across worker processes.
            report = session.scalar(select(Report).where(Report.id == report_id).with_for_update())
            if report is None:
                raise LookupError("未找到该报告。")
            existing = session.scalar(select(Task).where(Task.report_id == report_id, Task.status.in_(["queued", "processing"])).order_by(Task.created_at.desc()))
            if existing:
                return existing.id, False
            task_id = identifier()
            session.add(Task(id=task_id, report_id=report_id, status="queued", stage="等待处理", message="任务已进入后台队列。"))
            report.status, report.error = "queued", None
        if _worker_connection is not None:
            schedule(task_id)
        return task_id, True
