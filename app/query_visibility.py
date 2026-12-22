"""Limit verified field exclusions to the local collection that owns them."""
import json
import re
from uuid import UUID

from sqlalchemy import and_, or_, true

from app.config import DATA_DIR


def load_exclusions(path):
    """An installation without local exceptions has no hidden fields."""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError
        result = {}
        for report, keys in data.items():
            if (str(UUID(report)) != report or not isinstance(keys, list) or not keys
                    or not all(isinstance(k, str) and re.fullmatch(r"[a-zA-Z0-9_]+", k) for k in keys)):
                raise ValueError
            result[report] = frozenset(keys)
        return result
    except (ValueError, OSError) as exc:
        raise RuntimeError("本机查询排除清单无效，请检查 data/query-hidden-fields.json。") from exc


_REPORT_FIELDS = load_exclusions(DATA_DIR / "query-hidden-fields.json")


def hidden_keys(report_id):
    return _REPORT_FIELDS.get(report_id, frozenset())


def visible_field(report_id_column, field_key_column):
    if not _REPORT_FIELDS:
        return true()
    return and_(*(or_(report_id_column != report_id, field_key_column.not_in(keys))
                  for report_id, keys in _REPORT_FIELDS.items()))


def hide_record_fields(record):
    """Filter a response copy, including nested repeated tests and their value maps."""
    keys = hidden_keys(record.get('report_id'))
    if not keys:
        return record
    result = dict(record)
    for name in ('values', 'raw_values', 'field_quality', 'display_values', 'manual_corrections'):
        if isinstance(record.get(name), dict):
            result[name] = {key: value for key, value in record[name].items() if key not in keys}
    if 'fields' in record:
        result['fields'] = [field for field in record['fields'] if field.get('key') not in keys]
    if 'details' in record:
        result['details'] = [dict(detail, fields=[field for field in detail.get('fields', [])
                                                  if field.get('key') not in keys])
                             for detail in record['details']]
    if 'content_groups' in record:
        result['content_groups'] = [
            dict(group, field_refs=[ref for ref in group['field_refs'] if ref.get('key') not in keys])
            if group.get('field_refs') else group for group in record['content_groups']
        ]
    return result
