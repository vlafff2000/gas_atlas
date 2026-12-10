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


def signature(module, manifest, raw, thin):
    filters, values = well_filter.split(raw)
    params = module.spec.coerce(values)
    version = f"{program_stamp()}:{manifest['revision']}:{manifest.get('snapshot')}"
    body = json.dumps([module.spec.id, version, params, filters, thin], sort_keys=True, ensure_ascii=False)
    return version, hashlib.sha256(body.encode()).hexdigest()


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
                    # Снимки имеют неизменяемые ключи. Более новая ревизия вытесняет прежнюю.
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
