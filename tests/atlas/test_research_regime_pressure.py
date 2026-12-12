from io import BytesIO

import pandas as pd
import pytest
from starlette.testclient import TestClient

from atlas.api import create_app
from atlas.domain import DatasetKind
from atlas.modules._research_diagnostics import BAR
from atlas.modules._research_regime_pressure import at_depth
from atlas.modules._research_signals import static_gas_pressure
from atlas.modules.research import ResearchModule
from atlas.projects import Projects
from atlas.research_import import record_label


@pytest.mark.parametrize('source', ['report', 'static'])
def test_research_exports_one_reservoir_pressure_for_all_modes(tmp_path, source):
    projects = Projects(tmp_path)
    pid = projects.store.create('Пересчёт по режимам')
    date = pd.Timestamp('2025-11-15')
    rates = [10., 20., 30., 40.]
    common = 100. * BAR if source == 'report' else 95.
    original = pd.DataFrame({'well': '17', 'date': date, 'q': rates, 'p_res': 100., 'p_bh': 90.,
                             'dp2': 1900., 'method': 'Установившиеся отборы'})
    windows, records = [], []
    factor = static_gas_pressure(1., 750., .6, 25., .9)
    for mode, q in enumerate(rates, 1):
        p_bh = (common**2 - (2 * q + .03 * q**2) * BAR**2)**.5
        start = date.replace(hour=10) + pd.Timedelta(minutes=25 * (mode - 1))
        stop = start + pd.Timedelta(minutes=10)
        before = start - pd.Timedelta(minutes=10)
        windows.append(f'{mode}; {start}; {stop}')
        if mode == 1:
            static_window = f'{before}; {start}'
        for stamp in pd.date_range(before, stop, freq='min', inclusive='left'):
            resting = stamp < start
            records.append(dict(well='17', date=stamp, record='r', source_row=len(records) + 1, file='log.csv',
                                regime='', location='annulus', reference='gauge',
                                pressure_bar=((95. if mode == 1 else 94. - mode) if resting else p_bh) / factor - 1.01,
                                q_thousand_m3_day=0. if resting else q))
    projects.store.commit(pid, {DatasetKind.GDI: original, DatasetKind.GDI_TRACE: pd.DataFrame(records)})
    params = dict(variant='trace', diagnosis_windows='\n'.join(windows), pressure_reservoir_source=source,
                  pressure_flow_record=record_label('17', 'log.csv', 'r'),
                  atmosphere=1.01, hydrostatic_confirm=True, depth_tvd=750, gas_gravity=.6, temperature=25., z_factor=.9)
    if source == 'static':
        params.update(pressure_static_window=static_window, pressure_static_confirm=True)
    with TestClient(create_app(projects)) as client:
        route = '/api/modules/research'
        result = client.post(route + '/run', json={'project': pid, 'params': params})
        assert result.is_success, result.text
        audit = next(t for t in result.json()['tables'] if t['id'] == 'research-regime-pressures')['rows']
        assert audit[3] == pytest.approx([common] * 4)
        assert any(series['name'] == 'Пересчитанные режимы' for chart in result.json()['charts'] for series in chart['series'])
        state = f'/api/projects/{pid}/state/research'
        save = client.post(state, json={'params': params})
        assert save.is_success, save.text
        export = client.post(route + '/export', json={'project': pid, 'params': params, 'target': 'tables',
                                                     'id': 'research-gdm', 'format': 'xlsx'})
        assert export.is_success, export.text
        modes = pd.read_excel(BytesIO(export.content))
        assert modes.wbp.tolist() == pytest.approx([common] * 4)
        assert modes.Q.tolist() == [10000, 20000, 30000, 40000]
        assert modes.bhp.is_monotonic_decreasing
        assert modes.A.tolist() == pytest.approx([2 * BAR**2] * 4)
        assert modes.B.tolist() == pytest.approx([.03 * BAR**2] * 4)
        raw = projects.store.load(pid)[1][DatasetKind.GDI]
        assert raw.p_res.tolist() == [100.] * 4

        if source == 'static':
            invalid = {**params, 'pressure_static_window': windows[0].split('; ', 1)[1]}
            rejected = client.post(state, json={'params': invalid})
            assert not rejected.is_success
            assert 'пересекается с рабочим режимом' in rejected.text
        else:
            legacy = client.post(route + '/export', json={'project': pid, 'params': {**params, 'pressure_rests': 'старый формат'},
                                                         'target': 'tables', 'id': 'research-gdm', 'format': 'xlsx'})
            assert legacy.is_success, legacy.text
            settings = projects.store.manifest(pid)['settings']
            accepted = settings['panels']['research']['accepted']
            accepted.pop('pressure_reservoir_source')
            accepted['gdm_modes'][0]['wbp'] -= 1
            projects.store.commit(pid, settings=settings)
            previous = client.post(route + '/run', json={'project': pid, 'params': params})
            assert previous.is_success, previous.text
            assert 'заново примите вариант' in previous.text
            assert all(table['id'] != 'research-gdm' for table in previous.json()['tables'])


def test_flowing_tubing_uses_friction_and_static_tubing_uses_hydrostatics():
    params = {p.name: p.default for p in ResearchModule.spec.params}
    params.update(hydrostatic_confirm=True, flow_confirm=True, depth_tvd=750, gas_gravity=.6, z_factor=.9,
                  pipe_length=800, diameter_mm=100, roughness_mm=.02, viscosity_mpas=.012)
    part = pd.DataFrame({'pressure_bar': [80.]})
    static = at_depth(part, 'tubing', False, 0, params).iloc[0]
    flowing = at_depth(part, 'tubing', True, 100, params).iloc[0]
    assert 80 < static < flowing
