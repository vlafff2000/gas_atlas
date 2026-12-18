"""Давления на интервале притока по рабочим ступеням и общей статике исследования."""
from __future__ import annotations

import numpy as np
import pandas as pd

from atlas.engine.modules import gdi as calculation
from ..contract import Axis, Chart, Column, ParamError, Series, Table, plain
from ..domain import DatasetKind as D
from . import _research_signals as signals
from ._research_diagnostics import BAR, MIN_DISTINCT, close_rate, select_numbers
from ._research_pressure import profile
from ._research_regimes import describe, manual_windows


def trace_choices(data, well):
    return {name: raw for name, raw in signals.records(data, D.GDI_TRACE, well)
            if raw.location.iloc[0] in ('tubing', 'annulus', 'downhole')}


def read_trace(raw, params):
    _, _, _, clean, gaps = signals.trace_data(raw)
    if raw.reference.iloc[0] == 'absolute':
        return clean, gaps
    atmosphere = params['atmosphere']
    if atmosphere <= 0:
        raise ParamError('Для избыточной записи укажите атмосферное давление.')
    return clean.assign(pressure_bar=clean.pressure_bar + atmosphere), gaps


def at_depth(part, location, flowing, q, params):
    inlet = part.pressure_bar.where(part.pressure_bar.gt(0))
    if location == 'downhole':
        return inlet
    if not params['hydrostatic_confirm']:
        raise ParamError('Подтвердите сухой газовый столб и гидравлическую связь с интервалом притока.')
    tvd, gravity, temperature, z = (params[key] for key in ('depth_tvd', 'gas_gravity', 'temperature', 'z_factor'))
    if tvd <= 0 or gravity < .1 or z < .1:
        raise ParamError('Укажите вертикальную глубину, плотность газа и Z.')
    if not flowing or location == 'annulus' and params['pressure_method'] == 'static':
        return signals.static_gas_pressure(inlet, tvd, gravity, temperature, z)
    if not params['flow_confirm']:
        raise ParamError('Подтвердите путь потока и постоянный расход на каждой рабочей ступени.')
    port_tvd = params['port_tvd'] if location == 'annulus' else 0
    try:
        _, pressure, _ = profile(inlet, tvd=tvd, gravity=gravity, temperature=temperature, z=z,
                                 port_tvd=port_tvd, length=params['pipe_length'], diameter_mm=params['diameter_mm'],
                                 roughness_mm=params['roughness_mm'], viscosity_mpas=params['viscosity_mpas'],
                                 signed_q_thousand=q)
    except ValueError as exc:
        raise ParamError(str(exc)) from exc
    return pd.Series(pressure, index=part.index)


def mode_samples(trace, window, q, params, *, flowing):
    begin, end = window
    clean, gaps = trace
    part = clean[clean.date.ge(begin) & clean.date.lt(end)].copy()
    duration = min(end - begin, pd.Timedelta(minutes=params['regime_tail_min']))
    tail = part[part.date.ge(end - duration)]
    if (len(tail) < 3 or tail.date.iloc[-1] - tail.date.iloc[0] < duration / 2
            or end - tail.date.iloc[-1] > duration / 4 or gaps.loc[tail.index].iloc[1:].any()):
        raise ParamError('Конец интервала покрыт неполно или содержит разрыв.')
    rates = part.get('q_thousand_m3_day', pd.Series(dtype=float)).dropna()
    if not flowing and rates.ne(0).any():
        raise ParamError('В интервале остановки записан ненулевой расход.')
    if flowing and not all(value > 0 and close_rate(q, value) for value in rates):
        raise ParamError('Дебит записи меняется или расходится с расходом режима.')
    return part, tail.index


def sample(trace, window, location, q, params, *, flowing):
    begin, end = window
    part, tail_index = mode_samples(trace, window, q, params, flowing=flowing)
    gaps = trace[1]
    part['pressure_bar'] = at_depth(part, location, flowing, q, params)
    part['pressure_bar'] = part.pressure_bar.where(np.isfinite(part.pressure_bar))
    tail = part.loc[tail_index]
    if tail.pressure_bar.isna().any():
        raise ParamError('Для части замеров на конце интервала не рассчитано давление на глубине.')
    info = describe(tail, '', begin, end, params)
    if not flowing and info['state'] != 'Условная стабилизация':
        raise ParamError('Остановка не достигла заданных порогов стабилизации давления.')
    return float(info['tail_median']), tail.date.iloc[-1], part, gaps.loc[part.index], tail_index


def reservoir_pressure(diagnosis, sources, flow_name, params):
    if params['pressure_reservoir_source'] == 'report':
        pressures = diagnosis.rows.p_res
        pressures = pressures[np.isfinite(pressures) & pressures.gt(0)]
        if pressures.empty:
            raise ParamError('В отчёте или БД нет Рпл исследования. Выберите подтверждённую статику.')
        if pressures.max() - pressures.min() > 1e-6:
            raise ParamError('В БД указаны разные Рпл. Проверьте отчёт или выберите одну подтверждённую статику.')
        return float(pressures.iloc[0]) * BAR, 'Отчёт / БД ГДИ', None, None
    if not params['pressure_static_confirm']:
        raise ParamError('Подтвердите остановку и восстановление давления для оценки Рпл.')
    try:
        # Используем тот же формат времени UTC, что и для рабочих интервалов.
        interval, = manual_windows('Статика; ' + params['pressure_static_window'].strip())
        window = interval[1:]
    except ValueError as exc:
        raise ParamError('Укажите один интервал статики: начало UTC; конец UTC.') from exc
    start, end = window
    if any(start < work_end and end > work_start for work_start, work_end in diagnosis.windows.values()):
        raise ParamError('Интервал статики пересекается с рабочим режимом.')
    name = params['pressure_static_record'] or flow_name
    raw = sources.get(name)
    if raw is None:
        raise ParamError('Выберите запись статики для этой скважины.')
    value, stamp, series, gaps, _ = sample(read_trace(raw, params), window, str(raw.location.iloc[0]), 0, params, flowing=False)
    return value, name, stamp, ('Давление в статике', series, gaps)


def calculate(data, diagnosis, params):
    active = diagnosis.rows.loc[diagnosis.active]
    available = active.index[active.q.gt(0) & np.isfinite(active.q)]
    ids = (select_numbers(params['diagnosis_modes'], available)
           if params['diagnosis_modes'].strip() else set(available))
    if not ids:
        raise ParamError('Для пересчёта нужны режимы с известным положительным дебитом.')
    sources = trace_choices(data, str(active.well.iloc[0]))
    name = params['pressure_flow_record']
    flow = sources.get(name)
    if flow is None:
        raise ParamError('Выберите рабочую запись для этой скважины.')
    flow_trace = read_trace(flow, params)
    flow_loc = str(flow.location.iloc[0])
    rows, values, segments = [], {}, []
    reservoir_error = ''
    try:
        pr, source, rest_stamp, static_segment = reservoir_pressure(diagnosis, sources, name, params)
        if static_segment is not None:
            segments.append(static_segment)
    except ParamError as exc:
        pr, source, rest_stamp = None, '', None
        reservoir_error = f'Рпл: {exc}'
    for mode in active.index.intersection(sorted(ids)):
        point = active.loc[mode]
        work = diagnosis.windows.get(mode)
        audit = dict(mode=mode, q=point.q, res_report=plain(point.p_res * BAR), bh_report=plain(point.p_bh * BAR),
                     p_res=pr, p_bh=None, dp2=None, rest_stamp=rest_stamp, work_stamp=None,
                     static_source=source, flow_source=name)
        messages = [reservoir_error] if reservoir_error else []
        if work is not None:
            try:
                pb, stamp, series, gaps, _ = sample(flow_trace, work, flow_loc, point.q, params, flowing=True)
                audit.update(p_bh=pb, work_stamp=stamp)
                segments.append((f'Рзаб · режим {mode}', series, gaps))
            except ParamError as exc:
                messages.append(f'Рзаб: {exc}')
        else:
            messages.append('Рзаб: задайте рабочий интервал UTC.')
        pb = audit['p_bh']
        if pr is not None and pb is not None:
            if pr > pb > 0:
                dp2 = (pr - pb) * (pr + pb)
                audit['dp2'] = dp2
                values[mode] = (pr / BAR, pb / BAR, dp2 / BAR**2)
            else:
                messages.append('Рпл исследования должно быть выше Рзаб.')
        audit['status'] = ' '.join(messages) or 'Давления рассчитаны'
        rows.append(audit)
    corrected = active.loc[list(values)].copy()
    if values:
        corrected[['p_res', 'p_bh', 'dp2']] = list(values.values())
    return corrected, pd.DataFrame(rows), segments


def fit(points, audit, threshold, *, approve=False):
    if approve and audit.p_res.isna().all():
        raise ParamError(audit.status.iloc[0])
    distinct = []
    for q in sorted(points.q):
        if not distinct or not close_rate(q, distinct[-1]):
            distinct.append(q)
    if len(distinct) < MIN_DISTINCT:
        raise ParamError('Для подбора нужны минимум три различимых режима с рассчитанными давлениями.')
    model = calculation.analyze_study(points, threshold)
    score = plain(model['r2_calc'])
    if approve:
        if len(points) != len(audit):
            raise ParamError('Для части выбранных режимов отсутствует пара Рпл и Рзаб. Проверьте таблицу пересчёта.')
        if score is None or score < threshold:
            raise ParamError(f'Подбор по пересчитанным давлениям не прошёл порог R² = {threshold:g}.')
    return model


def add_results(result, audit, segments, study_id):
    def pressure(key, label):
        return Column(key, label, 'бар абс.', 3, 'number')

    result.tables.append(Table('research-regime-pressures', 'Давления по режимам из исходных записей', audit, [
        Column('mode', 'Строка режима', kind='number'), Column('q', 'Q', 'тыс. м³/сут', 3, 'number'),
        pressure('res_report', 'Рпл отчёта'), pressure('p_res', 'Рпл исследования'),
        pressure('bh_report', 'Рзаб отчёта'), pressure('p_bh', 'Рзаб в конце режима'),
        Column('dp2', 'Пересчитанное ΔP²', 'бар²', 3, 'number'),
        Column('rest_stamp', 'Последний замер остановки UTC', kind='date'),
        Column('work_stamp', 'Последний замер отбора UTC', kind='date'),
        Column('static_source', 'Источник Рпл'), Column('flow_source', 'Запись отбора'), Column('status', 'Проверка')],
        note='Рпл общее для исследования. Источник — отчёт или конец выбранной подтверждённой статики. '
             'Рзаб — медиана конца рабочей ступени. При пересчёте потока дебит постоянен в пределах ступени.'))
    chart = Chart(f'research-pressure-{study_id}', 'Давление на глубине по ступеням ГДИ',
                  Axis('Время UTC', scale='time'), Axis('Давление, абс.', 'бар'))
    for label, segment, gaps in segments:
        chart.series.append(signals.pressure_series(label, segment, gaps))
    for key, stamp, label, color in [('p_res', 'rest_stamp', 'Рпл по статике', '#9d4c07'),
                                     ('p_bh', 'work_stamp', 'Рзаб в конце режима', '#007d87')]:
        values = audit.dropna(subset=[key, stamp]).drop_duplicates([key, stamp])
        if len(values):
            chart.series.append(Series(label, values[stamp].tolist(), values[key].tolist(), 'points', color=color))
    if chart.series:
        result.charts.append(chart)


def recorder_modes(result, trace, location, params, record, source_chart, raw_pressure):
    """Расчёт по подтверждённым окнам без обязательного отчёта ГДИ."""
    from ..contract import Note, Stat

    windows = manual_windows(params['regime_windows'])
    rates = {}
    for line in params['trace_rates'].splitlines():
        if not line.strip():
            continue
        label, value = (s.strip() for s in line.split(';'))
        q = float(value.replace(',', '.'))
        if label in rates or not 0 < q <= 10000:
            raise ValueError('Нужны уникальные названия и положительные расходы до 10 000.')
        rates[label] = q
    labels = [label for label, _, _ in windows]
    if not rates or any(labels.count(label) != 1 for label in rates):
        raise ValueError('Каждому расходу должен соответствовать один размеченный режим с тем же названием.')
    pr = params['trace_pr']
    chart = Chart(f'trace-pressure-{record}', 'Давление на глубине по режимам',
                  Axis('Время UTC', scale='time'), Axis('Рзаб, абс.', 'бар'))
    rows = []
    for label, start, end in windows:
        if label not in rates:
            continue
        q = rates[label]
        try:
            pb, _, series, _, used = sample(trace, (start, end), location, q, params, flowing=True)
        except ParamError as exc:
            result.notes.append(Note(f'{label} · {exc}', level='warning'))
            continue
        chart.series.append(Series(label, series.date.to_numpy(), series.pressure_bar.to_numpy(), 'points'))
        source_chart.series.append(used_points(label, series.loc[used].date, raw_pressure.loc[used]))
        chart.series.append(used_points(label, series.loc[used].date, series.loc[used].pressure_bar))
        dp2 = (pr - pb) * (pr + pb) if pr > pb > 0 else None
        rows.append(dict(mode=label, q=q, pb=pb, dp2=dp2))
    if not rows:
        return
    dates = pd.DatetimeIndex([date for series in chart.series for date in (series.x[0], series.x[-1])])
    signals.add_reservoir_reference(chart, dates, pr)
    result.charts.append(chart)
    points = pd.DataFrame(rows)
    result.tables.append(Table('trace-bottom', 'Медиана Рзаб на конце рабочего интервала', points, [
        Column('mode', 'Режим'), Column('q', 'Q', 'тыс. м³/сут', kind='number'),
        Column('pb', 'Рзаб, абс.', 'бар', kind='number'), Column('dp2', 'Рпл² − Рзаб²', 'бар²', kind='number')]))
    curves = indicator_charts(result, points, record, 'Рзаб, абс.', pr)
    if points.dp2.isna().any() or len(points) != len(rates):
        result.notes.append(Note('Для подбора нужны все указанные режимы и общее Рпл выше каждого Рзаб.', level='warning'))
        return
    distinct = []
    for q in sorted(points.q):
        if not distinct or not close_rate(q, distinct[-1]):
            distinct.append(q)
    if len(distinct) < MIN_DISTINCT:
        result.notes.append(Note('Для подбора A и B нужны три различимых дебита.'))
        return
    a, b, score = calculation.fit(points.q, points.dp2)
    if any(v is None or not np.isfinite(v) for v in (a, b, score)) or min(a, b) < 0:
        result.notes.append(Note('Не удалось подобрать физически допустимую кривую.', level='warning'))
        return
    x = np.linspace(0, points.q.max(), 100)
    for curve, y in zip(curves, (pr - np.sqrt(np.maximum(0, pr**2 - a*x - b*x*x)),
                                  a*x + b*x*x, a + b*x)):
        if curve.id.startswith('trace-indicator-dp-'):
            y = np.where(pr**2 >= a*x + b*x*x, y, np.nan)
        curve.series.append(Series('Аппроксимация', x, y, 'line'))
    result.summary.extend([Stat('A · бар² / (тыс. м³/сут)', f'{a:.6g}'),
                           Stat('B · бар² / (тыс. м³/сут)²', f'{b:.6g}'), Stat('R²', f'{score:.4f}')])


def used_points(label, dates, values):
    return Series(f'Учтённые замеры · {label}', dates.to_numpy(), values.to_numpy(), 'points',
                  color='#d97706', tooltip='Замер входит в медиану давления режима')


def indicator_charts(result, points, record, pressure_label, pr=None):
    """Режимные точки доступны и при недостаточном числе Q для аппроксимации."""
    axes = [('pressure', pressure_label, 'бар', points.pb)]
    if pr is not None:
        axes = [
            ('dp', 'Депрессия ΔP', 'бар', (pr - points.pb).where(points.dp2.notna())),
            ('dp2', 'Рпл² − Рзаб²', 'бар²', points.dp2),
            ('dp2-q', '(Рпл² − Рзаб²) / Q', 'бар²/(тыс. м³/сут)', points.dp2 / points.q),
        ] if points.dp2.notna().any() else axes
    curves = []
    for key, label, unit, y in axes:
        chart = Chart(f'trace-indicator-{record}' if key == 'dp2' else f'trace-indicator-{key}-{record}', f'{label} от расхода',
                      Axis('Q', 'тыс. м³/сут'), Axis(label, unit))
        chart.series.append(Series('Режимные точки', points.q, y, 'points',
                                   ids=points['mode'].tolist(), labels=points['mode'].tolist(), color='#d97706'))
        result.charts.append(chart)
        curves.append(chart)
    return curves


def preview_recorded_modes(result, chart, trace, params, record, *, bottomhole):
    """Предварительная медиана записи. Устьевое давление подписываем как измеренное."""
    from ..contract import Note

    clean, _ = trace
    mode = params['regime_mode']
    table = next((t for t in result.tables if t.id in ('trace-regime-analysis', 'trace-regimes')), None)
    if table is None:
        return
    try:
        if mode == 'manual':
            windows = manual_windows(params['regime_windows'])
            rates = {label.strip(): float(q.strip().replace(',', '.'))
                     for label, q in (line.split(';') for line in params['trace_rates'].splitlines() if line.strip())}
        else:
            windows = [(row.regime if mode == 'file' else f'Режим {i}', row.start, row.end)
                       for i, row in enumerate(table.frame.itertuples(), 1)]
            rates = {}
    except (ValueError, AttributeError):
        return
    rows = []
    pr = params['trace_pr'] if bottomhole else None
    for label, start, end in windows:
        if end <= start:
            continue
        if params.get('trace_recovery') and params.get('shut_in'):
            try:
                stop = signals.utc(params['shut_in'])
                resume = signals.utc(params['shut_end']) if params.get('shut_end') else clean.date.iloc[-1]
                if start < resume and end > stop:
                    continue
            except ValueError:
                pass
        q = rates.get(label)
        if q is None and 'q_thousand_m3_day' in clean:
            measured = clean.loc[clean.date.ge(start) & clean.date.lt(end), 'q_thousand_m3_day'].dropna()
            if not measured.empty:
                q = float(measured.iloc[-1])
        if q is None or not 0 < q <= 10000:
            continue
        try:
            part, used = mode_samples(trace, (start, end), q, params, flowing=True)
        except ParamError as exc:
            result.notes.append(Note(f'{label} · {exc}', level='warning'))
            continue
        tail = part.loc[used]
        pb = float(tail.pressure_bar.median())
        chart.series.append(used_points(label, tail.date, tail.pressure_bar))
        rows.append(dict(mode=label, q=q, pb=pb, dp2=(pr - pb)*(pr + pb) if pr is not None and pr > pb > 0 else np.nan))
    if rows:
        indicator_charts(result, pd.DataFrame(rows), record,
                         'Рзаб, абс.' if bottomhole else chart.y.label, pr)
