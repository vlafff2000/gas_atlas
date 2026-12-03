"""Двухзонная балансовая модель объекта с фиксированной калибровкой."""
from dataclasses import dataclass
from datetime import date, timedelta
from math import copysign, isfinite, pi, sqrt


@dataclass(frozen=True)
class Calibration:
    inner_thickness: float
    outer_thickness: float
    initial_outer_pressure: float
    initial_inner_radius: float
    initial_contact_radius: float
    gas_exchange: float
    water_displacement: float
    water_influx: float
    inner_expansion: float
    inner_contraction: float
    drawdown: float
    buildup: float
    stabilization: float
    outer_gas_factor: float
    minimum_outer_width_pct: float
    z_a: float
    z_b: float
    z_c: float

    def z(self, pressure: float) -> float:
        return self.z_a * pressure * pressure - self.z_b * pressure + self.z_c


@dataclass(frozen=True)
class InitialState:
    date: date
    inner_pressure: float
    gas_inventory_fact: float | None = None


@dataclass(frozen=True)
class DailyInput:
    date: date
    gas_rate: float
    inner_pressure_fact: float | None = None
    object_pressure_fact: float | None = None


@dataclass(frozen=True)
class BalanceRow:
    date: date
    gas_rate: float | None
    inner_pressure: float
    inner_pressure_without_drawdown: float
    outer_pressure: float
    object_pressure: float
    contour_pressure: float
    inner_radius: float
    contact_radius: float
    inner_pore_volume: float
    outer_pore_volume: float
    inner_gas: float
    outer_gas: float
    gas_inventory: float
    gas_transfer: float
    water_rate: float
    drawdown_correction: float
    inner_pressure_fact: float | None
    object_pressure_fact: float | None
    inner_pressure_error: float | None
    object_pressure_error: float | None


def _positive(value: float, description: str) -> float:
    if not isfinite(value) or value <= 0:
        raise ValueError(f'{description} должно быть конечным положительным числом')
    return value


def _geometry(c: Calibration, inner: float, contact: float) -> tuple[float, float]:
    _positive(inner, 'Радиус внутренней зоны')
    _positive(contact - inner, 'Ширина внешней зоны')
    return (pi * inner**2 * c.inner_thickness / 1e6,
            (contact**2 - inner**2) * c.outer_thickness * pi * c.outer_gas_factor / 1e6)


def _row(c: Calibration, day: date, gas_rate: float | None, p1: float, p2: float,
         correction: float, inner: float, contact: float, volumes: tuple[float, float],
         g1: float, g2: float, transfer: float, fact1: float | None, fact_object: float | None) -> BalanceRow:
    q1, q2 = volumes
    total = _positive(g1 + g2, 'Общее количество газа')
    _positive(p1 + correction, 'Давление внутренней зоны')
    _positive(p2, 'Давление внешней зоны')
    # VBA Pkontur(GPO) = 77 + Y(GPO) * 1.105 / 10.
    contour = 77 + 1 / (0.1846674301 * ((q1 + q2) / 0.7)**(-0.3815131731)) * 1.105 / 10
    k_water = c.water_displacement if p2 >= contour else c.water_influx
    water = 1e6 / 31 * (p2 - contour) * k_water
    average = g1 / total * p1 + g2 / total * p2
    return BalanceRow(day, gas_rate, p1 + correction, p1, p2, average, contour,
                      inner, contact, q1, q2, g1, g2, total, transfer, water, correction,
                      fact1, fact_object, None if fact1 is None else fact1 - (p1 + correction),
                      None if fact_object is None else fact_object - average)


def calculate(c: Calibration, initial: InitialState, daily: list[DailyInput]) -> list[BalanceRow]:
    """Рассчитать исходную строку и последовательность суток в единицах Excel."""
    p1 = _positive(initial.inner_pressure, 'Начальное давление внутренней зоны')
    p2 = _positive(c.initial_outer_pressure, 'Начальное давление внешней зоны')
    if initial.gas_inventory_fact is not None:
        _positive(initial.gas_inventory_fact, 'Начальный фактический запас газа')
    inner, contact = c.initial_inner_radius, c.initial_contact_radius
    q1, q2 = _geometry(c, inner, contact)
    g1 = q1 * p1 / _positive(c.z(p1), 'Коэффициент Z внутренней зоны')
    g2 = q2 * p2 / _positive(c.z(p2), 'Коэффициент Z внешней зоны')
    result = [_row(c, initial.date, None, p1, p2, 0, inner, contact, (q1, q2), g1, g2, 0, p1, None)]
    for item in daily:
        prev = result[-1]
        try:
            if item.date != prev.date + timedelta(days=1):
                raise ValueError(f'ожидается следующая дата {prev.date + timedelta(days=1)}. Укажите нулевой расход для суток простоя')
            if not isfinite(item.gas_rate):
                raise ValueError('расход должен быть конечным числом')
            for fact in (item.inner_pressure_fact, item.object_pressure_fact):
                if fact is not None:
                    _positive(fact, 'Фактическое давление')
            p1_prev, p2_prev = prev.inner_pressure, prev.outer_pressure
            transfer = copysign(sqrt(c.gas_exchange * abs(p1_prev*p1_prev - p2_prev*p2_prev)), p1_prev - p2_prev)
            radius_shift = transfer * (c.inner_expansion if transfer > 0 else c.inner_contraction)
            # В книге M использует DT предыдущей строки, равный нулю при старте.
            water_volume = prev.water_rate if len(result) > 1 else 0
            raw_contact = sqrt(prev.contact_radius**2 + water_volume / pi / c.outer_thickness / c.outer_gas_factor) - radius_shift
            raw_inner = prev.inner_radius + radius_shift
            width_factor = (100 + c.minimum_outer_width_pct) / 100
            inner = min(raw_inner, prev.contact_radius / width_factor) if prev.water_rate < 0 else raw_inner
            contact = max(raw_contact, inner * width_factor) if prev.water_rate > 0 else raw_contact
            q1, q2 = _geometry(c, inner, contact)
            rate = item.gas_rate
            g1 = _positive(prev.inner_gas + rate - transfer, 'Количество газа внутренней зоны')
            g2 = _positive(prev.outer_gas + transfer, 'Количество газа внешней зоны')
            p1 = g1 / q1 * _positive(c.z(p1_prev), 'Коэффициент Z внутренней зоны')
            p2 = g2 / q2 * _positive(c.z(p2_prev), 'Коэффициент Z внешней зоны')
            correction = prev.drawdown_correction * c.stabilization + rate * (c.buildup if rate > 0 else c.drawdown)
            result.append(_row(c, item.date, rate, p1, p2, correction, inner, contact,
                               (q1, q2), g1, g2, transfer, item.inner_pressure_fact, item.object_pressure_fact))
        except (ValueError, OverflowError) as exc:
            raise ValueError(f'{item.date}: {exc}') from exc
    return result
