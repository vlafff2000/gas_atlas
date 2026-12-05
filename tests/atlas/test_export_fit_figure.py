"""Пакетные вкладки «Экспорта» (фигуры кода 5.8): шкалы Y в файлах подбирает та же функция, что на экране разделов
и в интерактивном предпросмотре (atlas/axis_auto.py)."""
from __future__ import annotations

import plotly.graph_objects as go

from atlas import chart_labels
from atlas.axis_auto import auto_chart
from atlas.engine.core.reporting import FigureJob, ReportPlan
from atlas.export_chart import fit_figure, to_chart


def _figure(**layout):
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=[1, 2, 3, 4], y=[583.3, 760.0, 905.5, 1085.6], name='сезон 1', mode='lines'))
    fig.add_trace(go.Scatter(x=[1, 2, 3, 4], y=[0.31, 0.5, 0.7, 0.97], name='давление', mode='lines', yaxis='y2'))
    fig.update_layout(yaxis2={'overlaying': 'y', 'side': 'right'}, **layout)
    return fig


def _axes(fig):
    return [(a.range[0], a.range[1], a.dtick) if a.range is not None else None for a in (fig.layout.yaxis, fig.layout.yaxis2)]


def test_batch_file_axes_equal_interactive_preview():
    """Файл пакетной вкладки и интерактивный предпросмотр того же графика получают одни границы и шаг."""
    plan = chart_labels.labelled(ReportPlan([FigureJob('Отбор · 1', _figure, {}, 'production')], {}), {})
    job = plan.jobs[0]
    shown = auto_chart(to_chart(job.render(fit=False)))
    assert _axes(job.render()) == [(shown.axis_at(n).minimum, shown.axis_at(n).maximum, shown.axis_at(n).step) for n in ('y', 'y2')]
    assert _axes(job.render(fit=False)) == [None, None]         # интерактивному предпросмотру фигура отдаётся без подбора: он делает его сам


def test_fit_is_same_after_second_pass():
    once = _axes(fit_figure(_figure()))
    assert _axes(fit_figure(fit_figure(_figure()))) == once
    counts = {round((hi - lo) / step) for lo, hi, step in once}
    assert len(counts) == 1 and 4 <= counts.pop() <= 8          # число делений одно на обе шкалы


def test_manual_bounds_from_format_are_left_to_the_engineer():
    fig = _figure(meta={'format': {'axes': {'y': {'min': 100.0}}}})
    fit_figure(fig)
    assert fig.layout.yaxis.range is None                        # ручную шкалу рисует оформление, подбор её не трогает
    assert fig.layout.yaxis2.range is not None


def test_hidden_series_do_not_stretch_the_axis():
    fig = _figure()
    fig.add_trace(go.Scatter(x=[1, 2], y=[5000.0, 9000.0], name='скрытый', visible=False))
    assert _axes(fit_figure(fig)) == _axes(fit_figure(_figure()))


def test_level_line_outside_fit_keeps_old_axis():
    fig = _figure()
    fig.add_hline(y=2500.0)
    fit_figure(fig)
    assert fig.layout.yaxis.range is None and fig.layout.yaxis2.range is not None


def test_figure_that_series_cannot_describe_is_not_touched():
    for extra in (go.Box(y=[1.0, 2.0, 30.0], name='ящик'),
                  go.Scatter(x=[1, 2], y=[10.0, 20.0], error_y={'array': [500.0, 500.0]}, name='с планками'),
                  go.Scatter(x=[1, 2], y=[10.0, 20.0], stackgroup='s', name='стопка')):
        fig = _figure()
        fig.add_trace(extra)
        assert _axes(fit_figure(fig)) == [None, None]


def test_png_is_drawn_with_fitted_ticks():
    """В готовом рисунке деления те же: проверяем по осям Matplotlib."""
    import matplotlib.pyplot as plt
    from atlas.engine.core import export
    seen = {}
    real = plt.close

    def keep(f=None):
        if f is not None and hasattr(f, 'axes') and f.axes:
            seen['y'] = [round(float(v), 6) for v in f.axes[0].get_yticks()]
            seen['lim'] = f.axes[0].get_ylim()
        return real(f)
    plt.close = keep
    try:
        fig = fit_figure(_figure())
        export.figure_bytes(fig, 'png', 150, 160)
    finally:
        plt.close = real
    lo, hi, step = _axes(fig)[0]
    assert seen['lim'] == (lo, hi)
    assert seen['y'] == [round(lo + i * step, 6) for i in range(round((hi - lo) / step) + 1)]


def test_numeric_x_axis_is_fitted_too():
    fig = fit_figure(_figure())
    assert tuple(fig.layout.xaxis.range) == (0, 4) and fig.layout.xaxis.dtick == 1
    marked = _figure()
    marked.add_vline(x=9.0)                                      # линия за подобранным пределом: ось остаётся как была
    assert fit_figure(marked).layout.xaxis.range is None
    manual = _figure(meta={'format': {'axes': {'x': {'max': 3.0}}}})
    assert fit_figure(manual).layout.xaxis.range is None        # ручное сильнее
    dated = go.Figure(go.Scatter(x=['2024-01-01', '2024-02-01'], y=[1.0, 2.0]))
    dated.update_xaxes(type='date')
    assert fit_figure(dated).layout.xaxis.range is None


def test_branch_format_shared_grid_preserves_manual_bounds_on_three_axes():
    from atlas.export_chart import apply_branch_format

    fig = _figure()
    fig.add_trace(go.Scatter(x=[1, 2, 3, 4], y=[19, 27, 32, 39], mode='lines', yaxis='y3'))
    fig.update_layout(yaxis3={'overlaying': 'y', 'side': 'right', 'autorange': 'reversed'})
    doc = {'chart': {'y_intervals': 6}, 'axes': {'y': {'min': '550', 'max': '1150', 'step': '100'},
                                                'y2': {'min': '0.2', 'max': '1.4'}}}
    result = fit_figure(apply_branch_format(fig, doc))
    for axis in (result.layout.yaxis, result.layout.yaxis2, result.layout.yaxis3):
        lo, hi = sorted(axis.range)
        assert abs((hi - lo) / axis.dtick - 6) < 1e-8
        assert axis.tick0 == lo
    assert tuple(result.layout.yaxis.range) == (550, 1150)
    assert tuple(result.layout.yaxis2.range) == (0.2, 1.4)
    assert result.layout.yaxis3.range[0] > result.layout.yaxis3.range[1]


def test_calendar_steps_reach_export_renderer():
    from matplotlib.dates import date2num
    from matplotlib.figure import Figure
    from datetime import date

    from atlas.chart_style import clean_format
    from atlas.engine.core.export_style import apply_style
    from atlas.export_chart import apply_branch_format

    source = go.Figure(go.Scatter(x=['2024-01-15', '2024-08-25'], y=[1, 2]))
    source.update_xaxes(type='date')
    doc = clean_format({'axes': {'x': {'calendar_step_n': '2', 'step_unit': 'month',
                                       'calendar_minor_step_n': '1', 'minor_step_unit': 'month'}}})
    fig = apply_branch_format(source, doc)
    paper = Figure()
    ax = paper.subplots()
    ax.set_xlim(date2num(date(2024, 1, 15)), date2num(date(2024, 8, 25)))
    apply_style(paper, ax, {}, fig.layout.meta['style'], '', 1, 12, True)
    assert list(ax.get_xticks()) == [date2num(date(2024, m, 1)) for m in (3, 5, 7)]
    assert list(ax.get_xticks(minor=True)) == [date2num(date(2024, m, 1)) for m in (2, 4, 6, 8)]


def test_export_branch_data_limits_are_calculated_for_each_chart():
    def build(points):
        fig = go.Figure(go.Scatter(x=[1, 2], y=points, mode='lines'))
        fig.update_yaxes(range=[0, 200], dtick=20)
        return fig

    values = [[44.3, 87.2], [18.75, 23.125]]
    plan = ReportPlan([FigureJob(str(i), lambda points=points: build(points), {}, 'response')
                       for i, points in enumerate(values)], {})
    for mode, expected in [('data-exact', values), ('data-zero', [[0, 87.2], [0, 23.125]])]:
        form = {'fmt_response_doc': {'axes': {'y': {'fit': mode}}}}
        own = chart_labels.labelled(plan, form)
        for job, limits in zip(own.jobs, expected):
            rendered = job.render()
            assert list(rendered.layout.yaxis.range) == limits
            assert rendered.layout.yaxis.tick0 == limits[0]
            assert rendered.layout.meta['style']['axes']['y']['max'] == limits[1]


def _response_surface(values):
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=[1, 2], y=[80, 90], mode='lines', name='Пластовое давление'))
    fig.add_trace(go.Scatter(x=[1, 2], y=values, mode='lines', name='Уровень / Ризб', yaxis='y2'))
    fig.update_layout(meta={'module': 'response'}, yaxis2={'overlaying': 'y', 'side': 'right', 'autorange': 'reversed'})
    return fig


def test_response_family_zero_for_positive_negative_and_mixed_data():
    for values in ([20., 80.], [-120., -70.], [-100., 20.]):
        plan = ReportPlan([FigureJob('пример', lambda v=values: _response_surface(v), {}, 'response')], {})
        # Конфликтующие ручные границы и шаг отбрасываются при включенной настройке.
        form = {'response_zero_y2': True, 'fmt_response_doc': {'axes': {'y2': {'min': '30', 'max': '40', 'step': '2'}}}}
        job = chart_labels.labelled(plan, form).jobs[0]
        rendered = job.render()
        lo, hi = sorted(rendered.layout.yaxis2.range)
        assert lo <= 0 <= hi and lo <= min(values) and hi >= max(values)
        step, tick = rendered.layout.yaxis2.dtick, rendered.layout.yaxis2.tick0
        assert step > 0 and abs((0 - tick) / step - round((0 - tick) / step)) < 1e-8
        assert rendered.layout.yaxis2.range[0] > rendered.layout.yaxis2.range[1]
        assert rendered.layout.meta['style']['axes']['y2']['fit'] == 'zero'


def test_response_zero_with_one_requested_interval_and_both_signs():
    plan = ReportPlan([FigureJob('пример', lambda: _response_surface([-100., 20.]), {}, 'response')], {})
    form = {'response_zero_y2': True, 'fmt_response_doc': {'chart': {'y_intervals': 1}}}
    fig = chart_labels.labelled(plan, form).jobs[0].render()
    axis = fig.layout.yaxis2
    assert sorted(axis.range)[0] < 0 < sorted(axis.range)[1]
    assert abs((0 - axis.tick0) / axis.dtick - round((0 - axis.tick0) / axis.dtick)) < 1e-8
    assert (max(axis.range) - min(axis.range)) / axis.dtick == 2


def test_response_zero_setting_can_be_disabled_and_other_modules_unaffected():
    plan = ReportPlan([FigureJob('пример', lambda: _response_surface([20., 80.]), {}, 'response'),
                       FigureJob('иной', lambda: _response_surface([20., 80.]), {}, 'production')], {})
    form = {'response_zero_y2': False, 'fmt_response_doc': {'axes': {'y2': {'min': '20', 'max': '90'}}}}
    jobs = chart_labels.labelled(plan, form).jobs
    assert sorted(jobs[0].render().layout.yaxis2.range) == [20., 90.]
    assert 'zero' != jobs[1].render().layout.meta.get('style', {}).get('axes', {}).get('y2', {}).get('fit')


def test_response_signed_surface_axis_export_labels_and_units():
    """Обе части шкалы сохраняются в SVG с разными единицами и подписанным нулём."""
    import xml.etree.ElementTree as ET
    import plotly.graph_objects as go
    from atlas.engine.core.export import figure_bytes
    from atlas.engine.modules.response import EXCESS_AXIS_LABEL
    from atlas.chart_labels import fit_figure

    fig = go.Figure()
    fig.add_scatter(x=[1, 2, 3], y=[40, 42, 44], name='Рпл')
    fig.add_scatter(x=[1, 2, 3], y=[-30, -10, 20], name='Уровень и давление', yaxis='y2')
    fig.update_layout(yaxis2={'title': EXCESS_AXIS_LABEL, 'overlaying': 'y', 'side': 'right', 'rangemode': 'tozero'},
                      meta={'module': 'response'})
    svg = figure_bytes(fit_figure(fig), 'svg', dpi=150, width_mm=220)
    root = ET.fromstring(svg)
    texts = [''.join(t.itertext()) for t in root.findall('.//{http://www.w3.org/2000/svg}text')]
    assert 'Давление Ризб / Руст, кгс/см²' in texts and 'Уровень жидкости, м' in texts
    assert any(t.startswith('+') and t[1:].isdigit() for t in texts)
    assert any(t.startswith('-') and t[1:].isdigit() for t in texts)
    assert not any(t.startswith(('+', '-')) and ('кгс/см²' in t or t.endswith(' м')) for t in texts)
    assert '0' in texts
