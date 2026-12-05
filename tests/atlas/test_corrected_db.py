"""«Исправленная БД» вкладки: выгрузка с исключениями, структура листов и обратная загрузка в импорт."""
import io
from urllib.parse import unquote

import pandas as pd
import pytest
from starlette.testclient import TestClient

from atlas import corrected_db
from atlas.api import create_app
from atlas.domain import DatasetKind
from atlas.engine.core import config
from atlas.engine.core.loader import load_file
from atlas.projects import Projects


@pytest.fixture()
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'STORAGE', tmp_path / 'storage')
    projects = Projects(tmp_path / 'storage')
    pid = projects.create_demo()
    gdi = projects.data(pid).raw[DatasetKind.GDI]['_point_id'].iloc[0]
    response = projects.data(pid).raw[DatasetKind.RESPONSE]['_point_id'].iloc[0]
    production = projects.data(pid).raw[DatasetKind.PRODUCTION]['_point_id'].iloc[0]
    projects.change_exclusions(pid, DatasetKind.GDI, add=[gdi], reason='тест')
    projects.change_exclusions(pid, DatasetKind.RESPONSE, add=[f'{response}:level'], reason='тест')
    projects.change_exclusions(pid, DatasetKind.PRODUCTION, add=[production], reason='тест')
    return TestClient(create_app(projects)), pid, tmp_path


def test_gdi_export_drops_excluded_study_and_reimports(project):
    client, pid, tmp_path = project
    reply = client.get(f'/api/projects/{pid}/corrected-db', params={'module': 'gdi'})
    assert reply.status_code == 200
    assert reply.headers['content-type'].startswith('application/vnd.openxmlformats')
    assert 'исправленная_БД.xlsx' in unquote(reply.headers['content-disposition'])
    book = pd.read_excel(io.BytesIO(reply.content), sheet_name=None)
    assert list(book) == ['ГДИ']
    assert len(book['ГДИ']) == 119                      # 120 в проекте, одна точка исключена
    assert {'Скважина', 'Дата', 'Q', 'Рпл', 'Рзаб', 'Рпл2рз2', 'a', 'b', 'Метод'} <= set(book['ГДИ'].columns)
    path = tmp_path / 'gdi.xlsx'
    path.write_bytes(reply.content)
    loaded = load_file(str(path))
    assert loaded.counts['gdi'] == 119                  # файл загружается обратно в Атлас без потерь


def test_response_export_blanks_excluded_metric_and_keeps_rows(project):
    client, pid, _ = project
    reply = client.get(f'/api/projects/{pid}/corrected-db', params={'module': 'response'})
    frame = pd.read_excel(io.BytesIO(reply.content), sheet_name=0)
    assert len(frame) == 352                            # строки на месте, исключён только уровень
    assert frame['Уровень'].isna().sum() >= 1
    assert frame['Рпл привед'].notna().any()


def test_production_export_drops_excluded_day(project):
    client, pid, _ = project
    frame = pd.read_excel(io.BytesIO(client.get(f'/api/projects/{pid}/corrected-db',
                                                params={'module': 'production'}).content), sheet_name=0)
    assert len(frame) == 7907
    assert frame['Q'].notna().all()


def test_unknown_module_and_missing_project(project):
    client, pid, _ = project
    assert client.get(f'/api/projects/{pid}/corrected-db', params={'module': 'nope'}).status_code == 404
    assert client.get(f'/api/projects/{pid}/corrected-db').status_code == 400
    assert client.get('/api/projects/нет/corrected-db', params={'module': 'gdi'}).status_code == 404


def test_build_keeps_empty_dataset_headers():
    frame = pd.DataFrame({'_point_id': pd.Series(dtype=str), 'well': pd.Series(dtype=str),
                          'date': pd.Series(dtype='datetime64[ns]'), 'q': pd.Series(dtype=float), 'kind': pd.Series(dtype=str)})
    book = pd.read_excel(io.BytesIO(corrected_db.workbook({DatasetKind.PRODUCTION: corrected_db.dataset_frame(frame, DatasetKind.PRODUCTION, {})})),
                         sheet_name=None)
    assert list(book['Отбор и закачка'].columns) == ['Скважина', 'Дата', 'Q', 'Тип']


def test_response_export_with_gis_and_repairs(project):
    """Реальные необязательные наборы содержат двоеточия в названиях листов Excel."""
    _, pid, root = project
    projects = Projects(root / 'storage')
    dates = pd.to_datetime(['2024-03-30'])
    frames = {
        'gis_thermobaric': pd.DataFrame({'well': ['31'], 'date': dates, 'depth_m': [740.], 'pressure_kgs': [70.]}),
        'gis_filling': pd.DataFrame({'well': ['31'], 'date': dates, 'fill': ['вода']}),
        'gis_annotations': pd.DataFrame({'well': ['31'], 'date': dates, 'kind': ['замер'], 'text': ['ГИС']}),
        'krs_plan': pd.DataFrame({'well': ['31'], 'year': [2024], 'codes': ['КР']}),
        'gis_packs': pd.DataFrame({'well': ['31'], 'date': dates, 'pack': ['A'], 'h_eff_m': [2.], 'kg_avg': [.5], 'gvk_abs_m': [-700.]}),
    }
    _, original = projects.store.load(pid)
    projects.store.commit(pid, frames={**original, **frames}, settings=projects.store.manifest(pid)['settings'])
    client = TestClient(create_app(Projects(root / 'storage')))
    reply = client.get(f'/api/projects/{pid}/corrected-db', params={'module': 'response'})
    assert reply.status_code == 200, reply.text
    sheets = pd.read_excel(io.BytesIO(reply.content), sheet_name=None)
    assert {'Реагирование горизонтов', 'ГИС_ термобарика', 'ГИС_ заполнение ствола',
            'ГИС_ пометки отчётов', 'КРС_ план и выполнение КР', 'ГИС_ пачки'} <= set(sheets)
    assert len(sheets['ГИС_ термобарика']) == 1
    assert sheets['Реагирование горизонтов']['Уровень'].isna().any()


def test_sheet_names_are_unique_and_valid_after_truncation():
    used = set()
    names = [corrected_db.sheet_name(x, used) for x in ('ГИС: тест', 'ГИС/ тест', 'а' * 40, 'А' * 40)]
    assert len({name.casefold() for name in names}) == len(names)
    assert all(len(name) <= 31 and not any(c in name for c in r'[]:*?/\\') for name in names)
    assert names[:2] == ['ГИС_ тест', 'ГИС_ тест (2)']
