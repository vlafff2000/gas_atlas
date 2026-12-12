"""Устойчивость двучленной индикаторной кривой к составу ступеней расхода."""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from atlas.engine.modules import gdi
from ..contract import Column, Note, ParamError, Stat, Table
from ._research_diagnostics import SPECIAL_METHOD, close_rate
from .gdi import study_key

LABEL = 'Хьюбер по ΔP²/Q'


def stages(rows):
    """Границы относительно минимума группы, чтобы цепочка близких Q не слила весь диапазон."""
    groups = []
    for mode, q in rows.q.sort_values(kind='stable').items():
        if not groups or not close_rate(q, rows.at[groups[-1][0], 'q']):
            groups.append([])
        groups[-1].append(mode)
    return groups


def robust(rows, pct):
    groups = stages(rows)
    if len(groups) < 4:
        raise ParamError('Для устойчивого подбора нужны минимум четыре различимые ступени Q.')
    q, y = rows.q.to_numpy(float), rows.dp2.to_numpy(float)
    reduced = y / q
    scale = np.median([np.median(reduced[rows.index.get_indexer(ids)]) for ids in groups])
    weights = np.zeros(len(rows))
    for ids in groups:
        weights[rows.index.get_indexer(ids)] = 1 / len(ids)
    # Безразмерные коэффициенты близки по масштабу. Каждая ступень имеет суммарный вес 1.
    design = np.column_stack((np.ones(len(rows)), q / q.max()))
    cutoff = pct / 100

    def objective(x):
        residual = design @ x - reduced / scale
        psi = np.clip(residual, -cutoff, cutoff)
        return weights @ (psi * (residual - psi / 2)), design.T @ (weights * psi)

    solution = minimize(objective, [0.5, 0.5], jac=True, method='L-BFGS-B',
                        bounds=[(0, None), (0, None)], options={'gtol': 1e-10, 'ftol': 1e-14})
    if not solution.success or not np.isfinite(solution.x).all():
        raise ParamError('Подбор Хьюбера не сошёлся. Проверьте диапазон Q и ΔP².')
    a, b = solution.x * [scale, scale / q.max()]
    return dict(a_calc=float(a), b_calc=float(b), r2_calc=gdi.r_squared(q, y, a, b))


def robust_selection(diagnosis, params, threshold, approve=False):
    if diagnosis.special or not diagnosis.comparable or diagnosis.blocked.intersection(diagnosis.active):
        raise ParamError('Для подбора Хьюбера проверьте метод, общее Рпл и согласованность давлений режимов.')
    rows = diagnosis.rows.loc[diagnosis.active]
    fit = robust(rows, params['huber_pct'])
    if approve:
        if diagnosis.unresolved or diagnosis.candidates:
            raise ParamError('Сначала проверьте противоречивые режимы и кандидатов на снятие.')
        if fit['r2_calc'] < threshold:
            raise ParamError(f'Подбор Хьюбера не прошёл порог R² = {threshold:g} на исходных точках.')
    return rows, fit


def review(result, diagnosis, params, threshold, choices):
    """Контроль исключением группы. За пределами оставшихся Q результат только справочный."""
    use_huber = params['variant'] == 'huber'
    if use_huber:
        try:
            rows, fit = robust_selection(diagnosis, params, threshold)
        except ParamError as exc:
            result.notes.append(Note(str(exc), 'warning'))
            return
        status = 'Можно утвердить'
        if diagnosis.unresolved or diagnosis.candidates or fit['r2_calc'] < threshold:
            status = 'Только для сравнения. Проверьте режимы и порог R².'
            result.notes.append(Note(status, 'warning'))
        choices.append(('huber', LABEL, rows, fit, status))
    elif not choices:
        return
    else:
        key = {'recommended': 'recommended', 'manual': 'manual', 'trace': 'trace'}.get(params['variant'], 'all')
        choice = next((v for v in choices if v[0] == key), None)
        if choice is None:
            return
        _, _, rows, fit, _ = choice
    groups = stages(rows)
    result.summary.extend([Stat('Режимов в проверке', str(len(rows))), Stat('Различимых ступеней Q', str(len(groups)))])
    if len(groups) < 4 or diagnosis.special:
        if len(groups) < 4:
            result.notes.append(Note('Проверка устойчивости требует четырёх ступеней Q. После снятия одной должны остаться хотя бы три.'))
        return
    report = evaluate(rows, groups, params['diagnosis_dp2_pct'], params['huber_pct'] if use_huber else None)
    if len(report) < len(rows):
        result.notes.append(Note('Для проверки Хьюбера нужно пять различных ступеней Q.' if use_huber and len(groups) < 5
                                 else 'Часть проверочных подборов не сошлась.', 'warning'))
    if not report:
        return
    frame = pd.DataFrame(report)
    errors = frame.loc[frame.inside, 'error'].abs().dropna()
    if not errors.empty:
        result.summary.append(Stat('Макс. ошибка внутри диапазона', f'{errors.max():.1f} %'.replace('.', ','),
                                   'Поочерёдно исключается ступень со всеми повторами. Крайние Q не учитываются.'))
    flagged = frame.loc[frame.status.eq('Проверить'), 'mode']
    if len(flagged):
        result.notes.append(Note('Проверьте режимы ' + ', '.join(map(str, flagged)) +
                                 '. Прогноз без их ступени расходится с замерами. Точки сохранены.', 'warning'))
    method = LABEL if use_huber else 'МНК по ΔP²'
    result.tables.append(Table('research-stability', 'Устойчивость подбора по ступеням', frame, [
        Column('mode', 'Режим', kind='number'), Column('removed', 'Без режимов'),
        Column('q', 'Q', 'тыс. м³/сут', 3, 'number'), Column('value', 'Замер ΔP²', '(кгс/см²)²', 3, 'number'),
        Column('expected', 'Прогноз ΔP²', '(кгс/см²)²', 3, 'number'), Column('error', 'Замер к прогнозу', '%', 2, 'number'),
        Column('a', 'A без ступени', decimals=6, kind='number'), Column('b', 'B без ступени', decimals=8, kind='number'),
        Column('status', 'Оценка')],
        note=f'{method}. Временно убираем близкие Q (различие до 7 % от большего относительно минимума ступени). '
             f'Ошибка = 100 × (замер / прогноз − 1). Допуск ±{params["diagnosis_dp2_pct"]:g} %. '
             'Экстраполяция показана отдельно. Проверяется пересчёт по точкам, в том числе при просмотре коэффициентов отчёта.'))


def evaluate(rows, groups, tolerance, huber_pct=None):
    report = []
    for group in groups:
        train = rows.drop(index=group)
        if huber_pct is not None:
            if len(groups) < 5:
                continue
            try:
                trial = robust(train, huber_pct)
            except ParamError:
                continue
            a, b = trial['a_calc'], trial['b_calc']
        else:
            a, b, _ = gdi.fit(train.q, train.dp2)
        if a is None:
            continue
        for mode, point in rows.loc[group].iterrows():
            q = point.q
            prediction = a*q + b*q*q
            error = (point.dp2 / prediction - 1) * 100 if prediction > 0 else None
            inside = train.q.min() <= q <= train.q.max()
            report.append(dict(mode=mode, removed=', '.join(map(str, group)), q=q, value=point.dp2,
                               expected=prediction, error=error, a=a, b=b, inside=inside,
                               status='Экстраполяция' if not inside else
                               'Проверить' if error is None or abs(error) > tolerance else 'В допуске'))
    return report


def screen(result, chosen, tolerance):
    records = []
    for key, study in gdi.prepare(chosen).groupby(gdi.KEYS, sort=False, dropna=False):
        rows = study.loc[study.q.gt(0) & study.dp2.gt(0) & np.isfinite(study.q) & np.isfinite(study.dp2)].reset_index(drop=True)
        groups = stages(rows)
        maximum = rate = None
        if SPECIAL_METHOD.search(str(key[2])):
            status = 'Отдельная методика'
        elif len(groups) < 4:
            status = 'Меньше 4 ступеней'
        else:
            report = evaluate(rows, groups, tolerance)
            inside = [r for r in report if r['inside'] and r['error'] is not None]
            if inside:
                worst = max(inside, key=lambda r: abs(r['error']))
                maximum, rate = abs(worst['error']), worst['q']
            if maximum is not None and maximum > tolerance:
                status = 'Проверить'
            elif maximum is None or len(report) < len(rows):
                status = 'Неполная проверка'
            else:
                status = 'В допуске'
        records.append(dict(zip(gdi.KEYS, key), card=study_key(key), steps=len(groups), rate=rate, error=maximum, status=status))
    if not records:
        return
    frame = pd.DataFrame(records).sort_values('error', ascending=False, kind='stable')
    result.summary.append(Stat('Выше допуска по ступеням', str(frame.status.eq('Проверить').sum())))
    result.tables.append(Table('gdi-stability', 'Проверка устойчивости ГДИ', frame, [
        Column('well', 'Скважина'), Column('date', 'Дата', kind='date'), Column('method', 'Метод'), Column('study', 'Номер'),
        Column('steps', 'Ступеней Q', kind='number'), Column('rate', 'Q при макс. ошибке', 'тыс. м³/сут', 3, 'number'),
        Column('error', 'Макс. ошибка', '%', 2, 'number'), Column('card', 'Карточка ГДИ'), Column('status', 'Оценка')],
        note=f'МНК по положительным Q и ΔP². Максимум |замер / прогноз − 1| по внутренним ступеням. '
             f'Допуск ±{tolerance:g} %. Близкие Q до 7 % проверяются вместе. Оценка относится только к устойчивости подбора.'))
