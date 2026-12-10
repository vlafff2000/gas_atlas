"""Документ ГИС в реестре и датированные замеры в профильных таблицах проекта."""
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape
from zipfile import ZipFile

import pandas as pd
import pytest
from starlette.testclient import TestClient

from atlas.api import create_app
from atlas.projects import Projects


def word_report(date, pressure):
    texts = ['Заключение ГИС', 'Скважина: 21', f'Дата исследования: {date}', 'Альтитуда: 100 м',
             f'На глубине 760 м температура 25 °С, давление {pressure} кгс/см²']
    body = ''.join(f'<w:p><w:r><w:t>{escape(value)}</w:t></w:r></w:p>' for value in texts)
    content = BytesIO()
    with ZipFile(content, 'w') as archive:
        archive.writestr('word/document.xml', '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                         f'<w:body>{body}</w:body></w:document>')
    return content.getvalue()


def test_docx_import_updates_gis_and_preserves_existing_measurements(tmp_path):
    pytest.importorskip('pxg_core.gis_report')
    projects = Projects(tmp_path)
    pid = projects.store.create('ГИС')
    raw = pd.DataFrame([{'well': '21', 'date': pd.Timestamp('2026-10-20'), 'depth_m': 760., 'pressure_kgs': 79.}])
    projects.store.commit(pid, {'gis_thermobaric': raw})
    path = f'/api/projects/{pid}/import/gis-report'
    first = word_report('20.10.2026', 85)
    second = word_report('21.10.2026', 86)
    with TestClient(create_app(projects)) as client:
        for i, (content, added) in enumerate([(first, 0), (second, 1)], 1):
            response = client.post(path+'/inspect', params={'name': f'{i}.docx'}, content=content)
            assert response.is_success, response.text
            report = response.json()
            assert report['well'] == '21'
            assert report['database_rows'] == added
            assert report['duplicate'] == (not added)
            assert len(projects.store.load(pid)[1]['gis_thermobaric']) == 1
            reply = client.post(path+'/apply', json={'token': report['token'], 'append': True})
            assert reply.is_success, reply.text
            duplicate = client.post(path+'/apply', json={'token': report['token'], 'append': True})
            assert 'уже сохранён' in duplicate.json()['message']
        _, frames = projects.store.load(pid)
        assert frames['gis_thermobaric'].pressure_kgs.tolist() == [79., 86.]
        file = projects.store.path(pid) / 'originals' / frames['gis_report'].original.iloc[-1]
        assert file.read_bytes() == second
        reports_view = client.post('/api/modules/research/run', json={'project': pid, 'params': {'view': 'reports', 'well': '21'}})
        assert reports_view.is_success
        assert 'research-report-values' in [item['id'] for item in reports_view.json()['tables']]
        restored = projects.store.restore(projects.store.backup(pid))
        assert projects.store.manifest(restored)['tables']['gis_report'] == 2


def test_pdf_and_legacy_word_reports_feed_gis_tablet(tmp_path):
    parser = pytest.importorskip('pxg_core.gis_report')
    pytest.importorskip('pdfplumber')
    pytest.importorskip('pypdf')
    fixture = Path(parser.__file__).resolve().parents[1] / 'tests' / 'data_gis_report'
    if not fixture.is_dir():
        pytest.skip('Образцы PDF и DOC находятся в репозитории all_scripts')
    projects = Projects(tmp_path)
    pid = projects.store.create('Планшет')
    path = f'/api/projects/{pid}/import/gis-report'
    with TestClient(create_app(projects)) as client:
        for name in ('18_kasimov_191120.doc', '18_kasimov_201026.pdf'):
            response = client.post(path+'/inspect', params={'name': name}, content=(fixture/name).read_bytes())
            assert response.is_success, response.text
            report = response.json()
            assert report['well'] == '18'
            assert any(row['label'] == 'интервалы' and row['added'] > 0 for row in report['counts'])
            applied = client.post(path+'/apply', json={'token': report['token'], 'append': True})
            assert applied.is_success, applied.text
        run = client.post('/api/modules/research/run', json={'project': pid, 'params': {'view': 'gis', 'well': '18'}})
        assert run.is_success, run.text
        assert 'gis-planshet-18' in [item['id'] for item in run.json()['charts']]
