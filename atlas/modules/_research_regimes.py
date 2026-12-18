"""Предварительные границы режимов и статистика по исходной записи."""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..contract import Column, Event, Note, Table


def propose_boundaries(frame, pressure_delta, min_seconds):
    """Поиск устойчивых изменений медианы давления или измеренного Q.

    Границы локализуем по скачку на исходной записи. Окно из трёх точек
    по обе стороны не даёт одиночному выбросу сформировать новый режим.
    """
    pressure = frame.pressure_bar.to_numpy(dtype=float)
    channels = [(pressure, pressure_delta)]
    q = None
    if 'q_thousand_m3_day' in frame and frame.q_thousand_m3_day.notna().sum() >= 6:
        q = frame.q_thousand_m3_day.to_numpy(dtype=float)
        q_delta = max(float(np.nanmax(np.abs(q))) * .05, .01)
        channels.append((q, q_delta))
    if 'choke_pct' in frame and frame.choke_pct.notna().sum() >= 6:
        channels.append((frame.choke_pct.to_numpy(dtype=float), 2.0))
    size = len(frame)
    if size < 6:
        return []
    strength = np.zeros(size)
    rate_edges = np.zeros(size, dtype=bool)
    for signal, threshold in channels:
        windows = np.lib.stride_tricks.sliding_window_view(signal, 3)
        medians = np.median(windows, axis=1)
        support = np.ptp(windows, axis=1)
        jumps = np.abs(np.diff(signal)[2:-2]) / threshold
        shift = np.abs(medians[3:] - medians[:-3]) / threshold
        quiet = (support[3:] <= threshold) & (support[:-3] <= threshold)
        score = np.where(quiet & (shift >= 1) & (jumps >= .6), shift, 0)
        if signal is q:
            rate_edges[3:size-2] = score > 0
        strength[3:size-2] = np.maximum(strength[3:size-2], np.nan_to_num(score))
    seconds = (frame.date - frame.date.iloc[0]).dt.total_seconds().to_numpy()
    # Плавный переход между полками. Ищем начало направленного
    # изменения сглаженного P, а не каждую точку длинного фронта.
    smooth = pd.Series(pressure).rolling(3, center=True, min_periods=2).median().to_numpy()
    step = np.diff(smooth)
    active = np.sign(step) * (np.abs(step) >= pressure_delta / 30)
    edges = np.flatnonzero(np.diff(np.r_[0, active, 0]))
    for a, b in zip(edges, edges[1:]):
        if not active[a] or b - a < 2 or a < 2:
            continue
        change = abs(smooth[b] - smooth[a])
        if change >= pressure_delta and np.ptp(smooth[a-2:a+1]) < pressure_delta / 2:
            strength[a+1] = max(strength[a+1], change / pressure_delta)
    candidates = np.flatnonzero(strength > 0)
    # Сильнейшая точка в окрестности, затем соблюдение минимальной длительности.
    # Массив допустимости ограничивает работу при длинной шумной записи.
    allowed = (seconds >= min_seconds) & (seconds[-1] - seconds >= min_seconds)
    chosen = []
    # Измеренная ступень Q важнее запаздывающей реакции давления.
    for i in candidates[np.lexsort((-strength[candidates], ~rate_edges[candidates]))]:
        if allowed[i]:
            chosen.append(i)
            lo = seconds.searchsorted(seconds[i] - min_seconds, side='right')
            hi = seconds.searchsorted(seconds[i] + min_seconds, side='left')
            allowed[lo:hi] = False
    return sorted(chosen)


def manual_windows(text):
    windows = []
    for i, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            label, start, end = [field.strip() for field in line.split(';')]
            start = pd.to_datetime(start, format='ISO8601', utc=True).tz_convert(None)
            end = pd.to_datetime(end, format='ISO8601', utc=True).tz_convert(None)
            if not label or pd.isna(start) or pd.isna(end) or start >= end:
                raise ValueError
        except (ValueError, AttributeError) as exc:
            raise ValueError(f'Строка {i}: нужны название; начало UTC; конец UTC. Начало должно быть раньше конца.') from exc
        windows.append((label, start, end))
    windows.sort(key=lambda item: item[1])
    if any(right[1] < left[2] for left, right in zip(windows, windows[1:])):
        raise ValueError('Интервалы ручной разметки пересекаются.')
    return windows


def describe(part, label, start, end, params):
    pressure = part.pressure_bar
    tail = part[part.date.ge(end - pd.Timedelta(minutes=params['regime_tail_min']))]
    dt = (tail.date - tail.date.iloc[0]).dt.total_seconds().to_numpy() / 3600 if len(tail) else np.array([])
    slope = float(np.polyfit(dt, tail.pressure_bar, 1)[0]) if len(dt) >= 3 and dt[-1] > 0 else None
    spread = float(tail.pressure_bar.max() - tail.pressure_bar.min()) if len(tail) >= 3 else None
    stable = slope is not None and abs(slope) <= params['regime_max_slope'] and spread <= params['regime_max_range']
    q = part.dropna(subset=['q_thousand_m3_day']) if 'q_thousand_m3_day' in part else part.iloc[:0]
    # Давление для Q берём из той же строки, не переносим его с конца режима.
    paired = q.iloc[-1] if not q.empty else None
    row = dict(regime=label, start=start, end=end, count=len(part), minutes=(end - start).total_seconds() / 60,
               first=pressure.iloc[0], last=pressure.iloc[-1], minimum=pressure.min(), maximum=pressure.max(),
               mean=pressure.mean(), median=pressure.median(), tail_mean=tail.pressure_bar.mean(),
               tail_median=tail.pressure_bar.median(), slope=slope, spread=spread,
               temperature_change=None, q=None, q_date=None, pressure_at_q=None,
               state='Условная стабилизация' if stable else 'Есть изменения' if slope is not None else 'Мало замеров')
    if 'temperature_c' in part:
        temperature = part.temperature_c.dropna()
        if len(temperature) >= 2:
            row['temperature_change'] = temperature.iloc[-1] - temperature.iloc[0]
    if paired is not None:
        row.update(q=paired.q_thousand_m3_day, q_date=paired.date, pressure_at_q=paired.pressure_bar)
    return row


def add_regimes(result, chart, frame, gaps, params):
    if frame.empty:
        return
    mode = params['regime_mode']
    windows = []
    if mode == 'manual':
        try:
            windows = manual_windows(params['regime_windows'])
        except ValueError as exc:
            result.notes.append(Note(str(exc), level='warning'))
            return
    pieces = []
    for _, block in frame.groupby(gaps.cumsum(), sort=False):
        if mode == 'manual':
            for index, (label, lo, hi) in enumerate(windows):
                shared_boundary = index + 1 < len(windows) and hi == windows[index + 1][1]
                upper = block.date.lt(hi) if shared_boundary else block.date.le(hi)
                part = block[block.date.ge(lo) & upper]
                if not part.empty:
                    pieces.append((label, part))
        else:
            breaks = [0, *propose_boundaries(block, params['regime_pressure_delta'], params['regime_min_minutes'] * 60), len(block)]
            for lo, hi in zip(breaks, breaks[1:]):
                pieces.append((f'Кандидат {len(pieces) + 1}', block.iloc[lo:hi]))
    if not pieces:
        result.notes.append(Note('В указанных интервалах нет измерений.'))
        return
    if mode == 'auto':
        result.notes.append(Note('Предварительные границы по изменению давления, расхода или раскрытия КРУ. '
                                 'Сверьте кандидаты с журналом и подтвердите границы вручную.'))
    rows = []
    for label, part in pieces:
        start, end = part.date.iloc[0], part.date.iloc[-1]
        rows.append(describe(part, label, start, end, params))
        if len(chart.events) < 200:
            chart.events.append(Event(start, label, 'regime', x_end=end if end > start else None))
    if len(rows) > 200:
        result.notes.append(Note('На графике показаны первые 200 границ. Полный список доступен в таблице.'))
    result.tables.append(Table('trace-regime-analysis', 'Статистика режимов', pd.DataFrame(rows), [
        Column('regime', 'Режим'), Column('start', 'Первый замер UTC', kind='date'),
        Column('end', 'Последний замер UTC', kind='date'), Column('minutes', 'Длительность записи', 'мин', 2, 'number'),
        Column('count', 'Замеров', kind='number'), Column('first', 'P в начале', 'бар', 3, 'number'),
        Column('last', 'P в конце', 'бар', 3, 'number'), Column('mean', 'Среднее P', 'бар', 3, 'number'),
        Column('median', 'Медиана P', 'бар', 3, 'number'), Column('minimum', 'Минимум P', 'бар', 3, 'number'),
        Column('maximum', 'Максимум P', 'бар', 3, 'number'), Column('tail_mean', 'Среднее в конце', 'бар', 3, 'number'),
        Column('tail_median', 'Медиана в конце', 'бар', 3, 'number'),
        Column('slope', 'Тренд в конце', 'бар/ч', 3, 'number'), Column('spread', 'Размах в конце', 'бар', 3, 'number'),
        Column('temperature_change', 'Изменение температуры', '°C', 2, 'number'),
        Column('q', 'Последний Q с парой P', 'тыс. м³/сут', 3, 'number'), Column('q_date', 'Время пары UTC', kind='date'),
        Column('pressure_at_q', 'P в момент Q', 'бар', 3, 'number'), Column('state', 'По записи давления')],
        note='Пропуски разделяют интервалы. Критерии применены к последнему участку по доступным замерам. '
             'Условная стабилизация давления не подтверждает установившийся приток.', collapsed=True))


def recovery_candidates(result, frame, gaps, params):
    """Только гипотезы остановки. Не подставляем их в интерпретацию."""
    rows = []
    delta = params['regime_pressure_delta']
    duration = params['regime_min_minutes'] * 60
    for _, block in frame.groupby(gaps.cumsum(), sort=False):
        if len(block) < 6:
            continue
        p = block.pressure_bar.to_numpy(dtype=float)
        q = (block.q_thousand_m3_day.to_numpy(dtype=float) if 'q_thousand_m3_day' in block
             else np.full(len(p), np.nan))
        starts = set(propose_boundaries(block, delta, duration))
        # При измеренном Q отметка остановки точнее скачка давления.
        stops = set(np.flatnonzero((q[:-1] > 0) & (q[1:] == 0)) + 1)
        limit = len(p)
        ends = {}
        for i in sorted(starts | stops, reverse=True):
            ends[i] = limit
            if i in stops or np.median(p[i:i+3]) < np.median(p[i-3:i]):
                limit = i
        flow_indices = np.flatnonzero(np.isfinite(q) & (q != 0))
        for i in sorted(ends):
            if rows and block.date.iloc[i] <= rows[-1]['end']:
                continue
            before = np.median(p[max(0, i-3):i])
            if i not in stops and np.median(p[i:i+3]) <= before:
                continue
            until = ends[i]
            flow = flow_indices.searchsorted(i)
            if flow < len(flow_indices):
                until = min(until, flow_indices[flow])
            if until - i < 4:
                continue
            lo, hi = block.date.iloc[i], block.date.iloc[until-1]
            rise = np.median(p[until-3:until]) - before
            if (hi - lo).total_seconds() < duration or rise < delta:
                continue
            rows.append(dict(start=lo, end=hi, rise=rise,
                             reason='Q снизился до нуля, давление выросло' if i in stops
                             else 'Рост давления, проверьте остановку по журналу'))
    if rows:
        result.tables.append(Table('recovery-candidates', 'Возможные интервалы КВД', pd.DataFrame(rows), [
            Column('start', 'Начало UTC', kind='date'), Column('end', 'Конец UTC', kind='date'),
            Column('rise', 'Рост давления', 'бар', 3, 'number'), Column('reason', 'Признак')],
            collapsed=True, note='Рост давления может соответствовать снижению дебита без остановки.'))
