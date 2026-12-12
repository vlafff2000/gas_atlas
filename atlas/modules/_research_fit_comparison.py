"""Проверка чувствительности интерпретации к составу ступеней."""
from __future__ import annotations

import math
import re

import numpy as np
import pandas as pd

from atlas.engine.modules import gdi as calculation
from ..contract import Column, Note, ParamError, Series, Table, plain
from ._research_diagnostics import select_numbers


def working_rates(text, observed):
    if not text.strip():
        return sorted(set(float(q) for q in (observed.min(), observed.median(), observed.max())))
    try:
        values = [float(value.replace(',', '.')) for value in re.split(r'[;\s]+', text.strip()) if value]
    except ValueError:
        raise ParamError('Введите рабочие дебиты через пробел или точку с запятой.') from None
    if not values or len(values) > 20 or any(not math.isfinite(q) or not 0 < q <= 100000 for q in values):
        raise ParamError('Введите до 20 положительных рабочих дебитов в тыс. м³/сут (до 100 000).')
    return sorted(set(values))


def variants(diagnosis, params, fit_all, threshold):
    full = diagnosis.rows.loc[diagnosis.active]
    valid = full[np.isfinite(full.q) & np.isfinite(full.dp2) & full.q.gt(0) & full.dp2.gt(0)]
    if valid.empty:
        return []
    choices = [('all', 'Все действующие режимы', valid, fit_all, '')]
    for key, name, modes in [
        ('recommended', 'По диагностике', diagnosis.recommended() if diagnosis.candidates or diagnosis.blocked else []),
        ('manual', 'По выбору инженера', manual_modes(diagnosis, params)),
    ]:
        if not modes:
            continue
        selected = diagnosis.rows.loc[modes]
        selected = selected[selected.index.isin(valid.index)]
        if selected.empty:
            continue
        model = calculation.analyze_study(selected, threshold)
        try:
            diagnosis.selection({**params, 'variant': key}, threshold)
        except ParamError as exc:
            status = str(exc)
        else:
            status = 'Можно утвердить'
        choices.append((key, name, selected, model, status))
    return choices


def manual_modes(diagnosis, params):
    if params['variant'] != 'manual' or not params['diagnosis_modes'].strip():
        return []
    try:
        numbers = select_numbers(params['diagnosis_modes'], diagnosis.active)
    except ParamError:
        return []
    return [mode for mode in diagnosis.active if mode in numbers]


def model_values(model):
    return tuple(plain(model[key]) for key in ('a_calc', 'b_calc', 'r2_calc'))


def add_comparison(result, choices, params):
    if not choices or len(choices) == 1 and choices[0][0] == 'all' and not params['diagnosis_eval_q'].strip():
        return
    first, _, full, baseline, _ = choices[0]
    try:
        rates = working_rates(params['diagnosis_eval_q'], full.q)
    except ParamError as exc:
        result.notes.append(Note(str(exc), 'warning'))
        return
    a0, b0, _ = model_values(baseline) if first == 'all' else (None, None, None)
    pres = plain(full.p_res.dropna().median())
    coefficients, prediction = [], []
    for _, name, points, model, status in choices:
        low, high = float(points.q.min()), float(points.q.max())
        a, b, r2 = model_values(model)
        coefficients.append(dict(variant=name, modes=', '.join(map(str, points.index)), a=a, b=b, r2=r2,
                                 low=low, high=high, status=status or 'Исходный подбор'))
        if a is None or b is None:
            continue
        for q in rates:
            value = a * q + b * q**2
            original = a0 * q + b0 * q**2 if a0 is not None and b0 is not None else None
            delta = 100 * (value - original) / original if original else None
            depression = value / (pres + math.sqrt(pres**2 - value)) if pres and pres > 0 and 0 <= value <= pres**2 else None
            prediction.append(dict(variant=name, q=q, value=value, delta=delta, depression=depression,
                                   range='В диапазоне замеров' if low <= q <= high else 'Экстраполяция'))
    result.tables.append(Table('research-fit-variants', 'Сравнение вариантов интерпретации', pd.DataFrame(coefficients), [
        Column('variant', 'Выборка'), Column('modes', 'Режимы'), Column('a', 'a', decimals=5, kind='number'),
        Column('b', 'b', decimals=6, kind='number'), Column('r2', 'R² на своей выборке', decimals=4, kind='number'),
        Column('low', 'Q от', 'тыс. м³/сут', 3, 'number'), Column('high', 'Q до', 'тыс. м³/сут', 3, 'number'),
        Column('status', 'Оценка')],
        note='Сравните диапазон испытанных расходов и прогноз. R² посчитан для собственной выборки каждого варианта.'))
    if prediction:
        pressure = f' ΔP приведена к общей медиане Рпл {pres:.3f} кгс/см².' if pres else ''
        result.tables.append(Table('research-fit-prediction', 'Прогноз на рабочих дебитах', pd.DataFrame(prediction), [
            Column('variant', 'Выборка'), Column('q', 'Q', 'тыс. м³/сут', 3, 'number'),
            Column('value', 'ΔP²', '(кгс/см²)²', 3, 'number'), Column('depression', 'ΔP', 'кгс/см²', 3, 'number'),
            Column('delta', 'ΔP² к исходному подбору', '%', 2, 'number'), Column('range', 'Положение Q')],
            note='За пределами измеренного диапазона прогноз является экстраполяцией.' + pressure))


def decorate_variants(chart, orientation, choices):
    seen = set()
    for key, label, rows, model, status in choices:
        if key == 'all':
            seen.add(tuple(rows.index))
            continue
        numbers = tuple(rows.index)
        a, b, _ = model_values(model)
        if (key not in ('trace', 'huber') and numbers in seen) or a is None or b is None:
            continue
        seen.add(numbers)
        q = np.linspace(float(rows.q.min()), float(rows.q.max()), 80)
        y = a + b * q if orientation == 'linear' else a * q + b * q**2
        if key == 'trace':
            observed = rows.dp2 / rows.q if orientation == 'linear' else rows.dp2
            chart.series.append(Series('Пересчитанные режимы', rows.q.tolist(), observed.tolist(), 'points', color='#8251b3'))
        chart.series.append(Series(label, q.tolist(), y.tolist(), 'line', width=2.5, dashed=status != 'Можно утвердить',
                                   color='#008a70' if key == 'recommended' else '#b45309', tooltip=status))
