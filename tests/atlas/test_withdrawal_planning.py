from io import BytesIO

import pandas as pd
import pytest
from openpyxl import Workbook
from starlette.testclient import TestClient

from atlas.api import create_app
from atlas.projects import Projects
from atlas.withdrawal_plan import MODEL_HEADER, RATE_HEADER, WELL_HEADER, allocate


def test_allocate_honors_binding_goals_and_detects_conflict():
    capacity = pd.DataFrame([[30, 40], [50, 60]], index=['ГСП 4', 'ГСП 9'], columns=['2027-01', '2027-02'])
    tech = capacity * 0.1
    goals = dict(season_volume=100, group_targets='ГСП 9=50%', use_tech=True,
                 monthly_targets='2027-01=40\nГСП 4|2027-01=15')
    assert allocate(capacity, tech, goals).ravel() == pytest.approx([15, 35, 25, 25])
    assert allocate(capacity, tech, {**goals, 'monthly_targets': '2027-01=90'}) is None
    maximum = allocate(capacity, tech, dict(season_volume=0, group_targets='ГСП 4=50%', use_tech=False, monthly_targets=''))
    assert maximum.sum() == pytest.approx(140)


def test_plan_api_and_tnavigator_export(tmp_path):
    projects = Projects(tmp_path / 'projects')
    pid = projects.store.create('Проверка отбора')
    rows = []
    for well in ('31', '32'):
        for q in (10., 50., 100.):
            rows.append(dict(well=well, date=pd.Timestamp('2025-03-01'), method='Установившиеся отборы', study='1',
                             q=q, dp2=2 * q + 0.01 * q**2, p_res=80. if well == '31' else None, p_bh=(80**2 - 2*q - .01*q*q)**.5))
    projects.store.commit(pid, {
        'gdi': pd.DataFrame(rows),
        'construction': pd.DataFrame([
            dict(well='31', date=pd.Timestamp('2025-03-01'), element='Интервал перфорации', top_m=800, bottom_m=820),
            dict(well='32', date=pd.Timestamp('2025-03-01'), element='Интервал расширки', top_m=810, bottom_m=830),
        ]),
        'plan': pd.DataFrame([dict(group='ГСП 4', date=pd.Timestamp('2027-01-01'), plan_volume=3.1, kind='withdrawal')]),
    })
    client = TestClient(create_app(projects))
    with pytest.MonkeyPatch.context() as monkey:
        original = projects.select

        def select(*args, **kwargs):
            result = original(*args, **kwargs)
            result.mapping = {'31': {'group': 'ГСП 4'}, '32': {'group': 'ГСП 9'}, '33': {'group': 'ГСП 9'}}
            return result
        monkey.setattr(projects, 'select', select)
        path = tmp_path / 'limits.xlsx'
        book = Workbook()
        book.active.append([WELL_HEADER, RATE_HEADER, MODEL_HEADER])
        for row in [(31, 60, 'W31'), (32, 90, 'W32'), (33, 99, 'W33')]:
            book.active.append(row)
        book.save(path)
        root = '/api/modules/withdrawal-planning'
        params = dict(workbook=str(path), start='2027-01-21', end='2027-02-05', season_volume=1,
                      group_targets='ГСП 9=40%', monthly_targets='2027-01=0,6', model_groups='ГСП 4=G4\nГСП 9=G9')
        body = dict(project=pid, params=params)
        response = client.post(root + '/run', json=body)
        assert response.is_success, response.text
        result = response.json()
        tables = {t['id']: {c['key']: values for c, values in zip(t['columns'], t['rows'])} for t in result['tables']}
        assert tables['withdrawal-months']['cumulative'] == pytest.approx([.6, 1])
        assert tables['withdrawal-months']['tech'][0] == pytest.approx(1.1)
        assert tables['withdrawal-groups']['volume'] == pytest.approx([.6, .4])
        limits = tables['withdrawal-wells']
        assert limits['maximum'] == [60, 60, 90, 90, 0, 0]
        assert limits['pressure_source'][:4] == ['Из ГДИ', 'Из ГДИ', '', '']
        assert 'Предел депрессии проверит ГДМ' in limits['status'][2]
        assert limits['dp'][:4] == [2.8, 2.8, 4.1, 4.1]
        request = dict(body, target='schedule', revision=result['revision'])
        include = client.post(root + '/export', json=request)
        assert include.is_success, include.text
        assert '21 JAN 2027 /' in include.text and '6 FEB 2027 /' in include.text
        assert "'W31' OPEN GRUP 2* 60000.000000 /" in include.text
        assert "'W33' SHUT GRUP 2* 0" in include.text
        assert "GCONPROD\n 'G4' GRAT 2*" in include.text
        assert "'G4' GRAT 2* 0 /" in include.text and "'G9' GRAT 2* 0 /" in include.text
        targets = tables['withdrawal-group-month']
        assert targets['daily_target'] == pytest.approx([v * 1000 / (11 if month.endswith('01') else 5)
                                                       for v, month in zip(targets['volume'], targets['month'])])
        assert "'W31' YES /" in include.text
        for group, model in [('ГСП 4', 'G4'), ('ГСП 9', 'G9')]:
            values = [float(line.split()[3]) / 1000 for line in include.text.splitlines()
                      if line.strip().startswith(f"'{model}' GRAT 2* ")]
            expected = [rate for name, rate in zip(targets['group'], targets['daily_target']) if name == group]
            assert values == pytest.approx([*expected, 0])
        assert "'W32' SHUT /" in include.text
        assert include.text.splitlines().count('WELDRAW') == 1
        assert "'W31' 2.745862 GAS /" in include.text
        assert "'W32' 4.020726 GAS /" in include.text
        for line in include.text.splitlines():
            if ' OPEN GRUP ' in line:
                assert len(line.split()) == 6  # нет численного BHP после Q
        invalid = client.post(root + '/export', json={**request, 'params': {**params, 'season_volume': 10}})
        assert invalid.status_code == 400
        missing_mapping = client.post(root + '/export', json={**request, 'params': {**params, 'model_groups': ''}})
        assert missing_mapping.status_code == 400
        assert 'Укажите имя группы' in missing_mapping.json()['error']
        injection = client.post(root + '/export', json={**request, 'params': {**params, 'kind': 'injection'}})
        assert injection.is_success, injection.text
        assert "GCONINJE\n 'G4' GAS RATE " in injection.text
        assert "'W33' GAS OPEN GRUP 99000.000000 /" in injection.text
        assert 'WELDRAW' not in injection.text and 'GCONPROD' not in injection.text
        template = client.post(root + '/export', json=dict(project=pid, target='schedule-template'))
        assert pd.read_excel(BytesIO(template.content)).columns.tolist() == [WELL_HEADER, RATE_HEADER, MODEL_HEADER]
