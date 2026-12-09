"""Консервативный фильтр одиночных выбросов в измерениях реагирования."""
from __future__ import annotations

from collections.abc import Collection

import numpy as np
import pandas as pd

from .response import RESPONSE_FIELDS, SURFACE_FIELDS, display_values

# Минимум в исходных единицах (уровень в м, давления в кгс/см²).
MIN_JUMP = {'level': 20., 'pressure': 5., 'p_excess': 5., 'p_wellhead': 5.}
MAX_GAP_DAYS = 120
NOISE_MULTIPLIER = 4


def isolated_jumps(dates, values, min_jump):
    """Индексы выбросов, локальный прогноз и минимальное отклонение для исключения."""
    if len(values) < 5:
        return np.array([], dtype=int), np.array([]), np.array([])
    windows = np.lib.stride_tricks.sliding_window_view(values, 5)
    times = np.lib.stride_tricks.sliding_window_view(dates, 5)
    steps = np.diff(times, axis=1)
    nearby = ((steps > 0) & (steps <= MAX_GAP_DAYS)).all(axis=1)
    before_two, before, center, after, after_two = windows.T
    duration = steps[:, 1] + steps[:, 2]
    fraction = np.divide(steps[:, 1], duration, out=np.zeros_like(duration), where=duration > 0)
    expected = before + (after - before) * fraction
    local_noise = np.maximum.reduce([np.abs(before - before_two), np.abs(after - before), np.abs(after_two - after)])
    threshold = np.maximum(min_jump, NOISE_MULTIPLIER * local_noise)
    # Выход за обе соседние точки, а не просто резкий переход между режимами.
    separated = ((center - before > threshold) & (center - after > threshold)
                 | (before - center > threshold) & (after - center > threshold))
    picked = nearby & separated
    return np.flatnonzero(picked) + 2, expected[picked], threshold[picked]


def filter_outliers(frame: pd.DataFrame, manometer_wells: Collection[str] = ()) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Вернуть расчётный ряд без вылетов и объяснения. Исходная таблица не меняется."""
    if frame.empty:
        return frame, pd.DataFrame()
    working = frame.reset_index(drop=True)
    records = []
    masks = {}
    for (well, _), group in working.groupby(['well', 'horizon'], sort=False, dropna=False, observed=True):
        group = group.dropna(subset=['date']).sort_values('date', kind='stable')
        if len(group) < 5:
            continue
        duplicates = set()
        if str(well) in manometer_wells and {'p_excess', 'p_wellhead'}.issubset(group.columns):
            hidden = group.p_excess.notna() & display_values(group, 'p_excess', manometer_wells).isna()
            duplicates.update(group.index[hidden])
        dates = pd.to_datetime(group.date).to_numpy(dtype='datetime64[ns]')
        days = (dates - dates[0]) / np.timedelta64(1, 'D')
        for field in RESPONSE_FIELDS:
            if field not in group:
                continue
            values = pd.to_numeric(group[field], errors='coerce').to_numpy(dtype=float, na_value=np.nan)
            present = np.isfinite(values)
            row_positions = np.flatnonzero(present)
            points, expected, threshold = isolated_jumps(days[present], values[present], MIN_JUMP[field])
            if not len(points):
                continue
            if field in SURFACE_FIELDS:
                others = [name for name in SURFACE_FIELDS if name != field and name in group]
                switches = days[~present & group[others].notna().any(axis=1).to_numpy()]
                if len(switches):
                    earlier = np.searchsorted(switches, days[row_positions[points - 1]], side='right')
                    later = np.searchsorted(switches, days[row_positions[points + 1]], side='left')
                    keep = earlier == later
                    points, expected, threshold = points[keep], expected[keep], threshold[keep]
            for position, baseline, limit in zip(row_positions[points], expected, threshold):
                row = group.iloc[position]
                records.append({'well': row.well, 'horizon': row.horizon, 'date': row.date,
                                'field': field, 'value': values[position], 'expected': baseline, 'limit': limit})
                index = group.index[position]
                masks.setdefault(field, []).append(index)
                # Удаление Руст не должно проявлять скрытую копию того же замера как Ризб.
                if field == 'p_wellhead' and index in duplicates:
                    masks.setdefault('p_excess', []).append(index)
    if not records:
        return frame, pd.DataFrame()
    filtered = working.copy()
    for field, indices in masks.items():
        filtered.loc[indices, field] = np.nan
    filtered.index = frame.index
    return filtered, pd.DataFrame(records)
