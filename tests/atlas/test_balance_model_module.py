from datetime import date
import pandas as pd
import pytest
from atlas.balance_model import Calibration, DailyInput, InitialState
from atlas.balance_model.inputs import apply_monthly_plan
from atlas.contract import Data
from atlas.domain import DatasetKind as D
from atlas.modules.balance_model import BalanceModelModule
from atlas.modules.balance_comparison import BalanceComparisonModule

C = Calibration(6, 8, 84, 2800, 4100, 1e-5, .08, .03, 9, 12, .007, .008, .9, .25, 10, 8e-6, .0025, 1.01)


def project():
    ds = pd.to_datetime(['2025-01-02', '2025-01-03'])
    gas = pd.DataFrame({'date': ds, 'kind': ['withdrawal'] * 2, 'gas': [1000., 2000.], 'wells': [1, 1]})
    prod = pd.DataFrame({'date': ds, 'kind': ['withdrawal'] * 2, 'period': ['2024-2025'] * 2,
                         'well': ['1'] * 2, 'q': [1e6, 2e6]})
    survey = pd.DataFrame({'date': ds, 'well': ['1', '1'], 'group': ['ГСП 1', 'ГСП 1'], 'p_res': [70., 71.]})
    plan = pd.DataFrame({'date': [pd.Timestamp('2025-01-01')], 'kind': ['withdrawal'],
                         'group': ['ГСП 1'], 'plan_volume': [31.]})
    d = Data({D.GAS_DB: gas, D.PRODUCTION: prod, D.PRESSURE_SURVEY: survey, D.PLAN: plan})
    d.mapping = {'1': {'group': 'ГСП 1'}}
    d.settings = {'season_schedule': [['2024-11-01', 'withdrawal'], ['2025-05-01', 'injection']]}
    return d


def test_model_and_comparison(monkeypatch):
    monkeypatch.setattr('atlas.modules.balance_model.allowed', lambda token: token == 'ok')
    monkeypatch.setattr('atlas.modules.balance_model.read_case', lambda path: (C, InitialState(date(2025, 1, 1), 70), [], []))
    data = project()
    params = {'access': {'token': 'ok'}, 'workbook': '/example.xlsm', 'plan_seasons': []}
    model = BalanceModelModule().run(data, params)
    t = model.tables[0].frame
    assert t.gas_rate.tolist()[1:] == [-1., -2.]
    assert t.inner_pressure_fact.tolist()[1:] == [70., 71.]
    assert {'balance-z', 'balance-pore-volume', 'balance-gas-inventory', 'balance-pz-prod'} <= {c.id for c in model.charts}
    compare = BalanceComparisonModule().run(data, params)
    assert {'balance-deviation', 'balance-plan-withdrawal'} <= {t.id for t in compare.tables}
    assert {'balance-wells', 'balance-month-withdrawal'} <= {c.id for c in compare.charts}
    deviations = next(t.frame for t in compare.tables if t.id == 'balance-deviation')
    assert deviations.iloc[0]['max_abs'] == 0


def test_monthly_plan_distributes_volume_through_scheduled_days():
    data = project()
    result = apply_monthly_plan(data[D.GAS_DB], data[D.PRODUCTION], data[D.PLAN], data.settings, ['Отбор · 2024-2025'])
    jan = result[result.date.dt.month == 1]
    assert len(jan) == 31
    assert jan.gas.sum() == pytest.approx(31000.)
    assert (jan.gas == 1000.).all()


def test_model_replaces_selected_season_and_reports_deviation(monkeypatch):
    monkeypatch.setattr('atlas.modules.balance_model.allowed', lambda token: token == 'ok')
    monkeypatch.setattr('atlas.modules.balance_model.read_case', lambda path: (C, InitialState(date(2025, 1, 1), 70), [], []))
    data = project()
    params = {'access': {'token': 'ok'}, 'workbook': '/example.xlsm', 'plan_seasons': ['Отбор · 2024-2025']}
    model = BalanceModelModule().run(data, params)
    rows = model.tables[0].frame
    assert len(rows) == 31 and rows.gas_rate.dropna().tolist() == [-1.] * 30
    result = BalanceComparisonModule().run(data, params)
    errors = result.tables[0].frame.set_index('metric')
    assert errors.loc['Расход газа', 'max_abs'] == 1
    assert errors.loc['Отбор: месячный объём, по группам', 'max_abs'] == 28


def test_api_cache_does_not_bypass_expired_access(monkeypatch, tmp_path):
    from starlette.testclient import TestClient
    from atlas.api import create_app
    from atlas.balance_model import access
    monkeypatch.setattr(access, 'credential_path', lambda: tmp_path / 'credentials.sqlite3')
    monkeypatch.setattr('atlas.modules.balance_model.read_case', lambda path: (C, InitialState(date(2025, 1, 1), 70), [], []))
    class Projects:
        def select(self, pid, needs, optional, flt=None):
            return project()
    client = TestClient(create_app(Projects()))
    unlocked = client.post('/api/balance/unlock', json={'password': 'long-password-123', 'confirmation': 'long-password-123'}).json()
    token = unlocked['token']
    req = {'project': 'test', 'params': {'access': {'token': token}, 'workbook': '/example.xlsm', 'plan_seasons': []}}
    assert client.post('/api/modules/balance-model/run', json=req).json()['charts']
    assert client.post('/api/balance/lock', json={'token': token}).status_code == 200
    result = client.post('/api/modules/balance-model/run', json=req).json()
    assert not result['charts'] and any('пароль' in n['text'] for n in result['notes'])
