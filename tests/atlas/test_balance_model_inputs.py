from datetime import date
import pandas as pd
import pytest
from atlas.balance_model import DailyInput, InitialState
from atlas.balance_model.inputs import build_daily, signed_gas


def test_signed_units_and_fact_precedence():
    gas = pd.DataFrame({'date': pd.to_datetime(['2025-01-02', '2025-01-03']),
                        'kind': ['injection', 'withdrawal'], 'gas': [1000, 2500]})
    assert signed_gas(gas).tolist() == [1, -2.5]
    pressure = pd.DataFrame({'date': pd.to_datetime(['2025-01-02']), 'pressure': [97.]})
    initial = InitialState(date(2025, 1, 1), 90)
    daily = build_daily(initial, [DailyInput(date(2025, 1, 2), 8)], gas, pressure)
    assert [(x.gas_rate, x.inner_pressure_fact) for x in daily] == [(1, 97), (-2.5, None)]


def test_missing_day_is_not_zero():
    gas = pd.DataFrame({'date': pd.to_datetime(['2025-01-03']), 'kind': ['withdrawal'], 'gas': [2500]})
    with pytest.raises(ValueError, match='02.01.2025'):
        build_daily(InitialState(date(2025, 1, 1), 90), [], gas)
