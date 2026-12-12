import numpy as np
import pandas as pd
import pytest
from starlette.testclient import TestClient

from atlas.api import create_app
from atlas.projects import Projects
from atlas.modules._research_stability import robust, stages


def sample(q):
    q = np.array(q, float)
    dp2 = 2*q + .01*q*q
    return pd.DataFrame(dict(well='31', study='1', method='В шлейф', season='2025-2026',
                             date=pd.Timestamp('2025-12-01'), q=q, dp2=dp2,
                             p_res=80., p_bh=np.sqrt(80**2-dp2)))


def setup(tmp_path, rows):
    projects = Projects(tmp_path)
    pid = projects.store.create('ГДИ')
    projects.store.commit(pid, {'gdi': rows})
    return projects, pid, TestClient(create_app(projects))


def test_research_options_with_only_declared_dependencies(tmp_path):
    _, pid, client = setup(tmp_path, sample([10, 20, 30]))
    for key in ('season', 'research', 'gis_seasons', 'report', 'pressure_flow_record', 'pressure_static_record'):
        response = client.post('/api/modules/research/options', json=dict(
            project=pid, param=key, params=dict(well='31', season='2025-2026')))
        assert response.is_success, (key, response.text)
        if key in ('season', 'research'):
            assert response.json()[1]


def test_distinct_stages_and_robust_fit():
    frame = sample([100, 105, 110, 150, 200, 300])
    assert stages(frame) == [[0, 1], [2], [3], [4], [5]]
    fit = robust(frame, 5)
    assert fit['a_calc'] == pytest.approx(2)
    assert fit['b_calc'] == pytest.approx(.01)
    frame.loc[3, 'dp2'] *= 5
    fitted = robust(frame, 5)
    assert abs(fitted['a_calc'] - 2) < .20
    repeat = pd.concat([frame] + [frame.iloc[[3]]] * 15, ignore_index=True)
    assert robust(repeat, 5)['a_calc'] == pytest.approx(fitted['a_calc'])


def test_huber_preview_and_persistence(tmp_path):
    projects, pid, client = setup(tmp_path, sample([10, 20, 21, 30, 40, 50]))
    params = dict(variant='huber', huber_pct=4)
    url = '/api/modules/research/run'
    response = client.post(url, json=dict(project=pid, params=params))
    assert response.is_success, response.text
    result = response.json()
    table = next(t for t in result['tables'] if t['id'] == 'research-stability')
    assert table['rows'][1].count('2, 3') == 2
    assert table['rows'][-1].count('Экстраполяция') == 2
    for chart in result['charts'][:2]:
        assert any('Хьюбер' in s['name'] for s in chart['series'])
    save = client.post(f'/api/projects/{pid}/state/research', json={'params': params})
    assert save.is_success, save.text
    accepted = projects.store.manifest(pid)['settings']['panels']['research']['accepted']
    assert accepted['huber_pct'] == 4 and len(accepted['gdm_modes']) == 6


@pytest.mark.parametrize('method,q', [('изохронный', [10, 20, 30, 40, 50]), ('ДИКТ', [10, 20, 21, 30])])
def test_unsuitable_huber_not_approved(tmp_path, method, q):
    _, pid, client = setup(tmp_path, sample(q).assign(method=method))
    response = client.post(f'/api/projects/{pid}/state/research', json={'params': dict(variant='huber')})
    assert response.status_code == 400


def test_batch_screen_keeps_studies_separate_and_skips_endpoints(tmp_path):
    base = sample([10, 20, 30, 40, 50])
    other = base.copy().assign(study='2')
    other.loc[2, 'dp2'] *= 1.4
    _, pid, client = setup(tmp_path, pd.concat([base, other], ignore_index=True))
    response = client.post('/api/modules/gdi/run', json=dict(project=pid, params=dict(stability=True)))
    assert response.is_success, response.text
    table = next(t for t in response.json()['tables'] if t['id'] == 'gdi-stability')
    assert table['rows'][3] == ['2', '1']
    assert table['rows'][-1] == ['Проверить', 'В допуске']
    assert table['rows'][5][0] == 30
    card = table['rows'][-2][0]
    detail = client.post('/api/modules/research/run', json=dict(project=pid, params=dict(well='31', research=card)))
    assert detail.is_success and detail.json()['summary'][0]['value'] == card.split(' [')[0]
    assert '2 [' in card
