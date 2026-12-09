import numpy as np
from starlette.testclient import TestClient

from atlas.api import create_app
from atlas.modules._research_signals import bourdet, static_gas_pressure
from atlas.projects import Projects


def test_trace_file_roundtrip_quality_and_buildup(tmp_path):
    projects = Projects(tmp_path)
    pid = projects.store.create('Исследование')
    raw = b'elapsed_s;pressure\n0;42,0\n10;43,0\n10;44,0\n20;44,0\n30;45,0\n50;46,0\n90;47,0\n100;\n'
    with TestClient(create_app(projects)) as client:
        endpoint = f'/api/projects/{pid}/import/research-file'
        params = dict(name='mtu.csv', well='17', origin='2025-01-01T10:00:00', unit='bar',
                      reference='gauge', location='annulus')
        upload = client.post(endpoint, params=params, content=raw)
        assert upload.status_code == 200, upload.text
        again = client.post(endpoint, params=params, content=raw)
        assert 'уже' in again.json()['message']
        assert projects.store.manifest(pid)['tables']['gdi_trace'] == 8
        assert next((projects.store.path(pid) / 'originals').iterdir()).read_bytes() == raw
        run = client.post('/api/modules/research/run', json={'project': pid, 'params': {
            'view': 'buildup', 'well': '17', 'shut_in': '2025-01-01 10:00:00',
            'shut_end': '2025-01-01 10:01:30',
        }})
        assert run.status_code == 200, run.text
        result = run.json()
        assert len(result['charts']) == 3
        assert {v['label']: v['value'] for v in result['summary']}['Конфликтующие отметки'] == '1'
        assert result['charts'][1]['series'][0]['y'] == [42., 44., 45., 46., 47.]


def test_wrapped_las_preserves_null_and_curves_in_project(tmp_path):
    projects = Projects(tmp_path)
    pid = projects.store.create('Планшет')
    raw = b'~V\nVERS. 2.0 : version\nWRAP. YES\n~W\nNULL. -999.25\n~C\nDEPT.FT : depth\nGR.API : gamma\nNPHI.V/V : porosity\n~A\n1000\n22 -999.25\n1001\n24 0.21\n'
    with TestClient(create_app(projects)) as client:
        upload = client.post(f'/api/projects/{pid}/import/research-file', params={'name': 'pass.las', 'well': '17'}, content=raw)
        assert upload.status_code == 200, upload.text
        run = client.post('/api/modules/research/run', json={'project': pid, 'params': {'view': 'las'}})
        assert run.status_code == 200, run.text
        gr, porosity = run.json()['charts']
        assert gr['y']['inverse']
        assert np.isclose(gr['series'][0]['y'][0], 304.8)
        assert porosity['series'][0]['x'] == [None, .21]
        restored = projects.store.restore(projects.store.backup(pid))
        assert projects.store.manifest(restored)['tables']['gis_las'] == 4
        assert next((projects.store.path(restored) / 'originals').iterdir()).read_bytes() == raw


def test_engineering_methods_on_analytical_examples():
    elapsed = np.array([3, 10, 25, 70, 141])
    assert np.allclose(bourdet(elapsed, 2.5 * np.log(elapsed) + 1), 2.5)
    assert np.isclose(static_gas_pressure(50, 0, .6, 25, .92), 50)
    assert 52 < static_gas_pressure(50, 1000, .6, 25, .92) < 55


def test_two_sections_match_hydrostatics_at_zero_rate_and_reverse_friction():
    from atlas.modules._research_pressure import profile

    args = dict(tvd=1000, gravity=.6, temperature=25, z=.92, port_tvd=750, length=300,
                diameter_mm=120, roughness_mm=.02, viscosity_mpas=.012)
    no_flow = profile([50.], signed_q_thousand=0, **args)[1][0]
    extraction = profile([50.], signed_q_thousand=100, **args)[1][0]
    injection = profile([50.], signed_q_thousand=-100, **args)[1][0]
    assert np.isclose(no_flow, static_gas_pressure(50, 1000, .6, 25, .92))
    assert extraction > no_flow > injection
