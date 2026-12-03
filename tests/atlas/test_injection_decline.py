"""«Спад давления в конце закачки»: максимум и конец закачки, темп последнего месяца, поправки «Вручную», пустое давление."""
import pandas as pd
import pytest

from atlas.contract import Data, ParamError
from atlas.domain import DatasetKind
from atlas.modules.injection_decline import InjectionDeclineModule

PROD, OBJ = DatasetKind.PRODUCTION, DatasetKind.PRESSURE_SURVEY


def production():
    rows = []
    for period, start in (('2022', '2022-05-01'), ('2023', '2023-05-01')):
        for d in pd.date_range(start, periods=60):
            rows.append({'well': '1', 'date': d, 'q': 100000.0, 'kind': 'injection', 'period': period})
    rows.append({'well': '1', 'date': pd.Timestamp('2022-08-01'), 'q': 9e6, 'kind': 'withdrawal', 'period': '2022-2023'})
    return pd.DataFrame(rows)


def pressure():
    # 2022: давление растёт до конца закачки; 2023: максимум 140 за 2 суток до конца, к концу спад до 135
    p22 = [(d, 100 + i) for i, d in enumerate(pd.date_range('2022-05-01', periods=60, freq='D')[::5])]
    p23 = [(d, 120 + i * 0.3) for i, d in enumerate(pd.date_range('2023-05-01', periods=50, freq='D')[::5])]
    p23 += [(pd.Timestamp('2023-06-27'), 140.0), (pd.Timestamp('2023-06-29'), 135.0)]
    # «БД давлений по замерам»: одна эксплуатационная скважина с ГСП, среднее по скважинам на дату = её Рпл
    d = pd.DataFrame(p22 + p23, columns=['date', 'p_res'])
    return d.assign(well='1', group='ГСП-1')


def survey_rows(frame):
    # допустимы и строки вида date + pressure: у всех скважина «1» с ГСП
    frame = frame.copy()
    if 'pressure' in frame:
        frame['p_res'] = frame['p_res'].fillna(frame.pressure) if 'p_res' in frame else frame.pressure
    return frame.assign(well='1', group='ГСП-1')[['well', 'date', 'p_res', 'group']]


def run(params=None, frame=None, pres=None, manual=None):
    pres = pressure() if pres is None else survey_rows(pres)
    data = Data({PROD: production() if frame is None else frame, OBJ: pres})
    base = {'seasons': 5, 'periods': [], 'last_days': 30, 'tail_days': 45, 'manual': manual}
    return InjectionDeclineModule().run(data, {**base, **(params or {})})


def table(result):
    return result.tables[0].frame.set_index('period')


def test_max_end_drop_and_last_month():
    t = table(run())
    row = t.loc['2022']
    assert row.max_date == pd.Timestamp('2022-06-25')        # последний замер сезона — наибольший, до конца 4 сут
    assert row.pmax == pytest.approx(111.0)
    assert row.p_end == pytest.approx(111.0)                 # ближайший замер к концу закачки 29.06.2022
    assert row.fall == pytest.approx(0.0)
    assert row.last_mean == pytest.approx(100.0)
    assert row.last_share == pytest.approx(100.0)            # ровный темп: последний месяц = среднему за сезон
    assert 'наибольший замер' in row.basis


def test_decline_after_peak_and_warning_near_end():
    result = run()
    row = table(result).loc['2023']
    assert row.max_date == pd.Timestamp('2023-06-27') and row.pmax == pytest.approx(140.0)
    assert row.since_max == 2
    assert row.p_end == pytest.approx(135.0) and row.fall == pytest.approx(5.0)
    assert 'проверьте' in row.basis
    assert any('2023' in n.text and n.level == 'warning' for n in result.notes)


def test_manual_overrides_win_over_hints():
    manual = {'2023': {'start': '2023-05-01', 'end': '2023-06-28', 'max_date': '2023-06-10', 'last_from': '2023-06-01'}}
    row = table(run({'manual': manual})).loc['2023']
    assert row.end == pd.Timestamp('2023-06-29') and row.max_date == pd.Timestamp('2023-06-10')
    assert row.last_volume == pytest.approx(29 * 0.1, rel=1e-6)
    assert 'граница: проект' in row.basis and 'максимум: вручную' in row.basis and 'окно последнего месяца: вручную' in row.basis


def test_bad_manual_date_is_explained():
    with pytest.raises(ParamError, match='не распознана'):
        run({'manual': {'2023': {'max_date': 'не дата'}}})


def test_no_pressure_is_a_note_not_an_error():
    data = Data({PROD: production()})
    result = InjectionDeclineModule().run(data, {'seasons': 5, 'periods': [], 'last_days': 30, 'tail_days': 45,
                                                 'manual': None})
    assert result.tables and any('Нет давления объекта' in n.text for n in result.notes)
    assert {c.id for c in result.charts} == {'decline-rate', 'decline-tail'}


def test_no_seasons_gives_note():
    result = run({'periods': ['нет такого']})
    assert not result.tables and result.notes


def test_pressure_at_end_takes_first_measurement_after_end():
    pres = pd.concat([pressure(), pd.DataFrame({'date': [pd.Timestamp('2022-07-01')], 'pressure': [108.0]})], ignore_index=True)
    row = table(run(pres=pres)).loc['2022']
    assert row.p_end == pytest.approx(108.0)                    # замер через 2 сут после конца, а не 111 за 4 сут до него
    assert row.fall == pytest.approx(3.0)
    assert 'через 2 сут после конца' in row.basis


def test_rate_needed_to_hold_peak():
    frame = production()
    frame.loc[frame.period.eq('2023'), 'q'] = 120000.0          # средний темп 2023 — 120 тыс. м³/сут
    result = run(frame=frame, pres=pressure())
    hold = [t for t in result.tables if t.id == 'decline-hold-rate'][0].frame.set_index('period')
    assert hold.loc['2022', 'rate_req'] == pytest.approx(100.0) and hold.loc['2023', 'rate_req'] == pytest.approx(120.0)
    assert hold.loc['2023', 'gap_last'] == pytest.approx(120.0 - hold.loc['2023', 'last_mean'])
    assert any(c.id == 'decline-hold' for c in result.charts)
    assert any(s.label == 'Связь давления и темпа' for s in result.summary)


def test_fit_excluded_by_manual_flag_gives_note():
    manual = {'2023': {'fit': False}}
    result = run(manual=manual)
    assert not any(t.id == 'decline-hold-rate' for t in result.tables)
    assert any('не рассчитан' in n.text for n in result.notes)


def test_post_end_pressure_is_shown_but_not_used_for_max():
    pres = pd.concat([pressure(), pd.DataFrame({'date': [pd.Timestamp('2022-07-01')], 'pressure': [108.0]})], ignore_index=True)
    result = run(pres=pres)
    overlay = [c for c in result.charts if c.id == 'decline-overlay'][0]
    line = [x for x in overlay.series if x.name == 'сезон 2022'][0]
    assert 61 in list(line.x) and 108.0 in list(line.y)          # 1 июля = 61-е сутки от 1 мая, замер после конца виден на графике
    assert table(result).loc['2022'].pmax == pytest.approx(111.0)  # максимум по-прежнему только внутри сезона


def test_overlay_marks_end_of_each_season():
    result = run()
    overlay = [c for c in result.charts if c.id == 'decline-overlay'][0]
    names = [x.name for x in overlay.series]
    assert 'конец 2022' in names and 'на конец 2022' in names          # по умолчанию — от начала, конец отмечен
    end_line = [x for x in overlay.series if x.name == 'конец 2022'][0]
    assert list(end_line.x) == [59.0, 59.0]                              # 1 мая → 29 июня
    pres = pd.concat([pressure(), pd.DataFrame({'date': [pd.Timestamp('2022-07-01')], 'pressure': [108.0]})], ignore_index=True)
    by_end = [c for c in run({'x_mode': 'end'}, pres=pres).charts if c.id == 'decline-overlay'][0]
    assert 'конец 2022' not in [x.name for x in by_end.series]
    line = [x for x in by_end.series if x.name == 'сезон 2022'][0]
    assert -4.0 in list(line.x) and 2.0 in list(line.x)                  # 25 июня — за 4 сут до конца, 1 июля — через 2 сут после


def test_calendar_dates_on_all_charts_and_pressure_markers():
    import json
    from atlas.render import to_plotly

    prod = production()
    prod.loc[prod.period.eq('2023') & prod.kind.eq('injection'), 'q'] = 200000.0
    pres = pd.concat([pressure(), pd.DataFrame({'date': [pd.Timestamp('2022-07-01')], 'pressure': [108.0]})], ignore_index=True)
    result = run({'x_mode': 'date', 'manual': {'2022': {'max_date': '2022-06-11'}}}, frame=prod, pres=pres)
    charts = {c.id: c for c in result.charts}
    assert {'decline-overlay', 'decline-rate', 'decline-tail', 'decline-neutral', 'decline-scatter', 'decline-hold'} <= charts.keys()
    assert all(c.x.scale == 'time' for c in charts.values())
    overlay = charts['decline-overlay']
    line = next(s for s in overlay.series if s.name == 'сезон 2022')
    for name in ('на конец 2022', 'максимум 2022'):
        marker = next(s for s in overlay.series if s.name == name)
        assert pd.Timestamp(marker.x[0]) in set(pd.to_datetime(line.x))
        assert marker.y[0] == line.y[list(pd.to_datetime(line.x)).index(pd.Timestamp(marker.x[0]))]
    assert pd.Timestamp(next(s for s in overlay.series if s.name == 'на конец 2022').x[0]) == pd.Timestamp('2000-07-01')
    assert pd.Timestamp(next(s for s in charts['decline-neutral'].series if s.name == 'начало отбора 2022').x[0]) == pd.Timestamp('2000-08-01')
    for chart_id in ('decline-scatter', 'decline-hold'):
        assert all(pd.Timestamp(s.x[0]) == pd.Timestamp('2000-06-29') for s in charts[chart_id].series)
        assert charts[chart_id].y2 is not None
    json.dumps(result.to_json(thin=False), allow_nan=False)
    for chart in charts.values():
        assert to_plotly(chart).layout.xaxis.type == 'date'
        assert chart.x.style['date_format'] == 'dd.MM'


def test_technical_end_is_separate_and_marks_each_time_chart():
    result = run({'x_mode': 'date', 'manual': {'2022': {'tech_end': '2022-06-20'}}})
    assert table(result).loc['2022'].end == pd.Timestamp('2022-06-29')
    assert table(result).loc['2022'].tech_end == pd.Timestamp('2022-06-20')
    for chart in result.charts:
        if chart.id in ('decline-overlay', 'decline-rate', 'decline-tail', 'decline-neutral'):
            s = next(s for s in chart.series if s.name == 'технологический конец 2022')
            assert s.x == [pd.Timestamp('2000-06-20')] * 2
            assert '20.06.2022' in s.labels[0]


def test_common_calendar_preserves_leap_day_and_breaks_at_year_boundary():
    from atlas.contract import Axis, Chart, Series
    c = Chart('sample', 'sample', Axis('Дата', scale='time'), Axis('Значение'))
    c.series.append(Series('ряд', [pd.Timestamp('2019-12-31'), pd.Timestamp('2020-01-01'), pd.Timestamp('2020-02-29')], [1, 2, 3], 'line', labels=['a', 'b', 'c']))
    InjectionDeclineModule.calendar_days([c])
    assert c.series[0].x == [pd.Timestamp('2000-12-31'), None, pd.Timestamp('2000-01-01'), pd.Timestamp('2000-02-29')]
    assert c.series[0].y == [1, None, 2, 3]


def test_balance_rows_are_added_to_temporal_graphs_with_unit_conversion(monkeypatch):
    from atlas import balance_bridge
    monkeypatch.setattr(balance_bridge, 'get', lambda token: [
        {'date': '2022-05-01', 'pressure': 100.0, 'gas_rate': 0.125},
        {'date': '2022-06-20', 'pressure': 110.0, 'gas_rate': 0.25},
        {'date': '2022-07-01', 'pressure': 111.0, 'gas_rate': 0.0},
    ])
    result = run({'x_mode': 'date', 'balance': {'token': 'authorized'}, 'manual': {'2022': {'start': '2022-05-01', 'end': '2022-06-29'}}})
    charts = {c.id: c for c in result.charts}
    p = next(s for s in charts['decline-overlay'].series if s.name == 'Р1, баланс · 2022')
    assert p.y == [100.0, 110.0]
    assert p.x[1] == pd.Timestamp('2000-06-20') and '20.06.2022' in p.labels[1]
    q = next(s for s in charts['decline-rate'].series if s.name == 'DOS, баланс · 2022')
    assert q.y == [125.0, 250.0]
    tail_q = next(s for s in charts['decline-tail'].series if s.name == 'DOS, баланс · 2022')
    assert tail_q.axis == 'y2' and tail_q.y == [250.0]
    neutral = next(s for s in charts['decline-neutral'].series if s.name == 'Р1, баланс · 2022')
    assert neutral.y == [100.0, 110.0, 111.0]


def test_expired_balance_token_prompts_reload(monkeypatch):
    from atlas import balance_bridge
    monkeypatch.setattr(balance_bridge, 'get', lambda token: None)
    result = run({'balance': {'token': 'expired'}})
    assert any('загрузите их заново' in n.text for n in result.notes)


def test_balance_pressure_is_available_without_survey_database(monkeypatch):
    from atlas import balance_bridge
    monkeypatch.setattr(balance_bridge, 'get', lambda token: [{'date': '2022-05-01', 'pressure': 100.0, 'gas_rate': 0.125}])
    data = Data({PROD: production()})
    result = InjectionDeclineModule().run(data, {'x_mode': 'date', 'balance': {'token': 'ok'}})
    overlay = next(c for c in result.charts if c.id == 'decline-overlay')
    assert next(s for s in overlay.series if s.name == 'Р1, баланс · 2022').y == [100.0]


def test_balance_dates_do_not_change_fact_and_nearest_can_follow_withdrawal(monkeypatch):
    from atlas import balance_bridge
    monkeypatch.setattr(balance_bridge, 'get', lambda token: [
        {'date': '2022-05-01', 'pressure': 90.0, 'gas_rate': 0.1},
        {'date': '2022-05-11', 'pressure': 100.0, 'gas_rate': 0.2},
        {'date': '2022-06-22', 'pressure': 110.0, 'gas_rate': 0.3},
        {'date': '2022-07-07', 'pressure': 108.0, 'gas_rate': 0.0},
        {'date': '2022-07-11', 'pressure': 107.0, 'gas_rate': -0.1},
    ])
    params = {'x_mode': 'date', 'balance': {'token': 'ok'}, 'balance_dates': {'2022': {
        'start': '2022-05-10', 'end': '2022-06-20', 'w_start': '2022-07-10'}}}
    before, after = run({'x_mode': 'date'}), run(params)
    pd.testing.assert_frame_equal(table(before), table(after))
    charts = {c.id: c for c in after.charts}
    rate = next(s for s in charts['decline-rate'].series if s.name == 'DOS, баланс · 2022')
    assert rate.y == [200.0]
    neutral = next(s for s in charts['decline-neutral'].series if s.name == 'Р1, баланс · 2022')
    assert neutral.y == [100.0, 110.0, 108.0, 107.0]
    mark = next(s for s in charts['decline-neutral'].series if s.name == 'Р1 у начала отбора · 2022')
    assert mark.x == [pd.Timestamp('2000-07-11')] and mark.y == [107.0]
    assert '10.07.2022' in mark.labels[0] and '11.07.2022' in mark.labels[0]


def test_neutral_pressure_can_be_shown_without_fact_pressure(monkeypatch):
    from atlas import balance_bridge
    monkeypatch.setattr(balance_bridge, 'get', lambda token: [
        {'date': '2022-06-30', 'pressure': 102.0, 'gas_rate': 0.0},
        {'date': '2022-07-11', 'pressure': 101.0, 'gas_rate': 0.0},
    ])
    data = Data({PROD: production()})
    result = InjectionDeclineModule().run(data, {'x_mode': 'date', 'balance': {'token': 'ok'},
                                                'balance_dates': {'2022': {'end': '2022-06-29', 'w_start': '2022-07-10'}}})
    chart = next(c for c in result.charts if c.id == 'decline-neutral')
    assert next(s for s in chart.series if s.name == 'Р1, баланс · 2022').y == [102.0, 101.0]


def test_saved_legacy_dates_only_apply_to_balance(monkeypatch):
    from atlas import balance_bridge
    monkeypatch.setattr(balance_bridge, 'get', lambda token: [
        {'date': '2022-05-01', 'pressure': 90.0, 'gas_rate': 0.1},
        {'date': '2022-05-11', 'pressure': 100.0, 'gas_rate': 0.2},
    ])
    params = {'balance': {'token': 'ok'}, 'manual': {'2022': {'start': '2022-05-10'}}}
    result = run(params)
    pd.testing.assert_frame_equal(table(run()), table(result))
    chart = next(c for c in result.charts if c.id == 'decline-overlay')
    assert next(s for s in chart.series if s.name == 'Р1, баланс · 2022').y == [100.0]
    params['balance_dates'] = {'2022': {}}
    chart = next(c for c in run(params).charts if c.id == 'decline-overlay')
    assert list(next(s for s in chart.series if s.name == 'Р1, баланс · 2022').y) == [90.0, 100.0]


def test_fact_neutral_graph_includes_nearest_after_withdrawal():
    pres = pd.concat([pressure(), pd.DataFrame({'date': [pd.Timestamp('2022-07-20'), pd.Timestamp('2022-08-02')],
                                                 'pressure': [108.0, 107.0]})], ignore_index=True)
    result = run({'x_mode': 'date'}, pres=pres)
    chart = next(c for c in result.charts if c.id == 'decline-neutral')
    curve = next(s for s in chart.series if s.name == 'сезон 2022')
    assert pd.Timestamp('2000-07-20') in curve.x and pd.Timestamp('2000-08-02') in curve.x
    mark = next(s for s in chart.series if s.name == 'ближайшее давление к началу отбора 2022')
    assert mark.x == [pd.Timestamp('2000-08-02')] and mark.y == [107.0]


def test_withdrawal_start_uses_schedule_not_first_flow_or_old_manual_date():
    frame = production()
    frame.loc[frame.kind.eq('withdrawal'), 'date'] = pd.Timestamp('2022-10-30')
    pres = pd.concat([pressure(), pd.DataFrame({'date': [pd.Timestamp('2022-10-30'), pd.Timestamp('2022-11-02')],
                                                 'pressure': [108.0, 107.0]})], ignore_index=True)
    data = Data({PROD: frame, OBJ: survey_rows(pres)})
    data.settings = {'season_schedule': [['2022-05-01', 'injection'], ['2022-07-01', 'none'],
                                         ['2022-11-01', 'withdrawal']]}
    result = InjectionDeclineModule().run(data, {'x_mode': 'date', 'manual': {'2022': {'w_start': '2022-10-30'}}})
    row = next(t for t in result.tables if t.id == 'decline-neutral-table').frame.set_index('period').loc['2022']
    assert row.w_start == pd.Timestamp('2022-11-01')
    chart = next(c for c in result.charts if c.id == 'decline-neutral')
    start = next(s for s in chart.series if s.name == 'начало отбора 2022')
    assert start.x == [pd.Timestamp('2000-11-01')] * 2
    assert '01.11.2022' in start.labels[0]


def test_withdrawal_schedule_works_without_withdrawal_flow():
    data = Data({PROD: production().query("kind == 'injection'"), OBJ: pressure()})
    data.settings = {'season_schedule': [['2022-11-01', 'withdrawal'], ['2023-05-01', 'injection']]}
    result = InjectionDeclineModule().run(data, {'x_mode': 'date'})
    row = next(t for t in result.tables if t.id == 'decline-neutral-table').frame.set_index('period').loc['2022']
    assert row.w_start == pd.Timestamp('2022-11-01')


def test_combined_chart_separates_series_and_continues_pressure_to_withdrawal(monkeypatch):
    from atlas import balance_bridge
    monkeypatch.setattr(balance_bridge, 'get', lambda token: [
        {'date': '2022-06-20', 'pressure': 102.0, 'gas_rate': 0.1},
        {'date': '2022-07-20', 'pressure': 100.0, 'gas_rate': 0.0},
        {'date': '2022-08-02', 'pressure': 99.0, 'gas_rate': -0.1},
    ])
    pres = pd.concat([pressure(), pd.DataFrame({'date': [pd.Timestamp('2022-07-20'), pd.Timestamp('2022-08-02')],
                                                 'pressure': [108.0, 107.0]})], ignore_index=True)
    result = run({'x_mode': 'date', 'balance': {'token': 'ok'}}, pres=pres)
    chart = next(c for c in result.charts if c.id == 'decline-combined')
    by_name = {s.name: s for s in chart.series}
    fact = by_name['Давление, факт · 2022']
    rate = by_name['Закачка, факт · 2022']
    model = by_name['Р1, баланс · 2022']
    model_rate = by_name['DOS, баланс · 2022']
    assert len({fact.group, rate.group, model.group, model_rate.group}) == 4
    assert (fact.axis, rate.axis, model.axis, model_rate.axis) == ('y', 'y2', 'y', 'y2')
    assert pd.Timestamp('2000-07-20') in fact.x and pd.Timestamp('2000-08-02') in fact.x
    assert list(model.y) == [102.0, 100.0, 99.0] and list(model_rate.y) == [100.0]
    assert by_name['Начало отбора · 2022'].x == [pd.Timestamp('2000-08-01')] * 2
    assert by_name['Ближайшее давление к началу отбора · 2022'].y == [107.0]
    assert by_name['Р1 у начала отбора · 2022'].y == [99.0]
    for chart_id in ('decline-neutral', 'decline-combined'):
        series = next(c for c in result.charts if c.id == chart_id).series
        assert not any(s.name.startswith('начало отбора баланс · ') for s in series)
        assert next(s for s in series if s.name == 'Р1, баланс · 2022').kind == 'line'
    tail = next(c for c in result.charts if c.id == 'decline-tail')
    pressure_series = next(s for s in tail.series if s.name == 'сезон 2022')
    rate_series = next(s for s in tail.series if s.name == 'закачка 2022')
    assert pressure_series.group != rate_series.group and rate_series.legend


def test_neutral_period_pressure_before_withdrawal():
    pres = pd.concat([pressure(), pd.DataFrame({'date': [pd.Timestamp('2022-07-01')], 'pressure': [108.0]})], ignore_index=True)
    result = run(pres=pres)
    row = [t for t in result.tables if t.id == 'decline-neutral-table'][0].frame.set_index('period').loc['2022']
    assert row.w_start == pd.Timestamp('2022-08-01') and row.neutral_days == 33   # 29.06 → 01.08 (календарные сутки)
    assert row.p_w == pytest.approx(108.0) and row.p_w_date == pd.Timestamp('2022-07-01')
    assert row.fall_w_max == pytest.approx(3.0)
    assert result.charts[0].id == 'decline-neutral'                              # новый график — первым
    assert 'начало отбора 2022' in [x.name for x in result.charts[0].series]


def test_neutral_flags_pressure_taken_before_end():
    row = [t for t in run().tables if t.id == 'decline-neutral-table'][0].frame.set_index('period').loc['2022']
    assert row.p_w == pytest.approx(111.0) and 'нейтральном периоде замеров нет' in row.basis
    assert list([t for t in run().tables if t.id == 'decline-neutral-table'][0].frame.period) == ['2022']  # после 2023 отбора нет


@pytest.mark.parametrize(('mode', 'end_x', 'max_x'), [('start', 61.0, 40.0), ('end', 2.0, -19.0)])
def test_overlay_markers_use_the_dates_of_selected_measurements(mode, end_x, max_x):
    from atlas.render import to_plotly

    pres = pd.concat([pressure(), pd.DataFrame({'date': [pd.Timestamp('2022-07-01')], 'pressure': [108.0]})], ignore_index=True)
    manual = {'2022': {'max_date': '2022-06-11'}}
    result = run({'x_mode': mode, 'periods': ['2022']}, pres=pres, manual=manual)
    overlay = next(c for c in result.charts if c.id == 'decline-overlay')
    traces = {s.name: s for s in overlay.series}
    square, diamond = traces['на конец 2022'], traces['максимум 2022']
    assert (square.x[0], square.y[0], square.symbol) == (end_x, 108, 'square')
    assert (diamond.x[0], diamond.y[0], diamond.symbol) == (max_x, 108, 'diamond')
    assert 'замер 01.07.2022' in square.labels[0] and 'замер 10.06.2022' in diamond.labels[0]
    assert table(result).loc['2022'].max_date == pd.Timestamp('2022-06-11')

    # Те же координаты передаются статическому экспорту, и обе метки стоят на кривой.
    file_traces = {s.name: s for s in to_plotly(overlay).data}
    curve = file_traces['сезон 2022']
    samples = set(zip(curve.x, curve.y))
    assert {(end_x, 108), (max_x, 108)} <= samples
    for name, point in [('на конец 2022', (end_x, 108)), ('максимум 2022', (max_x, 108))]:
        trace = file_traces[name]
        assert (trace.x[0], trace.y[0]) == point


def test_overlay_includes_end_measurement_outside_regular_window():
    pres = pd.DataFrame({'date': pd.to_datetime(['2022-05-01', '2022-06-10', '2022-07-07']),
                         'pressure': [100.0, 120.0, 110.0]})
    result = run({'periods': ['2022'], 'x_mode': 'end'}, pres=pres)
    overlay = next(c for c in result.charts if c.id == 'decline-overlay')
    tail = next(c for c in result.charts if c.id == 'decline-tail')
    traces = {s.name: s for s in overlay.series}
    end = traces['на конец 2022']
    curve = traces['сезон 2022']
    assert (end.x[0], end.y[0]) == (8, 110)
    assert (end.x[0], end.y[0]) in zip(curve.x, curve.y)
    assert max(next(s for s in tail.series if s.name == 'сезон 2022').x) < 0
    assert table(result).loc['2022'].fall == 10
