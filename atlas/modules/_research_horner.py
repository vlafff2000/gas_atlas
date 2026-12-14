"""Диаграмма Хорнера для КВД газовой скважины по табличному псевдодавлению."""
from __future__ import annotations

import re

import numpy as np
import pandas as pd
from scipy.optimize import brentq

from ..contract import Axis, Chart, Column, Note, Series, Table
from ._research_rate_history import parse_rate_history, radial_skin, superposition_coordinate


class PseudoPressure:
    """Интеграл 2P/(μZ) с нулём на нижней отметке PVT.

    Между точками линейно интерполируется подынтегральная функция.
    Единицы входа: абсолютные бар, мПа·с, Z безразмерен.
    """

    def __init__(self, text):
        rows = []
        for number, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                fields = re.split(r'[;\t ]+', line.strip())
                if len(fields) != 3:
                    raise ValueError
                rows.append([float(field.replace(',', '.')) for field in fields])
            except ValueError as exc:
                raise ValueError(f'PVT, строка {number}: нужны P, μ и Z через пробел, табуляцию или точку с запятой.') from exc
        if len(rows) < 2:
            raise ValueError('Укажите хотя бы две строки PVT.')
        table = np.array(sorted(rows), dtype=float)
        self.table = table
        self.pressure, viscosity, z = table.T
        steps = np.diff(self.pressure)
        if not np.isfinite(table).all() or np.any(table <= 0) or np.any(steps <= 0):
            raise ValueError('P, μ и Z должны быть положительными и конечными, давления не должны повторяться.')
        self.integrand = 2 * self.pressure / viscosity / z
        if not np.isfinite(self.integrand).all():
            raise ValueError('Недопустимый диапазон подынтегральной функции PVT.')
        self.integral = np.r_[0., np.cumsum(steps * (self.integrand[:-1] + self.integrand[1:]) / 2)]
        if not np.isfinite(self.integral).all() or np.any(np.diff(self.integral) <= 0):
            raise ValueError('Проверьте диапазон значений PVT.')

    def __call__(self, pressure):
        p = np.asarray(pressure, dtype=float)
        i = np.clip(np.searchsorted(self.pressure, p, side='right') - 1, 0, len(self.pressure) - 2)
        dx = p - self.pressure[i]
        slope = (self.integrand[i + 1] - self.integrand[i]) / (self.pressure[i + 1] - self.pressure[i])
        value = self.integral[i] + dx * (self.integrand[i] + .5 * dx * slope)
        return np.where((p >= self.pressure[0]) & (p <= self.pressure[-1]), value, np.nan)

    def inverse(self, value):
        if not 0 <= value <= self.integral[-1]:
            return None
        return float(brentq(lambda p: float(self(p)) - value, self.pressure[0], self.pressure[-1]))


def radial_kh(slope, q_thousand, temperature_c):
    """kh (мД·м) из наклона m(P) по log10(H) для радиального притока.

    Q задан при 20 °C, 101325 Па и Z=1. Бар²/(мПа·с) переводим в Па²/(Па·с).
    """
    standard_rate = q_thousand * 1000 / 86400
    slope_si = abs(slope) * 1e13
    kh_si = standard_rate * 101325 * (temperature_c + 273.15) * np.log(10) / (2 * np.pi * 293.15 * slope_si)
    return kh_si / 9.869233e-16


def horner(result, part, gaps, elapsed, record, params, *, estimated=False):
    variable = params['horner_method'] == 'variable'
    method = 'Суперпозиция дебитов' if variable else 'Хорнер'
    if (not estimated and str(part.location.iloc[0]) != 'downhole') or not params['horner_confirm']:
        result.notes.append(Note('Для радиального анализа нужны забойные замеры и подтверждение радиального режима.',
                                 level='warning'))
        return
    if estimated:
        method += ' · расчётное Рзаб'
    history = None
    if variable:
        try:
            history = parse_rate_history(params['horner_rate_history'])
        except ValueError as exc:
            result.notes.append(Note(str(exc), level='warning'))
            return
    elif params['flow_hours'] <= 0:
        result.notes.append(Note('Укажите длительность предшествующего постоянного дебита.', level='warning'))
        return
    duration = history[0][0] / 3600 if history else params['flow_hours']
    q_ref = history[-1][1] if history else params['horner_q']
    if str(part.reference.iloc[0]) != 'absolute' and params['atmosphere'] <= 0:
        result.notes.append(Note('Для избыточных давлений задайте атмосферное давление.', level='warning'))
        return
    lo, hi = params['horner_from_s'], params['horner_to_s']
    if not 0 < lo < hi:
        result.notes.append(Note('Укажите положительные границы подбора после остановки в секундах.', level='warning'))
        return
    try:
        pseudo = PseudoPressure(params['horner_pvt'])
    except ValueError as exc:
        result.notes.append(Note(str(exc), level='warning'))
        return

    absolute = str(part.reference.iloc[0]) == 'absolute'
    snapshot = part.loc[elapsed.gt(0)].assign(elapsed=elapsed)
    snapshot['absolute'] = snapshot.pressure_bar if absolute else snapshot.pressure_bar + params['atmosphere']
    snapshot['pseudo'] = pseudo(snapshot['absolute'])
    if history:
        snapshot['horner'] = superposition_coordinate(snapshot.elapsed, history)
        result.tables.append(Table('horner-rate-history', 'Ступени отбора до остановки', pd.DataFrame(
            history, columns=['age', 'q']), [
                Column('age', 'До остановки', 'с', kind='number'),
                Column('q', 'Q после переключения', 'тыс. м³/сут', kind='number')], collapsed=True))
    else:
        snapshot['horner'] = np.log1p(duration * 3600 / snapshot.elapsed) / np.log(10)
    result.tables.append(Table('horner-pvt', 'Исходная таблица PVT', pd.DataFrame(pseudo.table, columns=['p', 'mu', 'z']), [
        Column('p', 'Давление абс.', 'бар', kind='number'), Column('mu', 'Вязкость', 'мПа·с', kind='number'),
        Column('z', 'Z', kind='number')], collapsed=True))
    chosen = snapshot[snapshot.elapsed.between(lo, hi)]
    column = Axis('Псевдодавление', 'бар²/(мПа·с)')
    axis = Axis('Σ(ΔQ/Qпосл)·log₁₀(1 + tᵢ/Δt)' if variable else 'log₁₀[(tработы + Δt)/Δt]')
    prefix = 'superposition' if variable else 'horner'
    chart = Chart(f'{prefix}-{record}', f'КВД · {method}', axis, column)
    chart.series.append(Series('Расчёт в диапазоне PVT' if estimated else 'Замеры в диапазоне PVT', snapshot.horner, snapshot.pseudo, 'points', color='#2563eb'))
    result.charts.append(chart)
    covered = snapshot.pseudo.notna()
    if not covered.all():
        result.notes.append(Note(f'За пределами таблицы PVT: {int((~covered).sum())} замеров.', level='warning'))
    if len(chosen) < 3 or chosen.pseudo.isna().any() or gaps.reindex(chosen.index, fill_value=False).iloc[1:].any():
        result.notes.append(Note('Нужны хотя бы три замера в выбранном непрерывном интервале, целиком внутри PVT.', level='warning'))
        return
    x, y = chosen.horner.to_numpy(), chosen.pseudo.to_numpy()
    if not np.isfinite(x).all() or np.ptp(x) < 1e-8 or np.ptp(y) == 0:
        result.notes.append(Note('Выбранный участок не даёт устойчивого подбора.', level='warning'))
        return
    slope, intercept = np.polyfit(x, y, 1)
    if not np.isfinite([slope, intercept]).all() or slope >= 0:
        result.notes.append(Note('Наклон на выбранном участке несовместим с восстановлением давления после отбора.', level='warning'))
        return
    fit = slope * x + intercept
    r_squared = float(1 - np.sum((y - fit)**2) / np.sum((y - y.mean())**2))
    extrapolated = pseudo.inverse(intercept)
    chart.series.append(Series('Выбранный участок', x, y, 'points', color='#d97706', symbol='diamond'))
    first, last = int(np.argmin(x)), int(np.argmax(x))
    chart.series.append(Series('Линия подбора', [float(x[first]), float(x[last])],
                               [float(fit[first]), float(fit[last])], 'line', color='#d97706'))
    chart.series.append(Series('Экстраполяция', [0., float(x[first])], [float(intercept), float(fit[first])],
                               'line', color='#a16207', dash='dash'))
    result.tables.append(Table('horner-fit', f'{method} по псевдодавлению', pd.DataFrame([{
        'count': len(chosen), 'start': chosen.date.iloc[0], 'end': chosen.date.iloc[-1],
        'flow_hours': duration, 'slope': slope, 'intercept': intercept, 'r2': r_squared,
        'extrapolated': extrapolated
    }]), [Column('count', 'Замеров', kind='number'), Column('start', 'Первый замер UTC', kind='date'),
         Column('end', 'Последний замер UTC', kind='date'), Column('flow_hours', 'От начала отбора до остановки', 'ч', kind='number'),
         Column('slope', 'Наклон', 'бар²/(мПа·с)', kind='number'),
         Column('intercept', 'Пересечение при X = 0', 'бар²/(мПа·с)', kind='number'),
         Column('r2', 'R²', kind='number'), Column('extrapolated', 'Экстраполяция давления, абс.', 'бар', kind='number')],
        note='Экстраполяция зависит от выбранного интервала и заданной истории отбора. '
             'Высокий R² сам по себе не подтверждает радиальный режим.'))
    diagnostics = chosen.assign(fit=fit, residual=y-fit)
    result.tables.append(Table('horner-points', 'Точки радиального подбора', diagnostics, [
        Column('date', 'Время UTC', kind='date'), Column('elapsed', 'После остановки', 'с', kind='number'),
        Column('absolute', 'Замеренное давление, абс.', 'бар', kind='number'),
        Column('horner', 'Координата X', kind='number'),
        Column('pseudo', 'Псевдодавление', 'бар²/(мПа·с)', kind='number'),
        Column('fit', 'По линии подбора', 'бар²/(мПа·с)', kind='number'),
        Column('residual', 'Замер минус подбор', 'бар²/(мПа·с)', kind='number')], collapsed=True))
    if q_ref > 0 and params['horner_temperature'] is not None:
        temp = params['horner_temperature']
        kh = radial_kh(slope, q_ref, temp)
        h = params['horner_thickness']
        result.tables.append(Table('horner-rock', 'Параметры радиального участка', pd.DataFrame([{
            'q': q_ref, 'temperature': temp, 'h': h or None, 'kh': kh, 'k': kh / h if h > 0 else None,
        }]), [Column('q', 'Q перед остановкой', 'тыс. м³/сут', kind='number'),
              Column('temperature', 'Температура пласта', '°C', kind='number'),
              Column('h', 'Эффективная толщина', 'м', kind='number'), Column('kh', 'Оценка kh', 'мД·м', 3, 'number'),
              Column('k', 'Оценка проницаемости', 'мД', 3, 'number')],
            note='Оценка по наклону псевдодавления в модели радиального притока. '
                 'Q приведён к 20 °C, 1,01325 бар и Z=1. Проницаемость k = kh/h доступна при заданной толщине.'))
        if not variable and params['skin_enabled']:
            add_skin(result, params, pseudo, extrapolated, slope, kh / h if h > 0 else None)
    else:
        result.notes.append(Note('Для оценки kh нужны расход перед остановкой и температура пласта.'))
    if extrapolated is None:
        result.notes.append(Note('Экстраполяция вышла за пределы PVT. Давление не определено.', level='warning'))


def add_skin(result, params, pseudo, extrapolated, slope, k):
    pwf, porosity, ct, radius = (params[key] for key in ('skin_pwf', 'skin_porosity', 'skin_ct', 'skin_radius'))
    if not params['skin_confirm'] or k is None or min(pwf, porosity, ct, radius) <= 0:
        result.notes.append(Note('Для оценки скина нужны подтверждённый радиальный приток до остановки, измеренное Рзаб, '
                                 'эффективная толщина, пористость, общая сжимаемость и радиус скважины.'))
        return
    if extrapolated is None or pwf >= extrapolated or not np.isfinite(pseudo(pwf)):
        result.notes.append(Note('Для скина предостановочное Рзаб должно быть ниже экстраполяции КВД, оба давления в диапазоне PVT.',
                                 level='warning'))
        return
    viscosity = float(np.interp(extrapolated, pseudo.pressure, pseudo.table[:, 1]))
    drop = float(pseudo(extrapolated) - pseudo(pwf))
    try:
        skin = radial_skin(drop, slope, params['flow_hours'] * 3600, k, porosity, viscosity, ct, radius)
    except ValueError as exc:
        result.notes.append(Note(str(exc), level='warning'))
        return
    result.tables.append(Table('horner-skin', 'Оценка кажущегося скина', pd.DataFrame([{
        'skin': skin, 'pwf': pwf, 'pi': extrapolated, 'porosity': porosity, 'ct': ct, 'radius': radius, 'mu': viscosity,
    }]), [Column('skin', 'Кажущийся скин', decimals=3, kind='number'),
          Column('pwf', 'Рзаб перед остановкой, абс.', 'бар', kind='number'),
          Column('pi', 'Экстраполяция КВД, абс.', 'бар', kind='number'),
          Column('porosity', 'Пористость', kind='number'), Column('ct', 'Сжимаемость', 'бар⁻¹', kind='number'),
          Column('radius', 'Радиус', 'м', kind='number'), Column('mu', 'Вязкость при экстраполяции', 'мПа·с', kind='number')],
        note='Бесконечно действующая радиальная модель при постоянном дебите и постоянной пьезопроводности. '
             'Оценка включает дополнительные потери при этом дебите, в том числе возможную нелинейную фильтрацию.'))
