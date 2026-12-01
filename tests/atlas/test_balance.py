from dataclasses import replace
from datetime import date

import pytest
from starlette.testclient import TestClient

from atlas.balance import Calibration, DailyInput, InitialState, calculate
from atlas.balance.service import create_app


CALIBRATION = Calibration(6, 8, 84, 2800, 4100, 1e-5, .08, .03, 9, 12,
                          .007, .008, .9, .25, 10, 8e-6, .0025, 1.01)


def test_balance_conserves_gas_and_keeps_facts_out_of_calculation():
    initial = InitialState(date(2025, 1, 1), 70)
    daily = [DailyInput(date(2025, 1, 2), 25), DailyInput(date(2025, 1, 3), -12)]
    rows = calculate(CALIBRATION, initial, daily)
    assert rows[-1].gas_inventory == pytest.approx(rows[0].gas_inventory + 13)
    assert rows[1].drawdown_correction == pytest.approx(25 * CALIBRATION.buildup)
    assert rows[2].drawdown_correction == pytest.approx(
        rows[1].drawdown_correction * CALIBRATION.stabilization - 12 * CALIBRATION.drawdown)
    assert rows[1].gas_transfer < 0
    assert rows[1].object_pressure == pytest.approx(
        (rows[1].inner_gas * rows[1].inner_pressure_without_drawdown
         + rows[1].outer_gas * rows[1].outer_pressure) / rows[1].gas_inventory)
    measured = replace(daily[-1], inner_pressure_fact=83, object_pressure_fact=78)
    with_facts = calculate(CALIBRATION, initial, [daily[0], measured])[-1]
    assert with_facts.inner_pressure == rows[-1].inner_pressure
    assert with_facts.object_pressure == rows[-1].object_pressure
    assert with_facts.inner_pressure_error == pytest.approx(83 - rows[-1].inner_pressure)
    assert with_facts.object_pressure_error == pytest.approx(78 - rows[-1].object_pressure)


def test_api_accepts_independent_facts_and_checks_daily_continuity():
    payload = {
        'initial': {'date': '2025-01-01', 'inner_pressure': 70},
        'daily': [
            {'date': '2025-01-02', 'gas_rate': 0, 'inner_pressure_fact': 74},
            {'date': '2025-01-03', 'gas_rate': 10, 'object_pressure_fact': 79},
        ],
    }
    client = TestClient(create_app(CALIBRATION))
    url = '/api/v1/balance/calculate'
    response = client.post(url, json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data['schema_version'] == 1
    assert data['rows'][2]['date'] == '2025-01-03'
    assert data['comparison']['inner_pressure']['count'] == 1
    assert data['comparison']['object_pressure']['count'] == 1
    assert data['comparison']['object_pressure']['rmse'] == abs(data['rows'][2]['object_pressure_error'])
    payload['daily'][1]['date'] = '2025-01-04'
    assert client.post(url, json=payload).status_code == 422
