"""Признаки нестандартных ГДИ и проверяемый отбор режимов для ГДМ."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
import re

import numpy as np
import pandas as pd

from atlas import gdi_mode_qc, passport_card
from atlas.engine.modules import gdi as calculation
from ..contract import Axis, Chart, Column, Event, Note, ParamError, Series, Table, plain
from ..domain import DatasetKind as D
from . import _research_signals as signals
from . import _research_stage_alignment as alignment
from ._research_regimes import describe, manual_windows

BAR = .980665
REPEAT_Q = .07
PRESSURE_RES = .5
DP2_ABSOLUTE = 1.0
MIN_DISTINCT = 3
SPECIAL_METHOD = re.compile(r'изохрон|isochron|не\W*установив|не\W*стационар|transient|unsteady|импульс|\b(?:КВД|КПД)\b', re.I)
ISOCHRONAL = re.compile(r'изохрон|isochron', re.I)
STEADY = re.compile(r'установив|steady|flow.after.flow|стабилиз', re.I)
LOCATIONS = signals.TRACE_LOCATIONS


def close_rate(first, second):
    return abs(first - second) <= REPEAT_Q * max(first, second)


def material_change(first, second, relative):
    return abs(first - second) > max(DP2_ABSOLUTE, relative * max(first, second))


def numbered(points):
    frame = points.reset_index(drop=True).copy()
    frame.index += 1
    frame.index.name = 'mode'
    for column in ('q', 'dp2', 'p_res', 'p_bh'):
        values = pd.to_numeric(frame.get(column, np.nan), errors='coerce')
        frame[column] = pd.Series(values, index=frame.index, dtype=float)
    return frame


def select_numbers(text, available):
    fields = re.split(r'[\s,;]+', text.strip()) if text.strip() else []
    if not fields or any(not re.fullmatch(r'[1-9][0-9]{0,5}', field) for field in fields):
        raise ParamError('Укажите номера строк режимов через пробел или запятую.')
    numbers = {int(field) for field in fields}
    if not numbers <= set(available):
        raise ParamError('В списке есть отсутствующие или ранее исключённые режимы.')
    return numbers


def mode_windows(text, available):
    try:
        windows = manual_windows(text)
    except ValueError as exc:
        raise ParamError(str(exc)) from exc
    ids = [label for label, _, _ in windows]
    if len(set(ids)) != len(ids) or set(ids) - {str(n) for n in available}:
        raise ParamError('Укажите для каждого интервала уникальный номер из таблицы «Диагностика режимов».')
    return {int(label): (begin, end) for label, begin, end in windows}


def ordered_modes(frame, windows, confirmed):
    if windows and set(frame.index) <= windows.keys():
        return sorted(frame.index, key=lambda mode: windows[mode][0])
    return list(frame.index) if confirmed else []


@dataclass
class Diagnosis:
    rows: pd.DataFrame
    active: list[int]
    order: list[int]
    signs: dict[int, list[str]]
    blocked: set[int]
    candidates: set[int]
    unresolved: list[tuple[int, int]]
    special: bool
    comparable: bool
    windows: dict
    traces: list
    evidence: pd.DataFrame
    proposals: list
    unassigned: list
    isochronal: bool
    input_review: list[gdi_mode_qc.Mode]

    def recommended(self):
        return [mode for mode in self.active if mode not in self.candidates and mode not in self.blocked]

    def selection(self, params, threshold):
        variant = params['variant']
        if variant in ('screened', 'screened_all'):
            try:
                selected = gdi_mode_qc.selected_numbers(self.input_review, 'recommended' if variant == 'screened' else 'all')
            except ValueError as exc:
                raise ParamError(str(exc)) from exc
            ids = [n for n in self.active if n in selected]
        elif variant == 'manual':
            numbers = select_numbers(params['diagnosis_modes'], self.active)
            ids = [n for n in self.active if n in numbers]
        else:
            ids = self.recommended()
            if self.special:
                raise ParamError('Метод исследования требует отдельной интерпретации. Для передачи выберите вручную сопоставимые режимы.')
            if not self.comparable:
                raise ParamError('Для подсказки проверьте сопоставимость Рпл и согласованность ΔP² с давлениями по режимам.')
            if any(a in ids and b in ids for a, b in self.unresolved):
                raise ParamError('В подборе остались противоречивые режимы. Проверьте записи и утвердите их вручную.')
        if any(n in self.blocked for n in ids):
            raise ParamError('В выборке есть режимы без согласованных положительных Q, ΔP² и пары Рпл > Рзаб.')
        rows = self.rows.loc[ids]
        distinct = []
        for q in sorted(rows.q):
            if not distinct or not close_rate(q, distinct[-1]):
                distinct.append(q)
        if len(distinct) < MIN_DISTINCT:
            raise ParamError('Для передачи этой интерпретации в ГДМ нужны минимум три различимых положительных дебита.')
        model = calculation.analyze_study(rows, threshold)
        score = plain(model['r2_calc'])
        if score is None or score < threshold:
            raise ParamError(f'Подбор по выбранным режимам не прошёл порог R² = {threshold:g}.')
        return rows, model

    def add_tables(self, result, threshold):
        if self.input_review:
            result.tables.append(Table('research-input-review', 'Входной контроль режимов', pd.DataFrame([
                dict(mode=m.number, q=m.q / 1000 if m.q is not None else None, branch=m.branch,
                     residual=m.residual_pct, verdict=m.decision, note=' · '.join(m.notes))
                for m in self.input_review]), [
                Column('mode', 'Режим', kind='number'), Column('q', 'Q', 'тыс. м³/сут', 3, 'number'),
                Column('branch', 'Ход'), Column('residual', 'Отклонение ΔP²', '%', 1, 'number'),
                Column('verdict', 'Решение'), Column('note', 'Причина')],
                note='Режим «По входному контролю» применяет отбор из этой таблицы. Для ручного решения укажите номера режимов.'))
        rows = []
        for mode, row in self.rows.iterrows():
            selected = mode in self.active
            state = ('Исключён ранее' if not selected else 'Проверить исходные данные' if mode in self.blocked else
                     'Кандидат на снятие' if mode in self.candidates else 'На проверку' if self.signs[mode] else 'Без замечаний')
            rows.append({'mode': mode, 'q': row.q, 'dp2': row.dp2, 'state': state,
                         'evidence': '; '.join(self.signs[mode])})
        result.tables.append(Table('research-diagnostics', 'Диагностика режимов', pd.DataFrame(rows), [
            Column('mode', 'Строка режима', kind='number'), Column('q', 'Q', 'тыс. м³/сут', 3, 'number'),
            Column('dp2', 'ΔP²', '(кгс/см²)²', 3, 'number'), Column('state', 'Решение для проверки'),
            Column('evidence', 'Наблюдения')],
            note='Номера относятся к строкам выбранного ГДИ. Порядок испытания задаётся подтверждением порядка строк или интервалами UTC.'))
        alignment.add_proposals(result, self.proposals, self.unassigned)
        if self.isochronal and self.windows:
            add_isochronal_intervals(result, self.windows, self.traces)
        if not self.evidence.empty:
            result.tables.append(Table('research-diagnostics-trace', 'Проверка по записи давления и дебита', self.evidence, [
                Column('mode', 'Строка режима', kind='number'), Column('source', 'Канал'), Column('file', 'Файл'),
                Column('begin', 'Начало UTC', kind='date'), Column('end', 'Конец UTC', kind='date'),
                Column('tail_begin', 'Начало окна оценки UTC', kind='date'),
                Column('slope', 'Тренд P в конце', 'бар/ч', 3, 'number'), Column('spread', 'Размах P', 'бар', 3, 'number'),
                Column('q', 'Медиана Q в конце', 'тыс. м³/сут', 3, 'number'), Column('q_spread', 'Размах Q', '%', 2, 'number'),
                Column('choke', 'Последнее раскрытие КРУ', '%', 2, 'number'),
                Column('choke_spread', 'Изменение КРУ в конце', 'п.п.', 2, 'number'), Column('state', 'Оценка участка')]))
        elif self.windows:
            result.notes.append(Note('В указанных интервалах UTC нет пригодной записи давления этой скважины.', 'warning'))
        if self.special:
            result.notes.append(Note('Метод указан как переходный или изохронный. Оцените ступени по методике исследования и сверьте длительности и восстановления перед выбором для ГДМ.', 'warning'))
        if not self.order:
            result.notes.append(Note('Проверьте последовательность ступеней по журналу ГДИ. До подтверждения программа сравнивает точки по дебиту и не называет их ранними или поздними.'))
        try:
            self.selection({'variant': 'recommended'}, threshold)
        except ParamError as exc:
            result.notes.append(Note(f'Подбор по подсказке: {exc}', 'warning'))

    def decorate(self, chart, orientation):
        if self.order:
            path = self.rows.loc[self.order]
            path = path[(path.q > 0) & (path.dp2 > 0) & np.isfinite(path.q) & np.isfinite(path.dp2)]
            if len(path) >= 2:
                values = path.dp2 / path.q if orientation == 'linear' else path.dp2
                chart.series.append(Series('Ход исследования', path.q.tolist(), values.tolist(), 'line', markers=True,
                                           color='#7c3aed', dashed=True, labels=[f'Режим {n}' for n in path.index],
                                           captions=[str(n) for n in path.index], ids=path._point_id.tolist(), dataset=D.GDI))

    def trace_charts(self, study_id):
        if not self.traces:
            return []
        charts = {}
        for label, location, reference, clean, gaps in self.traces:
            key = reference
            if key not in charts:
                charts[key] = Chart(f'research-{study_id}-trace-{key}', f'Ход исследования · давление ({reference})',
                                    Axis('Время UTC', scale='time'), Axis('Давление', 'бар'))
            chart = charts[key]
            chart.series.append(signals.pressure_series(label, clean, gaps))
            for col, title, unit in (('q_thousand_m3_day', 'Дебит', 'тыс. м³/сут'), ('choke_pct', 'КРУ', '%')):
                if col in clean and clean[col].notna().any():
                    # КРУ и дебит могут приходить из разных записей.
                    axis = next((name for name, a in chart.right_axes() if a.label == title),
                                'y2' if chart.y2 is None else 'y3')
                    setattr(chart, axis, Axis(title, unit))
                    rows = clean.dropna(subset=[col])
                    chart.series.append(Series(f'{title} · {location} · {label}', rows.date, rows[col], 'points', axis=axis))
        for reference, chart in charts.items():
            records = {label for label, _, kind, _, _ in self.traces if kind == reference}
            chart.events = [Event(lo, f'Режим {n}', 'regime', x_end=hi) for n, (lo, hi) in self.windows.items()]
            chart.events.extend(Event(p['start'], f"Предложение · режим {p['mode']}", 'regime', x_end=p['end'])
                                for p in self.proposals if 'record' not in p or p['record'] in records)
            chart.events.extend(Event(p['start'], 'Интервал без привязки', 'other', x_end=p['end'])
                                for p in [item for item in self.unassigned if item['record'] in records][:75])
        return list(charts.values())


def construction_context(data, well, date):
    frame = data.get(D.CONSTRUCTION)
    if frame is None or not {'well', 'date', 'element'} <= set(frame):
        return None
    stamps = pd.to_datetime(frame.date, errors='coerce')
    mask = frame.well.astype(str).eq(well) & stamps.le(date)
    if not mask.any():
        return None
    stamp = stamps.loc[mask].max()
    part = frame.loc[mask & stamps.eq(stamp)]
    kinds = set(part.element.map(passport_card.classify))
    notes = []
    if 'tubing' in kinds:
        notes.append('НКТ: проверьте путь потока, внутренний диаметр и глубину башмака при оценке выноса жидкости.')
    if 'packer' in kinds:
        notes.append('Пакер: уточните гидравлическую связь затрубья с забоем перед интерпретацией давления.')
    if kinds & {'perf', 'filter', 'perf_liner', 'perf_nipple'}:
        notes.append('Фильтр/перфорация: возможное изменение сопротивления проверяйте по повторным ступеням и данным о выносе жидкости или частиц.')
    if 'casing' in kinds and 'tubing' not in kinds:
        notes.append('В снимке есть эксплуатационная колонна. Уточните фактический канал отбора и полноту сведений о НКТ.')
    return f'Конструкция на {stamp:%d.%m.%Y}. ' + ' '.join(notes) if notes else None


def inspect_traces(data, well, windows, params):
    traces, records = [], []
    if not windows:
        return traces, pd.DataFrame()
    lo = min(begin for begin, _ in windows.values())
    hi = max(end for _, end in windows.values())
    margin = pd.Timedelta(minutes=max(15, params['regime_min_minutes']))
    starts = {begin for begin, _ in windows.values()}
    for name, raw in signals.records(data, D.GDI_TRACE, well):
        raw = raw[raw.date.between(lo - margin, hi + margin)]
        if raw.empty:
            continue
        _, _, _, clean, gaps = signals.trace_data(raw)
        location = str(raw.location.iloc[0])
        reference = 'абс.' if raw.reference.iloc[0] == 'absolute' else 'изб.'
        if clean.empty:
            continue
        traces.append((name, LOCATIONS.get(location, location), reference, clean, gaps))
        for mode, (begin, end) in windows.items():
            shared = end in starts
            mask = clean.date.ge(begin) & (clean.date.lt(end) if shared else clean.date.le(end))
            part = clean[mask]
            if part.empty:
                continue
            row = describe(part, str(mode), begin, end, params)
            duration = min((end - begin).total_seconds(), params['regime_tail_min'] * 60)
            tail = part[part.date.ge(end - pd.Timedelta(seconds=duration))]
            tail_span = (tail.date.iloc[-1] - tail.date.iloc[0]).total_seconds() if len(tail) else 0
            elapsed = (end - tail.date.iloc[-1]).total_seconds() if len(tail) else duration
            covered = len(tail) >= 3 and tail_span >= duration / 2 and elapsed <= duration / 4 and not gaps.loc[tail.index].iloc[1:].any()
            q = tail['q_thousand_m3_day'].dropna() if 'q_thousand_m3_day' in tail else pd.Series(dtype=float)
            q_median = plain(q.median()) if len(q) else None
            q_spread = 100 * (q.max() - q.min()) / q_median if q_median is not None and q_median > 0 and len(q) >= 3 else None
            q_dates = tail.loc[q.index, 'date']
            q_checked = (q_spread is not None and (q_dates.max() - q_dates.min()).total_seconds() >= duration / 2
                         and (end - q_dates.max()).total_seconds() <= duration / 4 and covered)
            choke = part['choke_pct'].dropna() if 'choke_pct' in part else pd.Series(dtype=float)
            choke_tail = choke[choke.index.isin(tail.index)]
            choke_spread = float(choke_tail.max() - choke_tail.min()) if len(choke_tail) >= 2 else None
            state = row['state'] if covered else 'Конец режима покрыт неполно'
            records.append(dict(mode=mode, source=LOCATIONS.get(location, location) + f' ({reference})', file=raw.file.iloc[0],
                                begin=begin, end=end, tail_begin=end - pd.Timedelta(seconds=duration),
                                location=location, slope=row['slope'], spread=row['spread'], q=q_median, q_spread=q_spread,
                                state=state, choke=choke.iloc[-1] if len(choke) else None, choke_spread=choke_spread,
                                stable=covered and row['state'] == 'Условная стабилизация',
                                end_pressure=row['tail_median'], q_checked=q_checked,
                                absolute=reference == 'абс.'))
    return traces, pd.DataFrame(records)


def add_isochronal_intervals(result, windows, traces):
    rows = []
    previous_end = None
    for mode, (begin, end) in windows.items():
        rest = (begin - previous_end).total_seconds() / 60 if previous_end is not None else None
        recovery, status = rest_evidence(traces, previous_end, begin)
        rows.append(dict(mode=mode, start=begin, duration=(end - begin).total_seconds() / 60,
                         rest=rest, recovery=recovery, status=status))
        previous_end = end
    typical = float(np.median([row['duration'] for row in rows]))
    for row in rows:
        row['difference'] = 100 * (row['duration'] - typical) / typical
    result.tables.append(Table('research-isochronal', 'Выдержки изохронного ГДИ', pd.DataFrame(rows), [
        Column('mode', 'Строка режима', kind='number'), Column('start', 'Начало UTC', kind='date'),
        Column('duration', 'Отбор', 'мин', 2, 'number'), Column('rest', 'Пауза перед ступенью', 'мин', 2, 'number'),
        Column('difference', 'Отличие от медианы', '%', 1, 'number'),
        Column('recovery', 'Последнее Рзаб перед ступенью', 'бар абс.', 3, 'number'), Column('status', 'Данные о паузе')],
        note='Нулевой Q в записи конца паузы и забойный замер видны отдельно. Сопоставьте восстановления и удлинённую ступень с методикой ГДИ.'))


def rest_evidence(traces, start, end):
    if start is None or start >= end:
        return None, '—'
    last = []
    for _, location, reference, clean, gaps in traces:
        if location != LOCATIONS['downhole'] or reference != 'абс.':
            continue
        tail_begin = max(start, end - pd.Timedelta(minutes=2))
        tail = clean[clean.date.ge(tail_begin) & clean.date.lt(end)]
        if len(tail) < 3 or gaps.loc[tail.index].iloc[1:].any() or end - tail.date.iloc[-1] > (end - tail_begin) / 2:
            continue
        rate = tail.get('q_thousand_m3_day', pd.Series(dtype=float)).dropna()
        last.append((tail.pressure_bar.iloc[-1], len(rate) >= 3 and rate.eq(0).all()))
    if len(last) != 1:
        return None, 'Забойный замер конца паузы не подтверждён'
    pressure, shut = last[0]
    return pressure, 'В конце паузы измерен нулевой Q' if shut else 'Закрытие уточнить по журналу'


def diagnose(original, data, params):
    rows = numbered(original)
    active = rows.index[~rows._point_id.isin(data.excluded)].tolist()
    windows = mode_windows(params['diagnosis_windows'], rows.index)
    order = [n for n in ordered_modes(rows, windows, params['diagnosis_order']) if n in active]
    signs = {n: [] for n in rows.index}
    traces, evidence = inspect_traces(data, str(rows.well.iloc[0]), windows, params)
    proposals, unassigned, contextual_traces = alignment.proposals(data, rows, params, close_rate, windows)
    method = str(rows.method.iloc[0])
    special = bool(SPECIAL_METHOD.search(method))
    steady = not special and (params['diagnosis_steady'] or STEADY.search(method))
    relative = params['diagnosis_dp2_pct'] / 100
    blocked, candidates, unresolved = set(), set(), []
    pairs = {}
    compatible_reservoir = {}
    for mode, point in rows.iterrows():
        q, dp2, pl, bh = (plain(point.get(k)) for k in ('q', 'dp2', 'p_res', 'p_bh'))
        if q is None or dp2 is None or min(q, dp2) <= 0:
            blocked.add(mode)
            signs[mode].append('Нет положительной пары Q и ΔP²')
            continue
        pairs[mode] = q, dp2
        if pl is None or bh is None or not pl > bh > 0:
            blocked.add(mode)
            signs[mode].append('Нет пары Рпл > Рзаб > 0 для передачи')
        elif material_change(dp2, pl**2 - bh**2, .02):
            blocked.add(mode)
            signs[mode].append('ΔP² расходится с квадратами давлений БД')
        else:
            compatible_reservoir[mode] = pl
    valid = [n for n in active if n in pairs and n not in blocked]
    for row in evidence.itertuples():
        if row.mode not in active:
            continue
        if row.state == 'Есть изменения' and row.q_checked and row.q_spread <= 100 * REPEAT_Q:
            signs[row.mode].append(f'{row.source}: в конце режима давление меняется при близком к постоянному измеренном Q')
        elif row.q_checked and row.q_spread > 100 * REPEAT_Q:
            signs[row.mode].append(f'{row.source}: расход меняется в конце режима')
        if row.choke_spread is not None and row.choke_spread > 1:
            signs[row.mode].append(f'{row.source}: КРУ менялось в конце режима. Сверьте ступень с журналом')
    pressures = [compatible_reservoir[n] for n in valid]
    comparable = bool(pressures) and max(pressures) - min(pressures) <= PRESSURE_RES
    if not comparable and pressures:
        for mode in valid:
            signs[mode].append('Рпл меняется между режимами. Проверьте восстановления и базу отсчёта')
    rank = {n: i for i, n in enumerate(order)}
    for left, right in combinations([n for n in active if n in pairs], 2):
        q1, p1 = pairs[left]
        q2, p2 = pairs[right]
        if not material_change(p1, p2, relative):
            continue
        if close_rate(q1, q2):
            high, low = (left, right) if p1 > p2 else (right, left)
            improves = high in rank and low in rank and rank[high] < rank[low]
            signs[high].append(f'Выше ΔP² при близком Q к режиму {low}' + ('; позже ΔP² снизилась' if improves else ''))
            signs[low].append(f'Ниже ΔP² при близком Q к режиму {high}')
            unresolved.append((high, low))
            if improves and comparable and not special and high in valid and low in valid and stable_repeat(evidence, low, pairs[low][0], rows.loc[low, 'p_bh']):
                candidates.add(high)
                signs[high].append('Поздний повтор согласован с забойным замером и стабильным Q. Проверьте продувку, вынос жидкости и переходный режим')
        elif (q2 - q1) * (p2 - p1) < 0:
            for a, b in ((left, right), (right, left)):
                signs[a].append(f'Обратный наклон ΔP²(Q) относительно режима {b}')
            unresolved.append((left, right))
            early, late = (left, right) if q1 < q2 else (right, left)
            if (steady and comparable and early in rank and late in rank and rank[early] < rank[late]
                    and early in valid and late in valid
                    and transient_at_fixed_rate(evidence, early, pairs[early][0], rows.loc[early, 'p_bh'])
                    and stable_repeat(evidence, late, pairs[late][0], rows.loc[late, 'p_bh'])):
                candidates.add(early)
                signs[early].append(f'Нет устойчивого конца ступени: Рзаб ещё росло при стабильном Q. '
                                    f'Режим {late} при большем Q подтверждён забойной записью')
    for mode in bends(pairs, active, relative):
        signs[mode].append('Локальный перегиб ΔP²/Q(Q). Сверьте соседние ступени, условия испытания и PVT')
    input_records = []
    for mode in active:
        point = rows.loc[mode]
        values = [plain(point.get(k)) for k in ('q', 'p_res', 'p_bh', 'dp2')]
        input_records.append((mode, *(v * factor if v is not None else None
                                       for v, factor in zip(values, (1000, BAR, BAR, BAR**2)))))
    input_review = gdi_mode_qc.assess(input_records, order=order, method=method,
                                     threshold=params.get('input_mode_threshold', gdi_mode_qc.DEFAULT_THRESHOLD))
    plotted = {trace[0]: trace for trace in [*traces, *contextual_traces]}
    return Diagnosis(rows, active, order, signs, blocked, candidates, unresolved, special, comparable,
                     windows, list(plotted.values()), evidence, proposals, unassigned, bool(ISOCHRONAL.search(method)), input_review)


def bends(pairs, active, relative):
    """Локальные отклонения от хорды на линеаризованной кривой без близких дебитов."""
    rates = sorted((q, y / q, mode) for mode, (q, y) in pairs.items() if mode in active)
    if len(rates) < 4:
        return []
    out = []
    for (q0, y0, _), (q1, y1, middle), (q2, y2, _) in zip(rates, rates[1:], rates[2:]):
        if close_rate(q0, q1) or close_rate(q1, q2):
            continue
        expected = y0 + (y2 - y0) * (q1 - q0) / (q2 - q0)
        if material_change(y1 * q1, expected * q1, relative):
            out.append(middle)
    return out


def checked_tail(evidence, mode, q, bottom):
    if evidence.empty:
        return None
    rows = evidence[evidence['mode'].eq(mode)]
    pressure = rows[rows.location.eq('downhole') & rows.absolute]
    # Нужен замер у забоя, согласованный с отчётом, и независимая проверка Q.
    if (len(pressure) != 1 or pressure.state.iloc[0] == 'Конец режима покрыт неполно' or
            abs(pressure.end_pressure.iloc[0] - bottom * BAR) > PRESSURE_RES or rows.choke_spread.gt(1).any()):
        return None
    measured = rows[rows.q_checked & rows.q.gt(0)]
    if measured.empty or not all(measured.q_spread.le(100 * REPEAT_Q) & measured.q.apply(lambda value: close_rate(q, value))):
        return None
    return pressure.iloc[0]


def stable_repeat(evidence, mode, q, bottom):
    tail = checked_tail(evidence, mode, q, bottom)
    return tail is not None and bool(tail.stable)


def transient_at_fixed_rate(evidence, mode, q, bottom):
    tail = checked_tail(evidence, mode, q, bottom)
    return tail is not None and tail.state == 'Есть изменения' and tail.slope > 0
