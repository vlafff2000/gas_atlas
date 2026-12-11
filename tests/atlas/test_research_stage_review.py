from io import BytesIO

import pandas as pd
from starlette.testclient import TestClient

from atlas.api import create_app
from atlas.modules._research_diagnostics import BAR
from atlas.projects import Projects


def project_with_stages(tmp_path, method='Установившиеся отборы', trace_location='downhole'):
    projects = Projects(tmp_path)
    pid = projects.store.create('Проверка интерпретации')
    date = pd.Timestamp('2025-11-15')
    rates = [10., 20., 30., 40.]
    values = [120., 44., 69., 96.]
    study = pd.DataFrame({'well': '17', 'date': date, 'q': rates, 'dp2': values, 'method': method,
                          'p_res': 80., 'p_bh': [(80**2 - value)**.5 for value in values]})
    windows, records = [], []
    for i, point in enumerate(study.itertuples(), 1):
        start = date.replace(hour=10) + pd.Timedelta(minutes=20 * (i - 1))
        finish = start + pd.Timedelta(minutes=10)
        windows.append(f'{i}; {start}; {finish}')
        for minute, stamp in enumerate(pd.date_range(start, finish, freq='min')):
            pressure = point.p_bh * BAR + ((minute - 8) * .12 if i == 1 else 0)
            records.append(dict(well='17', date=stamp, record='r', source_row=len(records) + 1, file='log.csv',
                                regime=f'Режим {i}', location=trace_location, reference='absolute',
                                pressure_bar=pressure, q_thousand_m3_day=point.q, choke_pct=i * 10))
    projects.store.commit(pid, {'gdi': study, 'gdi_trace': pd.DataFrame(records)})
    return projects, pid, '\n'.join(windows)


def table(reply, name):
    return next(t['rows'] for t in reply.json()['tables'] if t['id'] == name)


def test_proposals_are_used_only_after_confirmation_and_early_step_is_reviewed(tmp_path):
    projects, pid, windows = project_with_stages(tmp_path)
    with TestClient(create_app(projects)) as client:
        route = '/api/modules/research'
        get = lambda **params: client.post(route + '/run', json={'project': pid, 'params': params})
        initial = get()
        assert initial.is_success, initial.text
        assert table(initial, 'research-stage-proposals')[0] == [1, 2, 3, 4]
        assert table(initial, 'research-diagnostics')[3][0] == 'На проверку'
        assert initial.json()['charts'][-1]['events'][0]['label'] == 'Предложение · режим 1'

        params = {'diagnosis_windows': windows, 'variant': 'recommended', 'diagnosis_eval_q': '35; 50'}
        result = get(**params)
        assert result.is_success, result.text
        assert table(result, 'research-diagnostics')[3][0] == 'Кандидат на снятие'
        assert 'Рзаб ещё росло при стабильном Q' in table(result, 'research-diagnostics')[4][0]
        assert table(result, 'research-fit-variants')[0] == ['Все действующие режимы', 'По диагностике']
        prediction = table(result, 'research-fit-prediction')
        assert prediction[1] == [35, 50, 35, 50]
        assert prediction[-1] == ['В диапазоне замеров', 'Экстраполяция'] * 2
        assert prediction[3][2] > 0
        assert any(series['name'] == 'По диагностике' for series in result.json()['charts'][0]['series'])

        save = client.post(f'/api/projects/{pid}/state/research', json={'params': params})
        assert save.is_success, save.text
        download = client.post(route + '/export', json={'project': pid, 'params': params, 'target': 'tables',
                                                       'id': 'research-gdm', 'format': 'xlsx'})
        assert download.is_success, download.text
        assert pd.read_excel(BytesIO(download.content)).Q.tolist() == [20000, 30000, 40000]


def test_wellhead_and_isochronal_conditions_do_not_confirm_unstable_bottomhole_step(tmp_path):
    for method, location in [('Установившиеся отборы', 'tubing'), ('Изохронный', 'downhole')]:
        projects, pid, windows = project_with_stages(tmp_path, method, location)
        with TestClient(create_app(projects)) as client:
            response = client.post('/api/modules/research/run', json={
                'project': pid, 'params': {'diagnosis_windows': windows, 'diagnosis_steady': True}})
            assert response.is_success, response.text
            assert 'Кандидат на снятие' not in table(response, 'research-diagnostics')[3]
            if method == 'Изохронный':
                durations = table(response, 'research-isochronal')
                assert durations[2] == [10, 10, 10, 10]
                assert durations[3] == [None, 10, 10, 10]


def test_journal_uses_report_numbers_and_preserves_a_confirmed_window(tmp_path):
    projects, pid, windows = project_with_stages(tmp_path)
    _, frames = projects.store.load(pid)
    frames['gdi']['report_mode'] = [2, 4, 6, 8]
    projects.store.commit(pid, frames)
    first, second, *_ = windows.splitlines()
    _, start, end = second.split(';')
    params = {'diagnosis_windows': first, 'diagnosis_journal': f'Режим; Начало UTC; Конец UTC\n4;{start};{end}'}
    with TestClient(create_app(projects)) as client:
        body = {'project': pid, 'params': params}
        response = client.post('/api/modules/research/run', json=body)
        assert response.is_success, response.text
        proposed = table(response, 'research-stage-proposals')
        assert proposed[0] == [2]
        assert proposed[3] == ['Явные границы UTC']
        assert table(response, 'research-diagnostics-trace')[0] == [1]
