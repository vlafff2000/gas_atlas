"""Суперпозиция ступеней дебита и оценка скина по радиальной модели."""
from __future__ import annotations

import math

import numpy as np


def parse_rate_history(text):
    """Пары времени в секундах до остановки и дебита после переключения."""
    history = []
    for line_no, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            age, rate = (float(field.strip().replace(',', '.')) for field in line.split(';'))
        except ValueError as exc:
            raise ValueError(f'Строка {line_no}: укажите секунды до остановки и Q через точку с запятой.') from exc
        if not (math.isfinite(age) and math.isfinite(rate) and 0 < age <= 315_000_000 and 0 <= rate <= 10_000):
            raise ValueError(f'Строка {line_no}: допустимы положительное время до остановки и Q от 0 до 10 000.')
        if history and age >= history[-1][0]:
            raise ValueError('Историю нужно вводить в порядке событий: секунды до остановки строго убывают.')
        history.append((age, rate))
    if not history or history[0][1] <= 0 or history[-1][1] <= 0:
        raise ValueError('Укажите историю от начала отбора до последнего положительного дебита перед остановкой.')
    return history


def superposition_coordinate(elapsed, history):
    """Σ(ΔQ/Qпосл)·log10(1 + время от переключения до остановки / Δt).

    Формула использует Q=0 до первого события и после остановки. Ступени
    суммируются без построения большой матрицы точек × события.
    """
    t = np.asarray(elapsed, dtype=float)
    coordinate = np.zeros_like(t)
    reference = history[-1][1]
    # Суммирование по интервалам эквивалентно сумме по скачкам и устойчивее
    # для больших перепадов Q: здесь отсутствует вычитание больших вкладов.
    ends = [age for age, _ in history[1:]] + [0.]
    for (age, rate), end in zip(history, ends):
        coordinate += (rate / reference) * np.log1p((age - end) / (t + end))
    return coordinate / math.log(10)


def radial_skin(drop, slope, duration_s, permeability_md, porosity, viscosity_mpas, ct_bar_inv, radius_m):
    """Кажущийся скин при постоянном отборе в бесконечно действующем пласте.

    drop — разность псевдодавлений между экстраполяцией КВД и замером
    непосредственно перед остановкой. ct — общая сжимаемость системы.
    """
    k_si = permeability_md * 9.869233e-16
    denominator = porosity * (viscosity_mpas * .001) * (ct_bar_inv / 1e5)
    radius_squared = radius_m**2
    if denominator <= 0 or radius_squared <= 0:
        raise ValueError('Проверьте пористость, вязкость, общую сжимаемость и радиус.')
    diffusivity = k_si / denominator
    time_factor = 4 * diffusivity * duration_s / radius_squared
    if not math.isfinite(time_factor) or time_factor < 25:
        raise ValueError('Приток до остановки слишком короткий для логарифмического приближения линейного источника.')
    slope_ln = abs(slope) / math.log(10)
    return .5 * (drop / slope_ln - math.log(time_factor) + 0.5772156649015329)
