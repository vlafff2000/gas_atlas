import pandas as pd
from starlette.testclient import TestClient

from atlas.api import create_app
from atlas.modules._research_regimes import propose_boundaries
from atlas.projects import Projects


def test_pressure_step_but_not_single_outlier_proposes_boundary():
    frame = pd.DataFrame({'date': pd.date_range('2025-01-01', periods=18, freq='min'),
                          'pressure_bar': [40.] * 9 + [45.] * 9})
    frame.loc[4, 'pressure_bar'] = 51.
    assert propose_boundaries(frame, 1, 180) == [9]
    frame.loc[9:, 'pressure_bar'] = 40.
    assert propose_boundaries(frame, 1, 180) == []


def test_regime_table_keeps_pressure_at_measured_flow(tmp_path):
    projects = Projects(tmp_path)
    pid = projects.store.create('Режимы ГДИ')
    trace = b'elapsed_s;pressure;q_thousand_m3_day\n0;42;\n60;43;30\n120;45;\n180;47;\n'
    upload = dict(name='pressure.csv', well='17', origin='2025-01-01T10:00:00',
                  unit='bar', reference='absolute', location='downhole')
    with TestClient(create_app(projects)) as client:
        response = client.post(f'/api/projects/{pid}/import/research-file', params=upload, content=trace)
        assert response.status_code == 200, response.text
        req = {'project': pid, 'params': dict(view='trace', regime_mode='manual',
                 regime_windows='Отбор;2025-01-01T10:00:00;2025-01-01T10:03:00')}
        response = client.post('/api/modules/research/run', json=req)
        assert response.status_code == 200, response.text
        body = response.json()
        table = next(t for t in body['tables'] if t['id'] == 'trace-regime-analysis')
        fields = {c['key']: values[0] for c, values in zip(table['columns'], table['rows'])}
        assert fields['count'] == 4 and fields['last'] == 47
        assert fields['q'] == 30 and fields['pressure_at_q'] == 43
        assert len(body['charts'][0]['events']) == 1


def test_las_passes_match_units_and_share_depth_extent(tmp_path):
    projects = Projects(tmp_path)
    pid = projects.store.create('Повторные проходы')
    with TestClient(create_app(projects)) as client:
        labels = []
        for i, unit in enumerate(('API', 'API', 'GAPI')):
            raw = f'~V\nVERS. 2.0\n~C\nDEPT.M\nGR.{unit}\n~A\n{100-i} {i+1}\n{110+i} {i+2}\n'.encode()
            reply = client.post(f'/api/projects/{pid}/import/research-file',
                                params=dict(name=f'pass{i}.las', well='17'), content=raw)
            assert reply.status_code == 200, reply.text
            labels.append(reply.json()['record'])
        req = {'project': pid, 'params': dict(view='las', record=labels[0], las_passes=labels[1:], las_same_datum=True)}
        response = client.post('/api/modules/research/run', json=req)
        assert response.status_code == 200, response.text
        body = response.json()
        chart = body['charts'][0]
        assert [series['name'] for series in chart['series']] == ['pass0.las', 'pass1.las']
        assert chart['y']['minimum'] == 98 and chart['y']['maximum'] == 112
        audit = next(t for t in body['tables'] if t['id'] == 'las-comparison')
        assert 'Нет сопоставимой кривой' in audit['rows'][-1]
        req['params']['las_same_datum'] = False
        guarded = client.post('/api/modules/research/run', json=req).json()
        assert len(guarded['charts'][0]['series']) == 1
