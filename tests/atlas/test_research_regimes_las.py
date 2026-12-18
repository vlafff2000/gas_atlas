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


def test_gradual_transition_is_one_boundary():
    frame = pd.DataFrame({'date': pd.date_range('2025-01-01', periods=20, freq='min'),
                          'pressure_bar': [45.] * 7 + [44.8, 44.6, 44.4, 44.2] + [44.] * 9})
    assert propose_boundaries(frame, .5, 180) == [7]


def test_recovery_proposal_and_explicit_confirmation(tmp_path):
    projects = Projects(tmp_path)
    pid = projects.store.create('КВД')
    upload = dict(name='pressure.csv', well='17', origin='2025-01-01T10:00:00',
                  unit='bar', reference='absolute', location='downhole')
    with TestClient(create_app(projects)) as client:
        for q in (0, 20):
            upload['name'] = f'pressure{q}.csv'
            trace = 'elapsed_s;pressure;q_thousand_m3_day\n' + ''.join(
                f'{i*60};{40 if i < 10 else 44};{30 if i < 10 else q}\n' for i in range(20))
            saved = client.post(f'/api/projects/{pid}/import/research-file', params=upload, content=trace.encode())
            assert saved.status_code == 200
            for view in ('trace', 'buildup'):
                params = dict(view=view, record=saved.json()['record'])
                def run():
                    return client.post('/api/modules/research/run', json=dict(project=pid, params=params)).json()
                body = run()
                proposals = [t for t in body['tables'] if t['id'] == 'recovery-candidates']
                if q:
                    assert not proposals
                    continue
                assert not any(c['id'].startswith('buildup-') for c in body['charts'])
                start, end = [column[0] for column in proposals[0]['rows'][:2]]
                assert (start, end) == ('2025-01-01T10:10:00', '2025-01-01T10:19:00')
                if view == 'trace':
                    assert body['charts'][0]['events'][0]['x_end'] == '2025-01-01T10:09:00'
                params.update(trace_recovery=True, shut_in=start, shut_end=end)
                body = run()
                assert body['charts'][0]['events'][-1]['x_end'] == end
                assert any(c['id'].startswith('buildup-derivative-') for c in body['charts'])


def test_rate_edge_has_priority_over_pressure_response():
    frame = pd.DataFrame({'date': pd.date_range('2025-01-01', periods=20, freq='min'),
                          'pressure_bar': [45.] * 8 + [40.] * 12,
                          'q_thousand_m3_day': [120.] * 7 + [135.] * 13})
    assert propose_boundaries(frame, .5, 180) == [7]


def test_pressure_only_recovery_is_a_hint_and_stops_at_gap():
    from atlas.contract import Result
    from atlas.modules._research_regimes import recovery_candidates

    frame = pd.DataFrame({'date': pd.date_range('2025-01-01', periods=30, freq='min'),
                          'pressure_bar': [38.] * 10 + [38.4, 38.8, 39.2, 39.6] + [40.] * 16})
    gaps = pd.Series(False, index=frame.index)
    gaps.iloc[21] = True
    result = Result()
    recovery_candidates(result, frame, gaps, dict(regime_pressure_delta=.5, regime_min_minutes=5))
    proposal = result.tables[0].frame.iloc[0]
    assert proposal.start == frame.date.iloc[10] and proposal.end == frame.date.iloc[20]
    assert 'проверьте остановку' in proposal.reason
    assert not result.charts


def test_indicator_preview_highlights_exact_median_samples(tmp_path):
    projects = Projects(tmp_path)
    pid = projects.store.create('Предварительные диаграммы')
    upload = dict(name='pressure.csv', well='17', origin='2025-01-01T10:00:00',
                  unit='bar', reference='absolute', location='downhole')
    trace = 'elapsed_s;pressure;q_thousand_m3_day\n' + ''.join(
        f'{i * 60};{80 - 5 * (i // 10) + i % 3 / 10};{100 + 50 * (i // 10)}\n'
        for i in range(30))
    with TestClient(create_app(projects)) as client:
        saved = client.post(f'/api/projects/{pid}/import/research-file', params=upload, content=trace.encode())
        params = dict(view='trace', record=saved.json()['record'], trace_pr=100)
        response = client.post('/api/modules/research/run', json=dict(project=pid, params=params))
        assert response.status_code == 200, response.text
        body = response.json()
        diagrams = [c for c in body['charts'] if c['id'].startswith('trace-indicator-')]
        assert len(diagrams) == 3
        assert diagrams[0]['series'][0]['x'] == [100, 150, 200]
        marks = [s for s in body['charts'][0]['series'] if s['name'].startswith('Учтённые замеры')]
        assert all(len(s['x']) == 5 for s in marks)
        for highlight, depression in zip(marks, diagrams[0]['series'][0]['y']):
            assert depression == 100 - float(pd.Series(highlight['y']).median())
        params.update(regime_mode='manual', trace_convert=True,
                      regime_windows='Отбор;2025-01-01T10:00:00;2025-01-01T10:10:00',
                      trace_rates='Отбор;100')
        response = client.post('/api/modules/research/run', json=dict(project=pid, params=params))
        assert response.status_code == 200, response.text
        charts = response.json()['charts']
        actual = next(c for c in charts if c['id'].startswith('trace-pressure-'))
        raw_marks = next(s for s in charts[0]['series'] if s['name'] == 'Учтённые замеры · Отбор')
        depth_marks = next(s for s in actual['series'] if s['name'] == raw_marks['name'])
        assert depth_marks['x'] == raw_marks['x']
        assert len([c for c in charts if c['id'].startswith('trace-indicator-')]) == 3


def test_reservoir_reference_matches_pressure_datum(tmp_path):
    projects = Projects(tmp_path)
    pid = projects.store.create('Статическое давление')
    with TestClient(create_app(projects)) as client:
        for location, reference, expected in (
            ('downhole', 'absolute', 100),
            ('downhole', 'gauge', 99),
            ('annulus', 'absolute', None),
        ):
            upload = dict(name=f'{location}-{reference}.csv', well='17', origin='2025-01-01T10:00:00',
                          unit='bar', reference=reference, location=location)
            reply = client.post(f'/api/projects/{pid}/import/research-file', params=upload,
                                content=b'elapsed_s;pressure\n0;70\n60;71\n120;72\n')
            assert reply.status_code == 200, reply.text
            params = dict(view='trace', record=reply.json()['record'], trace_pr=100, atmosphere=1)
            if location == 'annulus':
                params.update(trace_convert=True, hydrostatic_confirm=True, depth_tvd=500,
                              gas_gravity=.6, z_factor=.9, pressure_method='static')
            result = client.post('/api/modules/research/run', json=dict(project=pid, params=params))
            assert result.status_code == 200, result.text
            charts = result.json()['charts']
            marks = [s for s in charts[0]['series'] if s['name'].startswith('Рпл · статическое')]
            if expected is None:
                assert not marks
                depth = next(c for c in charts if c['id'].startswith('trace-pressure-'))
                marks = [s for s in depth['series'] if s['name'].startswith('Рпл · статическое')]
                expected = 100
            assert len(marks) == 1
            assert marks[0]['y'] == [expected, expected]
            assert marks[0]['dashed']
            assert marks[0]['x'] == ['2025-01-01T10:00:00', '2025-01-01T10:02:00']
