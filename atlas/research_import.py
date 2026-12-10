"""Исходные ряды для рабочего места ГИС и ГДИ. Оригиналы остаются в архиве проекта."""
from __future__ import annotations

import hashlib
import io
import re
from zipfile import BadZipFile, ZipFile
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from .contract import ParamError
from .domain import DatasetKind as D
from .projects import Conflict

MAX_BYTES = 16 * 1024**2
MAX_CELLS = 1_000_000
PRESSURE_TO_BAR = {'bar': 1., 'MPa': 10., 'kgf/cm2': .980665}
DEPTH_TO_M = {'M': 1., 'FT': .3048}


def read_text(content: bytes) -> str:
    try:
        return content.decode('utf-8-sig')
    except UnicodeDecodeError:
        try:
            return content.decode('cp1251')
        except UnicodeDecodeError as exc:
            raise ParamError('Сохраните текстовый файл в UTF-8 или Windows-1251.') from exc


def numeric(series):
    return pd.to_numeric(series.astype(str).str.strip().str.replace(',', '.', regex=False), errors='coerce')


def recorder_format(text):
    first = next((line for line in text.splitlines() if line.strip()), '')
    headers = [value.strip().lower() for value in first.split('\t')]
    if headers[:3] == ['датавремя', 'давление', 'температура']:
        return 'mu'
    if headers[:2] == ['d:дата', 'm:время'] and len(headers) >= 3 and headers[2].startswith('p:давление'):
        return 'dmp'
    return None


def recorder_rows(text):
    """Текстовые выгрузки MU и регистраторов с колонками D:/M:/P:."""
    lines = text.splitlines()
    first = next((i for i, line in enumerate(lines) if line.strip()), None)
    if first is None:
        return None
    headers = [value.strip().lower() for value in lines[first].split('\t')]
    form = recorder_format(lines[first])
    if form == 'mu':
        header = lines[first + 1:first + 5]
        if (len(header) != 4 or header[0].strip().lower() != 'datetime\tp\tt'
                or not header[1].lower().startswith('dmyhms\t')
                or not header[2].lower().startswith('прибор\t')
                or not header[3].lower().startswith('сер.\t')):
            raise ParamError('В записи прибора ожидаются строки DateTime/P/T, единиц, прибора и серийного номера.')
        units = header[1].lower().split('\t')
        if len(units) < 3 or units[2].strip().replace('с', 'c') != '°c':
            raise ParamError('В записи прибора температура должна быть в °C.')
        start, pressure_unit = first + 5, units[1]
        columns = ('time', 'pressure', 'temperature_c')
    elif form == 'dmp':
        start, pressure_unit = first + 1, headers[2].partition(',')[2]
        columns = ('date_text', 'clock', 'pressure')
    else:
        return None

    unit = {'кгс/см2': 'kgf/cm2', 'kgf/cm2': 'kgf/cm2', 'бар': 'bar', 'bar': 'bar',
            'мпа': 'MPa', 'mpa': 'MPa'}.get(pressure_unit.replace('²', '2').replace(' ', ''))
    if unit is None:
        raise ParamError('В заголовке записи прибора не распознана единица давления. Ожидается кгс/см², бар или МПа.')
    records = []
    for line_no, line in enumerate(lines[start:], start + 1):
        if not line.strip():
            continue
        fields = line.split('\t')
        if any(value.strip() for value in fields[len(columns):]):
            raise ParamError(f'В строке {line_no} записи прибора больше полей, чем в заголовке.')
        records.append([line_no, *(fields + [''] * len(columns))[:len(columns)]])
        if len(records) * len(columns) > MAX_CELLS:
            raise ParamError('В таблице больше миллиона ячеек. Разделите запись на файлы.')
    rows = pd.DataFrame(records, columns=['source_row', *columns])
    if 'clock' in rows:
        rows['time'] = rows.pop('date_text').str.strip() + ' ' + rows.pop('clock').str.strip()
    return rows, unit


def recorder_dates(time, offset):
    """Преобразовать местные отметки времени прибора в UTC, сохранив доли секунды."""
    offset = offset or '+00:00'
    if not re.fullmatch(r'[+-](?:0[0-9]|1[0-4]):[0-5][0-9]', offset) or (offset[1:3] == '14' and offset[4:] != '00'):
        raise ParamError('Укажите смещение времени прибора относительно UTC, например +03:00.')
    normalized = time.str.strip().str.replace(r'(\d{2}:\d{2}:\d{2})[:,](\d+)$', r'\1.\2', regex=True)
    date = pd.Series(pd.NaT, index=time.index, dtype='datetime64[ns, UTC]')
    for year in ('%Y', '%y'):
        for fraction in ('', '.%f'):
            missing = date.isna()
            date.loc[missing] = pd.to_datetime(normalized[missing] + offset, utc=True, errors='coerce',
                                              format=f'%d.%m.{year} %H:%M:%S{fraction}%z')
    return date


def trace_location(name):
    tokens = re.findall(r'(?<![а-я])(?:затр(?:уб[а-я]*)?|уст(?:ь[а-я]*)?|нкт)(?![а-я])', Path(name).stem.lower())
    locations = {'annulus' if token.startswith('затр') else 'tubing' for token in tokens}
    return next(iter(locations)) if len(locations) == 1 else None


def read_trace(name, content, origin, unit, reference, location, utc_offset=None):
    """Таблица давления или исходная текстовая выгрузка прибора."""
    suffix = Path(name).suffix.lower()
    native = None
    if location in (None, '', 'auto'):
        location = trace_location(name)
    if reference not in ('absolute', 'gauge') or location not in ('annulus', 'tubing', 'downhole', 'flowline'):
        raise ParamError('Укажите отсчёт давления и место измерения. По имени файла распознаются «уст», «НКТ» и «затр».')
    try:
        if suffix in ('.xls', '.xlsx'):
            if suffix == '.xlsx':
                with ZipFile(io.BytesIO(content)) as archive:
                    if sum(item.file_size for item in archive.infolist()) > 128 * 1024**2:
                        raise ParamError('Распакованная книга превышает 128 МиБ. Разделите запись.')
            rows = pd.read_excel(io.BytesIO(content), nrows=MAX_CELLS + 1)
        elif suffix in ('.txt', '.csv', '.tsv'):
            content_text = read_text(content)
            native = recorder_rows(content_text)
            if native is None:
                rows = pd.read_csv(io.StringIO(content_text), sep=None, engine='python', nrows=MAX_CELLS + 1)
            else:
                rows, unit = native
        else:
            raise ParamError('Поддерживаются CSV, TXT, TSV, XLS, XLSX.')
    except ParamError:
        raise
    except (ValueError, ImportError, OSError, BadZipFile) as exc:
        raise ParamError(f'Таблица не прочитана: {exc}') from exc
    if unit not in PRESSURE_TO_BAR:
        raise ParamError('Укажите единицу давления.')
    if native is None and rows.size > MAX_CELLS:
        raise ParamError('В таблице больше миллиона ячеек. Разделите запись на файлы.')
    rows.columns = [str(x).strip().lower() for x in rows]
    if rows.columns.duplicated().any():
        raise ParamError('В таблице повторяются названия колонок.')
    if 'pressure' not in rows or not ({'elapsed_s', 'time'} & set(rows)):
        raise ParamError('Нужны колонки pressure и time (дата и время) либо elapsed_s (секунды от начала).')
    if native is not None:
        date = recorder_dates(rows['time'], utc_offset)
    elif 'elapsed_s' in rows:
        try:
            start = pd.to_datetime(origin, format='ISO8601', utc=True)
        except (ValueError, TypeError) as exc:
            raise ParamError('Для elapsed_s укажите время начала записи.') from exc
        if pd.isna(start):
            raise ParamError('Для elapsed_s укажите время начала записи.')
        seconds = numeric(rows['elapsed_s'])
        date = start + pd.to_timedelta(seconds.where(seconds.between(0, 3.15e8)), unit='s', errors='coerce')
    else:
        date = pd.to_datetime(rows['time'].astype(str), format='mixed', dayfirst=True, errors='coerce', utc=True)
    pressure = numeric(rows['pressure'])
    if not (date.notna() & np.isfinite(pressure)).any():
        raise ParamError('В записи нет читаемого времени или давления.')
    frame = pd.DataFrame({'source_row': rows['source_row'] if native is not None else np.arange(len(rows)) + 2, 'date': date.dt.tz_convert(None),
                          'pressure_original': rows['pressure'].astype(str),
                          'time_original': rows['elapsed_s' if 'elapsed_s' in rows else 'time'].astype(str),
                          'pressure_bar': pressure.where(np.isfinite(pressure)) * PRESSURE_TO_BAR[unit],
                          'location': location, 'reference': reference, 'pressure_unit': unit})
    for key in ('temperature_c', 'q_thousand_m3_day', 'choke_pct'):
        if key in rows:
            values = numeric(rows[key])
            frame[key] = values.where(np.isfinite(values))
    if 'regime' in rows:
        frame['regime'] = rows['regime'].fillna('').astype(str).str.strip()

    if native is not None:
        frame['source_utc_offset'] = utc_offset or '+00:00'
    return frame


def read_las(content):
    """LAS 2 ASCII. Сохраняет порядок кривых и точки NULL как пропуски."""
    section = ''
    curves = []
    measurements = []
    wrapped = False
    null = -999.25
    count = 0
    for line_no, source in enumerate(read_text(content).splitlines(), 1):
        line = source.partition('#')[0].strip()
        if not line:
            continue
        if line.startswith('~'):
            section = line[1:2].upper()
            continue
        if section in ('V', 'W', 'C'):
            item = re.match(r'^([^\.]+)\.([^\s:]*)\s*(.*?)\s*(?::.*)?$', line)
            if not item:
                continue
            name, unit, value = item.groups()
            name = name.strip().upper()
            if section == 'C':
                curves.append((name, unit))
            elif name == 'WRAP':
                wrapped = value.upper() == 'YES'
            elif name == 'VERS' and value.split() and value.split()[0] != '2.0':
                raise ParamError('Поддерживается LAS 2.0.')
            elif name == 'NULL':
                try:
                    null = float(value)
                except ValueError as exc:
                    raise ParamError(f'LAS: неверный NULL в строке {line_no}.') from exc
        elif section == 'A':
            if not curves:
                raise ParamError('LAS: нет описания кривых.')
            try:
                values = [float(t.replace('D', 'E').replace('d', 'e')) for t in line.split()]
            except ValueError as exc:
                raise ParamError(f'LAS: неверное число в строке {line_no}.') from exc
            count += len(values)
            if count > MAX_CELLS:
                raise ParamError('LAS содержит больше миллиона значений.')
            if not wrapped and len(values) != len(curves):
                raise ParamError(f'LAS: в строке {line_no} число значений не совпадает с перечнем кривых.')
            measurements.extend(values)
    if len(curves) < 2 or not measurements or len(measurements) % len(curves):
        raise ParamError('LAS: нужны глубина, хотя бы одна кривая и полный блок измерений.')
    depth_unit = curves[0][1].upper()
    if depth_unit not in DEPTH_TO_M:
        raise ParamError('LAS: единица глубины должна быть M или FT.')
    values = np.asarray(measurements).reshape(-1, len(curves))
    values[(values == null) | ~np.isfinite(values)] = np.nan
    if np.isnan(values[:, 0]).any():
        raise ParamError('LAS содержит строки без глубины.')
    return pd.concat([pd.DataFrame({'sample': np.arange(len(values)) + 1,
                                    'depth_m': DEPTH_TO_M[depth_unit] * values[:, 0],
                                    'curve': f'{i}: {name}', 'unit': unit, 'value': values[:, i]})
                      for i, (name, unit) in enumerate(curves[1:], 1)], ignore_index=True)


def record_label(well, filename, record):
    return f'№ {well} · {filename} [{record}]'


def import_file(projects, pid, query, content):
    name = Path(query.get('name', '').replace('\\', '/')).name
    well = query.get('well', '').strip()
    if not name or not well or len(well) > 80:
        raise ParamError('Выберите файл и укажите номер скважины как в проекте.')
    if not content or len(content) > MAX_BYTES:
        raise ParamError('Размер исходного файла должен быть от 1 байта до 16 МиБ.')
    if name.lower().endswith('.las'):
        frame, kind = read_las(content), D.GIS_LAS
    else:
        frame = read_trace(name, content, query.get('origin') or None, query.get('unit'),
                           query.get('reference'), query.get('location'), query.get('utc_offset'))
        kind = D.GDI_TRACE
    fingerprint = hashlib.sha256(content).hexdigest()
    metadata = [fingerprint, well]
    if kind == D.GDI_TRACE:
        if 'source_utc_offset' in frame:
            metadata.extend(frame.iloc[0][['source_utc_offset', 'pressure_unit', 'reference', 'location']])
        else:
            metadata.extend(query.get(k, '') for k in ('origin', 'unit', 'reference', 'location'))
    run = hashlib.sha256(repr(metadata).encode()).hexdigest()[:16]
    manifest, frames = projects.store.load(pid)
    existing = frames.get(kind.value)
    location = frame.location.iloc[0] if kind == D.GDI_TRACE else ''
    if existing is not None and existing['record'].eq(run).any():
        filename = existing.loc[existing['record'].eq(run), 'file'].iloc[0]
        return {'project': projects.summary(manifest), 'message': 'Эта запись уже есть в проекте.',
                'record': record_label(well, filename, run), 'location': location}
    frame = frame.assign(well=well, record=run, file=name, sha256=fingerprint)
    frames[kind.value] = pd.concat([existing, frame], ignore_index=True) if existing is not None else frame
    with TemporaryDirectory() as temporary:
        path = Path(temporary) / name
        path.write_bytes(content)
        original = projects.store.keep_original(pid, path)
    try:
        saved = projects.store.commit(pid, frames, expected=manifest['revision'], action='Импорт исходной записи исследования',
                                      details={'well': well, 'record': run, 'rows': len(frame), 'original': original})
    except ValueError as exc:
        if 'изменен' in str(exc):
            raise Conflict('Проект изменился во время импорта. Повторите загрузку.') from exc
        raise
    return {'project': projects.summary(saved), 'message': f'Запись сохранена. Строк: {len(frame)}.',
            'record': record_label(well, name, run), 'location': location}
