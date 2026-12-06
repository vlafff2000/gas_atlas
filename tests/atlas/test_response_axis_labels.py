"""Две подписи знаковой оси реагирования: редактирование и положение в файле."""
import xml.etree.ElementTree as ET
import plotly.graph_objects as go
import pytest
from atlas.chart_labels import fit_figure
from atlas.chart_style import clean_format as clean
from atlas.engine.core.export import figure_bytes
from atlas.engine.modules.response import EXCESS_AXIS_LABEL
from atlas.export_chart import apply_branch_format, to_chart


def fig():
    f = go.Figure()
    f.add_scatter(x=[1, 2, 3], y=[40, 42, 44], name='Рпл')
    f.add_scatter(x=[1, 2, 3], y=[-30, -10, 20], name='Уровень и давление', yaxis='y2')
    f.update_layout(yaxis2={'title': EXCESS_AXIS_LABEL, 'overlaying': 'y', 'side': 'right', 'rangemode': 'tozero'},
                    meta={'module': 'response', 'surface_axis': 'y2'})
    return fit_figure(f)


def scene(figure, fmt='png'):
    out = []
    figure_bytes(figure, fmt, dpi=150, width_mm=220, scene=out)
    return {entry['id']: entry for entry in out}


@pytest.mark.parametrize(('part', 'other'), [('pressure', 'level'), ('level', 'pressure')])
@pytest.mark.parametrize('fmt', ['png', 'svg', 'pdf'])
def test_two_labels_are_separately_movable_and_keep_axis_format_target(part, other, fmt):
    before = scene(fig(), fmt)
    for key in ('axis-title:y2:pressure', 'axis-title:y2:level'):
        assert before[key]['kind'] == 'axis-title' and before[key]['axis'] == 'y2'
    doc = clean({'elements': {f'axis-title:y2:{part}': {'dx': -.04, 'dy': .03}}})
    after = scene(apply_branch_format(fig(), doc), fmt)
    old, new = before[f'axis-title:y2:{part}']['box'], after[f'axis-title:y2:{part}']['box']
    assert abs((new[0] - old[0]) + .04) < .003
    assert abs((new[1] - old[1]) - .03) < .003
    assert after[f'axis-title:y2:{other}']['box'] == before[f'axis-title:y2:{other}']['box']


def test_label_text_size_color_font_and_visibility_survive_format_and_render():
    doc = clean({'axes': {'y2': {'surface_pressure_title': 'Давление, бар', 'surface_pressure_size': 20,
                                  'surface_pressure_color': '#a12345', 'surface_pressure_bold': True,
                                  'surface_level_title': 'Уровень, метры', 'surface_level_rotation': 45}}})
    formatted = apply_branch_format(fig(), doc)
    elements = scene(formatted)
    assert elements['axis-title:y2:pressure']['text'] == 'Давление, бар'
    assert elements['axis-title:y2:pressure']['size'] == 20
    assert elements['axis-title:y2:level']['text'] == 'Уровень, метры'
    svg = figure_bytes(formatted, 'svg', dpi=150, width_mm=220)
    root = ET.fromstring(svg)
    texts = [''.join(t.itertext()) for t in root.findall('.//{http://www.w3.org/2000/svg}text')]
    assert 'Давление, бар' in texts and 'Уровень, метры' in texts
    title = next(t for t in root.findall('.//{http://www.w3.org/2000/svg}text') if ''.join(t.itertext()) == 'Давление, бар')
    assert '#a12345' in title.attrib['style'] and 'font-weight: 700' in title.attrib['style']
    hidden = apply_branch_format(fig(), clean({'axes': {'y2': {'surface_level_visible': False}}}))
    assert 'axis-title:y2:level' not in scene(hidden)
    assert 'axis-title:y2:pressure' in scene(hidden)


def test_surface_identity_survives_generic_axis_title_override():
    f = fig()
    f.layout.yaxis2.title.text = 'Другая подпись'
    assert to_chart(f).y2.surface
    assert scene(f)['axis-title:y2:pressure']['text'] == 'Другая подпись'


def test_export_preview_and_download_keep_independent_title_format_and_position(tmp_path):
    import pandas as pd
    from starlette.testclient import TestClient
    from atlas.api import create_app
    from atlas.projects import Projects
    projects = Projects(tmp_path)
    pid = projects.store.create('Проверка')
    d = pd.DataFrame({'well': ['17'] * 4, 'horizon': ['A'] * 4,
                      'date': pd.to_datetime(['2024-01-01', '2024-02-01', '2024-03-01', '2024-04-01']),
                      'level': [-30., -10., None, None], 'p_excess': [None, None, 5., 15.], 'pressure': [40., 41., 42., 43.]})
    settings = projects.store.manifest(pid)['settings']; settings['working_horizons'] = ['A']
    projects.store.commit(pid, frames={'response': d}, settings=settings)
    client = TestClient(create_app(projects))
    root = f'/api/projects/{pid}/export'
    form = {'modules': ['response'], 'response_wells': ['17'], 'response_view': 'combined', 'response_split': 'well',
            'response_working': ['A'], 'formats': ['svg']}
    plan = client.post(root + '/plan', json={'form': form}).json()
    name = plan['charts'][0]['name']
    first = client.post(root + '/preview', json={'form': form, 'chart': name, 'scene': True})
    assert first.status_code == 200, first.text
    base = {item['id']: item for item in first.json()['scene']}
    assert {'axis-title:y2:pressure', 'axis-title:y2:level'} <= base.keys()
    doc = {'axes': {'y2': {'surface_pressure_title': 'Проверка давления', 'surface_pressure_size': 19,
                           'surface_level_title': 'Проверка уровня', 'surface_level_color': '#bb2244'}},
           'elements': {'axis-title:y2:pressure': {'dx': -.04, 'dy': .03}}}
    form['fmt_chart_docs'] = {name: doc}
    second = client.post(root + '/preview', json={'form': form, 'chart': name, 'scene': True})
    assert second.status_code == 200, second.text
    moved = {item['id']: item for item in second.json()['scene']}
    assert moved['axis-title:y2:pressure']['text'] == 'Проверка давления'
    assert moved['axis-title:y2:pressure']['size'] == 19
    assert moved['axis-title:y2:level']['text'] == 'Проверка уровня'
    assert not second.json()['missing']
    archive = client.post(root + '/archive', json={'form': form})
    assert archive.status_code == 200 and not archive.json()['errors'], archive.text


def test_surface_axis_line_colors_follow_series_and_allow_independent_overrides():
    import matplotlib.pyplot as plt
    from atlas.engine.core.export import _surface_axis

    traces = [go.Scatter(yaxis='y2', line={'color': '#12ab34'}, meta={'metric': 'level'}),
              go.Scatter(yaxis='y2', line={'color': '#cb9012'}, meta={'metric': 'p_excess'})]
    f, ax = plt.subplots()
    ax.set_ylim(-20, 20)
    _surface_axis(ax, 'y2', {'title_visible': False}, 10, traces)
    colors = [line.get_color() for line in ax.lines]
    assert '#12ab34' in colors and '#cb9012' in colors
    assert not ax.spines['right'].get_visible()
    plt.close(f)

    spec = clean({'axes': {'y2': {'surface_pressure_line_color': '#aa1122',
                                    'surface_level_line_color': '#1133bb',
                                    'surface_level_color': '#ffffff'}}})['axes']['y2']
    f, ax = plt.subplots()
    ax.set_ylim(-20, 20)
    _surface_axis(ax, 'y2', spec, 10, traces)
    colors = [line.get_color() for line in ax.lines]
    assert '#aa1122' in colors and '#1133bb' in colors
    assert '#ffffff' not in colors
    plt.close(f)


def test_surface_tick_and_title_colors_follow_series_and_can_be_set_independently():
    import matplotlib.pyplot as plt
    from atlas.engine.core.export import _surface_axis

    traces = [go.Scatter(yaxis='y2', line={'color': '#12ab34'}, meta={'metric': 'level'}),
              go.Scatter(yaxis='y2', line={'color': '#ef6700'}, meta={'metric': 'p_excess'})]
    for spec, expected in [({}, ('#12ab34', '#ef6700', '#12ab34', '#ef6700')),
                           ({'surface_level_line_color': '#010203', 'surface_pressure_line_color': '#040506',
                             'surface_level_tick_color': '#223344', 'surface_pressure_tick_color': '#556677',
                             'surface_level_color': '#778899', 'surface_pressure_color': '#8899aa'},
                            ('#223344', '#556677', '#778899', '#8899aa'))]:
        cleaned = clean({'axes': {'y2': spec}}).get('axes', {}).get('y2', {})
        f, ax = plt.subplots()
        ax.set_ylim(-20, 20)
        ax.set_yticks([-10, 0, 10])
        _surface_axis(ax, 'y2', cleaned, 10, traces)
        ticks = ax.yaxis.get_major_ticks()
        assert ticks[0].label2.get_color() == expected[0]
        assert ticks[1].label2.get_color() == '#555555'
        assert ticks[2].label2.get_color() == expected[1]
        titles = {t.get_text(): t.get_color() for t in ax.texts}
        assert titles['Уровень жидкости, м'] == expected[2]
        assert titles['Давление Ризб / Руст, кгс/см²'] == expected[3]
        plt.close(f)
