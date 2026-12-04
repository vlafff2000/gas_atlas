from dataclasses import astuple
from datetime import date
import pandas as pd
import pytest
from openpyxl import Workbook
from atlas.balance_model.workbook import read_case
from atlas.balance_model import Calibration
from atlas.contract import Data, ParamError
from atlas.domain import DatasetKind as D
from atlas.modules.balance_model import BalanceModelModule
from atlas.modules.balance_comparison import BalanceComparisonModule

C = Calibration(6, 8, 84, 2800, 4100, 1e-5, .08, .03, 9, 12, .007, .008, .9, .25, 10, 8e-6, .0025, 1.01)


def workbook(tmp_path, *, bad=False):
    wb = Workbook(); model = wb.active; model.title = 'Модель'; z = wb.create_sheet('Z')
    for i, value in enumerate(astuple(C)[:15], 2): model[f'A{i}'] = value
    for i, value in enumerate(astuple(C)[15:], 1): z[f'B{i}'] = value
    model['D18'] = 70
    model['A19'] = date(2025, 1, 2); model['B19'] = 1; model['C19'] = 0
    model['A20'] = date(2025, 1, 3); model['B20'] = 1
    model['A9506'] = date(2050, 12, 24); model['B9506'] = 1
    if bad: model['C20'] = 'не число'
    path = tmp_path / 'model.xlsx'; wb.save(path)
    return path


def test_automatic_dates_without_values_are_not_daily_inputs(tmp_path):
    path = workbook(tmp_path)
    c, initial, daily, reference = read_case(path)
    assert initial.date == date(2025, 1, 1)
    assert [(d.date, d.gas_rate) for d in daily] == [(date(2025, 1, 2), 0.0)]
    assert len(reference) == 2


def test_actual_bad_flow_is_not_silently_discarded(tmp_path):
    with pytest.raises(ValueError, match='C20.*число'):
        read_case(workbook(tmp_path, bad=True))


def test_both_modules_read_book_and_use_project_data(tmp_path):
    gas = pd.DataFrame({'date': pd.to_datetime(['2025-01-02', '2025-01-03']),
                        'kind': ['withdrawal', 'withdrawal'], 'gas': [1000., 2000.]})
    data = Data({D.GAS_DB: gas})
    params = {'workbook': str(workbook(tmp_path)), 'plan_seasons': [], 'scenarios': []}
    for cls in (BalanceModelModule, BalanceComparisonModule):
        result = cls().run(data, params)
        assert result.charts and result.tables
    model = BalanceModelModule().run(data, params)
    assert model.tables[0].frame.gas_rate.iloc[1:].tolist() == [-1., -2.]


def test_empty_input_is_not_silently_replaced_by_zero(tmp_path):
    gas = pd.DataFrame({'date': pd.to_datetime(['2025-01-04']), 'kind': ['withdrawal'], 'gas': [1000.]})
    with pytest.raises(ParamError, match='03.01.2025'):
        BalanceModelModule().run(Data({D.GAS_DB: gas}), {'workbook': str(workbook(tmp_path))})
