"""Паритет с 5.8: «Графики реагирования» рисуют то же, что ``atlas.engine.modules.charts.response_chart``."""
import numpy as np
import pandas as pd
import pytest
from starlette.testclient import TestClient

from atlas.chart_style import apply_format
from atlas.chart_view import apply_view
from atlas.engine.core import exclusions
from atlas.engine.core.config import ordered
from atlas.engine.core.demo import demo_frames
from atlas.engine.core.storage import Store
from atlas.engine.modules import charts as legacy_charts
from atlas.engine.modules.response import statistics
from atlas.api import create_app
from atlas.contract import Param, ParamError
from atlas.domain import DatasetKind
from atlas.modules.response import ResponseModule
from atlas.projects import Projects

RESPONSE = DatasetKind.RESPONSE


def object_pressure():
    dates = pd.date_range('2023-01-01', periods=44, freq='MS')
    return pd.DataFrame({'date': dates, 'pressure': 74 + np.sin(np.arange(44) / 3), 'file': 'Демонстрация',
                         'sheet': 'Давление объекта', '_row': range(2, 46)})


def survey():
    # одна эксплуатационная скважина с ГСП: среднее по скважинам на дату совпадает с её Рпл
    d = object_pressure()
    return pd.DataFrame({'well': '1', 'date': d.date, 'p_res': d.pressure, 'group': 'ГСП-1'})


@pytest.fixture()
def env(tmp_path):
    projects = Projects(tmp_path)
    store = projects.store
    pid = store.create('Объект с давлением')
    frames = {k: v for k, v in demo_frames().items() if k == 'response'}
    frames['pressure_survey'] = survey()
    store.commit(pid, frames=frames, settings={'manometer_wells': ['45']}, action='Загрузка')
    return TestClient(create_app(projects)), pid, projects


def run(client, pid, **params):
    r = client.post('/api/modules/response/run', json={'project': pid, 'params': params})
    assert r.status_code == 200, r.text
    return r.json()


def table(body, tid):
    return next(t for t in body['tables'] if t['id'] == tid)


def rows(t):
    return pd.DataFrame(dict(zip([c['key'] for c in t['columns']], t['rows'])))


WELLS = ['31', '45', '70', '73', '132']


def legacy_figures(projects, pid, wells, view, split, start=None, end=None):
    """То, что строит страница 5.8 (app/main.py) для тех же параметров: [(подпись, вид, фигура)]."""
    data = projects.data(pid)
    d, raw = data[RESPONSE], data.raw[RESPONSE]
    f = d[d.well.isin(wells)]
    if start:
        f = f[f.date.between(pd.Timestamp(start), pd.Timestamp(end))]
    sets = {'Все выбранные': f} if split == 'all' else {str(k): v for k, v in f.groupby('horizon' if split == 'horizon' else 'well')}
    out = []
    for label, part in sets.items():
        for metric in (['level', 'pressure'] if view == 'separate' else [view]):
            if metric != 'combined' and (metric not in part or not part[metric].notna().any()):
                continue
            fig = legacy_charts.response_chart(
                part, [], metric, legacy_charts.response_title(ordered(part.well), label, split),
                color_map=legacy_charts.well_colors(d.well), object_pressure=object_pressure()[['date', 'pressure']],
                manometer_wells=['45'], by_well=split == 'well',
                pressure_horizons=ordered(raw.loc[raw.pressure.notna(), 'horizon']))
            out.append((label, metric, fig))
    return out


@pytest.mark.parametrize('view', ['separate', 'combined', 'level', 'pressure'])
@pytest.mark.parametrize('split', ['horizon', 'all', 'well'])
def test_charts_match_58(env, view, split):
    client, pid, projects = env
    body = run(client, pid, wells=WELLS, view=view, split=split)
    theirs = legacy_figures(projects, pid, WELLS, view, split)
    ours = {(c['id'].split('-')[2], c['id'].split('-')[3]): c for c in body['charts']}
    assert sorted(ours) == sorted((label, metric) for label, metric, _ in theirs)
    for label, metric, fig in theirs:
        chart = ours[(label, metric)]
        assert chart['title'] == fig.layout.title.text + ' · ' + {'level': 'уровень', 'pressure': 'давление',
                                                                    'combined': 'уровень и давление'}[metric]
        assert chart['x']['scale'] == 'time'
        from atlas.render import axis_title
        assert axis_title(chart['y']['label'], chart['y']['unit']) == fig.layout.yaxis.title.text
        assert chart['y']['inverse'] == (fig.layout.yaxis.autorange == 'reversed')
        y2 = fig.layout.to_plotly_json().get('yaxis2', {})
        assert (chart['y2'] is not None) == (y2.get('overlaying') == 'y')
        if chart['y2']:
            assert chart['y2']['inverse'] == (y2.get('autorange') == 'reversed')
            assert axis_title(chart['y2']['label'], chart['y2']['unit']) == y2['title']['text']
        assert len(chart['series']) == len(fig.data)
        for old, new in zip(fig.data, chart['series']):
            assert old.name == new['name'] and old.line.color == new['color']
            assert (old.showlegend is not False) == new['legend']
            assert (old.yaxis or 'y') == new['axis'] and new['markers']
            symbol = old.marker.symbol or 'circle'
            assert symbol == new['symbol'] and (old.marker.color == 'white') == new['hollow']
            y_old = np.asarray(old.y, float)
            y_new = np.array([np.nan if v is None else v for v in new['y']], float)
            assert np.array_equal(y_old, y_new, equal_nan=True)
            assert new['x'] == pd.to_datetime(list(old.x)).strftime('%Y-%m-%d').tolist()
            if old.meta['module'] != 'object_pressure':       # среднее по скважинам БД замеров: точек исходной таблицы у него нет
                assert new['ids'] == [str(row[0]) for row in old.customdata]
                assert new['dataset'] == old.meta['module']


def test_semantic_colors_and_object_pressure(env):
    client, pid, _ = env
    body = run(client, pid, wells=['45'], view='combined', split='well')
    series = body['charts'][0]['series']
    assert [s['name'] for s in series] == ['Уровень жидкости', 'Давление (глубинный манометр)',
                                           'Пластовое давление объекта']
    assert [s['color'] for s in series] == ['#32BDA4', '#8B5CF6', '#DC3545']
    assert series[0]['hollow'] and series[0]['axis'] == 'y2' and series[2]['dataset'] == 'object_pressure'


def test_grouped_response_formats_pressure_by_source(env):
    client, pid, projects = env
    body = run(client, pid, wells=['31', '45'], view='combined', split='all')
    series = body['charts'][0]['series']
    pressure = {s['name']: s['format_label'] for s in series if s.get('format_label', '').startswith('Давление')}
    assert pressure == {'№ 31': 'Давление (пересчет)', '№ 45': 'Давление (глубинный манометр)'}

    module = ResponseModule()
    data = projects.data(pid)
    params = module.spec.coerce({'wells': ['31', '45'], 'view': 'combined', 'split': 'all'})
    chart = module.run(data, params).charts[0]
    looks = {'№ 45|line': {'width': 5}, pressure['№ 45'] + '|line': {'color': '#ff1133'}}
    for styled in (apply_format(chart, {'series': looks}), apply_view(chart, {'looks': looks})):
        assert [(s.name, s.format_label, s.look) for s in styled.series if s.look] == [
            ('№ 45', 'Уровень жидкости', {'width': 5}),
            ('№ 45', pressure['№ 45'], {'width': 5, 'color': '#ff1133'}),
        ]


def test_wells_follow_horizons_and_natural_order(env):
    client, pid, projects = env
    ask = lambda **p: client.post('/api/modules/response/options',
                                  json={'project': pid, 'param': 'wells', 'params': p}).json()
    assert ask(horizons=[]) == ['31', '45', '70', '73', '89', '132', '540', '541']
    assert ask(horizons=['Окский']) == ['31', '73', '540']
    body = run(client, pid, wells=WELLS, split='well', view='level')
    assert [c['title'] for c in body['charts']][:3] == ['Скважина №31 · уровень', 'Скважина №45 · уровень',
                                                        'Скважина №70 · уровень']
    # скважина вне выбранных горизонтов отбрасывается
    body = run(client, pid, wells=['31', '45'], horizons=['Окский'], view='level', split='all')
    assert body['charts'][0]['title'] == 'Скважина №31 · уровень'


def test_period_and_empty_selection(env):
    client, pid, projects = env
    body = run(client, pid, wells=WELLS, date_from='2024-01-01', date_to='2024-12-31', view='level', split='all')
    theirs = legacy_figures(projects, pid, WELLS, 'level', 'all', '2024-01-01', '2024-12-31')
    assert [len(s['y']) for s in body['charts'][0]['series']] == [len(t.y) for t in theirs[0][2].data]
    assert all(x.startswith('2024') for s in body['charts'][0]['series'] for x in s['x'])
    m = rows(table(body, 'measurements'))
    assert len(m) == 5 * 12 and set(m.columns) >= {'well', 'date', 'horizon', 'level', 'pressure'}
    stats = {st['label']: st['value'] for st in body['summary']}
    assert (stats['Горизонтов'], stats['Скважин'], stats['Действующих уровней']) == ('3', '5', '60')
    body = run(client, pid, wells=WELLS, date_from='2030-01-01')
    assert body['charts'] == [] and body['notes'][0]['text'] == 'Нет замеров в выбранном диапазоне.'
    assert run(client, pid, wells=[])['notes'][0]['text'] == 'Выберите скважины.'


def test_click_exclusion_of_pressure_keeps_level_and_is_seen_by_58(env):
    client, pid, projects = env
    body = run(client, pid, wells=['31'], view='pressure', split='well')
    point = body['charts'][0]['series'][0]['ids'][3]
    assert point.endswith(':pressure')
    r = client.post(f'/api/projects/{pid}/exclusions', json={'dataset': 'response', 'add': [point]})
    assert r.json()['added'] == 1
    m = Store(projects.store.root).manifest(pid)
    entry = m['settings']['excluded_points'][point]
    assert entry['metric'] == 'pressure' and entry['module'] == 'response' and entry['well'] == '31'
    shown = exclusions.apply(exclusions.identify_frames({'response': projects.data(pid).raw[RESPONSE]}), m['settings'])
    row = shown['response'][shown['response']['_point_id'] == point.rsplit(':', 1)[0]].iloc[0]
    assert np.isnan(row.pressure) and not np.isnan(row.level)        # 5.8 видит исключение давления, уровень цел
    after = run(client, pid, wells=['31'], view='pressure', split='well')['charts'][0]['series'][0]
    assert point not in after['ids'] and None not in after['y']
    pressure = table(run(client, pid, wells=['31']), 'points-pressure')
    assert pressure['action']['checked'][pressure['action']['ids'].index(point)]


def test_manual_filter_tables(env):
    client, pid, _ = env
    body = run(client, pid, wells=['31', '45'])
    level, pressure = table(body, 'points-level'), table(body, 'points-pressure')
    assert level['count'] == pressure['count'] == 88 and 'points-object' not in [t['id'] for t in body['tables']]
    assert all(i.endswith(':level') for i in level['action']['ids'])
    assert level['action']['dataset'] == 'response'
    first = level['action']['ids'][0]
    client.post(f'/api/projects/{pid}/exclusions', json={'dataset': 'response', 'add': [first], 'reason': 'Проверка'})
    assert table(run(client, pid, wells=['31', '45']), 'points-level')['action']['checked'][0]
    client.post(f'/api/projects/{pid}/exclusions', json={'dataset': 'response', 'remove': [first]})
    assert not table(run(client, pid, wells=['31', '45']), 'points-level')['action']['checked'][0]


def test_statistics_unchanged(env):
    """Сводка 5.8 по горизонтам (отчёт) считается по тем же данным, что видит модуль."""
    _, pid, projects = env
    s = statistics(projects.data(pid)[RESPONSE])
    assert s['Скважин'].sum() == 8


def test_saved_view_in_58_format(env):
    client, pid, projects = env
    params = dict(wells=['31', '73'], horizons=['Окский'], date_from='2024-01-01', view='combined', split='well')
    assert client.post(f'/api/projects/{pid}/state/response', json={'params': params}).status_code == 200
    saved = projects.store.manifest(pid)['settings']['panels']['response']
    assert saved == {'wells': ['31', '73'], 'horizons': ['Окский'], 'working': [], 'dates': ['2024-01-01', '2026-08-01'],
                     'view': 'combined', 'split': 'well'}
    back = client.get(f'/api/projects/{pid}/state/response').json()['panel']
    assert back == {'wells': ['31', '73'], 'horizons': ['Окский'], 'view': 'combined', 'split': 'well',
                    'date_from': '2024-01-01', 'date_to': '2026-08-01'}
    # вид, сохранённый в 5.8 (даты — объекты date, превращённые в строки)
    cfg = projects.store.manifest(pid)['settings']
    cfg['panels']['response'] = {'wells': ['540'], 'horizons': ['Окский', 'Турнейский'], 'working': ['Окский'],
                                 'dates': ['2023-05-01', '2025-01-01'], 'view': 'level', 'split': 'all'}
    projects.store.commit(pid, settings=cfg, action='Сохранение фильтров')
    back = client.get(f'/api/projects/{pid}/state/response').json()['panel']
    assert back['date_from'] == '2023-05-01' and back['view'] == 'level' and 'working' not in back


def test_working_horizons_are_shared_setting(env):
    client, pid, projects = env
    spec = next(s for s in client.get('/api/modules').json() if s['id'] == 'response')
    working = next(p for p in spec['params'] if p['name'] == 'working')
    assert working['setting'] == 'working_horizons'
    r = client.patch(f'/api/projects/{pid}/settings', json={'values': {'working_horizons': ['Окский']}})
    assert r.status_code == 200 and r.json()['settings']['working_horizons'] == ['Окский']
    assert projects.store.manifest(pid)['settings']['working_horizons'] == ['Окский']
    history = projects.store.history(pid)
    assert 'Выбор рабочих горизонтов' in history['Действие'].tolist()
    bad = client.patch(f'/api/projects/{pid}/settings', json={'values': {'working_horizons': 'Окский'}})
    assert bad.status_code == 400


@pytest.mark.parametrize('fmt,magic', [('png', b'\x89PNG'), ('svg', b'<?xml'), ('pdf', b'%PDF')])
def test_two_axis_chart_export(env, fmt, magic):
    client, pid, _ = env
    params = dict(wells=['45'], view='combined', split='well')
    chart = run(client, pid, **params)['charts'][0]
    r = client.post('/api/modules/response/export', json={'project': pid, 'params': params, 'target': 'chart',
                                                          'id': chart['id'], 'format': fmt, 'dpi': 300})
    assert r.status_code == 200 and r.content.startswith(magic)


def test_measurements_csv(env):
    client, pid, _ = env
    params = dict(wells=['31'])
    r = client.post('/api/modules/response/export', json={'project': pid, 'params': params, 'target': 'tables',
                                                          'id': 'measurements', 'format': 'csv'})
    assert r.status_code == 200 and 'Уровень жидкости, м' in r.content.decode('utf-8-sig').splitlines()[0]


def test_date_param():
    p = Param('d', 'Период с', 'date')
    assert p.coerce('') is None and p.coerce(None) is None
    assert p.coerce('2024-03-05') == '2024-03-05' and p.coerce('2024-03-05T10:00:00') == '2024-03-05'
    with pytest.raises(ParamError):
        p.coerce('вчера')


def test_demo_project_works(tmp_path):
    projects = Projects(tmp_path)
    client = TestClient(create_app(projects))
    pid = client.post('/api/projects/demo').json()['id']
    body = run(client, pid, wells=['31'], view='combined', split='horizon')
    assert body['charts'] and 'points-object' not in [t['id'] for t in body['tables']]


def test_level_band_separates_level_from_pressure(env):
    """Две шкалы: кривая уровня стоит отдельной полосой ниже (выше) давлений; «overlay» — как в 5.8."""
    from atlas.engine.modules.charts import separated_ranges
    pressure, level = np.linspace(50, 80, 20), np.linspace(10, 40, 20)
    for band in ('below', 'above', 'auto'):
        (p0, p1), (top, bottom) = separated_ranges(pressure, level, band)
        pos = lambda v: (v - p0) / (p1 - p0)                      # доля высоты от низа, давление растёт вверх
        lev = lambda v: (bottom - v) / (bottom - top)             # уровень: глубже — ниже
        p_band, l_band = (pos(pressure.min()), pos(pressure.max())), (lev(level.max()), lev(level.min()))
        low, high = sorted([p_band, l_band])
        overlap = max(0, low[1] - high[0])
        assert overlap < .7 * min(low[1] - low[0], high[1] - high[0]) and 0 < low[0] and high[1] < 1      # близко, но не поверх друг друга
        assert band == 'auto' or (l_band[0] < p_band[0]) == (band == 'below')
    assert separated_ranges(pressure, level, 'overlay') is None and separated_ranges([], level, 'below') is None
    assert separated_ranges([60, 60], [20, 20], 'below')
    client, pid, projects = env
    body = run(client, pid, wells=WELLS, view='combined', split='all')
    chart = body['charts'][0]
    assert chart['y']['minimum'] is not None and chart['y2']['minimum'] is not None and not chart['y2']['inverse']
    assert chart['y']['maximum'] > chart['y']['minimum'] and chart['y2']['minimum'] < chart['y2']['maximum']


def test_curve_breaks_after_long_pause():
    """Между замерами дальше порога кривая прерывается пустой точкой (не интерполируется); 0 — без разрывов; пустые значения остаются (исключённая точка — разрыв)."""
    import pandas as pd
    from atlas.modules.response import with_gaps
    dates = pd.Series(pd.to_datetime(['2024-01-01', '2024-01-20', '2024-09-01', '2024-09-10', '2024-09-15']))
    values = pd.Series([1.0, 2.0, 3.0, 4.0, np.nan])
    x, y, ids, labels = with_gaps(dates, values, list('abcde'), list('vwxyz'), 120)
    assert len(x) == 5 and np.isnan(y[2]) and y[1] == 2.0 and y[3] == 3.0       # пустая точка между 20.01 и 01.09
    assert ids == ['a', 'b', '', 'c', 'd'] and labels == list('vw') + [''] + list('xy')
    assert len(with_gaps(dates, values, None, list('vwxyz'), 0)[0]) == 4
    assert len(with_gaps(dates, values, None, list('vwxyz'), 400)[0]) == 4
    dates = pd.Series(pd.to_datetime(['2024-01-01', '2024-01-11', '2024-01-21']))
    values = pd.Series([1., np.nan, 3.])
    assert with_gaps(dates, values, ['a', 'b', 'c'], ['', '', ''], 20)[1].tolist() == [1., 3.]
    assert np.isnan(with_gaps(dates, values, ['a', 'b', 'c'], ['', '', ''], 19)[1][1])


def test_object_pressure_curve_one_source_per_horizon():
    import pandas as pd
    from atlas.modules.response import object_pressure_for
    frame = pd.DataFrame({'date': pd.to_datetime(['2024-01-01'] * 2 + ['2024-02-01']), 'horizon': ['A', 'B', 'A'], 'pressure': [50., 70., 52.]})
    part = pd.DataFrame({'horizon': ['A']})
    assert object_pressure_for(frame, part).pressure.tolist() == [50., 52.]            # только горизонт графика
    both = object_pressure_for(frame, pd.DataFrame({'horizon': ['A', 'B']}))
    assert both.pressure.tolist() == [60., 52.]                                         # одна точка на дату
    assert len(object_pressure_for(frame, pd.DataFrame({'horizon': ['Z']}))) == 2        # нет совпадений — вся таблица, без дублей дат


def test_object_curve_is_full_and_x_range_is_shared():
    """Кривая давления объекта не обрезается датами выбранной скважины; диапазон X одинаков у всех графиков модуля."""
    from atlas.modules.response import response_chart
    obj = object_pressure()
    short = pd.DataFrame({'well': '1', 'horizon': 'A', 'date': pd.to_datetime(['2023-02-01', '2023-03-01']), 'pressure': [70., 71.]})
    chart = response_chart(short, 'pressure', 't', 'id', {}, obj, set(), True, {'A'})
    curve = next(s for s in chart.series if s.name == 'Пластовое давление объекта')
    assert len([v for v in curve.y if not np.isnan(v)]) == len(obj)           # все точки объекта, не только 2 месяца
    xs = pd.Series([s.x[i] for s in chart.series for i in range(len(s.x))])
    assert chart.x.minimum is None                                              # диапазон задаёт вызывающий (module.charts)


def test_all_charts_share_x_range(env):
    client, pid, _ = env
    body = run(client, pid, wells=WELLS, view='separate', split='well')
    ranges = {(c['x']['minimum'], c['x']['maximum']) for c in body['charts']}
    assert len(body['charts']) > 1 and len(ranges) == 1 and None not in next(iter(ranges))


def test_object_pressure_export_matches_module_and_excludes_clicked_point(env):
    client, pid, projects = env
    params = {'wells': ['45'], 'view': 'pressure', 'split': 'well'}
    module = run(client, pid, **params)['charts'][0]
    expected = next(s for s in module['series'] if s['name'] == 'Пластовое давление объекта')
    url = f'/api/projects/{pid}/export'
    form = {'modules': ['response'], 'response_wells': ['45'], 'response_view': 'pressure',
            'response_split': 'well', 'formats': ['svg']}
    entries = client.post(url + '/plan', json={'form': form}).json()['charts']
    chart = client.post(url + '/chart', json={'form': form, 'chart': entries[0]['name'],
                                               'module': 'response', 'for_format': True}).json()
    actual = next(s for s in chart['series'] if s['name'] == 'Пластовое давление объекта')
    assert (actual['x'], actual['y'], actual['ids'], actual['dataset']) == (expected['x'], expected['y'], expected['ids'], expected['dataset'])
    point = next(i for i in actual['ids'] if i)
    result = client.post(f'/api/projects/{pid}/exclusions', json={'dataset': 'object_pressure', 'add': [point]})
    assert result.status_code == 200, result.text
    assert result.json()['added'] == 1
    again = run(client, pid, **params)['charts'][0]
    current = next(s for s in again['series'] if s['name'] == 'Пластовое давление объекта')
    assert point not in current['ids']
    updated = client.post(url + '/chart', json={'form': form, 'chart': entries[0]['name'],
                                                'module': 'response', 'for_format': True}).json()
    exported = next(s for s in updated['series'] if s['name'] == 'Пластовое давление объекта')
    assert (exported['x'], exported['y'], exported['ids']) == (current['x'], current['y'], current['ids'])
    result = client.post(f'/api/projects/{pid}/exclusions', json={'dataset': 'object_pressure', 'remove': [point]})
    assert result.status_code == 200 and result.json()['removed'] == 1


def test_object_pressure_matches_export_with_well_filter_and_date_range(env):
    client, pid, projects = env
    dates = pd.to_datetime(['2025-01-01', '2025-02-01', '2025-03-01', '2025-04-01'])
    response = pd.DataFrame({'well': ['31'] * 4, 'horizon': ['А'] * 4, 'date': dates,
                             'pressure': [50, 51, 52, 53], 'level': [10, 11, 12, 13]})
    survey = pd.DataFrame({'well': ['31'] * 4 + ['45'] * 4, 'date': list(dates) * 2,
                           'group': ['ГСП-1'] * 4 + ['ГСП-2'] * 4,
                           'p_res': [60, 62, 64, 66, 100, 102, 104, 106]})
    store = projects.store
    store.commit(pid, frames={'response': response, 'pressure_survey': survey}, settings=store.manifest(pid)['settings'])
    params = {'wells': ['31'], 'view': 'pressure', 'split': 'well', 'date_from': '2025-02-01',
              'date_to': '2025-03-01', 'well_filter': {'wells': ['31']}}
    module = run(client, pid, **params)['charts'][0]
    expected = next(s for s in module['series'] if s['name'] == 'Пластовое давление объекта')
    form = {'modules': ['response'], 'response_wells': ['31'], 'response_view': 'pressure',
            'response_split': 'well', 'response_dates': ['2025-02-01', '2025-03-01']}
    url = f'/api/projects/{pid}/export'
    name = client.post(url + '/plan', json={'form': form}).json()['charts'][0]['name']
    exported = client.post(url + '/chart', json={'form': form, 'chart': name, 'module': 'response', 'for_format': True})
    assert exported.status_code == 200, exported.text
    actual = next(s for s in exported.json()['series'] if s['name'] == 'Пластовое давление объекта')
    assert actual['y'] == expected['y'] == [82.0, 84.0]
    assert actual['x'] == expected['x']
    assert actual['ids'] == expected['ids']

    # Исключённый исходный замер меняет среднее одинаково на экране и в экспорте.
    source_id = projects.data(pid).raw[DatasetKind.PRESSURE_SURVEY].loc[
        lambda frame: frame.well.eq('45') & frame.date.eq(dates[1]), '_point_id'].item()
    result = client.post(f'/api/projects/{pid}/exclusions', json={'dataset': 'pressure_survey', 'add': [source_id]})
    assert result.status_code == 200 and result.json()['added'] == 1
    module = run(client, pid, **params)['charts'][0]
    expected = next(s for s in module['series'] if s['name'] == 'Пластовое давление объекта')
    exported = client.post(url + '/chart', json={'form': form, 'chart': name, 'module': 'response', 'for_format': True})
    actual = next(s for s in exported.json()['series'] if s['name'] == 'Пластовое давление объекта')
    assert actual['y'] == expected['y'] == [62.0, 84.0]
    assert actual['x'] == expected['x'] and actual['ids'] == expected['ids']


def test_module_downloads_omit_excluded_measurements(env, monkeypatch):
    import io
    import zipfile
    from atlas import render

    client, pid, projects = env
    dates = pd.date_range('2025-01-01', periods=5, freq='MS')
    response = pd.DataFrame({'well': ['31'] * 5, 'horizon': ['А'] * 5, 'date': dates,
                             'pressure': [50, 51, 999999, 53, 54], 'level': [10, 11, 12, 13, 14]})
    # Проверяем ручное исключение. Иначе автоматический фильтр уже убрал выброс,
    # и индекс 2 указывает на соседний замер 53. Автофильтр проверяет test_response_quality.
    settings = {**projects.store.manifest(pid)['settings'], 'response_auto_outliers': False}
    projects.store.commit(pid, frames={'response': response}, settings=settings)
    params = {'wells': ['31'], 'view': 'pressure', 'split': 'well'}
    before = run(client, pid, **params)['charts'][0]
    assert before['series'][0]['y'] == [50, 51, 999999, 53, 54]
    point = before['series'][0]['ids'][2]
    result = client.post(f'/api/projects/{pid}/exclusions', json={'dataset': 'response', 'add': [point]})
    assert result.status_code == 200 and result.json()['added'] == 1
    after = run(client, pid, **params)['charts'][0]
    assert after['series'][0]['y'] == [50, 51, 53, 54]

    rendered = []
    figure_bytes = render.figure_bytes
    def capture(figure, *args, **kwargs):
        rendered.append(list(figure.data[0].y))
        return figure_bytes(figure, *args, **kwargs)
    monkeypatch.setattr(render, 'figure_bytes', capture)
    body = {'project': pid, 'params': params, 'target': 'chart', 'id': after['id'], 'dpi': 150}
    for fmt in ('csv', 'svg'):
        download = client.post('/api/modules/response/export', json={**body, 'format': fmt})
        assert download.status_code == 200, download.text
        assert b'999999' not in download.content

    charts = client.post('/api/modules/response/export', json={**body, 'target': 'charts', 'layout': 'zip'})
    assert charts.status_code == 200, charts.text
    with zipfile.ZipFile(io.BytesIO(charts.content)) as archive:
        assert archive.namelist()
    assert len(rendered) == 2
    for values in rendered:
        assert np.allclose(values, [50, 51, 53, 54], equal_nan=True)


def test_long_module_series_keeps_exclusions_in_full_resolution_export(env):
    import io
    client, pid, projects = env
    dates = pd.date_range('2005-01-01', periods=5100, freq='D')
    pressure = np.full(len(dates), 50.)
    pressure[2500] = 999999
    frame = pd.DataFrame({'well': '31', 'horizon': 'А', 'date': dates, 'pressure': pressure, 'level': 10.})
    projects.store.commit(pid, frames={'response': frame}, settings=projects.store.manifest(pid)['settings'])
    params = {'wells': ['31'], 'view': 'pressure', 'split': 'well'}
    point = projects.data(pid).raw[RESPONSE].iloc[2500]['_point_id'] + ':pressure'
    r = client.post(f'/api/projects/{pid}/exclusions', json={'dataset': 'response', 'add': [point]})
    assert r.status_code == 200 and r.json()['added'] == 1
    chart = run(client, pid, **params)['charts'][0]
    series = chart['series'][0]
    assert series['total'] == 5099 and len(series['y']) < 5099
    assert 999999 not in series['y']
    body = {'project': pid, 'params': params, 'target': 'chart', 'id': chart['id'], 'format': 'csv'}
    download = client.post('/api/modules/response/export', json=body)
    assert download.status_code == 200, download.text
    exported = pd.read_csv(io.BytesIO(download.content), sep=';', decimal=',')
    assert len(exported) == 5099
    assert 999999 not in exported['Y'].values


def test_excluded_measurement_is_joined_or_broken_by_gap_in_module_and_export(env):
    client, pid, projects = env
    dates = pd.to_datetime(['2024-01-01', '2024-01-11', '2024-01-21'])
    frame = pd.DataFrame({'well': '31', 'horizon': 'А', 'date': dates,
                          'pressure': [50., 51., 52.], 'level': [10., 11., 12.]})
    projects.store.commit(pid, frames={'response': frame}, settings=projects.store.manifest(pid)['settings'])
    point = projects.data(pid).raw[RESPONSE].iloc[1]['_point_id'] + ':pressure'
    assert client.post(f'/api/projects/{pid}/exclusions', json={'dataset': 'response', 'add': [point]}).json()['added'] == 1
    root = f'/api/projects/{pid}/export'
    for days, expected in ((19, [50., None, 52.]), (20, [50., 52.]), (0, [50., 52.])):
        params = {'wells': ['31'], 'view': 'pressure', 'split': 'well', 'gap_days': days}
        series = run(client, pid, **params)['charts'][0]['series'][0]
        assert series['y'] == expected
        form = {'modules': ['response'], 'response_wells': ['31'], 'response_view': 'pressure',
                'response_split': 'well', 'response_gap_days': days, 'formats': ['svg']}
        plan = client.post(root + '/plan', json={'form': form}).json()
        chart = client.post(root + '/chart', json={'form': form, 'chart': plan['charts'][0]['name']})
        assert chart.status_code == 200, chart.text
        assert chart.json()['series'][0]['y'] == expected
