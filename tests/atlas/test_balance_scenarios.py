from datetime import date
import pytest
from atlas.balance_model import DailyInput
from atlas.balance_model.scenarios import apply_scenario, parse_daily


def base():
    return [DailyInput(date(2025, 1, 1), -2), DailyInput(date(2025, 1, 2), -4),
            DailyInput(date(2025, 2, 1), -3), DailyInput(date(2025, 2, 2), -3)]


def test_paste_factor_and_volume_transfer():
    source = base()
    result = apply_scenario(source, {'daily_text': '01.01.2025\t-3,0', 'from': '2025-01-01', 'to': '2025-01-31',
                                    'factor': '2', 'transfers': [{'from': '2025-01', 'to': '2025-02', 'volume': '7'}]}, {})
    assert [r.gas_rate for r in result] == pytest.approx([-3, -4, -6.5, -6.5])
    assert sum(r.gas_rate for r in result) == pytest.approx(-20)
    assert [r.gas_rate for r in source] == [-2, -4, -3, -3]


def test_only_selected_season_is_scaled():
    rows = [DailyInput(date(2024, 12, 1), -2), DailyInput(date(2025, 6, 1), 4)]
    result = apply_scenario(rows, {'season': 'Отбор · 2024-2025', 'factor': '1.5'}, {})
    assert [r.gas_rate for r in result] == [-3, 4]


def test_transfer_to_zero_rate_month():
    rows = [DailyInput(date(2025, 1, 1), -4), DailyInput(date(2025, 2, 1), 0), DailyInput(date(2025, 2, 2), 0)]
    result = apply_scenario(rows, {'transfers': [{'from': '2025-01', 'to': '2025-02', 'volume': 2}]}, {})
    assert [r.gas_rate for r in result] == [-2, -1, -1]


def test_duplicate_and_invalid_transfer_are_rejected():
    with pytest.raises(ValueError, match='повторяется'):
        parse_daily('2025-01-01 1\n2025-01-01 2')
    with pytest.raises(ValueError, match='превышает'):
        apply_scenario(base(), {'transfers': [{'from': '2025-01', 'to': '2025-02', 'volume': 7}]}, {})
    with pytest.raises(ValueError, match='одного режима'):
        apply_scenario(base(), {'daily_text': '2025-02-01 3', 'transfers': [{'from': '2025-01', 'to': '2025-02', 'volume': 1}]}, {})


def test_variant_charts_and_table(monkeypatch):
    from atlas.modules.balance_model import BalanceModelModule
    from atlas.balance_model import InitialState
    from test_balance_model_module import C, project
    monkeypatch.setattr('atlas.modules.balance_model.read_case', lambda path: (C, InitialState(date(2025, 1, 1), 70), [], []))
    result = BalanceModelModule().run(project(), {'workbook': '/fake.xlsm', 'scenarios': [{'name': 'Проба', 'factor': 2}]})
    curve = next(c for c in result.charts if c.id == 'balance-pressure-inner')
    assert {'Модель', 'Вариант · Проба'} <= {s.name for s in curve.series}
    base_table, variant_table = result.tables[:2]
    assert variant_table.frame.gas_rate.iloc[-1] == pytest.approx(base_table.frame.gas_rate.iloc[-1] * 2)
    monthly = next(t.frame for t in result.tables if t.id == 'balance-months-variant-1')
    assert monthly.iloc[0]['base'] == pytest.approx(3) and monthly.iloc[0]['variant'] == pytest.approx(6)


def test_missing_future_day_is_not_treated_as_zero(monkeypatch):
    from atlas.modules.balance_model import BalanceModelModule
    from atlas.balance_model import InitialState
    from atlas.contract import ParamError
    from test_balance_model_module import C, project
    monkeypatch.setattr('atlas.modules.balance_model.read_case', lambda path: (C, InitialState(date(2025, 1, 1), 70), [], []))
    with pytest.raises(ParamError, match='ожидается следующая дата'):
        BalanceModelModule().run(project(), {'workbook': '/fake.xlsm', 'scenarios': [{'name': 'Проба', 'daily_text': '2025-01-05 -1'}]})
