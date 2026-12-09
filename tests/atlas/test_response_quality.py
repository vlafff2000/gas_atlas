"""Автоисключение вылетов из БД давлений в реагировании и экспорте."""
import numpy as np
import pandas as pd
from starlette.testclient import TestClient

from atlas.api import create_app
from atlas.domain import DatasetKind
from atlas.engine.modules.response_quality import filter_outliers
from atlas.projects import Projects


def measurements():
    return pd.DataFrame({
        'well': ['17'] * 9, 'horizon': ['A'] * 9,
        'date': pd.date_range('2024-01-01', periods=9, freq='10D'),
        'pressure': [40., 41., 42., 800., 44., 45., 46., 47., 48.],
        'level': [-51., -52., -53., -54., -55., -1500., -57., -58., -59.],
    })


def test_filter_changes_only_the_measurement_with_an_isolated_jump():
    frame = measurements()
    frame.index = range(100, 109)
    filtered, audit = filter_outliers(frame)
    assert filtered.index.equals(frame.index)
    assert list(audit.field) == ['level', 'pressure']
    assert list(audit.expected) == [-56., 43.]
    assert pd.isna(filtered.loc[103, 'pressure'])
    assert pd.isna(filtered.loc[105, 'level'])
    assert filtered.loc[103, 'level'] == -54
    assert filtered.loc[105, 'pressure'] == 45
    assert frame.loc[103, 'pressure'] == 800
    assert frame.loc[105, 'level'] == -1500


def test_filter_preserves_shifts_gaps_and_changes_of_measurement_type():
    frame = measurements()
    frame['pressure'] = [40.] * 4 + [65.] * 5
    frame['level'] = [-50., -50., np.nan, -200., np.nan, -50., -50., -50., -50.]
    frame['p_excess'] = [np.nan, np.nan, 3., np.nan, 2., np.nan, np.nan, np.nan, np.nan]
    filtered, audit = filter_outliers(frame)
    pd.testing.assert_frame_equal(filtered, frame)
    assert audit.empty

    frame['level'] = -50.
    frame['p_wellhead'] = pd.array([20, 20, None, 100, 20, 20, 20, 20, 20], dtype='Int64')
    frame.loc[:, 'p_excess'] = np.nan
    frame.loc[3:, 'date'] += pd.Timedelta(days=140)
    filtered, audit = filter_outliers(frame)
    pd.testing.assert_frame_equal(filtered, frame)
    assert audit.empty

    frame = measurements()
    frame.loc[4:, 'horizon'] = 'B'
    frame.loc[7:, 'well'] = '18'
    filtered, audit = filter_outliers(frame)
    pd.testing.assert_frame_equal(filtered, frame)
    assert audit.empty


def test_removed_wellhead_pressure_does_not_reveal_duplicate_excess_pressure():
    frame = measurements().assign(
        p_wellhead=pd.array([10, 10, 10, 10, 95, 10, 10, 10, 10], dtype='Int64'),
        p_excess=[np.nan, np.nan, np.nan, np.nan, 95., np.nan, np.nan, np.nan, np.nan],
    )
    filtered, audit = filter_outliers(frame, {'17'})
    assert pd.isna(filtered.loc[4, 'p_wellhead']) and pd.isna(filtered.loc[4, 'p_excess'])
    assert audit.field.tolist().count('p_wellhead') == 1
    assert 'p_excess' not in audit.field.tolist()


def test_preview_and_export_use_the_same_filtered_pressure_database(tmp_path):
    projects = Projects(tmp_path)
    pid = projects.store.create('Вылеты замеров')
    rows = measurements()
    survey = rows[['well', 'horizon', 'date', 'level']].assign(
        p_excess=[3., 3., 3., 73., 3., 3., 3., 3., 3.],
        p_wellhead=[10., 10., 10., 10., 10., 10., 90., 10., 10.],
    )
    projects.store.commit(pid, frames={'response': rows.drop(columns='level'), 'pressure_survey': survey},
                          settings={'working_horizons': ['A']})
    client = TestClient(create_app(projects))
    root = f'/api/projects/{pid}'
    params = {'wells': ['17'], 'view': 'combined', 'split': 'well',
              'date_from': '2024-01-30', 'date_to': '2024-03-03', 'gap_days': 30}
    form = {'modules': ['response'], 'response_wells': ['17'], 'response_view': 'combined',
            'response_split': 'well', 'response_dates': ['2024-01-30', '2024-03-03'],
            'response_working': ['A'], 'response_gap_days': 30, 'formats': ['svg']}

    def values(chart):
        return {y for series in chart['series'] if not series['transition'] for y in series['y'] if y is not None}

    def run():
        reply = client.post('/api/modules/response/run', json={'project': pid, 'params': params})
        assert reply.status_code == 200, reply.text
        return reply.json()

    plan = client.post(root + '/export/plan', json={'form': form})
    assert plan.status_code == 200, plan.text
    chart_name = plan.json()['charts'][0]['name']

    def preview():
        reply = client.post(root + '/export/chart', json={'form': form, 'chart': chart_name, 'for_format': True})
        assert reply.status_code == 200, reply.text
        return reply.json()

    response = run()
    assert any(table['id'] == 'response-outliers' for table in response['tables'])
    spikes = {800., -1500., 73., 90.}
    assert spikes.isdisjoint(values(response['charts'][0]))
    assert values(preview()) == values(response['charts'][0])
    archive = client.post(root + '/export/archive', json={'form': form})
    assert archive.status_code == 200 and not archive.json()['errors'], archive.text
    data = projects.data(pid)
    raw = data.raw[DatasetKind.RESPONSE]
    assert set(raw.loc[3, ['pressure', 'p_excess']]) == {800., 73.}
    assert not data.excluded

    changed = client.patch(root + '/settings', json={'values': {'response_auto_outliers': False}})
    assert changed.status_code == 200, changed.text
    unfiltered = run()
    assert spikes.issubset(values(unfiltered['charts'][0]))
    assert values(preview()) == values(unfiltered['charts'][0])
