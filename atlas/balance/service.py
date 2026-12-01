"""Versioned JSON contract shared by the CLI and the local HTTP service."""
from dataclasses import asdict
from datetime import date
from math import fsum, sqrt

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from . import Calibration, DailyInput, InitialState, calculate


def _number(value, name: str, *, optional: bool = False) -> float | None:
    if optional and value is None:
        return None
    if type(value) not in (int, float):
        raise ValueError(f'Поле {name} должно быть числом')
    return float(value)


def _date(value) -> date:
    if not isinstance(value, str):
        raise ValueError('Укажите дату в формате ГГГГ-ММ-ДД')
    day = date.fromisoformat(value)
    if value != day.isoformat():
        raise ValueError('Укажите дату в формате ГГГГ-ММ-ДД')
    return day


def _validate_keys(data, required: set[str], optional: set[str]) -> None:
    if not isinstance(data, dict):
        raise ValueError('Ожидается объект JSON')
    if missing := required - data.keys():
        raise ValueError('Не указаны поля: ' + ', '.join(sorted(missing)))
    if unknown := data.keys() - required - optional:
        raise ValueError('Неизвестные поля: ' + ', '.join(sorted(unknown)))


def parse_case(data: dict) -> tuple[InitialState, list[DailyInput]]:
    _validate_keys(data, {'initial', 'daily'}, set())
    opening = data['initial']
    _validate_keys(opening, {'date', 'inner_pressure'}, {'gas_inventory_fact'})
    initial = InitialState(_date(opening['date']), _number(opening['inner_pressure'], 'inner_pressure'),
                           _number(opening.get('gas_inventory_fact'), 'gas_inventory_fact', optional=True))
    if not isinstance(data['daily'], list):
        raise ValueError('Поле daily должно быть списком суток')
    daily = []
    for index, row in enumerate(data['daily'], 1):
        try:
            _validate_keys(row, {'date', 'gas_rate'}, {'inner_pressure_fact', 'object_pressure_fact'})
            daily.append(DailyInput(
                _date(row['date']), _number(row['gas_rate'], 'gas_rate'),
                _number(row.get('inner_pressure_fact'), 'inner_pressure_fact', optional=True),
                _number(row.get('object_pressure_fact'), 'object_pressure_fact', optional=True),
            ))
        except (ValueError, OverflowError) as exc:
            raise ValueError(f'Запись {index}: {exc}') from exc
    return initial, daily


def _pressure_stats(errors: list[float]) -> dict:
    if not errors:
        return {'count': 0, 'bias': None, 'rmse': None}
    return {'count': len(errors), 'bias': fsum(errors) / len(errors),
            'rmse': sqrt(fsum(error**2 for error in errors) / len(errors))}


def run_case(c: Calibration, initial: InitialState, daily: list[DailyInput]) -> dict:
    rows = calculate(c, initial, daily)
    report = {}
    for key in ('inner_pressure', 'object_pressure'):
        # Начальное давление задаёт состояние и не служит проверочной точкой.
        errors = [value for row in rows[1:] if (value := getattr(row, key + '_error')) is not None]
        report[key] = _pressure_stats(errors)
    stock = initial.gas_inventory_fact
    report['initial_gas_inventory_fact'] = stock
    report['initial_gas_inventory_error'] = None if stock is None else stock - rows[0].gas_inventory
    return {'schema_version': 1, 'comparison': report,
            'rows': [dict(asdict(row), date=row.date.isoformat()) for row in rows]}


def create_app(calibration: Calibration) -> Starlette:
    async def evaluate(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
            initial, daily = parse_case(payload)
            return JSONResponse(await run_in_threadpool(run_case, calibration, initial, daily))
        except (ValueError, OverflowError) as exc:
            return JSONResponse({'error': str(exc)}, status_code=422)

    return Starlette(routes=[Route('/api/v1/balance/calculate', evaluate, methods=['POST'])])
