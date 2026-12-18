"""Диагностика исходных записей без изменения измерений."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from ..contract import Axis, Chart, Column, Event, Note, Result, Series, Stat, Table
from ..domain import DatasetKind as D
from ..research_import import record_label
from ._research_horner import horner
from ._research_pressure import dry_gas_density_factor, profile

from ._research_regimes import add_regimes, recovery_candidates

TRACE_LOCATIONS = {'annulus': 'затрубье', 'tubing': 'НКТ', 'downhole': 'забой', 'flowline': 'шлейф'}


def records(data, kind, well):
    frame = data.get(kind)
    if frame is None:
        return
    if well:
        frame = frame[frame.well.astype(str).eq(well)]
    for key, part in frame.groupby('record', sort=False):
        first = part.iloc[0]
        yield record_label(first.well, first.file, key), part


def bourdet(elapsed, change):
    """Трёхточечная производная по ln(t), с весами неравных шагов."""
    log_time = np.log(np.asarray(elapsed, float))
    y = np.asarray(change, float)
    left, right = np.diff(log_time)[:-1], np.diff(log_time)[1:]
    slopes = np.diff(y) / np.diff(log_time)
    return (slopes[:-1] * right + slopes[1:] * left) / (left + right)


def static_gas_pressure(inlet_bar, depth, gravity, temperature_c, z):
    """Изотермическая гидростатика сухого газа; вход и выход — абсолютные бары."""
    exponent = dry_gas_density_factor(gravity, temperature_c, z) * 9.80665 * depth
    return inlet_bar * math.exp(exponent)


def las(data, params):
    found = dict(records(data, D.GIS_LAS, params['well']))
    frame = found.get(params['record'] or next(iter(found), ''))
    if frame is None:
        return Result(notes=[Note('Выберите запись LAS. Файл можно добавить в разделе исходных записей.')])
    comparisons = params['las_passes']
    result = Result(notes=[Note('Глубина LAS приведена к метрам. Тип отсчёта берётся из паспорта замера.')])
    other = []
    if comparisons and not params['las_same_datum']:
        result.notes.append(Note('Для совмещения подтвердите одинаковый отсчёт глубины и её тип.', level='warning'))
    elif comparisons:
        for label in dict.fromkeys(comparisons):
            candidate = found.get(label)
            if candidate is not None and candidate.record.iloc[0] != frame.record.iloc[0] and candidate.well.iloc[0] == frame.well.iloc[0]:
                other.append(candidate)
        if len(other) > 5:
            result.notes.append(Note('На одном планшете показаны первые пять дополнительных проходов.', level='warning'))
            other = other[:5]
    top = min(float(p.depth_m.min()) for p in (frame, *other))
    bottom = max(float(p.depth_m.max()) for p in (frame, *other))
    try:
        top = float(params['las_from'].replace(',', '.')) if params['las_from'].strip() else top
        bottom = float(params['las_to'].replace(',', '.')) if params['las_to'].strip() else bottom
        if not math.isfinite(top + bottom) or top > bottom:
            raise ValueError
    except ValueError:
        result.notes.append(Note('Укажите числовые границы глубины: нижняя должна быть глубже верхней.', level='warning'))
        return result
    requested = set(params['las_curves'])
    compare_tracks = [las_channels(p) for p in other]
    audit = []
    colors = ('#007c89', '#a34009', '#3859b7', '#891779', '#3e751a', '#8e5a02')
    for key, part in las_channels(frame).items():
        curve = str(part.curve.iloc[0])
        if requested and curve not in requested:
            continue
        if not part.value.notna().any():
            continue
        curve_no, mnemonic = curve.split(': ', 1)
        chart = Chart(f'las-{part.record.iloc[0]}-{curve_no}', mnemonic,
                      Axis(mnemonic, str(part.unit.iloc[0])), Axis('Глубина LAS', 'м', inverse=True,
                           minimum=top if top < bottom else None, maximum=bottom if top < bottom else None))
        for index, (source, channel) in enumerate([(frame, part), *zip(other, (tracks.get(key) for tracks in compare_tracks))]):
            if channel is None or not channel.value.notna().any():
                audit.append(dict(curve=mnemonic, file=source.file.iloc[0], unit=key[1], status='Нет сопоставимой кривой'))
                continue
            label = str(source.file.iloc[0])
            if any(str(p.file.iloc[0]) == label and p.record.iloc[0] != source.record.iloc[0] for p in (frame, *other)):
                label += ' · ' + str(source.record.iloc[0])[:6]
            # Не сортируем измерения: исходный порядок прохода и пропуски остаются видимыми.
            chart.series.append(Series(label if other else mnemonic, channel.value.to_numpy(float),
                                       channel.depth_m.to_numpy(float), 'line', color=colors[index]))
            audit.append(dict(curve=mnemonic, file=label, unit=key[1], status='Базовый проход' if index == 0 else 'Совмещён'))
        result.charts.append(chart)
    result.tables.append(Table('las-values', 'Значения кривых LAS', pd.concat([frame, *other], ignore_index=True), [
        Column('file', 'Файл'), Column('sample', 'Строка замера', kind='number'),
        Column('depth_m', 'Глубина LAS', 'м', kind='number'),
        Column('curve', 'Кривая'), Column('unit', 'Единица из LAS'), Column('value', 'Значение', kind='number')], collapsed=True))
    if other and audit:
        result.tables.append(Table('las-comparison', 'Совмещение проходов', pd.DataFrame(audit), [
            Column('curve', 'Мнемоника'), Column('file', 'Файл'), Column('unit', 'Единица'), Column('status', 'Состояние')]))
    return result


def las_channels(frame):
    """Мнемоника, единица и порядковый номер повтора — ключ сопоставления."""
    counts = {}
    out = {}
    for header, part in frame.groupby('curve', sort=False):
        mnemonic = header.split(': ', 1)[1].strip().upper()
        name = (mnemonic, str(part.unit.iloc[0]).strip().upper())
        counts[name] = counts.get(name, 0) + 1
        out[(*name, counts[name])] = part
    return out


def trace_data(raw):
    prepared = raw.sort_values(['date', 'source_row'], kind='stable')
    valid = prepared.dropna(subset=['date', 'pressure_bar'])
    conflicts = valid.groupby('date').pressure_bar.nunique().loc[lambda n: n > 1].index
    clean = valid[~valid.date.isin(conflicts)].drop_duplicates('date', keep='first').copy()
    delta_t = clean.date.diff().dt.total_seconds()
    typical = delta_t.median()
    gaps = delta_t.gt(typical * 5) if pd.notna(typical) and typical > 0 else pd.Series(False, index=clean.index)
    interrupted = conflicts.union(prepared.loc[prepared.pressure_bar.isna(), 'date'].dropna()).sort_values()
    if len(interrupted) and len(clean) > 1:
        left = interrupted.searchsorted(clean.date.iloc[:-1], side='right')
        right = interrupted.searchsorted(clean.date.iloc[1:], side='left')
        gaps.iloc[1:] |= right > left
    return prepared, valid, conflicts, clean, gaps


def pressure_series(name, clean, gaps):
    x, y = [], []
    for row, gap in zip(clean.itertuples(), gaps):
        if gap:
            x.append(row.date)
            y.append(float('nan'))
        x.append(row.date)
        y.append(row.pressure_bar)
    return Series(name, x, y, 'line', markers=len(y) < 70)


def add_reservoir_reference(chart, dates, absolute_pr, *, gauge_offset=0):
    """Рпл на шкале записи или пересчитанного забойного давления."""
    if absolute_pr <= 0 or len(dates) < 2:
        return
    pressure = absolute_pr - gauge_offset
    scale = 'изб.' if gauge_offset else 'абс.'
    chart.series.append(Series(f'Рпл · статическое ({scale})', [dates.min(), dates.max()],
                               [pressure, pressure], 'line', dashed=True,
                               color='#7c3aed', width=2))


def temporal(data, params):
    found = dict(records(data, D.GDI_TRACE, params['well']))
    raw = found.get(params['record'] or next(iter(found), ''))
    if raw is None:
        return Result(notes=[Note('Выберите исходную запись давления. Можно добавить замеры МТУ или ручные замеры.')])
    result = Result()
    prepared, valid, conflicts, clean, gaps = trace_data(raw)
    record = str(raw.record.iloc[0])
    location = TRACE_LOCATIONS[str(raw.location.iloc[0])]
    absolute = raw.reference.iloc[0] == 'absolute'
    reference = 'абс.' if absolute else 'изб.'
    result.summary = [
        Stat('Строк в файле', str(len(raw))),
        Stat('Строк без времени или давления', str(len(raw) - len(valid))),
        Stat('Повторные отметки времени', str(int(valid.date.duplicated().sum()))),
        Stat('Конфликтующие отметки', str(len(conflicts))),
    ]
    if clean.empty:
        result.notes.append(Note('После проверки нет однозначных измерений. Проверьте таблицу источника.', level='warning'))
    repeated = clean.pressure_bar.eq(clean.pressure_bar.shift())
    repeats = repeated.groupby((~repeated).cumsum()).transform('sum').ge(5) & repeated
    result.summary += [Stat('Разрывы > 5 интервалов записи', str(int(gaps.sum()))),
                       Stat('Повторы давления в длинных сериях', str(int(repeats.sum())))]
    clock = ''
    if 'source_utc_offset' in raw and pd.notna(raw.source_utc_offset.iloc[0]):
        clock = f' В файле время прибора UTC{raw.source_utc_offset.iloc[0]}.'
    result.notes.append(Note(f'Место измерения: {location}. Давление {reference} Время на графике и в таблицах — UTC.'
                             f'{clock} Совпавшие замеры используются один раз. Конфликтующие отметки сохраняются в источнике.'))
    source_columns = [
        Column('source_row', 'Строка', kind='number'), Column('date', 'Время UTC', kind='date'),
        Column('time_original', 'Время в файле'), Column('pressure_original', 'Давление в файле'),
        Column('pressure_unit', 'Единица в файле'), Column('pressure_bar', 'Давление', 'бар', kind='number')]
    extra_columns = [Column('temperature_c', 'Температура', '°C', kind='number'),
                     Column('q_thousand_m3_day', 'Расход', 'тыс. м³/сут', kind='number'),
                     Column('choke_pct', 'Раскрытие КРУ', '%', kind='number')]
    source_columns += [col for col in extra_columns if col.key in prepared and prepared[col.key].notna().any()]
    if 'regime' in prepared and prepared.regime.fillna('').ne('').any():
        source_columns.append(Column('regime', 'Режим из файла'))
    result.tables.append(Table('trace-source', 'Исходная запись давления', prepared, source_columns, collapsed=True))
    chart = Chart(f'trace-{record}', f'Место измерения: {location}', Axis('Время UTC', scale='time'),
                  Axis(f'Давление ({reference})', 'бар'))
    overlay = params['view'] == 'trace' and params.get('trace_overlay', True)
    chart.series.append(pressure_series(f'{location} · {raw.file.iloc[0]}' if overlay else 'Исходные измерения', clean, gaps))
    if overlay and not clean.empty:
        start, end = clean.date.iloc[0], clean.date.iloc[-1]
        different_reference = False
        for other in found.values():
            first = other.iloc[0]
            if str(first.record) == record or str(first.well) != str(raw.well.iloc[0]):
                continue
            if other.date.min() > end or other.date.max() < start:
                continue
            if first.reference != raw.reference.iloc[0]:
                different_reference = True
                continue
            _, _, _, points, breaks = trace_data(other)
            if not points.empty and points.date.iloc[0] <= end and points.date.iloc[-1] >= start:
                chart.series.append(pressure_series(f'{TRACE_LOCATIONS[str(first.location)]} · {first.file}', points, breaks))
        if different_reference:
            result.notes.append(Note('Записи с другим отсчётом давления доступны по отдельности в списке записей.'))
    if repeats.any():
        flagged = clean[repeats]
        chart.series.append(Series('Одинаковые показания подряд', flagged.date, flagged.pressure_bar, 'points',
                                   color='#c0392b', tooltip='Проверьте прибор и фазу исследования'))
    if location == 'забой':
        if absolute or params['atmosphere'] > 0:
            add_reservoir_reference(chart, clean.date, params['trace_pr'],
                                    gauge_offset=0 if absolute else params['atmosphere'])
        elif params['trace_pr'] > 0:
            result.notes.append(Note('Для отметки Рпл на избыточной забойной записи задайте атмосферное давление.'))
    result.charts.append(chart)
    if params['view'] in ('trace', 'buildup') and not clean.empty:
        recovery_candidates(result, clean, gaps, params)
    if params['view'] == 'trace':
        if params['regime_mode'] == 'file':
            regime_events(result, chart, clean, gaps)
        else:
            add_regimes(result, chart, clean, gaps, params)
        for column in extra_columns:
            if column.key not in prepared:
                continue
            points = prepared.dropna(subset=['date', column.key])
            if points.empty:
                continue
            auxiliary = Chart(f'trace-{record}-{column.key}', f'{column.label}: {location}',
                              Axis('Время UTC', scale='time'), Axis(column.label, column.unit),
                              events=list(chart.events))
            auxiliary.series.append(Series(column.label, points.date.to_numpy(), points[column.key].to_numpy(), 'points'))
            result.charts.append(auxiliary)
    combined = params['view'] == 'trace'
    if params['view'] == 'buildup' or combined and params.get('trace_recovery'):
        recovery = clean
        estimated = combined and params.get('trace_convert') and params.get('trace_depth_recovery')
        if estimated:
            if (location in ('НКТ', 'затрубье') and params['hydrostatic_confirm'] and params['depth_tvd'] > 0
                    and params['gas_gravity'] >= .1 and params['z_factor'] >= .1 and (absolute or params['atmosphere'] > 0)):
                inlet = clean.pressure_bar if absolute else clean.pressure_bar + params['atmosphere']
                recovery = clean.assign(reference='absolute', pressure_bar=static_gas_pressure(
                    inlet, params['depth_tvd'], params['gas_gravity'], params['temperature'], params['z_factor']))
            else:
                result.notes.append(Note('Для расчётной КВД подтвердите сухой столб в НКТ или затрубье, проверьте глубину, отсчёт давления и свойства газа.', level='warning'))
                recovery = None
        if recovery is not None:
            buildup(result, recovery, gaps, record, 'расчётное, абс.' if estimated else reference, params, estimated=estimated)
        if any(c.id == f'buildup-{record}' for c in result.charts):
            chart.events.append(Event(utc(params['shut_in']), 'КВД', 'regime',
                                      x_end=utc(params['shut_end']) if params['shut_end'] else None))
    if combined and not (params.get('trace_convert') and params['regime_mode'] == 'manual'
                         and params['trace_rates'].strip()):
        from ._research_regime_pressure import preview_recorded_modes
        preview_recorded_modes(result, chart, (clean, gaps), params, record, bottomhole=absolute and location == 'забой')
    if params['view'] == 'pressure_trace' or combined and params.get('trace_convert'):
        if absolute:
            inlet = clean.pressure_bar
        elif params['atmosphere'] > 0:
            inlet = clean.pressure_bar + params['atmosphere']
        else:
            result.notes.append(Note('Введите атмосферное давление для перехода к абсолютному.', level='warning'))
            return result
        if combined and params['regime_mode'] == 'manual' and params['trace_rates'].strip():
            from ._research_regime_pressure import recorder_modes
            if location == 'шлейф':
                result.notes.append(Note('Нельзя использовать шлейф как устье.', level='warning'))
                return result
            try:
                recorder_modes(result, (clean.assign(pressure_bar=inlet), gaps), str(raw.location.iloc[0]), params, record,
                               chart, clean.pressure_bar)
            except ValueError as exc:
                result.notes.append(Note(f'Проверьте интервалы и дебиты (название; Q). {exc}', level='warning'))
            for c in result.charts:
                if c.id == f'trace-pressure-{record}':
                    c.events = list(chart.events)
            return result
        if params['depth_tvd'] <= 0 or params['z_factor'] < .1 or params['gas_gravity'] < .1:
            result.notes.append(Note('Укажите вертикальный перепад глубины и допустимые параметры газа (относительная плотность и Z не ниже 0,1).', level='warning'))
            return result
        if location == 'НКТ' and params['pressure_method'] == 'two_sections':
            params = {**params, 'port_tvd': 0}
            if not params['hydrostatic_confirm']:
                result.notes.append(Note('Подтвердите сухой газ и связь НКТ с интервалом притока.', level='warning'))
                return result
        elif location != 'затрубье' or not params['hydrostatic_confirm']:
            result.notes.append(Note('Подтвердите сухой столб в затрубье. Для НКТ выберите метод с потоком и задайте длину от устья.', level='warning'))
            return result
        pressure_result(result, clean.assign(inlet_bar=inlet), record, params)
        if combined and result.charts[-1].id == f'trace-pressure-{record}':
            result.charts[-1].events = list(chart.events)
    return result


def regime_events(result, chart, frame, gaps):
    if 'regime' not in frame or frame.empty:
        return
    labels = frame.regime.fillna('').astype(str)
    intervals = (labels.ne(labels.shift()) | gaps).cumsum()
    rows = []
    for _, part in frame.groupby(intervals, sort=False):
        label = labels.loc[part.index[0]]
        if not label:
            continue
        start, end = part.date.iloc[0], part.date.iloc[-1]
        rows.append(dict(regime=label, start=start, end=end, count=len(part),
                         first=float(part.pressure_bar.iloc[0]), last=float(part.pressure_bar.iloc[-1])))
        chart.events.append(Event(start, f'Режим {label}', 'regime', x_end=end if end > start else None))
    if rows:
        result.tables.append(Table('trace-regimes', 'Интервалы по меткам файла', pd.DataFrame(rows), [
            Column('regime', 'Режим'), Column('start', 'Первый замер UTC', kind='date'),
            Column('end', 'Последний замер UTC', kind='date'), Column('count', 'Замеров', kind='number'),
            Column('first', 'Первое давление', 'бар', kind='number'),
            Column('last', 'Последнее давление', 'бар', kind='number')],
            note='Границы отражают доступные измерения. Установившийся режим подтверждается отдельно.'))


def utc(value):
    out = pd.to_datetime(value, format='ISO8601', utc=True)
    if pd.isna(out):
        raise ValueError('Время не указано.')
    return out.tz_convert(None)


def pressure_result(result, values, record, params):
    inlet_bar = values.inlet_bar.where(values.inlet_bar.gt(0))
    columns = [Column('date', 'Время UTC', kind='date'), Column('inlet_bar', 'На устье, абс.', 'бар', kind='number')]
    is_static = params['pressure_method'] == 'static'
    if is_static:
        values = values.assign(calculated_bar=static_gas_pressure(inlet_bar, params['depth_tvd'],
                               params['gas_gravity'], params['temperature'], params['z_factor']))
        result.notes.append(Note('Гидростатика для сухого газа. Температура и Z постоянны по глубине и заданы пользователем.'))
    else:
        if not params['flow_confirm'] or not params['signed_q_thousand']:
            result.notes.append(Note('Подтвердите путь от патрубка и введите ненулевой постоянный расход.', level='warning'))
            return
        try:
            start, end = utc(params['flow_from']), utc(params['flow_to'])
            if end <= start:
                raise ValueError('Конец режима должен быть позже начала.')
            values = values[values.date.between(start, end)]
            if values.empty:
                raise ValueError('В выбранном режиме нет измерений.')
            port, bottom, reynolds = profile(
                values.inlet_bar.where(values.inlet_bar.gt(0)),
                tvd=params['depth_tvd'], gravity=params['gas_gravity'], temperature=params['temperature'], z=params['z_factor'],
                port_tvd=params['port_tvd'], length=params['pipe_length'], diameter_mm=params['diameter_mm'],
                roughness_mm=params['roughness_mm'], viscosity_mpas=params['viscosity_mpas'],
                signed_q_thousand=params['signed_q_thousand'])
        except (ValueError, AttributeError) as exc:
            result.notes.append(Note(f'Проверьте время и путь потока. {exc}', level='warning'))
            return
        values = values.assign(port_bar=port, calculated_bar=bottom)
        columns.append(Column('port_bar', 'На патрубке, абс.', 'бар', kind='number'))
        result.notes.append(Note(f'Гидростатика до патрубка и трение Дарси после него. Re = {reynolds:.4g}. '
                                 'Температура, Z, вязкость и сечение постоянны на заданном пути.'))
        skipped = int(values.calculated_bar.isna().sum())
        if skipped:
            result.notes.append(Note(f'Пропущено точек: {skipped}. Проверьте давления и скорость потока. '
                                     'Расчёт без ускорения ограничен оценкой числа Маха до 0,25.', level='warning'))
    columns.append(Column('calculated_bar', 'На заданной вертикальной глубине, абс.', 'бар', kind='number'))
    result.tables.append(Table('trace-hydrostatic', 'Оценка давления на глубине', values, columns))
    chart = Chart(f'trace-pressure-{record}', 'Давление сухого газа на заданной глубине',
                  Axis('Время UTC', scale='time'), Axis('Давление (абс.)', 'бар'))
    chart.series.append(Series('Расчётное давление', values.date.to_numpy(), values.calculated_bar.to_numpy(), 'points'))
    add_reservoir_reference(chart, values.loc[values.calculated_bar.notna(), 'date'], params['trace_pr'])
    result.charts.append(chart)


def buildup(result, clean, gaps, record, reference, params, *, estimated=False):
    if not params['shut_in']:
        result.notes.append(Note('Укажите время остановки по журналу. КВД строится по выбранному интервалу записи.'))
        return
    try:
        start = utc(params['shut_in'])
        end = utc(params['shut_end']) if params['shut_end'] else None
        if end is not None and end <= start:
            raise ValueError
    except (ValueError, AttributeError):
        result.notes.append(Note('Введите начало и конец в формате ГГГГ-ММ-ДД ЧЧ:ММ. Конец должен быть позже начала.', level='warning'))
        return
    part = clean[clean.date.ge(start)]
    if end is not None:
        part = part[part.date.le(end)]
    if part.empty:
        result.notes.append(Note('В выбранном интервале нет измерений.', level='warning'))
        return
    if estimated and (part.pressure_bar.le(0).any() or
                      'q_thousand_m3_day' in part and part.q_thousand_m3_day.dropna().ne(0).any()):
        result.notes.append(Note('Для КВД на глубине нужны положительные абсолютные давления и остановка без расхода.', level='warning'))
        return
    initial = float(part.pressure_bar.iloc[0])
    elapsed = (part.date - start).dt.total_seconds()
    change = part.pressure_bar - initial
    result.summary.extend([Stat('Первое зарегистрированное давление', f'{initial:.3g} бар'),
                           Stat('Последнее зарегистрированное давление', f'{part.pressure_bar.iloc[-1]:.3g} бар'),
                           Stat('Изменение давления', f'{change.iloc[-1]:.3g} бар'),
                           Stat('До первого замера', f'{elapsed.iloc[0]:.3g} с'),
                           Stat('До последнего замера', f'{elapsed.iloc[-1]:.3g} с')])
    # Скорость отражает только последние измерения в непрерывном фрагменте.
    split_at = np.flatnonzero(gaps.reindex(part.index, fill_value=False).to_numpy())
    tail = part.iloc[split_at[-1] if len(split_at) else 0:].tail(5)
    if len(tail) >= 3:
        t_hours = (tail.date - tail.date.iloc[0]).dt.total_seconds().to_numpy() / 3600
        speed = float(np.polyfit(t_hours, tail.pressure_bar.to_numpy(), 1)[0])
        result.summary.append(Stat(f'Скорость по последним {len(tail)} точкам', f'{speed:.3g} бар/ч'))
    if estimated:
        result.notes.append(Note('КВД и производная по расчётному Рзаб. Гидростатика сухого газа с постоянными Z и температурой.'))
    else:
        result.notes.append(Note('ΔP отсчитывается от первого доступного замера после остановки. '
                             'Диагностика строится по записанному давлению. Для оценки параметров пласта нужны '
                             'подтверждённое забойное давление, свойства газа и история дебитов.'))
    result.charts.append(Chart(f'buildup-{record}', 'Кривая восстановления давления',
                               Axis('После остановки', 'ч'), Axis(f'Давление ({reference})', 'бар'),
                               series=[Series('Расчётное Рзаб' if estimated else 'Измерения', elapsed.to_numpy() / 3600, part.pressure_bar.to_numpy(), 'points')]))
    lo, hi = params['horner_from_s'], params['horner_to_s']
    show_fit = params['use_horner'] and 0 < lo < hi <= elapsed.iloc[-1]
    if show_fit:
        result.charts[-1].events.append(Event(lo / 3600, 'Участок подбора', 'regime', x_end=hi / 3600))
    if params['use_horner']:
        horner(result, part, gaps, elapsed, record, params, estimated=estimated)
    later = elapsed.gt(0)
    if later.sum() < 3:
        return
    t, dp = elapsed[later], change[later]
    derivative = bourdet(t, dp)
    # Не вычисляем производную через разрыв или конфликтующий участок, удалённый при контроле записи.
    broken = gaps.reindex(t.index, fill_value=False).to_numpy()[1:]
    derivative[broken[:-1] | broken[1:]] = np.nan
    chart = Chart(f'buildup-derivative-{record}', 'КВД: изменение и логарифмическая производная давления',
                  Axis('После остановки', 'с', scale='log'), Axis('ΔP, dP/dln(t)', 'бар'))
    if show_fit:
        chart.events.append(Event(lo, 'Участок подбора', 'regime', x_end=hi))
    chart.series.append(Series('ΔP', t.to_numpy(), dp.to_numpy(), 'points', color='#2563eb'))
    chart.series.append(Series('Производная Бурде', t.to_numpy()[1:-1], derivative, 'points', color='#c0392b'))
    result.charts.append(chart)
    result.tables.append(Table('buildup-derivative', 'Диагностические точки КВД', pd.DataFrame({
        'elapsed': t.to_numpy()[1:-1], 'change': dp.to_numpy()[1:-1], 'derivative': derivative,
    }), [Column('elapsed', 'После остановки', 'с', kind='number'), Column('change', 'ΔP', 'бар', kind='number'),
         Column('derivative', 'dP/dln(t)', 'бар', kind='number')]))
