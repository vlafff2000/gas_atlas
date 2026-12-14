from io import BytesIO
from zipfile import ZipFile

import pytest
from starlette.testclient import TestClient

from atlas.api import create_app
from atlas.contract import ParamError
from atlas.gas_passport import parse, inspect
from atlas.projects import Projects


def test_passport():
    text = 'Метан 96,5\nЭтан 2,3\n' + 'газ 0,1\n'*12 + 'Плотность 31369-2021 0,7065\n101,325 кПа 20,0 °C'
    values = parse(text)
    assert values['composition']['Этан'] == 2.3
    assert values['gravity'] == pytest.approx(.7065 / 1.2041, abs=1e-6)
    grouped = text.replace('\n', ' ', 11).replace('°C', r'$^{\circ} \mathrm{C}$')
    assert parse(grouped) == values
    with pytest.raises(ParamError):
        parse(text.replace('20,0', '15,0'))
    archive = BytesIO()
    with ZipFile(archive, 'w') as z:
        z.writestr('1.pdf', b'%PDF')
        z.writestr('2.pdf', b'%PDF')
    with pytest.raises(ParamError):
        inspect(archive.getvalue())


def test_gauge_to_indicator_and_recovery(tmp_path):
    projects = Projects(tmp_path)
    pid = projects.store.create('Манометр')
    values = [48]*10 + [46]*10 + [43]*10 + list(range(44, 51))
    trace = 'elapsed_s;pressure\n' + ''.join(f'{i*60};{p}\n' for i, p in enumerate(values))
    upload = dict(name='pressure.csv', well='17', origin='2025-01-01T10:00:00',
                  unit='bar', reference='absolute', location='annulus')
    with TestClient(create_app(projects)) as client:
        response = client.post(f'/api/projects/{pid}/import/research-file', params=upload, content=trace.encode())
        assert response.status_code == 200, response.text
        params = dict(view='trace', regime_mode='manual', trace_convert=True, trace_recovery=True,
                      trace_depth_recovery=True, depth_tvd=500, temperature=20, gas_gravity=.6, z_factor=.93,
                      hydrostatic_confirm=True, shut_in='2025-01-01 10:30:00', shut_end='2025-01-01 10:36:00',
                      trace_pr=52, trace_rates='A;100\nB;200\nC;300',
                      regime_windows='\n'.join(f'{name};2025-01-01 10:{i}0:00;2025-01-01 10:{i+1}0:00'
                                               for i, name in enumerate('ABC')))
        response = client.post('/api/modules/research/run', json={'project': pid, 'params': params})
        assert response.status_code == 200, response.text
        body = response.json()
        ids = [c['id'] for c in body['charts']]
        for prefix in ('trace-pressure-', 'trace-indicator-', 'buildup-derivative-'):
            assert any(i.startswith(prefix) for i in ids), body['notes']
        assert len(body['charts'][0]['events']) == 4
        bottom = next(t for t in body['tables'] if t['id'] == 'trace-bottom')
        assert len(bottom['rows'][2]) == 3 and bottom['rows'][2][0] > 48
        assert len(body['charts'][-1]['series']) == 2
