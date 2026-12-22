"""MySQL 业务表：规范化字段供 SQL 检索，JSON 保留完整证据。"""
from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, JSON, Numeric, String, Text
from sqlalchemy.orm import declarative_base

Base = declarative_base()


def _utc_now():
    """Keep the established naive UTC representation of MySQL DATETIME."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class AppMeta(Base):
    __tablename__ = "app_meta"
    key = Column(String(80), primary_key=True)
    value = Column(Text, nullable=False)


class Report(Base):
    __tablename__ = "reports"
    id = Column(String(36), primary_key=True)
    file_name = Column(String(255), nullable=False)
    file_hash = Column(String(64), nullable=False, unique=True)
    format = Column(String(16), nullable=False)
    stored_path = Column(Text, nullable=False)
    report_type = Column(String(255), default="待识别", nullable=False)
    status = Column(String(24), default="uploaded", nullable=False, index=True)
    record_count = Column(Integer, default=0, nullable=False)
    asset_count = Column(Integer, default=0, nullable=False)
    error = Column(Text)
    document = Column(JSON)
    summaries = Column(JSON)
    created_at = Column(DateTime, default=_utc_now, nullable=False)
    updated_at = Column(DateTime, default=_utc_now, onupdate=_utc_now, nullable=False)


class Task(Base):
    __tablename__ = "tasks"
    id = Column(String(36), primary_key=True)
    report_id = Column(String(36), ForeignKey("reports.id"), nullable=False, index=True)
    status = Column(String(24), default="queued", nullable=False, index=True)
    stage = Column(String(120), default="等待处理", nullable=False)
    message = Column(Text)
    error = Column(Text)
    created_at = Column(DateTime, default=_utc_now, nullable=False)
    updated_at = Column(DateTime, default=_utc_now, onupdate=_utc_now, nullable=False)


class Record(Base):
    __tablename__ = "records"
    id = Column(String(36), primary_key=True)
    report_id = Column(String(36), ForeignKey("reports.id"), nullable=False, index=True)
    local_id = Column(String(128), nullable=False)
    sample_no = Column(String(255), index=True)
    well = Column(String(255), index=True)
    stratum = Column(String(255), index=True)
    depth = Column(Text)
    testing_no = Column(String(255), index=True)
    record_type = Column(String(255), index=True)
    payload = Column(JSON, nullable=False)
    __table_args__ = (Index("ix_records_sample_context", "sample_no", "well", "stratum"),)


class FieldDefinition(Base):
    __tablename__ = "field_definitions"
    key = Column(String(120), primary_key=True)
    label = Column(String(255), nullable=False)
    value_type = Column(String(24), nullable=False)
    unit = Column(String(80))


class RecordCorrection(Base):
    """Manual query-layer overrides. Parser rows and original evidence stay intact."""
    __tablename__ = "record_corrections"
    record_id = Column(String(36), primary_key=True)
    field_key = Column(String(120), primary_key=True)
    report_id = Column(String(36), ForeignKey("reports.id"), nullable=False, index=True)
    revision = Column(String(36), nullable=False)
    record_fingerprint = Column(String(64), nullable=False)
    metadata_snapshot = Column(JSON, nullable=False)
    value = Column(JSON)
    text_value = Column(Text)
    low = Column(Numeric(65, 30))
    high = Column(Numeric(65, 30))


class QueryFieldValue(Base):
    """Rebuildable semantic projection; raw business tables remain untouched."""
    __tablename__ = "query_field_values_v2"
    id = Column(String(96), primary_key=True)
    origin_id = Column(Integer, nullable=False, index=True)
    record_id = Column(String(36), nullable=False, index=True)
    detail_id = Column(String(36), index=True)
    field_key = Column(String(120), nullable=False, index=True)
    legacy_key = Column(String(120), nullable=False, index=True)
    label = Column(String(255), nullable=False)
    unit = Column(String(80))
    text_value = Column(Text)
    numeric_value = Column(Float, index=True)
    range_min = Column(Float)
    range_max = Column(Float)
    value_type = Column(String(24), nullable=False)
    source_id = Column(String(128))
    field_status = Column(String(32), nullable=False)
    value_status = Column(String(32), nullable=False)
    group_name = Column(String(32), nullable=False)
    context = Column(String(255))
    evidence = Column(JSON, nullable=False)
    __table_args__ = (Index('ix_qfv2_lookup','field_key','record_id','numeric_value'),)


class Detail(Base):
    __tablename__ = "details"
    id = Column(String(36), primary_key=True)
    record_id = Column(String(36), ForeignKey("records.id"), nullable=False, index=True)
    local_id = Column(String(128))
    label = Column(Text)
    payload = Column(JSON, nullable=False)


class FieldValue(Base):
    __tablename__ = "field_values"
    id = Column(Integer, primary_key=True, autoincrement=True)
    record_id = Column(String(36), ForeignKey("records.id"), nullable=False, index=True)
    detail_id = Column(String(36), ForeignKey("details.id"), index=True)
    field_key = Column(String(120), ForeignKey("field_definitions.key"), nullable=False, index=True)
    raw_name = Column(Text)
    raw_value = Column(Text)
    text_value = Column(Text)
    numeric_value = Column(Float, index=True)
    range_min = Column(Float)
    range_max = Column(Float)
    value_type = Column(String(24), nullable=False)
    unit = Column(String(80))
    source_id = Column(String(128))
    method = Column(String(80))
    review_required = Column(Boolean, default=False, nullable=False)
    __table_args__ = (Index("ix_field_values_lookup", "field_key", "numeric_value", "record_id"),)


class Source(Base):
    __tablename__ = "sources"
    report_id = Column(String(36), ForeignKey("reports.id"), primary_key=True)
    id = Column(String(128), primary_key=True)
    kind = Column(String(40))
    text = Column(Text)
    payload = Column(JSON, nullable=False)


class Asset(Base):
    __tablename__ = "assets"
    report_id = Column(String(36), ForeignKey("reports.id"), primary_key=True)
    id = Column(String(128), primary_key=True)
    kind = Column(String(40), nullable=False)
    stored_path = Column(Text)
    caption = Column(Text)
    source_id = Column(String(128))
    payload = Column(JSON, nullable=False)

class Issue(Base):
    __tablename__ = "issues"
    id = Column(Integer, primary_key=True, autoincrement=True)
    report_id = Column(String(36), ForeignKey("reports.id"), nullable=False, index=True)
    code = Column(String(100))
    message = Column(Text)
    source_id = Column(String(128))
    record_id = Column(String(36))
    payload = Column(JSON, nullable=False)


class IssueReview(Base):
    """解析检查的独立人工留痕；原问题重解析替换后仍保留事件。"""
    __tablename__ = "issue_reviews"
    id = Column(Integer, primary_key=True, autoincrement=True)
    report_id = Column(String(36), ForeignKey("reports.id"), nullable=False, index=True)
    fingerprint = Column(String(64), nullable=False)
    issue_id = Column(Integer, nullable=False)
    decision = Column(String(24), nullable=False)
    snapshot = Column(JSON, nullable=False)
    created_at = Column(DateTime, default=_utc_now, nullable=False)
    __table_args__ = (Index("ix_issue_reviews_report_fingerprint", "report_id", "fingerprint"),)
