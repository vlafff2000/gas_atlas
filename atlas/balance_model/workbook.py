"""Read calibration and reference values without opening Excel or running VBA."""
from datetime import date, timedelta
from math import isclose, isfinite
from pathlib import Path

from openpyxl import load_workbook

from . import Calibration, DailyInput, InitialState, calculate


def _number(value, cell: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value):
        raise ValueError(f'Ячейка {cell} должна содержать число')
    return float(value)


def _blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _calibration(wb) -> Calibration:
    try:
        model, z = wb['Модель'], wb['Z']
    except KeyError as exc:
        raise ValueError('Нужны листы «Модель» и «Z» из исходной книги') from exc
    values = [_number(model[f'A{i}'].value, f'Модель!A{i}') for i in range(2, 17)]
    values.extend(_number(z[f'B{i}'].value, f'Z!B{i}') for i in range(1, 4))
    return Calibration(*values)


def read_calibration(path: Path) -> Calibration:
    wb = load_workbook(path, data_only=True, read_only=True)
    try:
        return _calibration(wb)
    finally:
        wb.close()


def read_case(path: Path):
    wb = load_workbook(path, data_only=True, read_only=True)
    try:
        calibration = _calibration(wb)
        model_rows = list(wb['Модель'].iter_rows(min_row=18, max_col=27, values_only=True))
    finally:
        wb.close()
    if len(model_rows) < 2:
        raise ValueError('Нет суточных данных в исходной книге')
    opening, first = model_rows[:2]
    first_date = first[0]
    if not isinstance(first_date, date):
        raise ValueError('В ячейке A19 должна быть дата первых суток')
    first_date = date.fromisoformat(first_date.isoformat()[:10])
    initial = InitialState(first_date - timedelta(days=1), _number(opening[3], 'D18'),
                           None if opening[4] is None else _number(opening[4], 'E18'))
    daily, reference = [], [opening]
    for i, row in enumerate(model_rows[1:], 19):
        # Даты и шаг могут быть протянуты формулами на годы вперёд. Пустые
        # расход и замер не образуют сутки исходного ряда и не означают ноль.
        if _blank(row[2]) and _blank(row[3]):
            continue
        day, step, rate, fact = row[:4]
        if not isinstance(day, date) or step != 1:
            raise ValueError(f'Строка {i}: ожидается дата и шаг в одни сутки')
        daily.append(DailyInput(date.fromisoformat(day.isoformat()[:10]), _number(rate, f'C{i}'),
                                None if _blank(fact) else _number(fact, f'D{i}')))
        reference.append(row)
    return calibration, initial, daily, reference


_REFERENCE_COLUMNS = {
    'inner_gas': 8, 'inner_pressure_without_drawdown': 9, 'drawdown_correction': 10,
    'inner_pressure': 11, 'contact_radius': 13, 'inner_radius': 15, 'inner_pore_volume': 16,
    'outer_pore_volume': 17, 'outer_pressure': 18, 'outer_gas': 19, 'gas_inventory': 20,
    'object_pressure': 21, 'gas_transfer': 23, 'contour_pressure': 25, 'water_rate': 26,
}


def verify_workbook(path: Path) -> dict:
    c, initial, daily, reference = read_case(path)
    errors = {name: 0.0 for name in _REFERENCE_COLUMNS}
    checked = 0
    for result, cached in zip(calculate(c, initial, daily), reference, strict=True):
        for name, col in _REFERENCE_COLUMNS.items():
            expected = cached[col]
            if expected is None and name == 'gas_transfer' and result.gas_rate is None:
                continue
            actual = getattr(result, name)
            expected = _number(expected, f'результат Excel {result.date}, столбец {col + 1}')
            if not isclose(actual, expected, rel_tol=1e-10, abs_tol=1e-8):
                raise ValueError(f'{result.date}, {name}: Python {actual}, Excel {expected}')
            errors[name] = max(errors[name], abs(actual - expected))
            checked += 1
    return {'days': len(daily), 'checked_values': checked, 'max_absolute_difference': errors}
