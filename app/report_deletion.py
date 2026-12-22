"""Archive one idle report before removing its active database records.

Original uploads and parsed files stay on disk. Only the
active database rows are removed; no archive or retained file is mounted as a download.
"""
from __future__ import annotations

import base64
from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import uuid

from sqlalchemy import delete, select

from app.config import DATA_DIR
from app.db import session_scope
from app.field_quality import _lock as projection_lock
from app.models import (Asset, Detail, FieldDefinition,
                        FieldValue, Issue, IssueReview, QueryFieldValue,
                        Record, RecordCorrection, Report, Source, Task)
from app.record_corrections import installed as has_record_corrections


class ReportBusyError(RuntimeError):
    pass


class ArchiveError(RuntimeError):
    pass


def _encode(value):
    if isinstance(value, (datetime, date)):
        return {"__datetime__": value.isoformat()}
    if isinstance(value, Decimal):
        return {"__decimal__": str(value)}
    if isinstance(value, bytes):
        return {"__bytes__": base64.b64encode(value).decode("ascii")}
    raise TypeError(type(value).__name__)


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=_encode,
                      allow_nan=False, indent=2).encode("utf8")


def _write_new(path, contents):
    with path.open("xb") as target:
        target.write(contents)
        target.flush()
        os.fsync(target.fileno())


def _hash_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _no_links(path):
    # Windows junctions are directory reparse points, not always symlinks.
    for part in (path, *path.parents):
        if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
            raise ArchiveError("报告文件路径无法安全备份。")
        if part.exists() and getattr(part.lstat(), "st_file_attributes", 0) & 0x400:
            raise ArchiveError("报告文件路径无法安全备份。")


def _safe_path(path, roots):
    path = Path(path).absolute()
    _no_links(path)
    resolved = path.resolve()
    if not any(resolved.is_relative_to(root.resolve()) for root in roots):
        raise ArchiveError("报告文件不在可备份的数据目录。")
    return resolved


def _tree_files(directory):
    """Walk only a checked tree, rejecting links and special files."""
    _no_links(directory)
    if not directory.exists():
        return
    if not directory.is_dir():
        raise ArchiveError("报告文件目录无法备份。")
    for child in sorted(directory.iterdir()):
        _no_links(child)
        mode = child.stat().st_mode
        if stat.S_ISDIR(mode):
            yield from _tree_files(child)
        elif stat.S_ISREG(mode):
            yield child
        else:
            raise ArchiveError("报告包含无法备份的文件。")


def _archive_report(report, tables):
    """Make a verified, private recovery copy; failure leaves the DB intact."""
    data_root = DATA_DIR.absolute()
    _no_links(data_root)
    upload_root, parsed_root = data_root / "uploads", data_root / "parsed"
    archive_root = data_root / "deleted_reports"
    _no_links(archive_root)
    archive_root.mkdir(parents=True, exist_ok=True)
    report_name = str(uuid.UUID(report.id))
    archive = archive_root / (report_name + "-" + uuid.uuid4().hex)
    archive.mkdir(exist_ok=False)
    manifest = {"version": 1, "report_id": report.id, "file_hash": report.file_hash,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "phase": "backup_before_database_delete",
                "scope": "database rows and present managed files; missing files are recorded, not recreated",
                "retained_original_files": True, "files": []}
    paths = {}

    def add_file(path, role):
        checked = _safe_path(path, (upload_root, parsed_root))
        relative = checked.relative_to(data_root.resolve()).as_posix()
        if not checked.exists():
            manifest["files"].append({"source": relative, "role": role, "state": "missing"})
            return
        if not checked.is_file():
            raise ArchiveError("报告文件无法备份。")
        entry = paths.setdefault(relative, {"source": checked, "roles": []})
        if role not in entry["roles"]:
            entry["roles"].append(role)

    if report.stored_path:
        add_file(report.stored_path, "original")
    else:
        manifest["files"].append({"source": None, "role": "original", "state": "missing"})
    parsed = _safe_path(parsed_root / report_name, (parsed_root,))
    for path in _tree_files(parsed):
        add_file(path, "parsed")
    for asset in tables[Asset.__tablename__]:
        if asset["stored_path"]:
            add_file(asset["stored_path"], "asset")

    for relative, entry in paths.items():
        source = entry["source"]
        digest = _hash_file(source)
        destination = archive / "files" / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        if _hash_file(destination) != digest or _hash_file(source) != digest:
            raise ArchiveError("报告文件在备份时发生变化，请稍后重试。")
        manifest["files"].append({"source": relative,
                                  "backup": destination.relative_to(archive).as_posix(),
                                  "roles": entry["roles"], "state": "copied",
                                  "bytes": destination.stat().st_size, "sha256": digest})

    payload = _json_bytes({"version": 1, "report_id": report.id, "tables": tables})
    _write_new(archive / "database.json", payload)
    database_digest = hashlib.sha256(payload).hexdigest()
    if _hash_file(archive / "database.json") != database_digest:
        raise ArchiveError("报告数据备份校验未通过。")
    manifest["database"] = {"file": "database.json", "sha256": database_digest,
                            "rows": {name: len(rows) for name, rows in tables.items()}}
    _write_new(archive / "manifest.json", _json_bytes(manifest))
    return archive


def _snapshot_rows(session, model, condition, *, lock=True):
    statement = select(model.__table__).where(condition).order_by(*model.__table__.primary_key.columns)
    if lock:
        statement = statement.with_for_update()
    return [dict(row) for row in session.execute(statement).mappings()]


def _delete_locked_report(session, report):
    """Called with the parent-row and projection locks held through commit."""
    if report.status in {"queued", "processing"}:
        raise ReportBusyError("报告正在处理，请等待任务结束后再删除。")
    if session.scalar(select(Task.id).where(Task.report_id == report.id,
                                           Task.status.in_(("queued", "processing"))).limit(1)):
        raise ReportBusyError("报告正在处理，请等待任务结束后再删除。")
    records = _snapshot_rows(session, Record, Record.report_id == report.id)
    record_ids = [row["id"] for row in records]
    conditions = {Record: Record.report_id == report.id,
                  Detail: Detail.record_id.in_(record_ids),
                  FieldValue: FieldValue.record_id.in_(record_ids),
                  QueryFieldValue: QueryFieldValue.record_id.in_(record_ids)}
    for model in (Task, Asset, Source, Issue, IssueReview):
        conditions[model] = model.report_id == report.id
    if has_record_corrections(session):
        conditions[RecordCorrection] = RecordCorrection.report_id == report.id
    tables = {Report.__tablename__: [{column.name: getattr(report, column.name)
                                     for column in Report.__table__.columns}],
              Record.__tablename__: records}
    for model, condition in conditions.items():
        if model is not Record:
            tables[model.__tablename__] = _snapshot_rows(session, model, condition)
    field_keys = {row["field_key"] for row in tables[FieldValue.__tablename__]}
    tables[FieldDefinition.__tablename__] = _snapshot_rows(
        session, FieldDefinition, FieldDefinition.key.in_(field_keys), lock=False)
    try:
        _archive_report(report, tables)
    except (OSError, ValueError, TypeError) as exc:
        # Do not expose paths, driver errors, or document contents in HTTP.
        raise ArchiveError("报告备份未完成，未执行删除，请稍后重试。") from exc

    for model in (QueryFieldValue, IssueReview, Issue, FieldValue,
                  Detail, Record, Asset, Source, Task):
        session.execute(delete(model).where(conditions[model]))
    if RecordCorrection in conditions:
        session.execute(delete(RecordCorrection).where(conditions[RecordCorrection]))
    session.delete(report)


def delete_report(report_id):
    """The parent-row lock also serializes enqueue/review against deletion."""
    with session_scope() as session:
        report = session.scalar(select(Report).where(Report.id == report_id).with_for_update())
        if report is None:
            raise LookupError("未找到该报告，可能已经删除。")
        # Acquire before taking child locks: a simultaneous projection rebuild
        # must not hold this lock while waiting for our child-row locks.
        with projection_lock:
            _delete_locked_report(session, report)
            session.commit()
    # Invalidate only after commit. The catalogue's membership key also makes
    # other processes observe deletion without borrowing old cached statistics.
    from app.catalog_stats import invalidate_statistics
    invalidate_statistics()
    return {"deleted": True, "report_id": report_id, "message": "报告已删除，可以重新上传。"}
