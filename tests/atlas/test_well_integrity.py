"""Сводка и хронология технических заключений ГИС рядом с фактическими МКД/МКП."""
from io import BytesIO

import pandas as pd
from openpyxl import load_workbook
from starlette.testclient import TestClient

from atlas.api import create_app
from atlas.domain import DatasetKind
from atlas.engine.core.loader import load_file
from atlas.modules.well_integrity import GAS, MIXED, findings, from_annulus, measurements, paired, per_day
from atlas.projects import Projects


def annotations():
    return pd.DataFrame([
        ('№017', '2025-01-15', GAS, 'Газ за ЭК', 700, 710),
        ('17', '2025-01-15', GAS, 'Газ за ЭК на втором участке', 720, 725),
        ('17', '2025-01-15', GAS + ' — не выявлено', 'В остальном интервале не отмечено', 725, 740),
        ('17', '2025-04-15', GAS + ' — не выявлено', 'Скоплений не выявлено', 700, 710),
        ('17', '2025-04-15', 'Заколонный переток', 'Признаки перетока', None, None),
        ('18', '2025-01-15', GAS, 'Газ за колонной', 700, 705),
        ('18', '2025-01-15', 'Скопления газа в пласте-коллекторе', 'Пласт газонасыщен', 725, 735),
        ('18', '2025-01-15', 'ГВК не выявлен', 'Обычная пометка планшета', None, None),
    ], columns=['well', 'date', 'kind', 'text', 'from_m', 'to_m']).assign(file='report.docx')


def annulus():
    return pd.DataFrame([
        ('17', '2025-01-13', 6., 0., True, False),
        ('17', '2025-01-17', 9., 7., True, True),
        ('17', '2025-04-15', 0., 0., True, True),
        ('18', '2025-02-25', 18., 20., True, True),
        ('19', '2025-01-15', 30., 50., True, True),
    ], columns=['well', 'date', 'p', 'q', 'p_measured', 'q_measured'])


def test_same_well_nearest_date_separate_channels_and_conflicting_intervals():
    daily = per_day(findings(annotations()))
    assert set(daily.problem) == {GAS, 'Заколонный переток'}
    matched = paired(daily[daily.problem.eq(GAS)], measurements(annulus()),
                     {'match_days': 10, 'p_threshold': 2, 'q_threshold': 5}).set_index(['well', 'date'])
    first = matched.loc[('17', pd.Timestamp('2025-01-15'))]
    assert first.observation == MIXED
    assert (first.p, first.q, first.p_lag, first.q_lag) == (6., 7., -2, 2)
    assert first.comparison == 'МКД и МКП на разных датах'
    assert matched.loc[('17', pd.Timestamp('2025-04-15')), 'comparison'] == 'Оба показателя в пределах порогов'
    assert matched.loc[('18', pd.Timestamp('2025-01-15')), 'comparison'] == 'Нет замеров в окне'
    reverse = from_annulus(measurements(annulus()), daily[daily.problem.eq(GAS)],
                           {'match_days': 10, 'p_threshold': 2, 'q_threshold': 5}).set_index(['well', 'date'])
    assert reverse.loc[('17', pd.Timestamp('2025-01-13')), 'gis_lag'] == 2
    assert pd.isna(reverse.loc[('19', pd.Timestamp('2025-01-15')), 'gis_date'])
    legacy = measurements(pd.DataFrame([{'well': '17', 'date': '2025-01-15', 'p': 0., 'q': 7.}]))
    assert pd.isna(legacy.p.iloc[0]) and legacy.q.iloc[0] == 7.


def test_import_preserves_explicit_zero_and_missing_field(tmp_path):
    path = tmp_path / 'mk.csv'
    path.write_text('дата;номер_скважины;расход_газа_МК_сут;давление_МК\n'
                    '2025-09-01;78;0;\n2025-09-02;78;;0\n', encoding='utf-8')
    data = load_file(path, 'annulus', 'withdrawal', 'м³/сут', 'тыс. м³/сут').frames['annulus']
    assert data.q.tolist() == [0., 0.]
    assert data.p.tolist() == [0., 0.]
    assert data.q_measured.tolist() == [True, False]
    assert data.p_measured.tolist() == [False, True]


def test_module_builds_report_and_exports_xlsx_using_saved_project_data(tmp_path):
    projects = Projects(tmp_path)
    pid = projects.store.create('Техсостояние')
    projects.store.commit(pid, {'gis_annotations': annotations().assign(date=lambda f: pd.to_datetime(f.date)),
                                'annulus': annulus().assign(date=lambda f: pd.to_datetime(f.date).astype('datetime64[us]'))})
    restored = projects.store.restore(projects.store.backup(pid))
    assert DatasetKind.ANNULUS in projects.data(restored)
    with TestClient(create_app(projects)) as client:
        root = '/api/modules/well_integrity'
        available = client.post(root+'/options', json={'project': restored, 'param': 'wells', 'params': {}})
        assert available.json() == ['17', '18', '19']
        request = {'project': restored, 'params': {'wells': ['17', '18'], 'date_from': '2025-01-15', 'date_to': '2025-01-15'}}
        result = client.post(root+'/run', json=request)
        assert result.is_success, result.text
        tables = {t['id']: t for t in result.json()['tables']}
        assert tables['integrity-overview']['rows'][0] == ['17', '18']
        assert tables['integrity-overview']['rows'][4] == [1, 1]
        assert tables['integrity-match']['rows'][3] == ['2025-01-13', None]
        assert {c['id'] for c in result.json()['charts']} == {'integrity-annulus-17', 'integrity-gis-17'}
        xlsx = client.post(root+'/export', json={**request, 'target': 'tables', 'id': 'integrity-overview', 'format': 'xlsx'})
        assert xlsx.is_success, xlsx.text[:2000]
        book = load_workbook(BytesIO(xlsx.content))
        assert any(row[0] == '17' for row in book.active.values)
        svg = client.post(root+'/export', json={**request, 'target': 'chart', 'id': 'integrity-gis-17', 'format': 'svg'})
        assert svg.is_success, svg.text[:2000]


def test_project_wells_visible_without_technical_findings(tmp_path):
    projects = Projects(tmp_path)
    pid = projects.store.create('Справочник скважин')
    projects.store.commit(pid, {
        'gis_annotations': annotations().iloc[[-1]].assign(date=lambda f: pd.to_datetime(f.date)),
        'annulus': annulus().iloc[[4]].assign(date=pd.Timestamp('2025-01-15'), p_measured=False, q_measured=False),
    })
    with TestClient(create_app(projects)) as client:
        root = '/api/modules/well_integrity'
        available = client.post(root+'/options', json={'project': pid, 'param': 'wells', 'params': {}})
        assert available.json() == ['18', '19']
        result = client.post(root+'/run', json={'project': pid, 'params': {'wells': ['№018']}})
        assert result.is_success, result.text
        assert 'Скважины 18' in str(result.json()['notes'])
