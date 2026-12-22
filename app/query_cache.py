"""Bounded, copy-on-read catalogue cache keyed by a verified data snapshot."""
from __future__ import annotations

from collections import OrderedDict
import copy
import hashlib
import json
import threading

from sqlalchemy import select

from app.models import AppMeta, Report

_catalogues = OrderedDict()
_lock = threading.RLock()
_MAX_CATALOGUES = 32


def dataset_snapshot(session, *, projected=True):
    """Call after ensure_projection; membership also catches empty report deletion."""
    if projected:
        signature = session.scalar(select(AppMeta.value).where(AppMeta.key == 'field_quality_signature'))
    else:
        # Older DB layouts have no projection marker to trust. Still publish a
        # truthful version, but the caller must not share a catalogue cache.
        from app.field_quality import signature as raw_signature
        signature = raw_signature(session)
    # Only changes to query-relevant report metadata invalidate the catalogue.
    members = tuple(session.execute(select(Report.id, Report.report_type,
                                           Report.record_count, Report.status)
                                    .order_by(Report.id)).all())
    source = json.dumps(['query-read-v4-visible-fields', signature, [list(row) for row in members]],
                        ensure_ascii=False, default=str, separators=(',', ':'))
    version = hashlib.sha256(source.encode('utf8')).hexdigest()
    bind = session.get_bind()
    url = getattr(bind, 'engine', bind).url
    database = (url.drivername, url.host, url.port, url.database)
    return database, version, members


def get_catalogue(key):
    with _lock:
        value = _catalogues.get(key)
        if value is None:
            return None
        _catalogues.move_to_end(key)
        return copy.deepcopy(value)


def put_catalogue(key, catalog):
    value = copy.deepcopy(catalog)
    with _lock:
        _catalogues[key] = value
        _catalogues.move_to_end(key)
        while len(_catalogues) > _MAX_CATALOGUES:
            _catalogues.popitem(last=False)


def clear_catalogues():
    """Maintenance/testing helper; correctness does not depend on process invalidation."""
    with _lock:
        _catalogues.clear()
