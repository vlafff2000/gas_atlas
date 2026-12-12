from io import BytesIO

import pandas as pd
from openpyxl import load_workbook

from atlas import render
from atlas.contract import Axis, Chart, Data, Series
from atlas.domain import DatasetKind


def test_pareto_excel_keeps_line():
    chart = Chart('pareto', 'Вклад', Axis('Скважина', scale='category'), Axis('V'),
                  [Series('V', ['1', '2'], [8, 2], 'bar'),
                   Series('Доля', ['1', '2'], [80, 100], 'line', axis='y2')], y2=Axis('%'))
    wb = load_workbook(BytesIO(render.chart_xlsx(chart)[0]))
    assert [type(c).__name__ for c in wb['График']._charts[0]._charts] == ['BarChart', 'LineChart']


def calculate(rows, **params):
    from atlas.modules.production_lab import ProductionLab
    frame = pd.DataFrame(rows, columns=['well', 'date', 'q'])
    frame['date'] = pd.to_datetime(frame.date)
    frame['period'] = frame.date.dt.year.astype(str)
    frame['kind'] = 'withdrawal'
    data = Data({DatasetKind.PRODUCTION: frame})
    module = ProductionLab()
    params = module.spec.coerce(dict(groups=['Без группы'], wells=['1', '2'],
                                     periods=list(frame.period.unique()), **params))
    return module.run(data, params)


def test_missing_zero_conflict_and_repeated_rates():
    result = calculate([('1', '2022-01-01', 1000), ('1', '2022-01-01', 1000),
                        ('2', '2022-01-01', 0), ('1', '2022-01-02', 20),
                        ('1', '2022-01-02', 50), ('2', '2022-01-02', 0),
                        ('1', '2022-01-04', 500), ('2', '2022-01-04', 500)], limit=1)
    assert 'конфликтом' in result.notes[0].text
    days = result.tables[1].frame
    assert days.coverage.tolist() == [100, 50, 0, 100]
    assert days.q.iloc[1] == 0 and pd.isna(days.q.iloc[2])
    assert days['rank'].dropna().tolist() == [100, 100]
    assert result.charts[-1].series[1].y == [75, 100]


def test_pairs_ignore_unmatched_days_and_zero_denominator():
    result = calculate([('1', '2021-01-01', 0), ('1', '2021-01-02', 9000),
                        ('2', '2021-01-01', 2000), ('1', '2022-01-01', 2000),
                        ('2', '2022-01-02', 1000)], pairs=50)
    rows = result.tables[2].frame.set_index('well')
    assert rows.loc['1', 'delta'] == 2 and pd.isna(rows.loc['1', 'pct'])
    assert rows.loc['2', 'days'] == 0 and pd.isna(rows.loc['2', 'delta'])
    assert next(c for c in result.charts if c.id == 'paired').series[1].x == [0]


def test_no_rates():
    result = calculate([('1', '2021-01-01', -999.25)])
    assert not result.charts and result.summary[1].value == '—'


def test_report(tmp_path):
    from starlette.testclient import TestClient
    from atlas.api import create_app
    from atlas.projects import Projects
    client = TestClient(create_app(Projects(tmp_path)))
    pid = client.post('/api/projects/demo').json()['id']
    base = '/api/modules/production_lab/'
    for kind in ('withdrawal', 'injection'):
        params = dict(kind=kind)
        for key in ('groups', 'wells', 'periods'):
            params[key] = client.post(base + 'options', json=dict(project=pid, param=key, params=params)).json()
        body = dict(project=pid, params=params)
        response = client.post(base + 'run', json=body)
        assert response.status_code == 200 and response.json()['charts']
        body.update(target='lab', revision=response.json()['revision'])
        response = client.post(base + 'export', json=body)
        assert response.status_code == 200
        wb = load_workbook(BytesIO(response.content))
        assert wb['Тепловая карта'].conditional_formatting
        assert wb['Контроль по суткам'].max_row > 10
        assert wb['График 2']._charts[0].series
        assert client.post(base + 'export', json=dict(body, revision=-1)).status_code == 409
