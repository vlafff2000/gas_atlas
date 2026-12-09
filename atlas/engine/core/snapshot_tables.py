"""Два формата таблиц снимка проекта. Выбор формата записи хранится в манифесте."""
from __future__ import annotations

import contextlib

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

DUCK_FILE = 'tables.duckdb'


def duckdb_module():
    try:
        import duckdb
    except ImportError as exc:
        raise ValueError('Для проектов DuckDB нужна полная сборка с библиотекой DuckDB.') from exc
    return duckdb


def quote_identifier(value):
    return '"' + value.replace('"', '""') + '"'


@contextlib.contextmanager
def connection(path, read_only=False):
    # Все запросы относятся к локальному файлу снимка, без расширений и внешних источников.
    with duckdb_module().connect(str(path), read_only=read_only, config={'threads': '2', 'enable_external_access': 'false'}) as db:
        yield db


def as_arrow(frame):
    clean = frame.copy(deep=False)
    clean.attrs = {}
    try:
        return pa.Table.from_pandas(clean, preserve_index=False)
    except (pa.ArrowTypeError, pa.ArrowInvalid):
        # Совместимо со старым импортом смешанных столбцов.
        for col in clean.columns[clean.dtypes.eq(object)]:
            clean[col] = clean[col].map(lambda v: v if v is None or (isinstance(v, float) and v != v) else str(v))
        return pa.Table.from_pandas(clean, preserve_index=False)


def write_snapshot(folder, frames, engine):
    if engine == 'duckdb':
        with connection(folder / DUCK_FILE) as db:
            db.execute('BEGIN')
            db.execute('CREATE TABLE _atlas_schemas (name VARCHAR PRIMARY KEY, schema BLOB, rows BIGINT)')
            for name, frame in frames.items():
                arrow = as_arrow(frame)
                encoded = arrow.schema.serialize().to_pybytes()
                # DuckDB 1.2 stores TIMESTAMPTZ at microsecond precision.
                for i, field in enumerate(arrow.schema):
                    if pa.types.is_timestamp(field.type) and field.type.tz:
                        arrow = arrow.set_column(i, field.name, arrow.column(i).cast(pa.int64()))
                db.register('_incoming', arrow)
                try:
                    db.execute(f'CREATE TABLE {quote_identifier(name)} AS SELECT * FROM _incoming')
                finally:
                    db.unregister('_incoming')
                db.execute('INSERT INTO _atlas_schemas VALUES (?, ?, ?)', [name, encoded, len(frame)])
            db.execute('COMMIT')
            db.execute('CHECKPOINT')
    else:
        for name, frame in frames.items():
            pq.write_table(as_arrow(frame), folder / (name + '.parquet'), compression='zstd')


def columns(folder, name):
    if (folder / DUCK_FILE).is_file():
        with connection(folder / DUCK_FILE, read_only=True) as db:
            return schema_for(db, name).names
    return pq.ParquetFile(folder / (name + '.parquet')).schema_arrow.names


def schema_for(db, name):
    row = db.execute('SELECT schema FROM _atlas_schemas WHERE name = ?', [name]).fetchone()
    if row is None:
        raise KeyError(name)
    return pa.ipc.read_schema(pa.BufferReader(row[0]))


def duck_arrow(db, name, selected=None):
    original = schema_for(db, name)
    fields = original if selected is None else pa.schema([original.field(key) for key in selected], metadata=original.metadata)
    listing = ', '.join(quote_identifier(field.name) for field in fields)
    result = db.execute(f'SELECT {listing} FROM {quote_identifier(name)}').fetch_arrow_table()
    arrays = []
    for field in fields:
        source = result[field.name]
        arrays.append(pa.nulls(len(source)) if pa.types.is_null(field.type) else source.cast(field.type))
    return pa.Table.from_arrays(arrays, schema=fields)


def read_frame(folder, name, selected=None):
    if (folder / DUCK_FILE).is_file():
        with connection(folder / DUCK_FILE, read_only=True) as db:
            if selected == []:
                count = db.execute('SELECT rows FROM _atlas_schemas WHERE name = ?', [name]).fetchone()[0]
                return pd.DataFrame(index=pd.RangeIndex(count))
            return duck_arrow(db, name, selected).to_pandas()
    return pd.read_parquet(folder / (name + '.parquet'), columns=selected)


def read_snapshot(folder, names=None):
    if (folder / DUCK_FILE).is_file():
        with connection(folder / DUCK_FILE, read_only=True) as db:
            names = names if names is not None else [row[0] for row in db.execute('SELECT name FROM _atlas_schemas').fetchall()]
            return {name: duck_arrow(db, name).to_pandas() for name in names}
    names = names if names is not None else [p.stem for p in sorted(folder.glob('*.parquet'))]
    return {name: read_frame(folder, name) for name in names}


def profile(folder, names):
    if (folder / DUCK_FILE).is_file():
        with connection(folder / DUCK_FILE, read_only=True) as db:
            rows = db.execute('SELECT COALESCE(SUM(rows),0) FROM _atlas_schemas').fetchone()[0]
        return rows, (folder / DUCK_FILE).stat().st_size
    stats = [pq.ParquetFile(folder / (name + '.parquet')).metadata for name in names]
    return sum(m.num_rows for m in stats), sum(
        m.row_group(i).total_byte_size for m in stats for i in range(m.num_row_groups))
