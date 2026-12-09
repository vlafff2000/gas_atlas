"""Однофазный расчёт по двум участкам подтверждённого пути давления.

До патрубка статический газ, после патрубка — труба постоянного сечения.
Температура, Z и вязкость постоянны. Все вычисления ведутся в СИ.
"""
from __future__ import annotations

import math

import numpy as np


def dry_gas_density_factor(gravity, temperature_c, z):
    """Множитель K из уравнения плотности газа rho = K P."""
    return .028965 * gravity / (8.314462618 * z * (temperature_c + 273.15))


def darcy_factor(reynolds, roughness_ratio):
    if reynolds < 2300:
        return 64 / reynolds
    turbulent = (-1.8 * math.log10((roughness_ratio / 3.7)**1.11 + 6.9 / reynolds))**-2
    if reynolds >= 4000:
        return turbulent
    blend = (reynolds - 2300) / 1700
    return (1 - blend) * 64 / reynolds + blend * turbulent


def profile(inlet_bar, *, tvd, gravity, temperature, z, port_tvd, length,
            diameter_mm, roughness_mm, viscosity_mpas, signed_q_thousand):
    """P² на интервале притока. Q положителен при отборе (поток вверх).

    Объём приведён к 20 °C, 101325 Па и Z=1. Геометрия подтверждается инженером.
    При слишком больших скоростях модель без ускорительного члена неприменима.
    """
    if not 0 <= port_tvd <= tvd or length <= 0 or length < tvd - port_tvd:
        raise ValueError('Проверьте вертикальные отметки и длину пути после патрубка.')
    if diameter_mm < 1 or viscosity_mpas < .00001 or not 0 <= roughness_mm < diameter_mm:
        raise ValueError('Проверьте внутренний диаметр, шероховатость и вязкость.')
    k = dry_gas_density_factor(gravity, temperature, z)
    gravity_factor = 9.80665 * k
    port_pa = np.asarray(inlet_bar, dtype=float) * 1e5 * math.exp(gravity_factor * port_tvd)
    standard_density = dry_gas_density_factor(gravity, 20, 1) * 101325
    diameter = diameter_mm / 1000
    area = math.pi * diameter**2 / 4
    mass_flux = standard_density * abs(signed_q_thousand) * 1000 / (86400 * area)
    reynolds = mass_flux * diameter / (viscosity_mpas / 1000)
    friction_factor = darcy_factor(reynolds, roughness_mm / diameter_mm) if reynolds > 0 else 0
    exponent = 2 * gravity_factor * (tvd - port_tvd)
    gravity_integral = length * math.expm1(exponent) / exponent if exponent else length
    friction = math.copysign(friction_factor * mass_flux**2 / (diameter * k), signed_q_thousand)
    pressure_squared = port_pa**2 * math.exp(exponent) + friction * gravity_integral
    with np.errstate(divide='ignore', invalid='ignore'):
        bottom_pa = np.sqrt(np.where(pressure_squared > 0, pressure_squared, np.nan))
        # Грубая верхняя оценка отношения скорости к изотермической скорости звука.
        mach = mass_flux / (math.sqrt(k) * np.minimum(port_pa, bottom_pa))
    valid = (port_pa > 0) & (mach <= .25) & np.isfinite(bottom_pa)
    return port_pa / 1e5, np.where(valid, bottom_pa / 1e5, np.nan), reynolds
