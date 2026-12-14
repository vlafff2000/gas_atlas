"""Предзаполнение расчёта по записи манометра с указанием источников."""
import json
import math

import pandas as pd

from .contract import Data, ParamError
from .domain import DatasetKind as D
from .modules._research_signals import records
from .passport_card import classify
from .research_reports import construction_at, well_rows

ROUGHNESS_URL = 'https://www.engineeringtoolbox.com/surface-roughness-ventilation-ducts-d_209.html'
BAR_PER_KGF = .980665


def number(value):
    try:
        n = float(str(value).strip().replace(',', '.'))
    except (ValueError, TypeError):
        return None
    return n if math.isfinite(n) else None


def scalar(fields, labels, units):
    values = {
        number(field.get('value')) for field in fields
        if not field.get('row') and (field.get('label') or '').strip().casefold() in labels
        and (field.get('unit') or '').strip().casefold().replace(' ', '') in units
    } - {None}
    return next(iter(values)) if len(values) == 1 else None


def preview(projects, project, body):
    _, frames = projects.store.load(project)
    sources = iter(records(Data(frames), D.GDI_TRACE, str(body.get('well', ''))))
    key = body.get('record')
    raw = next((frame for name, frame in sources if not key or name == key), None)
    if raw is None or raw.empty:
        raise ParamError('Сначала выберите запись манометра.')
    well = str(raw.well.iloc[0])
    started = pd.to_datetime(raw.date, errors='coerce').min()
    if pd.isna(started):
        raise ParamError('В записи манометра нет даты.')
    reports = well_rows(frames, 'gdi_report', well)
    options = [
        dict(id=row.sha256, name=row.file, date=pd.Timestamp(row.date).date().isoformat())
        for row in reports.sort_values('date', ascending=False).itertuples()
    ] if not reports.empty else []
    same_day = [row['id'] for row in options if row['date'] == started.date().isoformat()]
    chosen = body.get('report')
    if chosen is None:
        chosen = same_day[0] if len(same_day) == 1 else ''
    details = {}
    if chosen:
        row = reports.loc[reports.sha256.eq(chosen)] if not reports.empty else reports
        if row.empty:
            raise ParamError('Выберите отчёт ГДИ по этой скважине.')
        details = json.loads(row.iloc[0].details)
    result = suggest(frames, well, started, str(raw.location.iloc[0]), details)
    return dict(result, well=well, date=started.date().isoformat(), reports=options, report=chosen)


def suggest(frames, well, started, location, details):
    values, notes = [], []
    fields = details.get('fields', ())
    report = details.get('name') or 'Отчёт ГДИ'
    project_source = 'Конструкция скважины'
    report_date = pd.to_datetime(details.get('started'), errors='coerce')
    if pd.notna(report_date) and report_date.date() != started.date():
        notes.append('Дата отчёта отличается от начала записи. Проверьте соответствие исследования.')
    construction = construction_at(frames, well, started)

    def add(key, label, value, unit, source, check=False):
        if value is not None:
            values.append(dict(key=key, label=label, value=value, unit=unit, source=source, check=check))

    def of(labels, units):
        return scalar(fields, labels, units)

    types = construction['element'].map(classify) if 'element' in construction else pd.Series(dtype=str)
    tubing = construction.loc[types.eq('tubing')]
    if location == 'tubing':
        add('pressure_method', 'Метод пересчёта для записи в НКТ', 'two_sections', '', 'Место установки манометра')
        diameters = [number(v) for v in tubing.get('inner_diameter_mm', ())]
        distinct = {v for v in diameters if v is not None and 1 <= v <= 2000}
        pdf_diameter = number(details.get('diameter_mm')) or of({'внутренний диаметр нкт'}, {'мм'})
        if len(distinct) == 1 and all(v in distinct for v in diameters):
            diameter = next(iter(distinct))
            add('diameter_mm', 'Внутренний диаметр НКТ', diameter, 'мм', project_source)
            if pdf_diameter is not None and abs(pdf_diameter - diameter) > .1:
                notes.append(f'Диаметр НКТ в отчёте {pdf_diameter:g} мм, в конструкции {diameter:g} мм.')
        elif len(distinct) <= 1 and pdf_diameter is not None and 1 <= pdf_diameter <= 2000:
            add('diameter_mm', 'Внутренний диаметр НКТ', pdf_diameter, 'мм', report)
        elif len(distinct) > 1:
            notes.append('В конструкции несколько диаметров НКТ. Уточните расчётное сечение вручную.')
    port_md = None
    if location == 'annulus':
        diameter = of({'внутренний диаметр пути от патрубка', 'внутренний диаметр трубы после патрубка'}, {'мм'})
        if diameter is not None and 1 <= diameter <= 2000:
            add('diameter_mm', 'Внутренний диаметр пути после патрубка', diameter, 'мм', report)
        ports = construction.loc[types.eq('perf_nipple')]
        if len(ports) == 1 and (md := number(ports.iloc[0].get('top_m'))) is not None and md > 0:
            port_md = md
            add('port_tvd', 'Верх патрубка по стволу · MD ≈ TVD', md, 'м', project_source, True)
    if location in ('tubing', 'annulus'):
        add('roughness_mm', 'Шероховатость стальной трубы', .045, 'мм', 'Engineering ToolBox · сварная сталь')
    ranges = details.get('perforations') or next(
        (row['report'] for row in details.get('comparisons', ()) if row['parameter'] == 'Интервалы перфорации'), [])
    perf = construction.loc[types.isin(('perf', 'perf_liner'))]
    intervals = list(zip(perf.get('top_m', ()), perf.get('bottom_m', ())))
    valid = [(a, b) for a, b in intervals if pd.notna(a) and pd.notna(b) and 0 < a < b <= 10000]
    depth_source = project_source
    if not valid:
        valid = [(a, b) for a, b in ranges if 0 < a < b <= 10000]
        depth_source = report
    interval = next(iter(valid)) if len(set(valid)) == 1 else None
    depth_md = sum(interval) / 2 if interval else None
    tvd = of({'вертикальная глубина ип', 'вертикальная глубина интервала притока',
              'вертикальная глубина уровня приведения'}, {'м'})
    if tvd is not None and 0 < tvd <= 10000:
        add('depth_tvd', 'Вертикальная глубина интервала притока', tvd, 'м', report)
    elif location in ('tubing', 'annulus'):
        add('depth_tvd', 'Середина перфорации по стволу · MD ≈ TVD', depth_md,
            'м', depth_source, True)
        notes.append('Подтвердите глубину приведения. Для наклонной скважины используйте TVD по инклинометрии.')
    if location == 'tubing':
        shoe = number(tubing.bottom_m.max()) if not tubing.empty else number(details.get('tubing_depth'))
        if shoe is not None and depth_md is not None and shoe < depth_md:
            notes.append(f'Башмак НКТ на {shoe:g} м выше уровня приведения {depth_md:g} м. Проверьте сечение пути ниже НКТ.')
        add('pipe_length', 'Длина пути от устья до ИП при постоянном сечении',
            depth_md, 'м', depth_source, True)
    elif port_md is not None and depth_md is not None and depth_md > port_md:
        add('pipe_length', 'Длина пути от патрубка до ИП при постоянном сечении',
            depth_md - port_md, 'м', f'{project_source} · {depth_source}', True)
    temperature = of({'пластовая температура'}, {'°c', '°с'})
    if temperature is None:
        temperature = number(details.get('formation_temperature'))
    for key, label, value, unit, lo, hi, check in (
        ('horner_temperature', 'Пластовая температура для Хорнера', temperature, '°C', -80, 300, False),
        ('temperature', 'Пластовая температура как оценка температуры столба',
         temperature, '°C', -80, 300, True),
        ('z_factor', 'Коэффициент Z', of({'коэффициент сверхсжимаемости газа в пластовых условиях'}, {'б.р.', '', 'д.ед.'}), '', .1, 2, False),
        ('viscosity_mpas', 'Динамическая вязкость газа', of({'динамическая вязкость газа в пластовых условиях'}, {'мпа·с', 'мпа*с'}), 'мПа·с', .00001, 1, False),
        ('gas_gravity', 'Относительная плотность газа по воздуху', of({'относительная плотность газа по воздуху'}, {'б.р.', '', 'д.ед.'}), '', .1, 2, False),
        ('trace_pr', 'Абсолютное пластовое давление', of({'абсолютное пластовое давление'}, {'бар'}), 'бар', .01, 3000, False),
    ):
        if value is not None and lo <= value <= hi:
            add(key, label, value, unit, report, check)
    if not any(row['key'] == 'trace_pr' for row in values):
        pressure = number(details.get('reservoir_kgf_cm2')) or of(
            {'пластовое давление на уровне ип', 'пластовое давление'}, {'кгс/см2', 'кгс/см²'})
        if pressure is not None and 0 < pressure * BAR_PER_KGF <= 3000:
            add('trace_pr', 'Рпл · подтвердите, что в отчёте отсчёт абсолютный',
                round(pressure * BAR_PER_KGF, 6), 'бар', report, True)
    rates = [
        dict(name=f'Режим {mode["n"]}', value=q, in_calc=bool(mode.get('in_calc')))
        for mode in details.get('regimes', ()) if mode['n'] > 0
        and (q := number(mode.get('q'))) is not None and 0 < q <= 10000
    ]
    if (details.get("pvt_input") or {}).get("text"):
        pvt = details['pvt_input']
        add('horner_pvt', 'Таблица PVT для Хорнера', pvt['text'], '', pvt['source'], True)
    return dict(values=values, rates=rates, notes=notes, roughness_url=ROUGHNESS_URL)
