"""Предпросмотр PDF, дозапись ГДИ, источник и сверка с проектом."""
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from starlette.testclient import TestClient

from atlas import research_reports as reports
from atlas.api import create_app
from atlas.projects import Projects


PDF = b'%PDF-1.4\n% fixture parsed by the report reader'


def stub_report(monkeypatch, second=39):
    mapping = pytest.importorskip('pxg_core.гдис_карта')
    reader = pytest.importorskip('pxg_core.гдис_pdf')
    scan = reader.Scan(file='17.pdf', items=[
        reader.Item('kv', 'Скважина', values={'': '17'}),
        reader.Item('kv', 'Дата и время начала исследования', values={'': f'09.12.2026 09:53:{second:02d}'}),
        reader.Item('kv', 'Метод исследования', values={'': 'КВД + ИД'}),
        reader.Item('kv', 'Внутренний диаметр НКТ', 'мм', values={'': '76'}),
        reader.Item('kv', 'Глубина спуска НКТ', 'м', values={'': '737.4'}),
        reader.Item('param', 'Кровля', 'м', values={'1': '758'}),
        reader.Item('param', 'Подошва', 'м', values={'1': '768'}),
        reader.Item('param', 'Пластовое давление', 'кгс/см²', '4', values={'': '92'}),
        reader.Item('param', 'Коэфф. фильтрац. сопротивления a', '(кгс/см²)²/(тыс.м³/сут)', '4', values={'': '0.5'}),
        reader.Item('param', 'Коэфф. фильтрац. сопротивления b', '(кгс/см²)²/(тыс.м³/сут)²', '4', values={'': '0.003'}),
        reader.Item('regimes', 'qg', 'тыс.м³/сут', values={'1': '200', '2': '220', '3': '0'}),
        reader.Item('regimes', 'Pман на ИП', 'кгс/см²', values={'1': '90', '2': '89', '3': '92'}),
    ])
    monkeypatch.setattr(mapping, 'load_saved', lambda *args: {})
    monkeypatch.setattr(reports, 'report_pages', lambda path, force: (
        scan, [['Отчёт о гидродинамическом исследовании']], 'OCR MinerU' if force else 'Текстовый слой PDF'))


def test_preview_comparison_append_and_repeat(tmp_path, monkeypatch):
    stub_report(monkeypatch)
    projects = Projects(tmp_path)
    pid = projects.store.create('Проверка ГДИ')
    projects.store.commit(pid, {
        'construction': pd.DataFrame([
            dict(well='17', date=pd.Timestamp('2025-01-01'), element='НКТ', top_m=0., bottom_m=737.4, inner_diameter_mm=70.),
            dict(well='17', date=pd.Timestamp('2025-01-01'), element='Перфорация', top_m=758., bottom_m=768.),
        ]),
        'bottom': pd.DataFrame([
            dict(well='17', date=pd.Timestamp('2026-01-01'), bottom_m=775.),
            dict(well='17', date=pd.Timestamp('2026-12-10'), bottom_m=760.),
        ]),
    })
    path = f'/api/projects/{pid}/import/gdi-report'
    with TestClient(create_app(projects)) as client:
        preview = client.post(path+'/inspect', params={'name': '17', 'ocr': 'true'}, content=PDF)
        assert preview.is_success, preview.text
        info = preview.json()
        assert info['source'] == 'OCR MinerU'
        assert info['database_rows'] == 2 and info['name'] == '17.pdf'
        comparisons = {row['parameter']: row for row in info['comparisons']}
        assert comparisons['Внутренний диаметр НКТ']['status'] == 'Расхождение'
        assert comparisons['Интервалы перфорации']['status'] == 'Совпадает'
        assert comparisons['Забой на дату исследования']['project'] == 775.
        assert comparisons['Последний замер забоя']['project'] == 760.
        assert 'gdi' not in projects.store.manifest(pid)['tables']
        saved = client.post(path+'/apply', json={'token': info['token'], 'append': True})
        assert saved.is_success, saved.text
        again = client.post(path+'/apply', json={'token': info['token'], 'append': True})
        assert 'уже сохранён' in again.json()['message']
        for view in ('gdi', 'reports'):
            reply = client.post('/api/modules/research/run', json={'project': pid, 'params': {'view': view, 'well': '17'}})
            assert reply.is_success and reply.json()['tables'], reply.text
        duplicate = client.post(path+'/inspect', params={'name': 'другая копия.pdf'}, content=PDF+b' revised')
        assert duplicate.json()['duplicate']
        attached = client.post(path+'/apply', json={'token': duplicate.json()['token'], 'append': True})
        assert attached.is_success, attached.text
    _, frames = projects.store.load(pid)
    assert frames['gdi'].q.tolist() == [200., 220.]
    assert frames['gdi'].dp2.tolist() == [92**2-90**2, 92**2-89**2]
    assert len(frames['gdi_report']) == 2
    assert hashlib.sha256(PDF).hexdigest() in frames['gdi_report'].sha256.values
    original = projects.store.path(pid) / 'originals' / frames['gdi_report'].original.iloc[0]
    assert original.read_bytes() == PDF
    restored = projects.store.restore(projects.store.backup(pid))
    assert projects.store.manifest(restored)['tables']['gdi_report'] == 2


def test_mixed_formats_guide_user_to_specialized_import(tmp_path):
    with TestClient(create_app(Projects(tmp_path))) as client:
        for name, content in [('17', PDF), ('17уст.txt', 'ДатаВремя\tДавление\tТемпература\n'.encode('cp1251'))]:
            reply = client.post('/api/import/files', params={'name': name}, content=content)
            assert reply.is_success and 'Отчёты и записи ГИС и ГДИ' in reply.json()['error']


def test_ocr_adapter_passes_layout_to_shared_parser(tmp_path, monkeypatch):
    reader = pytest.importorskip('pxg_core.гдис_pdf')
    ocr_pages = pytest.importorskip('pxg_core.ocr_mineru')
    engine = pytest.importorskip('pxg_ocr.engine')
    pypdf = pytest.importorskip('pypdf')
    calls = []
    monkeypatch.setattr(pypdf, 'PdfReader', lambda *args: SimpleNamespace(is_encrypted=False, pages=[None]))
    monkeypatch.setattr(reader, 'layout_pages', lambda *args: [[]])
    monkeypatch.setattr(engine, 'start', lambda path, **kwargs: (
        calls.append(kwargs['ocr_mode']) or SimpleNamespace(state='done', dir=tmp_path)))
    monkeypatch.setattr(engine, 'collect', lambda *args: {'files': ['report_content_list.json'], 'md': ''})
    monkeypatch.setattr(ocr_pages, 'read_ocr_pages', lambda path: (
        calls.append(Path(path).name) or [['Отчёт о гидродинамическом исследовании', 'Скважина                    17']]))
    scan, _, source = reports.report_pages(tmp_path/'17.pdf', False)
    assert calls == ['auto', 'report_content_list.json']
    assert scan.items[0].values == {'': '17'}
    assert source == 'OCR MinerU'


def test_pvzg_uses_native_z_and_viscosity_for_kvd(tmp_path):
    pytest.importorskip('schedule_pxg.gdi_adapt.model_phases')
    pdf = pytest.importorskip('pxg_core.гдис_pdf')
    deck = tmp_path / 'BASE.DATA'
    deck.write_text('RUNSPEC\nMETRIC\nPROPS\nPVZG\n35 /\n25 .95 .015 200 .8 .02 /\nSCHEDULE\n')
    scan = pdf.Scan(file='x', items=[
        pdf.Item('kv', 'Пластовая температура', '°C', values={'': '35'}),
        pdf.Item('kv', 'Абсолютное пластовое давление', 'бар', values={'': '200'}),
        pdf.Item('kv', 'Коэффициент сверхсжимаемости газа в пластовых условиях', 'б. р.', values={'': '0.8'}),
    ])
    results, model = reports.pvt_comparison({'base_model': str(deck)}, SimpleNamespace(p_res=None), scan)
    assert model == dict(text='25; 0.015; 0.95\n200; 0.02; 0.8', temperature=35., source='BASE.DATA')
    assert results[-1]['status'] == 'Совпадает'
    scan.items[0].values[''] = '40'
    _, model = reports.pvt_comparison({'base_model': str(deck)}, SimpleNamespace(p_res=None), scan)
    assert model is None


def test_gauge_inputs_combines_saved_report_and_construction(tmp_path, monkeypatch):
    stub_report(monkeypatch)
    projects = Projects(tmp_path)
    pid = projects.store.create('Манометр')
    projects.store.commit(pid, {'construction': pd.DataFrame([
        dict(well='17', date=pd.Timestamp('2026-01-01'), element='НКТ',
             top_m=0., bottom_m=737.4, inner_diameter_mm=70.),
        dict(well='17', date=pd.Timestamp('2026-01-01'), element='Перфорация',
             top_m=758., bottom_m=768., inner_diameter_mm=None),
        dict(well='17', date=pd.Timestamp('2027-01-01'), element='НКТ',
             top_m=0., bottom_m=750., inner_diameter_mm=89.),
    ])})
    base = f'/api/projects/{pid}/import'
    with TestClient(create_app(projects)) as client:
        preview = client.post(base+'/gdi-report/inspect', params={'name': '17.pdf'}, content=PDF)
        assert preview.is_success, preview.text
        saved = client.post(base+'/gdi-report/apply', json={'token': preview.json()['token'], 'append': False})
        assert saved.is_success, saved.text
        trace = client.post(base+'/research-file', params=dict(
            name='17.csv', well='17', origin='2026-12-09T09:53:39', unit='bar',
            reference='absolute', location='tubing'), content=b'elapsed_s;pressure\n0;42\n60;43\n')
        assert trace.is_success, trace.text
        request = {'well': '17', 'record': trace.json()['record']}
        reply = client.post(base+'/gauge-inputs', json=request)
        assert reply.is_success, reply.text
        inputs = reply.json()
        values = {row['key']: row for row in inputs['values']}
        assert inputs['report']
        assert values['diameter_mm']['value'] == 70.
        assert values['depth_tvd']['value'] == 763. and values['depth_tvd']['check']
        assert values['pipe_length']['value'] == 763. and values['pipe_length']['check']
        assert values['trace_pr']['value'] == 90.22118 and values['trace_pr']['check']
        assert values['roughness_mm']['value'] == .045
        assert [r['value'] for r in inputs['rates']] == [200., 220.]
        assert client.post(base+'/gauge-inputs', json={**request, 'report': 'elsewhere'}).status_code == 400
