import numpy as np
from starlette.testclient import TestClient

from atlas.api import create_app
from atlas.modules._research_horner import PseudoPressure
from atlas.projects import Projects


def test_pseudopressure_integral_has_analytical_constant_property_solution():
    pvt = PseudoPressure('30;0,02;1\n60;0,02;1\n100;0,02;1')
    pressure = np.array([30, 45, 70, 100])
    expected = (pressure**2 - 30**2) / .02
    assert np.allclose(pvt(pressure), expected)
    assert np.isclose(pvt.inverse(expected[2]), pressure[2])
    assert np.isnan(pvt(20)) and pvt.inverse(expected[-1] + 1) is None


def test_horner_fits_downhole_record_and_refuses_other_locations(tmp_path):
    projects = Projects(tmp_path)
    pid = projects.store.create('КВД по Хорнеру')
    times = np.array([100, 200, 400, 800, 1200, 3600])
    # При постоянных μ и Z псевдодавление пропорционально P² − Pmin².
    pressure = np.sqrt(80**2 - 400 * np.log10(1 + 4 * 3600 / times))
    content = ('elapsed_s;pressure\n' + '\n'.join(f'{t};{p}' for t, p in zip(times, pressure))).encode()
    origin = '2025-01-01T10:00'
    with TestClient(create_app(projects)) as client:
        for location in ('downhole', 'annulus'):
            link = client.post(f'/api/projects/{pid}/import/research-file', params=dict(
                name=f'{location}.csv', well='17', origin=origin, unit='bar', reference='absolute',
                location=location), content=content)
            assert link.status_code == 200, link.text
            req = {'project': pid, 'params': dict(view='buildup', well='17', shut_in=origin,
                use_horner=True, horner_confirm=True, flow_hours=4, horner_from_s=200, horner_to_s=1200,
                horner_pvt='50;0,02;1\n90;0,02;1', horner_q=100, horner_temperature=20,
                horner_thickness=10, record=link.json()['record'])}
            response = client.post('/api/modules/research/run', json=req)
            assert response.status_code == 200, response.text
            result = response.json()
            table = next((t for t in result['tables'] if t['id'] == 'horner-fit'), None)
            if location == 'downhole':
                assert table is not None
                assert np.isclose(table['rows'][-1][0], 80)
                assert np.isclose(table['rows'][-2][0], 1)
                rock = next(t for t in result['tables'] if t['id'] == 'horner-rock')
                kh, k = (row[0] for row in rock['rows'][-2:])
                assert 217 < kh < 219
                assert np.isclose(k, kh / 10)
            else:
                assert table is None and any('забойные замеры' in n['text'] for n in result['notes'])
