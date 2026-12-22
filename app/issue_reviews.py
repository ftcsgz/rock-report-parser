"""保留解析问题和原文确认记录，公开解析状态独立统一为三种。"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict

from sqlalchemy import select

from app.models import Issue, IssueReview, Record, Report, Source

RETIRED_CODES = {"generic_extraction_review"}
NOTICE_CODES = {"incomplete_composition"}
CONFIRMABLE_CODES = {
    "incomplete_composition", "description_difference", "metadata_difference",
    "reversed_range", "ambiguous_number", "unexplained_subrow",
}
COMPLETED_STATUSES = {"success", "partial", "completed"}


def _digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _record_identity(record):
    if record is None:
        return None
    payload = record.payload or {}
    return {name: getattr(record, name) for name in
            ("local_id", "sample_no", "well", "stratum", "depth", "testing_no", "record_type")} | {
                name: payload.get(name) for name in
                ("entity_kind", "sample_group", "member_sample_nos", "instance_source_ids", "source_ids")}


def issue_fingerprint(report, issue, source, record):
    """不依赖自增Issue ID；任何原文、问题内容或实际归属变化都使旧确认失效。"""
    payload = dict(issue.payload or {})
    # Issue.payload may contain the parser's local record ID. Use the current
    # persisted record identity instead of a database row or incidental ID.
    payload.pop("record_id", None)
    scope = {"kind": "report"} if not issue.record_id else {
        "kind": "record", "identity": _record_identity(record),
        "unresolved_id": issue.record_id if record is None else None,
    }
    return _digest({"version": 1, "file_hash": report.file_hash,
                    "source_id": issue.source_id,
                    "source": None if source is None else {
                        "kind": source.kind, "text": source.text, "payload": source.payload},
                    "scope": scope, "code": issue.code, "message": issue.message, "payload": payload})


def _iso(value):
    return value.isoformat(timespec="seconds") + "Z" if value else None


def issue_json(report, issue, source=None, record=None, history=()):
    fingerprint = issue_fingerprint(report, issue, source, record)
    history = [event for event in history if event.fingerprint == fingerprint]
    latest = history[-1] if history else None
    source_available = source is not None and bool((source.text or "").strip())
    can_confirm = (report.status in COMPLETED_STATUSES and issue.code in CONFIRMABLE_CODES and source_available
                   and (not issue.record_id or record is not None))
    return dict(issue.payload or {}, id=issue.id, code=issue.code, message=issue.message,
                record_id=issue.record_id, source_id=issue.source_id, fingerprint=fingerprint,
                category="notice" if issue.code in NOTICE_CODES else "review",
                can_confirm=bool(can_confirm), source_available=bool(source_available),
                source_location=(source.payload or {}).get("location", {}) if source else {},
                sample_no=record.sample_no if record else None,
                testing_no=record.testing_no if record else None,
                review={"decision": latest.decision if latest else "pending",
                        "updated_at": _iso(latest.created_at) if latest else None,
                        "history": [{"decision": event.decision, "updated_at": _iso(event.created_at)}
                                    for event in history]})


def parse_summary(issues):
    result = {"notice_count": 0, "pending_count": 0, "acknowledged_count": 0, "total": len(issues)}
    for item in issues:
        if item["review"]["decision"] == "original_confirmed":
            result["acknowledged_count"] += 1
        elif item["category"] == "notice":
            result["notice_count"] += 1
        else:
            result["pending_count"] += 1
    return result


def display_status(status, summary):
    """问题数量只保留为后台记录，不再改变任务的公开完成状态。"""
    if status in COMPLETED_STATUSES:
        return "success"
    if status == "processing":
        return "processing"
    return "uploaded"


def issue_views(session, reports):
    """批量只读当前问题所需的来源和身份；不加载整份报告document。"""
    report_map = {report.id: report for report in reports}
    result = {report_id: [] for report_id in report_map}
    if not report_map:
        return result
    issues = list(session.scalars(select(Issue).where(Issue.report_id.in_(report_map))
                                 .order_by(Issue.id)))
    issues = [issue for issue in issues if issue.code not in RETIRED_CODES]
    if not issues:
        return result
    source_ids = {issue.source_id for issue in issues if issue.source_id}
    sources = {(source.report_id, source.id): source for source in session.scalars(
        select(Source).where(Source.report_id.in_(report_map), Source.id.in_(source_ids)))} if source_ids else {}
    record_ids = {issue.record_id for issue in issues if issue.record_id}
    records = {record.id: record for record in session.scalars(
        select(Record).where(Record.report_id.in_(report_map), Record.id.in_(record_ids)))} if record_ids else {}
    histories = defaultdict(list)
    for event in session.scalars(select(IssueReview).where(IssueReview.report_id.in_(report_map))
                                 .order_by(IssueReview.id)):
        histories[(event.report_id, event.fingerprint)].append(event)
    for issue in issues:
        report = report_map[issue.report_id]
        source = sources.get((issue.report_id, issue.source_id))
        record = records.get(issue.record_id)
        if record is not None and record.report_id != issue.report_id:
            record = None
        fingerprint = issue_fingerprint(report, issue, source, record)
        result[issue.report_id].append(issue_json(report, issue, source, record,
                                                 histories[(issue.report_id, fingerprint)]))
    return result


def report_parse_state(report, issues):
    summary = parse_summary(issues)
    return {"parse_summary": summary, "display_status": display_status(report.status, summary)}


def set_issue_review(session, report_id, issue_id, fingerprint, decision):
    if decision not in {"original_confirmed", "pending"}:
        raise ValueError("不支持的解析检查核对决定。")
    # Serialize manual actions for this report, including two tabs changing a
    # decision at once. No Issue, Report or field value is rewritten.
    report = session.scalar(select(Report).where(Report.id == report_id).with_for_update()
                            .execution_options(populate_existing=True))
    issue = session.scalar(select(Issue).where(Issue.id == issue_id, Issue.report_id == report_id))
    if report is None or issue is None or issue.code in RETIRED_CODES:
        raise KeyError("未找到当前解析检查项，请刷新报告。")
    if report.status not in COMPLETED_STATUSES:
        raise LookupError("报告当前尚未完成解析，请等待解析完成后再核对。")
    issues = issue_views(session, [report])[report_id]
    item = next(item for item in issues if item["id"] == issue_id)
    if item["fingerprint"] != fingerprint:
        raise LookupError("原文或样品归属已变化，请刷新并重新核对。")
    if decision == "original_confirmed" and not item["can_confirm"]:
        raise ValueError("此问题不能通过确认原文直接解除，请核对解析或归属。")
    if decision != item["review"]["decision"]:
        source = session.get(Source, {"report_id": report_id, "id": issue.source_id}) if issue.source_id else None
        record = session.get(Record, issue.record_id) if issue.record_id else None
        if record is not None and record.report_id != report_id:
            record = None
        snapshot = {key: item[key] for key in
                    ("code", "message", "source_id", "record_id", "sample_no", "testing_no", "source_location")}
        snapshot.update(file_hash=report.file_hash, source_text=source.text if source else None,
                        source_payload_hash=_digest(source.payload) if source else None,
                        record_identity=_record_identity(record))
        session.add(IssueReview(report_id=report_id, issue_id=issue_id, fingerprint=fingerprint,
                                decision=decision, snapshot=snapshot))
        session.flush()
    return report, issue_views(session, [report])[report_id]
