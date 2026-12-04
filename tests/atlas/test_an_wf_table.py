"""«Авторский надзор»: таблица ВФ по скважинам (табл. 1.6) и график — расчёт на малом примере вручную."""
import numpy as np
import pandas as pd
import pytest

from atlas.contract import Data, ParamError
from atlas.domain import DatasetKind
from atlas.modules import an_wf_table as wf


def production():
    rows = []
    for period, start in (('2023/24', '2023-11-01'), ('2024/25', '2024-11-01')):
        for day in pd.date_range(start, periods=150):
            for well, q in (('1', 100000), ('2', 100000), ('3', 100000), ('4', 0), ('5', 100000)):
                if well == '3' and period == '2024/25':
                    q = 0
                rows.append((well, day, q, 'withdrawal', period))
    return pd.DataFrame(rows, columns=['well', 'date', 'q', 'kind', 'period'])


def water():
    rows = [
        ('1', '2023-12-01', 10.0, ''), ('1', '2024-01-01', 20.0, ''),      # два замера: среднее 15, максимум 20
        ('1', '2024-12-01', 0.0, ''),                                      # сухо
        ('2', '2023-12-01', 0.0, ''), ('2', '2024-12-01', np.nan, 'КРС'),  # сухо; простой по причине
        ('3', '2023-12-01', 44.8, ''), ('3', '2024-12-01', 0.0, ''),       # скв. 3 в 2024/25 без расхода: простой
        ('5', '2023-12-01', 7.0, ''),
    ]
    return pd.DataFrame(rows, columns=['well', 'date', 'water_factor_l', 'comment']).assign(date=lambda d: pd.to_datetime(d.date))


def run(overrides=None, **params):
    data = Data({DatasetKind.WATER: water(), DatasetKind.PRODUCTION: production()})
    data.mapping = {w: {'group': 'ГСП 9'} for w in '12345'}
    if overrides:
        data.settings[wf.OVERRIDES_KEY] = overrides
    base = {'groups': ['ГСП 9'], 'periods': [], 'agg': 'mean', **params}
    return wf.WaterFactorTableModule().run(data, base)


def matrix(result):
    return result.tables[0].frame.set_index('well')


def test_cells_value_dry_idle_and_missing():
    m = matrix(run())
    assert m.loc['1', 's0'] == '15' and m.loc['1', 's1'] == wf.DRY       # среднее по двум замерам; замер без воды
    assert m.loc['2', 's0'] == wf.DRY and m.loc['2', 's1'] == wf.IDLE    # КРС — простой
    assert m.loc['3', 's0'] == '44,8' and m.loc['3', 's1'] == wf.IDLE    # ВФ=0 при нулевом расходе газа — простой
    assert m.loc['4', 's0'] == wf.IDLE                                   # скважина без суток с расходом в сезоне — простой, а не «сухо»... но замеров нет
    assert m.loc['5', 's1'] == wf.NONE                                   # работала, замера нет


def test_max_instead_of_mean_and_colors():
    r = run(agg='max')
    assert matrix(r).loc['1', 's0'] == '20'
    fills = {(s.fill, tuple(s.rows), s.columns[0]) for s in r.tables[0].styles}
    assert (wf.DRY_FILL, (0,), 's1') in fills and (wf.IDLE_FILL, (1, 2, 3), 's1') in fills


def test_chart_counts_wells_with_water_and_max_wf():
    r = run()
    bars, line, gas = r.charts[0].series
    assert bars.y.tolist() == [3, 0] and line.y[0] == pytest.approx(44.8) and np.isnan(line.y[1])
    assert r.charts[0].y2 is not None and line.axis == 'y2'
    assert r.charts[0].y3 is not None and gas.axis == 'y3' and gas.markers
    assert gas.y.tolist() == pytest.approx([60, 45])


def test_add_top_measurements_only_for_chosen_season():
    result = run(top_counts={'2023/24': 3})
    points = next(s for s in result.charts[0].series if s.name == 'Замеры ВФ · 2023/24')
    assert points.x == ['2023/24'] * 3 and points.y.tolist() == [44.8, 20, 10]
    assert 'скв. 3' in points.labels[0] and '01.2024' in points.labels[1]
    assert not any(s.name == 'Замеры ВФ · 2024/25' for s in result.charts[0].series)
    # Линия и таблица продолжают использовать среднее / ручные значения, точки — реальные замеры.
    assert matrix(result).loc['1', 's0'] == '15'


def test_volume_respects_selection_exclusions_and_missing_data():
    prod = production()
    prod['_excluded'] = prod.well.eq('2') & prod.period.eq('2023/24')
    data = Data({DatasetKind.WATER: water(), DatasetKind.PRODUCTION: prod})
    data.mapping = {w: {'group': 'ГСП 9' if w in '12' else 'ГСП 8'} for w in '12345'}
    result = wf.WaterFactorTableModule().run(data, {'groups': ['ГСП 9'], 'periods': [], 'agg': 'mean'})
    assert result.charts[0].series[2].y.tolist() == pytest.approx([15, 30])


def test_invalid_top_count_rejected():
    with pytest.raises(ParamError, match='целым числом'):
        run(top_counts={'2023/24': 2.5})


def test_common_count_can_be_overridden_for_one_season():
    result = run(top_default=3, top_counts={'2023/24': 1})
    # В другом сезоне положительных замеров нет; у первого настройки отключают дополнительные точки.
    assert not any(s.name.startswith('Замеры ВФ ·') for s in result.charts[0].series)


def test_additional_points_include_multiple_measurements_in_same_month():
    extra = pd.DataFrame([('1', pd.Timestamp('2024-01-15'), 19., '')], columns=['well', 'date', 'water_factor_l', 'comment'])
    data = Data({DatasetKind.WATER: pd.concat([water(), extra], ignore_index=True), DatasetKind.PRODUCTION: production()})
    data.mapping = {w: {'group': 'ГСП 9'} for w in '12345'}
    result = wf.WaterFactorTableModule().run(data, {'groups': ['ГСП 9'], 'periods': [], 'agg': 'mean', 'top_counts': {'2023/24': 3}})
    points = next(s for s in result.charts[0].series if s.name == 'Замеры ВФ · 2023/24')
    assert points.y.tolist() == [44.8, 20, 19] and '15.01.2024' in points.labels[2]


def test_manual_override_wins_and_is_reported():
    r = run({'1|2024/25': {'status': 'value', 'value': 5.5}, '5|2024/25': {'status': 'idle'}})
    m = matrix(r)
    assert m.loc['1', 's1'] == '5,5' and m.loc['5', 's1'] == wf.IDLE
    check = r.tables[2].frame.set_index('key')
    assert check.loc['1|2024/25', 'auto'] == wf.DRY and check.loc['1|2024/25', 'manual'] == '5,5'
    assert r.tables[1].frame.set_index('season').loc['2024/25', 'wet'] == 1


def test_parse_manual():
    assert wf.parse_manual('') is None and wf.parse_manual('Простой') == {'status': 'idle'}
    assert wf.parse_manual('сухо') == {'status': 'dry'} and wf.parse_manual('12,5') == {'status': 'value', 'value': 12.5}
    for bad in ('abc', '0', '-3'):
        with pytest.raises(ParamError):
            wf.parse_manual(bad)
    assert wf.with_overrides({}, {'1|2023/24': {'manual': 'простой'}})[wf.OVERRIDES_KEY] == {'1|2023/24': {'status': 'idle'}}
    assert wf.with_overrides({wf.OVERRIDES_KEY: {'a|b': {'status': 'idle'}}}, {'a|b': ''})[wf.OVERRIDES_KEY] == {}


def test_without_factor_column_gives_warning():
    data = Data({DatasetKind.WATER: water().drop(columns='water_factor_l'), DatasetKind.PRODUCTION: production()})
    r = wf.WaterFactorTableModule().run(data, {'groups': [], 'periods': [], 'agg': 'mean'})
    assert not r.tables and r.notes[0].level == 'warning'


def test_wf_status_endpoint_saves_to_project_settings(tmp_path):
    import sys
    sys.path.insert(0, 'tests/atlas')
    from starlette.testclient import TestClient

    from _wells_data import make_project
    from atlas.api import create_app
    from atlas.projects import Projects

    projects = Projects(tmp_path)
    client = TestClient(create_app(projects))
    pid = make_project(projects)
    r = client.post(f'/api/projects/{pid}/wf-status', json={'changes': {'31|2023/24': {'manual': 'простой'}, '45|2023/24': {'manual': '12,5'}}})
    assert r.status_code == 200, r.text
    assert projects.manifest(pid)['settings'][wf.OVERRIDES_KEY] == {'31|2023/24': {'status': 'idle'}, '45|2023/24': {'status': 'value', 'value': 12.5}}
    assert client.post(f'/api/projects/{pid}/wf-status', json={'changes': {'31|2023/24': {'manual': 'мусор'}}}).status_code == 400


def data_with_cycles():
    rows = []
    for kind, period, day, values in (
        ('withdrawal', '2023/24', '2023-11-01', (10, 20, 30)),
        ('injection', '2024', '2024-06-01', (7, 8, 1)),
        ('withdrawal', '2024/25', '2024-11-01', (12, 10, 30)),
        ('injection', '2025', '2025-06-01', (14, 3, 1)),
    ):
        for well, volume in zip(('1', '2', '3'), values):
            rows.append((well, pd.Timestamp(day), volume * 1e6, kind, period))
    prod = pd.DataFrame(rows, columns=['well', 'date', 'q', 'kind', 'period'])
    obs = pd.DataFrame([('1', pd.Timestamp('2023-11-01'), 10.), ('1', pd.Timestamp('2024-11-01'), 15.)],
                       columns=['well', 'date', 'water_factor_l'])
    data = Data({DatasetKind.WATER: obs, DatasetKind.PRODUCTION: prod})
    data.mapping = {'1': {'group': 'ГСП 9'}, '2': {'group': 'ГСП 4'}, '3': {'group': 'ГСП 1'}}
    return data


def test_extra_axes_pair_cycles_and_use_all_groups():
    data = data_with_cycles()
    params = {'groups': ['ГСП 9'], 'periods': [], 'agg': 'mean',
              'gas_metrics': ['object', 'gsp94_injection', 'gsp9_balance']}
    result = wf.WaterFactorTableModule().run(data, params)
    chart = result.charts[0]
    assert chart.axis_names() == ['y', 'y2', 'y3', 'y4', 'y5']
    assert [s.axis for s in chart.series[2:5]] == ['y3', 'y4', 'y5']
    assert chart.series[2].y.tolist() == pytest.approx([60, 52])
    assert chart.series[3].y.tolist() == pytest.approx([15, 17])
    assert chart.series[4].y.tolist() == pytest.approx([3, -2])
    assert 'закачка 2024' in chart.series[4].labels[0]
    assert chart.y5.from_zero is False


def test_gsp9_and_gsp4_without_missing_as_zero():
    data = data_with_cycles()
    data._frames[DatasetKind.PRODUCTION] = data[DatasetKind.PRODUCTION][~((data[DatasetKind.PRODUCTION].well == '2') & (data[DatasetKind.PRODUCTION].period == '2024'))]
    params = {'groups': ['ГСП 9'], 'periods': [], 'agg': 'mean',
              'gas_metrics': ['gsp9_injection', 'gsp94_withdrawal', 'gsp94_injection']}
    chart = wf.WaterFactorTableModule().run(data, params).charts[0]
    assert chart.series[2].y.tolist() == pytest.approx([7, 14])
    assert chart.series[3].y.tolist() == pytest.approx([30, 22])
    assert np.isnan(chart.series[4].y[0]) and chart.series[4].y[1] == 17
    assert 'нет данных' in chart.series[4].labels[0]


def test_no_extra_axes_or_too_many():
    assert run(gas_metrics=[]).charts[0].axis_names() == ['y', 'y2']
    with pytest.raises(ParamError, match='не более трёх'):
        run(gas_metrics=['selected', 'object', 'gsp9_injection', 'gsp9_balance'])


def test_gsp4_can_also_be_shown_separately():
    chart = wf.WaterFactorTableModule().run(data_with_cycles(), {'groups': ['ГСП 9'], 'periods': [], 'agg': 'mean',
                                                                  'gas_metrics': ['gsp4_withdrawal', 'gsp4_injection']}).charts[0]
    assert chart.series[2].y.tolist() == pytest.approx([20, 10])
    assert chart.series[3].y.tolist() == pytest.approx([8, 3])


def test_missing_paired_injection_does_not_use_next_cycle():
    data = data_with_cycles()
    prod = data[DatasetKind.PRODUCTION]
    data._frames[DatasetKind.PRODUCTION] = prod[prod.period.ne('2024')]
    chart = wf.WaterFactorTableModule().run(data, {'groups': ['ГСП 9'], 'periods': [], 'agg': 'mean',
                                                   'gas_metrics': ['gsp9_injection', 'gsp9_balance']}).charts[0]
    assert np.isnan(chart.series[2].y[0]) and chart.series[2].y[1] == 14
    assert np.isnan(chart.series[3].y[0]) and chart.series[3].y[1] == -2


def test_object_volume_uses_metering_source():
    data = data_with_cycles()
    data._frames[DatasetKind.GAS_DB] = pd.DataFrame({'kind': ['withdrawal'], 'date': [pd.Timestamp('2023-11-01')], 'gas': [99000.]})
    result = wf.WaterFactorTableModule().run(data, {'groups': ['ГСП 9'], 'periods': [], 'agg': 'mean', 'gas_metrics': ['object']})
    curve = result.charts[0].series[2]
    assert curve.y.tolist() == pytest.approx([99, 52])
    assert 'учёта' in curve.labels[0]
