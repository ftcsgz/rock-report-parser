"""CSV downloads with a bounded working set and a consistent database snapshot."""
from __future__ import annotations

import csv
import io
import json
from tempfile import SpooledTemporaryFile

from fastapi.responses import StreamingResponse

from app import record_corrections as corrections
from app.field_catalog import query_values
from app.field_quality import decorate_projection
from app.query_visibility import hide_record_fields

BATCH_SIZE = 128
SPOOL_BYTES = 2 * 1024 * 1024


def csv_cell(value):
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    text = str(value)
    if isinstance(value, str) and text.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def _row(record, columns, changes):
    data = hide_record_fields(record)

    def value(column):
        key = column['key']
        raw = data['values'].get(key)
        change = changes.get(key)
        if change and change.metadata_snapshot['kind'] == 'number':
            return raw  # Validated decimal literal, including negative numbers.
        return csv_cell(raw)

    return [csv_cell(data.get("file_name")), csv_cell(data.get("report_type")), csv_cell(data["id"]),
            *(value(c) for c in columns), csv_cell(data.get('field_quality', {}))]


def write_records(output, session, statement, columns, projected, load_records):
    """The query already includes a unique ID tie-breaker. Do not retain all IDs."""
    text = io.TextIOWrapper(output, encoding="utf-8-sig", newline="")
    try:
        writer = csv.writer(text)
        headers = [c["label"] + (f" ({c['unit']})" if c.get("unit") else "") for c in columns]
        writer.writerow(["报告文件", "报告类型", "记录ID", *map(csv_cell, headers), "非可靠数值的原文与质量（JSON）"])
        offset = 0
        while True:
            ids = list(session.scalars(statement.limit(BATCH_SIZE).offset(offset)))
            if not ids:
                break
            batch = load_records(session, ids)
            if projected:
                batch = decorate_projection(session, batch, columns)
            else:
                batch = [query_values(record, columns) for record in batch]
            saved = corrections.read_changes(session, ids)
            for record in corrections.overlay(batch, saved, columns):
                writer.writerow(_row(record, columns, saved.get(record["id"], {})))
            if len(ids) < BATCH_SIZE:
                break
            offset += len(ids)
    finally:
        text.detach()


class CsvDownload(StreamingResponse):
    """Finish queries before sending headers. On disconnect always release the file."""
    def __init__(self, output):
        self.output = output
        size = output.tell()
        output.seek(0)
        super().__init__(iter(lambda: output.read(64 * 1024), b""), media_type="text/csv; charset=utf-8",
                         headers={"Content-Disposition": "attachment; filename=rock-report-query.csv",
                                  "Content-Length": str(size), "Cache-Control": "no-store"})

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.output.close()


def csv_download(prepare):
    output = SpooledTemporaryFile(max_size=SPOOL_BYTES, mode="w+b")
    try:
        prepare(output)
        return CsvDownload(output)
    except BaseException:
        output.close()
        raise
