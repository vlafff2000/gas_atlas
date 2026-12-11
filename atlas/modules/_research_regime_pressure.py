"""Давления на интервале притока по рабочим ступеням и предшествующим остановкам."""
from __future__ import annotations

import numpy as np
import pandas as pd

from atlas.engine.modules import gdi as calculation
from ..contract import Axis, Chart, Column, ParamError, Series, Table, plain
from ..domain import DatasetKind as D
from . import _research_signals as signals
from ._research_diagnostics import BAR, MIN_DISTINCT, close_rate, mode_windows, select_numbers
from ._research_pressure import profile
from ._research_regimes import describe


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


def sample(trace, window, location, q, params, *, flowing):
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
    part['pressure_bar'] = at_depth(part, location, flowing, q, params)
    part['pressure_bar'] = part.pressure_bar.where(np.isfinite(part.pressure_bar))
    tail = part.loc[tail.index]
    if tail.pressure_bar.isna().any():
        raise ParamError('Для части замеров на конце интервала не рассчитано давление на глубине.')
    info = describe(tail, '', begin, end, params)
    if not flowing and info['state'] != 'Условная стабилизация':
        raise ParamError('Остановка не достигла заданных порогов стабилизации давления.')
    return float(info['tail_median']), tail.date.iloc[-1], part, gaps.loc[part.index]


def calculate(data, diagnosis, params):
    active = diagnosis.rows.loc[diagnosis.active]
    available = active.index[active.q.gt(0) & np.isfinite(active.q)]
    ids = (select_numbers(params['diagnosis_modes'], available)
           if params['diagnosis_modes'].strip() else set(available))
    if not ids:
        raise ParamError('Для пересчёта нужны режимы с известным положительным дебитом.')
    rests = mode_windows(params['pressure_rests'], diagnosis.rows.index)
    sources = trace_choices(data, str(active.well.iloc[0]))
    names = (params['pressure_flow_record'], params['pressure_static_record'] or params['pressure_flow_record'])
    flow, rest = (sources.get(name) for name in names)
    if flow is None or rest is None:
        raise ParamError('Выберите рабочую запись и запись остановок для этой скважины.')
    flow_trace = read_trace(flow, params)
    rest_trace = (flow_trace if flow is rest else read_trace(rest, params)) if params['pressure_static_confirm'] else None
    flow_loc, rest_loc = str(flow.location.iloc[0]), str(rest.location.iloc[0])
    rows, values, segments = [], {}, []
    for mode in active.index.intersection(sorted(ids)):
        point = active.loc[mode]
        work, pause = diagnosis.windows.get(mode), rests.get(mode)
        audit = dict(mode=mode, q=point.q, res_report=plain(point.p_res * BAR), bh_report=plain(point.p_bh * BAR),
                     p_res=None, p_bh=None, dp2=None, rest_stamp=None, work_stamp=None,
                     static_source=names[1], flow_source=names[0])
        messages = []
        if work is not None:
            try:
                pb, stamp, series, gaps = sample(flow_trace, work, flow_loc, point.q, params, flowing=True)
                audit.update(p_bh=pb, work_stamp=stamp)
                segments.append((f'Рзаб · режим {mode}', series, gaps))
            except ParamError as exc:
                messages.append(f'Рзаб: {exc}')
        else:
            messages.append('Рзаб: задайте рабочий интервал UTC.')
        if rest_trace is None:
            messages.append('Рпл: подтвердите остановки по журналу ГДИ.')
        elif pause is None or work is None or pause[1] > work[0] or any(
                other[0] < work[0] and other[1] > pause[0] for other in diagnosis.windows.values()):
            messages.append('Рпл: укажите отдельную остановку непосредственно перед этой ступенью.')
        else:
            try:
                pr, stamp, series, gaps = sample(rest_trace, pause, rest_loc, 0, params, flowing=False)
                audit.update(p_res=pr, rest_stamp=stamp)
                segments.append((f'Давление в остановке перед режимом {mode}', series, gaps))
            except ParamError as exc:
                messages.append(f'Рпл: {exc}')
        pr, pb = audit['p_res'], audit['p_bh']
        if pr is not None and pb is not None:
            if pr > pb > 0:
                dp2 = (pr - pb) * (pr + pb)
                audit['dp2'] = dp2
                values[mode] = (pr / BAR, pb / BAR, dp2 / BAR**2)
            else:
                messages.append('Оценка Рпл должна быть выше Рзаб.')
        audit['status'] = ' '.join(messages) or 'Давления рассчитаны'
        rows.append(audit)
    corrected = active.loc[list(values)].copy()
    if values:
        corrected[['p_res', 'p_bh', 'dp2']] = list(values.values())
    return corrected, pd.DataFrame(rows), segments


def fit(points, audit, threshold, *, approve=False):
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
        pressure('res_report', 'Рпл отчёта'), pressure('p_res', 'Оценка Рпл перед режимом'),
        pressure('bh_report', 'Рзаб отчёта'), pressure('p_bh', 'Рзаб в конце режима'),
        Column('dp2', 'Пересчитанное ΔP²', 'бар²', 3, 'number'),
        Column('rest_stamp', 'Последний замер остановки UTC', kind='date'),
        Column('work_stamp', 'Последний замер отбора UTC', kind='date'),
        Column('static_source', 'Запись остановки'), Column('flow_source', 'Запись отбора'), Column('status', 'Проверка')],
        note='Оценка Рпл — медиана конца подтверждённой остановки. При неполном восстановлении используйте отдельную интерпретацию КВД. '
             'Рзаб — медиана конца рабочей ступени. При пересчёте потока дебит постоянен в пределах ступени.'))
    chart = Chart(f'research-pressure-{study_id}', 'Давление на глубине по ступеням ГДИ',
                  Axis('Время UTC', scale='time'), Axis('Давление, абс.', 'бар'))
    for label, segment, gaps in segments:
        chart.series.append(signals.pressure_series(label, segment, gaps))
    for key, stamp, label, color in [('p_res', 'rest_stamp', 'Оценка Рпл перед режимом', '#9d4c07'),
                                     ('p_bh', 'work_stamp', 'Рзаб в конце режима', '#007d87')]:
        values = audit.dropna(subset=[key, stamp])
        if len(values):
            chart.series.append(Series(label, values[stamp].tolist(), values[key].tolist(), 'points', color=color))
    if chart.series:
        result.charts.append(chart)
