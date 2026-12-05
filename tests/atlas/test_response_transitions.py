"""Переходы между уровнем и устьевым давлением на графиках реагирования."""
import numpy as np
import pandas as pd
from atlas.modules.response import response_chart
from atlas.engine.modules.charts import response_chart as exported


def frame():
    return pd.DataFrame({'well': ['17'] * 5, 'horizon': ['A'] * 5,
        'date': pd.to_datetime(['2024-01-01', '2024-01-11', '2024-01-21', '2024-01-31', '2024-02-10']),
        'level': [-10., np.nan, np.nan, -20., np.nan], 'p_excess': [np.nan, 3., 4., np.nan, np.nan],
        'p_wellhead': [np.nan, np.nan, np.nan, np.nan, 2.], 'pressure': [40.] * 5,
        '_point_id': ['response:' + str(i) for i in range(5)]})


def test_interactive_and_export_transitions_keep_original_points_and_break_old_runs():
    d = frame()
    chart = response_chart(d, 'combined', 't', 'id', {'17': '#123456'}, None, set(), True, {'A'}, gap_days=30)
    legacy = exported(d, ['A'], 'combined', by_well=True, pressure_horizons=['A'], interactive=False, data_limits=True, gap_days=30)
    assert sum(s.transition for s in chart.series) == 3
    assert sum(bool((t.meta or {}).get('response_transition')) for t in legacy.data) == 3
    for source in ('Уровень жидкости', 'Ризб', 'Руст'):
        primary = next(s for s in chart.series if s.name == source and not s.transition)
        plot = next(t for t in legacy.data if t.name == source and not (t.meta or {}).get('response_transition'))
        assert np.allclose(primary.y, plot.y, equal_nan=True)
        assert len(primary.ids) == len(primary.y)
    level = next(s for s in chart.series if s.name == 'Уровень жидкости' and not s.transition)
    assert np.allclose(level.y, [-10., np.nan, -20.], equal_nan=True)
    links = [s for s in chart.series if s.transition]
    assert all(not s.markers and not s.legend and s.ids is None and s.axis == 'y2' for s in links)
    assert sorted((float(s.y[0]), float(s.y[1])) for s in links) == [(-20., 2.), (-10., 3.), (4., -20.)]


def test_gap_and_ambiguous_simultaneous_measurements_do_not_invent_transitions():
    d = frame()
    chart = response_chart(d, 'combined', 't', 'id', {'17': '#123456'}, None, set(), True, {'A'}, gap_days=9)
    assert not any(s.transition for s in chart.series)
    d.loc[1, 'p_wellhead'] = 7.
    chart = response_chart(d, 'combined', 't', 'id', {'17': '#123456'}, None, set(), True, {'A'}, gap_days=30)
    assert not any(s.transition and s.y[0] == -10. for s in chart.series)
    level = next(s for s in chart.series if s.name == 'Уровень жидкости' and not s.transition)
    assert np.isnan(level.y[1])


def test_excluded_point_does_not_create_transition_and_wells_stay_independent():
    d = frame()
    d.loc[1, 'p_excess'] = np.nan
    chart = response_chart(d, 'combined', 't', 'id', {'17': '#123456'}, None, set(), True, {'A'}, gap_days=30)
    assert sorted((float(s.y[0]), float(s.y[1])) for s in chart.series if s.transition) == [(-20., 2.), (-10., 4.), (4., -20.)]
    other = d.iloc[[1]].copy()
    other['well'], other['p_excess'] = '18', 99.
    both = pd.concat([d, other], ignore_index=True)
    chart = response_chart(both, 'combined', 't', 'id', {'17': '#123456', '18': '#654321'}, None, set(), False, {'A'}, gap_days=30)
    assert not any(s.transition and 99. in s.y for s in chart.series)


def test_transition_only_for_rendered_metric_and_original_ids_remain_excludable():
    d = frame()
    level = response_chart(d, 'level', 't', 'id', {'17': '#123456'}, None, set(), True, {'A'}, gap_days=10)
    links = [s for s in level.series if s.transition]
    assert len(links) == 3 and all(s.axis == 'y' for s in links)
    assert all(not s.transition or s.dataset is None for s in level.series)
    actual = [identifier for s in level.series if not s.transition and s.ids for identifier in s.ids if identifier]
    assert 'response:0:level' in actual and 'response:1:p_excess' in actual
    assert 'response:4:p_wellhead' in actual


def test_preview_and_download_use_same_transitions_and_exclusions(tmp_path):
    from starlette.testclient import TestClient
    from atlas.api import create_app
    from atlas.projects import Projects
    from atlas.domain import DatasetKind
    projects = Projects(tmp_path)
    pid = projects.store.create('Переходы')
    d = frame().drop(columns='_point_id')
    projects.store.commit(pid, frames={'response': d}, settings={'working_horizons': ['A']})
    client = TestClient(create_app(projects))
    params = {'wells': ['17'], 'view': 'combined', 'split': 'well', 'gap_days': 30}
    reply = client.post('/api/modules/response/run', json={'project': pid, 'params': params})
    assert reply.status_code == 200, reply.text
    shown = reply.json()['charts'][0]
    assert sum(bool(s['transition']) for s in shown['series']) == 3
    root = f'/api/projects/{pid}/export'
    form = {'modules': ['response'], 'response_wells': ['17'], 'response_view': 'combined', 'response_split': 'well',
            'response_gap_days': 30, 'response_working': ['A'], 'formats': ['svg']}
    plan = client.post(root + '/plan', json={'form': form})
    assert plan.status_code == 200, plan.text
    name = plan.json()['charts'][0]['name']
    preview = client.post(root + '/chart', json={'form': form, 'chart': name, 'for_format': True})
    assert preview.status_code == 200, preview.text
    assert sum(bool(s['transition']) for s in preview.json()['series']) == 3
    point = projects.data(pid).raw[DatasetKind.RESPONSE].iloc[1]['_point_id'] + ':p_excess'
    assert client.post(f'/api/projects/{pid}/exclusions', json={'dataset': 'response', 'add': [point]}).json()['added'] == 1
    updated = client.post(root + '/chart', json={'form': form, 'chart': name, 'for_format': True})
    assert updated.status_code == 200, updated.text
    links = [s for s in updated.json()['series'] if s['transition']]
    assert sorted((s['y'][0], s['y'][1]) for s in links) == [(-20., 2.), (-10., 4.), (4., -20.)]
    archive = client.post(root + '/archive', json={'form': form})
    assert archive.status_code == 200 and not archive.json()['errors'], archive.text


def test_format_does_not_add_false_markers_to_transition_lines():
    from atlas.chart_format import apply as apply_legacy
    from atlas.export_chart import apply_branch_format
    fig = exported(frame(), ['A'], 'combined', by_well=True, pressure_horizons=['A'], interactive=False, data_limits=True, gap_days=30)
    changed = apply_legacy(fig, {'series': [{'match': 'уровень жидкости', 'width': 0}]})
    assert all(t.visible is False for t in changed.data if (t.meta or {}).get('response_transition') and t.name == 'Уровень жидкости')
    fig = exported(frame(), ['A'], 'combined', by_well=True, pressure_horizons=['A'], interactive=False, data_limits=True, gap_days=30)
    formatted = apply_branch_format(fig, {'series': {'Уровень жидкости|line': {'marker': True}}})
    for trace in formatted.data:
        if (trace.meta or {}).get('response_transition'):
            assert 'markers' not in (trace.mode or '')


def test_excess_and_wellhead_transition_breaks_the_old_excess_segment():
    d = frame()
    d['level'] = np.nan
    d['p_excess'] = [1., np.nan, np.nan, np.nan, 5.]
    d['p_wellhead'] = [np.nan, 2., np.nan, 4., np.nan]
    chart = response_chart(d, 'combined', 't', 'id', {'17': '#123456'}, None, set(), True, {'A'}, gap_days=30)
    excess = next(s for s in chart.series if s.name == 'Ризб' and not s.transition)
    assert np.allclose(excess.y, [1., np.nan, 5.], equal_nan=True)
    links = sorted((s.y[0], s.y[1]) for s in chart.series if s.transition)
    assert links == [(1., 2.), (4., 5.)]
