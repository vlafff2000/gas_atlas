"""«БД давлений по замерам» (месячные отчёты, База ПХГ): распознавание, загрузка во вкладке «Импорт», замена по скважине и дате,
чек-лист и ряд Рпл на графике «Производительность скважин»."""
import io
from zipfile import ZipFile

import numpy as np
import pandas as pd
import pytest
from starlette.testclient import TestClient

from _wells_data import make_project
from atlas.api import create_app
from atlas.engine.core import survey_import
from atlas.imports import Imports, special_kind
from atlas.projects import Projects

HEAD = ['Скважина', 'Дата', 'Горизонт', 'Категория', 'Руст', 'Избыточное давление', 'Рпл', 'Уровень жидкости', 'Примечание', 'Источник']


def book(rows):
    buf = io.BytesIO()
    with pd.ExcelWriter(buf) as xw:
        pd.DataFrame(rows, columns=HEAD).to_excel(xw, sheet_name='Данные', index=False)
    return buf.getvalue()


ROWS = [[31, '2025-09-15', 'Щигровский', 'Эксплуатационная', 95.0, None, 108.5, None, '', 'сентябрь.xlsx'],
        [31, '2025-10-15', 'Щигровский', 'Эксплуатационная', 96.0, None, 'н.д.', None, 'н.д.', 'октябрь.xlsx'],
        [540, '2025-09-20', 'Окский', 'Наблюдательная', None, None, 77.0, 120.0, '', 'сентябрь.xlsx'],
        [None, '2025-09-20', '', '', None, None, 1.0, None, '', '']]


@pytest.fixture()
def env(tmp_path):
    projects = Projects(tmp_path)
    return TestClient(create_app(projects)), make_project(projects), projects


def test_read_keeps_raw_values_and_reports_skipped():
    d, warn = survey_import.read('БД давлений по замерам.xlsx', book(ROWS))
    assert d.well.tolist() == ['31', '31', '540'] and any('Пропущено строк' in w for w in warn)
    assert d.p_res.tolist()[0] == 108.5 and np.isnan(d.p_res.tolist()[1])         # текст «н.д.» — пропуск, не ноль
    assert d.note.tolist()[1] == 'н.д.' and d.level.iloc[2] == 120.0


def test_survey_book_is_recognized_and_replaced_by_well_and_date(env):
    _, pid, projects = env
    tables = pd.read_excel(io.BytesIO(book(ROWS)), sheet_name=None, header=None)
    assert special_kind(tables, 'БД давлений по замерам.xlsx')[0] == 'survey'
    done = Imports(projects).survey_load(pid, 'a.xlsx', book(ROWS), 'new')
    assert 'замеров 3' in done['message'] and projects.manifest(pid)['tables']['pressure_survey'] == 3
    fix = [[31, '2025-09-15', 'Щигровский', 'Эксплуатационная', 95.0, None, 110.0, None, '', 'сентябрь.xlsx']]
    Imports(projects).survey_load(pid, 'b.xlsx', book(fix), 'new')          # та же скважина и дата заменяется, остальные остаются
    d = projects.data(pid)['pressure_survey']
    assert len(d) == 3 and d[(d.well == '31') & (d.date == '2025-09-15')].p_res.iloc[0] == 110.0
    Imports(projects).survey_load(pid, 'c.xlsx', book(fix[:1] and [[31, '2025-09-15'] + fix[0][2:6] + [999.0] + fix[0][7:]]), 'old')
    assert projects.data(pid)['pressure_survey'].query("well=='31' and date=='2025-09-15'").p_res.iloc[0] == 110.0   # «оставить прежние»


def test_checklist_lists_survey(env):
    from atlas import import_checklist
    _, pid, projects = env
    Imports(projects).survey_load(pid, 'a.xlsx', book(ROWS), 'new')
    items = {i['key']: i for i in import_checklist.build(projects.manifest(pid))}
    assert items['pressure_survey']['count'] == 3 and 'Производительность' in items['pressure_survey']['used']


def test_response_plots_survey_excess_and_level_in_interactive_and_export(env):
    client, pid, projects = env
    well = '702'
    rows = [
        [well, '2025-02-01', 'Контрольный', 'Наблюдательная', None, 0, None, -125, '', ''],
        [well, '2025-03-01', 'Контрольный', 'Наблюдательная', None, '2,5', None, 0, '', ''],
        [well, '2025-04-01', 'Контрольный', 'Наблюдательная', None, None, None, -5, '', ''],
        [well, '2025-05-01', 'Контрольный', 'Наблюдательная', None, -7, None, -3, '', ''],
    ]
    Imports(projects).survey_load(pid, 'Замеры.xlsx', book(rows), 'new')
    form = {'modules': ['response'], 'response_wells': [well], 'response_split': 'well',
            'formats': ['csv', 'svg']}
    root = f'/api/projects/{pid}'

    def interactive(view):
        reply = client.post('/api/modules/response/run', json={
            'project': pid, 'params': {'wells': [well], 'view': view, 'split': 'well'}})
        assert reply.status_code == 200, reply.text
        return reply.json()['charts'][0]

    def exporting(view):
        params = {**form, 'response_view': view}
        r = client.post(root + '/export/plan', json={'form': params})
        assert r.status_code == 200, r.text
        name = r.json()['charts'][0]['name']
        r = client.post(root + '/export/chart', json={'form': params, 'chart': name, 'for_format': True})
        assert r.status_code == 200, r.text
        return r.json()

    for view in ('level', 'separate', 'pressure', 'combined'):
        for chart in (interactive(view), exporting(view)):
            level = next(s for s in chart['series'] if s['name'] == 'Уровень жидкости')
            excess = next(s for s in chart['series'] if s['name'] == 'Ризб')
            assert excess['x'] == ['2025-02-01', '2025-03-01', '2025-04-01', '2025-05-01']
            assert excess['y'] == [0, 2.5, None, None]
            assert level['y'] == [-125, 0, -5, -3]
            assert excess['format_label'] == 'Ризб' and excess['axis'] == level['axis']
            assert excess['color'] != level['color'] and excess['legend']
            assert not chart[level['axis']]['inverse']
            assert 'Ризб' in chart[level['axis']]['label']

    names = client.post(root + '/export/series', json={'form': form}).json()['series']['response']
    assert 'Ризб' in names
    excess = next(s for s in interactive('level')['series'] if s['name'] == 'Ризб')
    r = client.post(root + '/exclusions', json={'dataset': 'response', 'add': [excess['ids'][1]]})
    assert r.status_code == 200 and r.json()['added'] == 1, r.text
    for chart in (interactive('level'), exporting('level')):
        assert next(s for s in chart['series'] if s['name'] == 'Ризб')['y'] == [0, None, None, None]
        assert next(s for s in chart['series'] if s['name'] == 'Уровень жидкости')['y'][1] == 0

    r = client.post(root + '/export/archive', json={'form': {**form, 'response_view': 'level'}})
    assert r.status_code == 200 and not r.json()['errors'], r.text
    archive = projects.store.path(pid) / 'exports' / r.json()['files'][0]
    with ZipFile(archive) as pack:
        assert any('Ризб' in pack.read(name).decode('utf-8-sig') for name in pack.namelist() if name.endswith('.csv'))
        assert any('Ризб' in pack.read(name).decode('utf-8') for name in pack.namelist() if name.endswith('.svg'))


def test_manometer_well_head_and_excess_share_level_axis_in_export(env):
    client, pid, projects = env
    dates = pd.to_datetime(['2025-02-01', '2025-03-01', '2025-04-01'])
    frames = {'response': pd.DataFrame({'well': ['447'] * 3, 'horizon': ['А'] * 3, 'date': dates,
                                       'pressure': [80, 81, 82], 'level': [-10, -5, 0]})}
    settings = projects.manifest(pid)['settings']
    projects.store.commit(pid, frames=frames, settings={**settings, 'manometer_wells': ['447']})
    data = [['447', '2025-02-01', 'А', 'Наблюдательная', 4, 4, None, -10, '', ''],
            ['447', '2025-03-01', 'А', 'Наблюдательная', 5, 2, None, -5, '', ''],
            ['447', '2025-04-01', 'А', 'Наблюдательная', 0, None, None, 0, '', '']]
    Imports(projects).survey_load(pid, 'Замеры.xlsx', book(data), 'new')
    root = f'/api/projects/{pid}'
    params = {'wells': ['447'], 'view': 'combined', 'split': 'well'}
    result = client.post('/api/modules/response/run', json={'project': pid, 'params': params})
    assert result.status_code == 200, result.text
    form = {'modules': ['response'], 'response_wells': ['447'], 'response_split': 'well',
            'response_view': 'combined', 'formats': ['svg']}
    plan = client.post(root + '/export/plan', json={'form': form}).json()
    assert len(plan['charts']) == 1
    reply = client.post(root + '/export/chart', json={'form': form, 'chart': plan['charts'][0]['name'],
                                                     'for_format': True})
    assert reply.status_code == 200, reply.text
    for chart in (result.json()['charts'][0], reply.json()):
        series = {s['name']: s for s in chart['series']}
        assert series['Давление (глубинный манометр)']['axis'] == 'y'
        assert series['Уровень жидкости']['axis'] == series['Ризб']['axis'] == series['Руст']['axis'] == 'y2'
        assert series['Руст']['y'] == [4, 5, 0]
        assert series['Ризб']['y'] == [None, 2, None]
        assert all(word in chart['y2']['label'] for word in ('Уровень', 'Ризб', 'Руст'))
    names = client.post(root + '/export/series', json={'form': form}).json()['series']['response']
    assert {'Руст', 'Ризб'} <= set(names)
    hidden = {**form, 'fmt_response_doc': {'series': {'Руст|line': {'line': False, 'marker': False}}}}
    chart = client.post(root + '/export/chart', json={'form': hidden, 'chart': plan['charts'][0]['name']})
    assert chart.status_code == 200, chart.text
    assert 'Руст' not in [s['name'] for s in chart.json()['series']]
    assert 'Ризб' in [s['name'] for s in chart.json()['series']]
    head = next(s for s in result.json()['charts'][0]['series'] if s['name'] == 'Руст')
    removed = client.post(root + '/exclusions', json={'dataset': 'response', 'add': [head['ids'][1]]})
    assert removed.status_code == 200 and removed.json()['added'] == 1
    assert projects.data(pid).raw['response'].loc[lambda d: d.well.eq('447'), 'p_wellhead'].tolist() == [4, 5, 0]
