"""Материализованные результаты экранных видов в DuckDB проекта."""
from __future__ import annotations

import gzip
import hashlib
import json
from functools import lru_cache
from pathlib import Path

import portalocker

from . import well_filter
from .engine.core import snapshot_tables as snapshots

# Расчёты по снимку и настройкам. Текущая дата, внешние модели, Excel и файлы на сетевых дисках
# могут измениться независимо от ревизии проекта и сюда не входят.
MODULES = frozenset({
    'production', 'histograms', 'gas_accounting', 'elpro_compare', 'plan_fact', 'seasonal', 'seasonal_groups',
    'gdi', 'gdi_trend', 'response', 'research', 'gis', 'ggh', 'water', 'well_integrity', 'fund_hist',
})
# Ряды этих модулей имеют явные цвета и не используют справочник групп при расчёте.
WITHOUT_GROUPS = frozenset({'gdi', 'gdi_trend', 'ggh'})
MAX_ENTRIES = 128
MAX_VIEW_BYTES = 48 * 1024**2
MAX_BYTES = 128 * 1024**2


@lru_cache(maxsize=1)
def program_stamp():
    root = Path(__file__).parent
    sha = hashlib.sha256()
    for path in sorted(root.rglob('*.py')):
        if path.is_file():
            sha.update(str(path.relative_to(root)).encode())
            sha.update(hashlib.sha256(path.read_bytes()).digest())
    return sha.hexdigest()


def signature(module, path, manifest, raw, thin):
    filters, values = well_filter.split(raw)
    params = module.spec.coerce(values)
    version = program_stamp()
    try:
        inputs = dependencies(module.spec, path, manifest, params, filters)
    except (OSError, KeyError, ValueError, snapshots.duckdb_module().Error):
        # Если старый снимок уже удалён или хеш недоступен, ключ ограничен ревизией.
        inputs = {'revision': manifest['revision'], 'snapshot': manifest.get('snapshot')}
    body = json.dumps([module.spec.id, version, params, filters, thin, inputs], sort_keys=True, ensure_ascii=False)
    return version, hashlib.sha256(body.encode()).hexdigest()


def dependencies(spec, path, manifest, params, filters):
    tables = manifest['tables']
    settings = manifest.get('settings', {})
    folder = path / 'snapshots' / str(manifest.get('snapshot'))
    mid = spec.id
    view = params.get('view')
    if (mid == 'research' and view == 'gdi') or params.get('builder_layouts'):
        # Принятая интерпретация ГДИ может читаться из журнала. Макеты могут брать дополнительные источники.
        return {'revision': manifest['revision'], 'snapshot': manifest.get('snapshot')}

    wells = params.get('wells') if mid in WITHOUT_GROUPS else None
    if mid == 'gdi' and params['seasons'] and params['season_wells']:
        wells = None       # Сводка в этом режиме учитывает состав скважин всего сезона.
    required = {kind.value for kind in (*spec.needs, *spec.optional)}
    stamps = {}
    for name in sorted(required):
        if not tables.get(name):
            continue
        stamp, _, per_well = snapshots.read_graph_inputs(folder, name)
        stamps[name] = {well: per_well.get(well) for well in wells} if wells and per_well else stamp
        if mid == 'gdi' and name == 'gdi' and (params['date_from'] or params['date_to']):
            period = snapshots.gdi_period_stamp(folder, tuple(sorted(set(wells or ()))), params['date_from'], params['date_to'])
            if period is not None:
                stamps[name] = period
    inputs = {'tables': stamps, 'settings': settings}
    if mid not in WITHOUT_GROUPS or (filters and filters['groups']):
        # Состав групп зависит от нескольких источников. Суточные значения расходов в него не входят.
        groups = {}
        for name, count in tables.items():
            if count:
                _, stamp, _ = snapshots.read_graph_inputs(folder, name)
                if stamp is not None:
                    groups[name] = stamp
        inputs.update(groups=groups, manual_groups=manifest.get('groups', {}))
    return inputs


class GraphCache:
    def __init__(self, path):
        self.path = path / 'cache' / 'charts.duckdb'

    def read(self, key):
        if not self.path.is_file():
            return None
        try:
            with snapshots.connection(self.path, read_only=True) as db:
                row = db.execute('SELECT payload FROM views WHERE key = ?', [key]).fetchone()
            return json.loads(gzip.decompress(row[0])) if row else None
        except (OSError, ValueError, snapshots.duckdb_module().Error):
            return None

    def write(self, version, key, result):
        raw = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
        if len(raw) > MAX_VIEW_BYTES:
            return False
        payload = gzip.compress(raw, compresslevel=2)
        try:
            self.path.parent.mkdir(exist_ok=True)
            with portalocker.Lock(str(self.path.with_suffix('.lock')), mode='a', timeout=.25):
                with snapshots.connection(self.path) as db:
                    db.execute('BEGIN')
                    db.execute('CREATE TABLE IF NOT EXISTS views (key VARCHAR PRIMARY KEY, version VARCHAR, '
                               'payload BLOB, bytes BIGINT, created TIMESTAMP DEFAULT current_timestamp)')
                    # Отдельные виды разных снимков сосуществуют до достижения лимита.
                    db.execute('DELETE FROM views WHERE version <> ?', [version])
                    db.execute('INSERT OR REPLACE INTO views (key, version, payload, bytes) VALUES (?, ?, ?, ?)',
                               [key, version, payload, len(payload)])
                    db.execute('''DELETE FROM views WHERE key IN (
                        SELECT key FROM (
                            SELECT key, row_number() OVER (ORDER BY created DESC, key) AS position,
                                   sum(bytes) OVER (ORDER BY created DESC, key ROWS UNBOUNDED PRECEDING) AS used
                            FROM views
                        ) WHERE position > ? OR used > ?
                    )''', [MAX_ENTRIES, MAX_BYTES])
                    db.execute('COMMIT')
            return True
        except (OSError, ValueError, portalocker.exceptions.LockException, snapshots.duckdb_module().Error):
            return False
