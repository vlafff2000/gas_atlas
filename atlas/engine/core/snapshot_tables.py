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


def storage_arrow(arrow):
    # TIMESTAMPTZ сохраняется в исходной точности как целочисленная отметка.
    for i, field in enumerate(arrow.schema):
        if pa.types.is_timestamp(field.type) and field.type.tz:
            arrow = arrow.set_column(i, field.name, arrow.column(i).cast(pa.int64()))
    return arrow


def insert_arrow(db, name, arrow, *, create=False):
    db.register('_incoming', storage_arrow(arrow))
    try:
        table = quote_identifier(name)
        statement = f'CREATE TABLE {table} AS' if create else f'INSERT INTO {table}'
        db.execute(statement + ' SELECT * FROM _incoming')
    finally:
        db.unregister('_incoming')


@contextlib.contextmanager
def new_duck_snapshot(folder):
    with connection(folder / DUCK_FILE) as db:
        db.execute('BEGIN')
        db.execute('CREATE TABLE _atlas_schemas (name VARCHAR PRIMARY KEY, schema BLOB, rows BIGINT)')
        yield db
        db.execute('COMMIT')
        db.execute('CHECKPOINT')


def write_snapshot(folder, frames, engine):
    if engine == 'duckdb':
        with new_duck_snapshot(folder) as db:
            for name, frame in frames.items():
                arrow = as_arrow(frame)
                insert_arrow(db, name, arrow, create=True)
                db.execute('INSERT INTO _atlas_schemas VALUES (?, ?, ?)', [name, arrow.schema.serialize().to_pybytes(), len(frame)])
    else:
        for name, frame in frames.items():
            pq.write_table(as_arrow(frame), folder / (name + '.parquet'), compression='zstd')


def migrate_parquet(source, destination, names):
    """Переносит содержимое текущего снимка порциями. Перед переключением сверяет все значения."""
    with new_duck_snapshot(destination) as db:
        for name, expected in names.items():
            with pq.ParquetFile(source / (name + '.parquet')) as file:
                schema = file.schema_arrow
                if file.metadata.num_rows != expected:
                    raise ValueError(f'Число строк в таблице {name} не совпадает с манифестом.')
                insert_arrow(db, name, schema.empty_table(), create=True)
                for batch in file.iter_batches(batch_size=65536):
                    insert_arrow(db, name, batch)
                db.execute('INSERT INTO _atlas_schemas VALUES (?, ?, ?)', [name, schema.serialize().to_pybytes(), expected])
                validate_copy(db, name, file, schema)


def validate_copy(db, name, file, schema):
    result = db.execute(f'SELECT * FROM {quote_identifier(name)}').fetch_record_batch(65536)
    incoming = iter(file.iter_batches(batch_size=65536))
    left = next(incoming, None)
    for result_batch in result:
        right = restore_schema(result_batch, schema)
        while len(right):
            if left is None:
                raise ValueError(f'После переноса увеличилось число строк в таблице {name}.')
            chunk = min(len(left), len(right))
            for source, copied in zip(left.slice(0, chunk).columns, right.slice(0, chunk).columns):
                if pa.types.is_dictionary(source.type):
                    source, copied = source.dictionary_decode(), copied.dictionary_decode()
                if pa.types.is_floating(source.type):
                    import pyarrow.compute as pc
                    source = pc.if_else(pc.is_nan(source), None, source)
                    copied = pc.if_else(pc.is_nan(copied), None, copied)
                if not source.equals(copied):
                    raise ValueError(f'Не совпали значения таблицы {name} после переноса.')
            left = left.slice(chunk) if len(left) > chunk else next(incoming, None)
            right = right.slice(chunk)
    if left is not None:
        raise ValueError(f'После переноса уменьшилось число строк в таблице {name}.')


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
    return restore_schema(result, fields)


def restore_schema(result, fields):
    arrays = []
    for field in fields:
        source = result[field.name]
        arrays.append(pa.nulls(len(source)) if pa.types.is_null(field.type) else source.cast(field.type))
    if isinstance(result, pa.RecordBatch):
        return pa.RecordBatch.from_arrays(arrays, schema=fields)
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
