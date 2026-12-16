from io import BytesIO

import pandas as pd
from starlette.testclient import TestClient

from atlas.api import create_app
from atlas.modules._research_diagnostics import BAR, bends
from atlas.projects import Projects


def setup_study(tmp_path, method='ДИКТ', trace=True, absolute=True):
    projects = Projects(tmp_path)
    pid = projects.store.create('Режимы ГДИ')
    day = pd.Timestamp('2025-11-15')
    rates = [20., 10., 20., 30., 40.]
    dp2 = [180., *(2 * q + .01 * q**2 for q in rates[1:])]
    gdi = pd.DataFrame({'well': '17', 'date': day, 'method': method, 'study': '1',
                        'q': rates, 'dp2': dp2, 'p_res': 80., 'p_bh': [(80**2 - value)**.5 for value in dp2]})
    frames = {'gdi': gdi, 'construction': pd.DataFrame({
        'well': ['17', '17', '17'], 'date': [day, day, day + pd.Timedelta(days=1)],
        'element': ['НКТ', 'Пакер', 'Фильтр'], 'top_m': [0., 800., 840.], 'bottom_m': [799., 801., 890.],
    })}
    date = pd.date_range('2025-11-15 10:04:00', periods=7, freq='min')
    if trace:
        frames['gdi_trace'] = pd.DataFrame({
            'well': '17', 'date': date, 'record': 'rec', 'source_row': range(len(date)),
            'file': 'trace.csv', 'pressure_bar': gdi.p_bh.iloc[2] * BAR, 'q_thousand_m3_day': 20.,
            'location': 'downhole', 'reference': 'absolute' if absolute else 'gauge', 'choke_pct': 45.,
        })
    projects.store.commit(pid, frames)
    return projects, pid


def data_table(response, key):
    return next(t for t in response.json()['tables'] if t['id'] == key)['rows']


def test_confirmed_repeat_preserves_observations_and_exports_reviewed_modes(tmp_path):
    projects, pid = setup_study(tmp_path)
    params = {'diagnosis_order': True, 'diagnosis_windows': '3; 2025-11-15 10:00:00; 2025-11-15 10:10:00',
              'variant': 'recommended'}
    url = '/api/modules/research/run'
    with TestClient(create_app(projects)) as client:
        body = {'project': pid, 'params': params}
        response = client.post(url, json=body)
        assert response.is_success, response.text
        assert data_table(response, 'research-diagnostics')[3][0] == 'Кандидат на снятие'
        assert data_table(response, 'research-selected-fit')[0] == ['2, 3, 4, 5']
        assert len(response.json()['charts']) == 3
        assert response.json()['charts'][-1]['events'][0]['label'] == 'Режим 3'
        assert any('Пакер' in note['text'] and 'Фильтр/перфорация' not in note['text'] for note in response.json()['notes'])
        accepted = client.post(f'/api/projects/{pid}/state/research', json={'params': params})
        assert accepted.is_success, accepted.text
        saved = projects.store.manifest(pid)['settings']['panels']['research']['accepted']
        assert [x['Q'] for x in saved['gdm_modes']] == [10000, 20000, 30000, 40000]
        assert [x['included'] for x in saved['mode_review']] == [False, True, True, True, True]
        assert len(projects.store.load(pid)[1]['gdi']) == 5
        after = client.post(url, json=body)
        assert data_table(after, 'research-decisions')[1] == ['Нет', 'Да', 'Да', 'Да', 'Да']
        export = client.post('/api/modules/research/export', json={
            **body, 'target': 'tables', 'id': 'research-gdm', 'format': 'xlsx'})
        assert export.is_success, export.text
        assert pd.read_excel(BytesIO(export.content)).Q.tolist() == [10000, 20000, 30000, 40000]


def test_missing_or_gauge_trace_does_not_confirm_cleanup_and_manual_modes_remain_available(tmp_path):
    projects, pid = setup_study(tmp_path, absolute=False)
    params = {'diagnosis_windows': '3; 2025-11-15 10:00:00; 2025-11-15 10:10:00'}
    with TestClient(create_app(projects)) as client:
        url = '/api/modules/research/run'
        result = client.post(url, json={'project': pid, 'params': params})
        assert result.is_success, result.text
        notes = [x['text'] for x in result.json()['notes']]
        assert any('Проверьте последовательность ступеней' in text for text in notes)
        assert data_table(result, 'research-diagnostics')[3][0] == 'На проверку'
        save = f'/api/projects/{pid}/state/research'
        skipped = client.post(save, json={'params': {**params, 'variant': 'recommended'}})
        assert skipped.status_code == 400
        raw = client.post(save, json={'params': params})
        assert raw.is_success, raw.text
        review = projects.store.manifest(pid)['settings']['panels']['research']['accepted']
        assert review['gdm_modes'] == []
        manual = client.post(save, json={'params': {**params, 'variant': 'manual', 'diagnosis_modes': '2, 3, 4, 5'}})
        assert manual.is_success, manual.text


def test_isochronal_method_preserves_transient_stages_for_engineer(tmp_path):
    projects, pid = setup_study(tmp_path, method='Модифицированный изохронный', trace=False)
    with TestClient(create_app(projects)) as client:
        params = {'diagnosis_order': True, 'variant': 'recommended'}
        result = client.post('/api/modules/research/run', json={'project': pid, 'params': params})
        assert result.is_success, result.text
        assert any('Метод указан как переходный или изохронный' in n['text'] for n in result.json()['notes'])
        assert 'Кандидат на снятие' not in data_table(result, 'research-diagnostics')[3]
        failed = client.post(f'/api/projects/{pid}/state/research', json={'params': params})
        assert failed.status_code == 400
        assert 'отдельной интерпретации' in failed.text


def test_linearized_bends_detect_shape_without_interpreting_physical_cause():
    rates = [10., 20., 30., 40., 50.]
    normalized = [2., 4., 3., 7., 8.]
    assert bends({i: (q, q * y) for i, (q, y) in enumerate(zip(rates, normalized))}, range(5), .1) == [1, 2, 3]
    assert bends({i: (q, q * (2 + .01 * q)) for i, q in enumerate(rates)}, range(5), .1) == []


def test_primary_input_control_applies_only_the_unique_interior_deviation(tmp_path):
    projects = Projects(tmp_path)
    pid = projects.store.create('Входной контроль ГДИ')
    rates = [20., 30., 40., 50., 60., 30.]
    dp2 = [2*q + .02*q*q for q in rates]
    dp2[2] *= 2.5
    frame = pd.DataFrame({'well': '17', 'date': pd.Timestamp('2025-11-15'), 'method': 'ДИКТ',
                          'study': '1', 'q': rates, 'dp2': dp2, 'p_res': 80.,
                          'p_bh': [(80**2 - value)**.5 for value in dp2]})
    projects.store.commit(pid, {'gdi': frame})
    params = {'diagnosis_order': True, 'variant': 'screened'}
    with TestClient(create_app(projects)) as client:
        response = client.post('/api/modules/research/run', json={'project': pid, 'params': params})
        assert response.is_success, response.text
        audit = data_table(response, 'research-input-review')
        assert audit[4][2] == 'Кандидат на снятие'
        assert audit[2][5] == 'Обратный ход'
        assert data_table(response, 'research-selected-fit')[0] == ['1, 2, 4, 5, 6']
        accepted = client.post(f'/api/projects/{pid}/state/research', json={'params': params})
        assert accepted.is_success, accepted.text
        saved = projects.store.manifest(pid)['settings']['panels']['research']['accepted']
        assert [x['Q'] for x in saved['gdm_modes']] == [20000, 30000, 50000, 60000, 30000]
        assert len(projects.store.load(pid)[1]['gdi']) == 6
