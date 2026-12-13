"""Расчёт сезонного графика отбора и выгрузка управления скважинами."""
from __future__ import annotations

import math
import re
from pathlib import Path
from zipfile import BadZipFile

import numpy as np
import pandas as pd
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from scipy.optimize import linprog

from .contract import ParamError
from .engine.core.loader import well_ids, normalize_groups

WELL_HEADER = 'Скважина'
RATE_HEADER = 'Q проектный, тыс. м³/сут'
MODEL_HEADER = 'Имя в модели'
MONTH_NAMES = 'JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC'.split()
VOLUME_TOL = 1e-7


def number(raw, label):
    try:
        value = float(str(raw).strip().replace(',', '.'))
    except (ValueError, TypeError):
        value = math.nan
    if not math.isfinite(value) or value < 0:
        raise ParamError(f'{label} — нужно неотрицательное число.')
    return value


def read_limits(path):
    if Path(path).suffix.lower() != '.xlsx':
        raise ParamError('Выберите книгу проектных расходов в формате XLSX.')
    try:
        book = load_workbook(path, read_only=True, data_only=True)
    except (OSError, InvalidFileException, BadZipFile, ValueError, KeyError) as exc:
        raise ParamError(f'Не удалось открыть книгу проектных расходов ({exc}).') from exc
    try:
        rows = book.active.values
        headers = [str(x or '').strip() for x in next(rows, ())]
        if not {WELL_HEADER, RATE_HEADER} <= set(headers):
            raise ParamError('На активном листе в первой строке нужны колонки «Скважина» и «Q проектный, тыс. м³/сут».')
        index_well, index_q = headers.index(WELL_HEADER), headers.index(RATE_HEADER)
        index_name = headers.index(MODEL_HEADER) if MODEL_HEADER in headers else None
        result = []
        wells, names = set(), set()
        for row_number, row in enumerate(rows, 2):
            raw_well, raw_q = row[index_well], row[index_q]
            raw_name = row[index_name] if index_name is not None else None
            if all(x is None or not str(x).strip() for x in (raw_well, raw_q, raw_name)):
                continue
            well = str(well_ids(pd.Series([raw_well])).iloc[0]).removeprefix('№').strip()
            name = str(raw_name if raw_name is not None else well).strip()
            if isinstance(raw_name, float) and raw_name.is_integer():
                name = str(int(raw_name))
            if not well or not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
                raise ParamError(f'Строка {row_number} — проверьте номер скважины и имя в модели (латиница, цифры, точка, дефис или подчёркивание).')
            if well in wells or name.upper() in names:
                raise ParamError(f'Строка {row_number} — повтор скважины или имени в модели ({well}, {name}).')
            wells.add(well)
            names.add(name.upper())
            result.append((well, name, number(raw_q, f'Строка {row_number}, проектный расход')))
        if not result:
            raise ParamError('В книге нет строк с проектными расходами.')
        return result
    finally:
        book.close()


def month_intervals(start, end):
    return [(str(m), max(start, m.start_time.date()), min(end, m.end_time.date()))
            for m in pd.period_range(start, end, freq='M')]


def assignments(text):
    seen = set()
    for line in text.splitlines():
        if not line.strip():
            continue
        key, sep, value = line.partition('=')
        key = key.strip()
        if not sep or not key or key in seen:
            raise ParamError(f'Проверьте строку «{line.strip()}». Укажите один раз «название=значение».')
        seen.add(key)
        yield key, value.strip()


def monthly_pressures(text, months):
    values = {}
    for key, raw in assignments(text):
        value = number(raw, f'Рпл за {key}')
        if key not in months or value <= 0:
            raise ParamError(f'Укажите месяц внутри сезона и положительное Рпл ({key}).')
        values[key] = value
    return values


def allocate(capacity, tech, params):
    """Млн м³. Точные цели — равенства, доступный объём — верхняя граница."""
    groups = list(capacity.index)
    months = list(capacity.columns)
    shape = capacity.shape
    upper = capacity.to_numpy().ravel()
    total = np.ones(shape).ravel()
    season = params['season_volume']
    rows, targets = [], []
    if season > 0:
        rows.append(total)
        targets.append(season)
    seen_groups = set()
    for label, raw in assignments(params['group_targets']):
        group = normalize_groups(pd.Series([label])).iloc[0]
        if group not in groups or group in seen_groups:
            raise ParamError(f'Проверьте группу «{label}» в целях. Используйте название из таблицы доступных объёмов.')
        seen_groups.add(group)
        row = np.zeros(shape)
        row[groups.index(group), :] = 1
        value = number(raw.removesuffix('%'), f'Цель группы {label}')
        if raw.endswith('%'):
            if value > 100:
                raise ParamError(f'Доля группы {label} должна быть от 0 до 100 %.')
            rows.append(row.ravel() - total * value / 100)
            targets.append(0)
        else:
            rows.append(row.ravel())
            targets.append(value)
    seen_months = set()
    for label, raw in assignments(params['monthly_targets']):
        group_label, sep, month = label.partition('|')
        group = normalize_groups(pd.Series([group_label.strip()])).iloc[0] if sep else None
        month = month.strip() if sep else label
        if month not in months or (sep and group not in groups):
            raise ParamError(f'Проверьте месяц (ГГГГ-ММ) и группу в накопленной цели «{label}».')
        if (group, month) in seen_months:
            raise ParamError(f'Повтор накопленной цели «{label}».')
        seen_months.add((group, month))
        row = np.zeros(shape)
        if group is None:
            row[:, :months.index(month) + 1] = 1
        else:
            row[groups.index(group), :months.index(month) + 1] = 1
        rows.append(row.ravel())
        targets.append(number(raw, f'Накопленный объём на конец {label}'))
    bounds = [(0., v) for v in upper]
    first = linprog(-total, A_eq=rows or None, b_eq=targets or None, bounds=bounds, method='highs')
    if not first.success:
        return None
    if not season:
        season = float(first.x.sum())
        rows.append(total)
        targets.append(season)
    if season <= VOLUME_TOL:
        return np.zeros(shape)

    # Сохраняем пропорции там, где техническая карта и обязательные цели оставили свободу.
    baseline = upper * season / upper.sum()
    if params['use_tech'] and tech.notna().any().any():
        tech_values = tech.to_numpy().ravel()
        baseline = np.where(np.isnan(tech_values), baseline, tech_values)
    # При равных условиях штрафуем концентрацию отклонения в одной группе или месяце.
    # Кусочно-линейный штраф на основе касательных к квадрату относительной ошибки.
    from scipy.sparse import csr_matrix, eye, hstack, vstack
    size = len(upper)
    diagonal = eye(size, format='csr')
    scale = np.maximum(upper, 0.01)
    inequalities, rhs = [], []
    for fraction in (0.005, 0.02, 0.05, 0.1, 0.2, 0.35, 0.5, 0.75, 1.0, 2.0):
        slope = 2 * fraction
        for sign in (-1, 1):
            inequalities.append(hstack([sign * slope * diagonal, -diagonal]))
            rhs.append(sign * slope * baseline + fraction ** 2 * scale)
    deviation = linprog(
        np.r_[np.zeros(size), np.ones(size)], A_eq=hstack([csr_matrix(rows), csr_matrix((len(rows), size))]), b_eq=targets,
        A_ub=vstack(inequalities), b_ub=np.concatenate(rhs), bounds=bounds + [(0, None)] * size, method='highs')
    if not deviation.success:
        return None
    return np.clip(deviation.x[:size], 0, upper).reshape(shape)


def model_group_names(groups, active_groups, text):
    """Имена уже существующих групп модели, без изменения GRUPTREE."""
    configured = {}
    known = list(groups)
    for source, target in assignments(text):
        group = normalize_groups(pd.Series([source])).iloc[0]
        if group not in known or group in configured:
            raise ParamError(f'Проверьте название группы «{source}» в сопоставлении с моделью.')
        configured[group] = target
    names = {group: configured.get(group, group) for group in active_groups}
    for group, name in names.items():
        if not re.fullmatch(r"[A-Za-z0-9_.-][A-Za-z0-9_. -]*", name):
            raise ParamError(f'Укажите имя группы «{group}» в модели, например «{group}=GSP_9».')
    if len({v.upper() for v in names.values()}) != len(names):
        raise ParamError('Несколько групп Атласа сопоставлены с одной группой модели.')
    return names


def schedule(frame, end, kind='withdrawal', group_mapping=''):
    """Цели групп, индивидуальные ограничения и закрытие скважин после сезона."""
    from datetime import timedelta

    def dates(day):
        return f'DATES\n {day.day} {MONTH_NAMES[day.month - 1]} {day.year} /\n/'

    def deck_rate(rate):
        return math.floor(rate * 1000 * 1e6) / 1e6

    injection = kind == 'injection'
    group_keyword, group_control = ('GCONINJE', 'GAS RATE') if injection else ('GCONPROD', 'GRAT 2*')
    well_keyword = 'WCONINJE' if injection else 'WCONPROD'
    planned = frame.groupby(['start', 'group'], sort=True).rate.sum()
    active_groups = list(planned[planned.gt(VOLUME_TOL)].index.get_level_values('group').unique())
    group_names = model_group_names(frame.group.unique(), active_groups, group_mapping)
    active = sorted(set(frame.loc[frame.rate.gt(VOLUME_TOL), 'model']))
    lines = ['-- Gas Atlas: group forecast, METRIC (Sm3/day, bar)',
             '-- Use existing WELSPECS and GRUPTREE group membership.']
    if not injection:
        lines.append('-- WELDRAW drawdown limits remain active until changed.')
    written_limits = {}
    for step, (day, rows) in enumerate(frame.groupby('start', sort=True)):
        lines.append(dates(day))
        if step == 0:
            lines.extend(['WGRUPCON', *(f" '{name}' YES /" for name in active), '/'])
        lines.append(well_keyword)
        drawdown = []
        for row in rows.itertuples():
            field = 'GAS ' if injection else ''
            rate_field = '' if injection else '2* '
            if row.rate > VOLUME_TOL:
                lines.append(f" '{row.model}' {field}OPEN GRUP {rate_field}{deck_rate(row.maximum):.6f} /")
                if not injection and written_limits.get(row.model) != row.dp:
                    drawdown.append(f" '{row.model}' {row.dp * 0.980665:.6f} GAS /")
                    written_limits[row.model] = row.dp
            else:
                lines.append(f" '{row.model}' {field}SHUT GRUP {rate_field}0 /")
        lines.extend(['/', group_keyword])
        for group in active_groups:
            lines.append(f" '{group_names[group]}' {group_control} {deck_rate(planned.get((day, group), 0)):.6f} /")
        lines.append('/')
        if drawdown:
            lines.extend(['WELDRAW', *drawdown, '/'])
    lines.extend([dates(end + timedelta(days=1)), group_keyword])
    lines.extend(f" '{group_names[group]}' {group_control} 0 /" for group in active_groups)
    lines.extend(['/', 'WELOPEN'])
    lines.extend(f" '{name}' SHUT /" for name in sorted(set(frame.model)))
    return ('\n'.join([*lines, '/', ''])).encode('ascii')
