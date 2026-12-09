import pandas as pd
from starlette.testclient import TestClient

from atlas.api import create_app
from atlas.projects import Projects


def test_research_reads_project_and_exports_comparison(tmp_path):
    projects = Projects(tmp_path)
    pid = projects.store.create('Проверка ГИС и ГДИ')
    rows = []
    for study in ('I', 'II'):
        for q in (10., 20., 30.):
            rows.append(dict(well='17', date=pd.Timestamp('2025-03-01'), method='ДИКТ', study=study,
                             season='2024-2025', q=q, dp2=2 * q + .01 * q**2, p_res=50.,
                             p_bh=(50**2 - 2*q - .01*q**2)**.5,
                             a_db=2.1, b_db=.01))
    projects.store.commit(pid, frames={'gdi': pd.DataFrame(rows)})
    with TestClient(create_app(projects)) as client:
        route = '/api/modules/research'
        req = {'project': pid, 'params': {'well': '17'}}
        response = client.post(route + '/run', json=req)
        assert response.status_code == 200, response.text
        result = response.json()
        tables = {t['id']: t for t in result['tables']}
        ids = tables['research-register']['rows'][0]
        assert len(set(ids)) == 2
        req['params']['research'] = ids[1]
        response = client.post(route + '/run', json=req)
        assert response.status_code == 200, response.text
        result = response.json()
        standard, linear = result['charts']
        assert standard['y']['label'] == 'ΔP²' and linear['y']['label'] == 'ΔP²/Q'
        assert standard['series'][0]['ids'] == linear['series'][0]['ids']
        assert len(standard['series'][0]['ids']) == 3
        assert linear['series'][0]['y'][0] == 2.1
        status = client.post(f'/api/projects/{pid}/state/research', json={'params': req['params']})
        assert status.status_code == 200, status.text
        snap = projects.store.manifest(pid)['settings']['panels']['research']
        assert snap['research'] == ids[1]
        assert snap['accepted']['included_points'] == standard['series'][0]['ids']
        download = client.post(route + '/export', json={**req, 'target': 'tables', 'id': 'research-comparison', 'format': 'xlsx'})
        assert download.status_code == 200 and download.content.startswith(b'PK')
        handoff = client.post(route + '/export', json={**req, 'target': 'tables', 'id': 'research-gdm', 'format': 'xlsx'})
        assert handoff.status_code == 200, handoff.text
        from io import BytesIO
        exported = pd.read_excel(BytesIO(handoff.content))
        assert list(exported) == ['well', 'date', 'wbp', 'bhp', 'Q', 'A', 'B']
        assert exported.Q.tolist() == [10000, 20000, 30000]
        assert abs(exported.wbp.iloc[0] - 50 * .980665) < 1e-8


def test_missing_gdi_and_gis_have_separate_messages(tmp_path):
    projects = Projects(tmp_path)
    pid = projects.store.create('Пустой проект')
    with TestClient(create_app(projects)) as client:
        for view, expected in (('gdi', 'нет ГДИ'), ('gis', 'Базы ГИС')):
            result = client.post('/api/modules/research/run', json={'project': pid, 'params': {'view': view}})
            assert result.status_code == 200, result.text
            assert expected in result.json()['notes'][0]['text']


def test_workspace_uses_existing_gis_packs_and_intervals(tmp_path):
    projects = Projects(tmp_path)
    pid = projects.store.create('ГИС без ГДИ')
    dates = pd.to_datetime(['2024-04-01', '2025-04-01'])
    projects.store.commit(pid, frames={
        'gis_packs': pd.DataFrame({'well': ['17', '17'], 'date': dates, 'pack': ['A', 'A']}),
        'gis_intervals': pd.DataFrame({'well': ['17', '17'], 'date': dates, 'pack': ['A', 'A'],
                                       'from_m': [900., 901.], 'to_m': [905., 905.], 'kg': [.4, .65]}),
    })
    with TestClient(create_app(projects)) as client:
        response = client.post('/api/modules/research/run', json={
            'project': pid, 'params': {'view': 'gis', 'planshet_gvk': False},
        })
        assert response.status_code == 200, response.text
        figure = response.json()['charts'][0]['figure']
        assert figure['kind'] == 'planshet'
        assert figure['data']['well'] == '17'
        assert figure['data']['show_gvk'] is False
        assert [track['bars'][0]['kg'] for track in figure['data']['tracks']] == [.4, .65]
