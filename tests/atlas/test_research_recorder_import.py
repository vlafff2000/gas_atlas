"""Импорт исходных выгрузок трубного и затрубного давления."""
import numpy as np
import pandas as pd
import pytest
from starlette.testclient import TestClient

from atlas.api import create_app
from atlas.contract import ParamError
from atlas.projects import Projects
from atlas.research_import import read_trace


TUBING = (
    'ДатаВремя\tДавление\tТемпература\r\n'
    'DateTime\tP\tT\r\n'
    'dmyhms\tкгс/см2\t°C\r\n'
    'Прибор\tMU-10\tMU-10\r\n'
    'сер.\t123\t123\r\n'
    '08.12.2026 01:10:01\t-0.0031\t18.7\r\n\r\n'
    '08.12.2026 01:10:02\t0.0031\t18.6\r\n'
).encode('cp1251')
ANNULUS = (
    'D:Дата\tM:Время\tP:Давление, кгс/см2\t\r\n'
    '08.12.26\t01:10:01:123\t0,073\t\r\n'
    '08.12.26\t01:10:01:456\t0,071\t\r\n'
).encode('cp1251')


def test_recorders_keep_original_measurements_and_convert_native_units_and_clock():
    tubing = read_trace('17уст.txt', TUBING, None, 'bar', 'gauge', 'auto', '+03:00')
    assert tubing.location.eq('tubing').all()
    assert tubing.pressure_unit.eq('kgf/cm2').all()
    assert tubing.source_row.tolist() == [6, 8]
    assert tubing.date.iloc[0] == pd.Timestamp('2026-12-07 22:10:01')
    assert tubing.pressure_original.tolist() == ['-0.0031', '0.0031']
    assert np.allclose(tubing.pressure_bar, [-0.0030400615, 0.0030400615])
    assert tubing.temperature_c.tolist() == [18.7, 18.6]

    annulus = read_trace('17затр.txt', ANNULUS, None, None, 'gauge', 'auto', '+03:00')
    assert annulus.location.eq('annulus').all()
    assert annulus.date.tolist() == [pd.Timestamp('2026-12-07 22:10:01.123'), pd.Timestamp('2026-12-07 22:10:01.456')]
    assert annulus.time_original.iloc[0] == '08.12.26 01:10:01:123'
    assert annulus.pressure_original.iloc[0] == '0,073'
    assert 'temperature_c' not in annulus

    with pytest.raises(ParamError, match='смещение'):
        read_trace('17затр.txt', ANNULUS, None, None, 'gauge', 'auto', '+19:00')
    unknown_unit = ANNULUS.decode('cp1251').replace('кгс/см2', 'вольт').encode('cp1251')
    with pytest.raises(ParamError, match='единица давления'):
        read_trace('17затр.txt', unknown_unit, None, 'bar', 'gauge', 'auto')


def test_both_recorder_files_can_be_selected_as_separate_traces(tmp_path):
    projects = Projects(tmp_path)
    pid = projects.store.create('Записи приборов')
    endpoint = f'/api/projects/{pid}/import/research-file'
    with TestClient(create_app(projects)) as client:
        records = []
        params = dict(well='17', location='auto', reference='gauge', utc_offset='+03:00')
        for name, content in [('17уст.txt', TUBING), ('17затр.txt', ANNULUS)]:
            upload = client.post(endpoint, params={**params, 'name': name}, content=content)
            assert upload.status_code == 200, upload.text
            records.append(upload.json()['record'])
        assert records[0] != records[1]
        duplicate = client.post(endpoint, params={**params, 'name': '17уст.txt', 'unit': 'MPa', 'location': 'tubing'},
                                content=TUBING)
        assert duplicate.status_code == 200 and duplicate.json()['record'] == records[0]
        assert projects.store.manifest(pid)['tables']['gdi_trace'] == 4
        assert {file.read_bytes() for file in (projects.store.path(pid) / 'originals').iterdir()} == {TUBING, ANNULUS}
        for record, location, chart_count in zip(records, ['НКТ', 'затрубье'], [2, 1]):
            run = client.post('/api/modules/research/run', json={'project': pid, 'params': {
                'view': 'trace', 'well': '17', 'record': record,
            }})
            assert run.status_code == 200, run.text
            charts = run.json()['charts']
            assert len(charts) == chart_count
            assert location.lower() in charts[0]['title'].lower()
            assert len(charts[0]['series'][0]['y']) == 2
