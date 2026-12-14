"""Сопоставление рассчитанного режима с фактами и месячным планом по группам."""
import numpy as np
import pandas as pd

from atlas.balance_model.inputs import signed_gas
from atlas.contract import Axis, Chart, Column, Data, Module, ModuleSpec, Note, Result, Series, Table
from atlas.domain import DatasetKind
from atlas.engine.modules.seasons import run_label
from .an_report import object_pressure_of
from .balance_model import BalanceModelModule, PROD, PLAN, GAS
from .plan_fact import compare, summed


def plan_rate_steps(volume, rate, dates):
    """Расход за сутки действует от накопления предыдущих суток до текущего."""
    x = [0.0]
    y = [rate.iloc[0]]
    labels = [dates[0]]
    for end, daily_rate, date in zip(volume, rate, dates):
        if daily_rate != y[-1]:
            x.append(x[-1])
            y.append(daily_rate)
            labels.append(date)
        x.append(end)
        y.append(daily_rate)
        labels.append(date)
    return x, y, labels


def withdrawal_comparison(frame, gas, data, result):
    if 'balance_plan_season' not in frame:
        return []
    pressures, _, _ = object_pressure_of(data)
    if pressures is not None:
        pressures = pressures.assign(date=pd.to_datetime(pressures.date).dt.normalize()).groupby('date').pressure.mean()
    schedule = sorted((pd.Timestamp(day).normalize(), kind) for day, kind in data.settings.get('season_schedule') or ())
    charts = []
    for season, plan in frame.dropna(subset=['balance_plan_season']).groupby('balance_plan_season', sort=False):
        if not season.startswith('Отбор · '):
            continue
        period = season.split(' · ', 1)[1]
        plan = plan.sort_values('date').dropna(subset=['gas_rate'])
        if plan.empty:
            continue
        # Границы факта берём из расписания, включая дни до первой и после последней строки техкарты.
        spans = [(start, schedule[i + 1][0] if i + 1 < len(schedule) else None)
                 for i, (start, kind) in enumerate(schedule)
                 if kind == 'withdrawal' and run_label(kind, start) == period]
        if not spans:
            spans = [(plan.date.iloc[0], plan.date.iloc[-1] + pd.Timedelta(days=1))]
        dates = pd.DatetimeIndex(gas.index)
        in_season = np.zeros(len(dates), dtype=bool)
        for start, end in spans:
            mask = dates >= start
            if end is not None:
                mask &= dates < end
            in_season |= mask
        fact = gas[in_season]
        plan_rate = -plan.gas_rate.clip(upper=0)
        plan_volume = plan_rate.cumsum()

        chart = Chart(f'balance-withdrawal-comparison-{period}', f'Давление и суточный отбор · {period}',
                      Axis('Накопленный отбор за сезон', 'млн м³', from_zero=True),
                      Axis('Давление эксплуатационной зоны', 'кгс/см²'), crosshair=True,
                      y2=Axis('Суточный отбор объекта', 'млн м³/сут', from_zero=True))
        plan_dates = plan.date.dt.strftime('%d.%m.%Y').tolist()
        step_x, step_y, step_dates = plan_rate_steps(plan_volume, plan_rate, plan_dates)
        chart.series.extend([
            Series('Давление · техрежим', plan_volume, plan.inner_pressure, 'line', color='#696d73', labels=plan_dates),
            Series('Суточный отбор · техрежим', step_x, step_y, 'line', axis='y2', color='#163e78', labels=step_dates),
        ])
        if not fact.empty:
            fact_volume = fact.cumsum()
            chart.series.append(Series('Суточный отбор · факт', fact_volume, fact, 'line',
                                       axis='y2', color='#c62828', symbol='square', markers=True, look={'marker': True},
                                       labels=fact.index.strftime('%d.%m.%Y').tolist()))
            if pressures is not None:
                observed = pressures.loc[fact.index[0]:fact.index[-1]].dropna()
                if not observed.empty:
                    chart.series.append(Series('Давление · факт', fact_volume.reindex(observed.index, method='ffill'),
                                               observed, 'points', color='#e96c0d', symbol='diamond', hollow=True,
                                               labels=observed.index.strftime('%d.%m.%Y').tolist(),
                                               look={'valueLabels': True, 'label_decimals': 2, 'label_hide_overlap': False}))
        charts.append(chart)
    if charts:
        result.notes.append(Note('На графике накопленного отбора факт и техрежим имеют собственные накопленные объёмы. '
                                 'Давление факта показано в пределах имеющихся данных учёта газа. '
                                 'При пропуске расхода внутри этого периода объём за день не добавляется.'))
    return charts


class BalanceComparisonModule(Module):
    spec = ModuleSpec(id='balance-comparison', title='Сопоставление факта и технологического режима',
                      group='Балансовая модель', order=11, needs=(GAS,),
                      optional=(DatasetKind.PRESSURE_SURVEY, PLAN, PROD), auto_run=False,
                      description='Отклонения давления и расхода, число скважин, план и факт по месяцам и группам.',
                      params=BalanceModelModule.spec.params)

    def options(self, name: str, data: Data, params: dict) -> list[str]:
        return BalanceModelModule().options(name, data, params)

    def run(self, data: Data, params: dict) -> Result:
        model = BalanceModelModule().run(data, params)
        result = Result(notes=list(model.notes))
        tables = [t for t in model.tables if t.id == 'balance-results']
        if not tables:
            return result
        data = data.unfiltered or data
        frame = tables[0].frame.copy()
        fact = signed_gas(data[GAS])
        frame['gas_fact'] = frame.date.map(fact)
        definitions = [('gas_rate', 'gas_fact', 'Расход газа', 'млн м³/сут'),
                       ('inner_pressure', 'inner_pressure_fact', 'Давление эксплуатационной зоны', 'кгс/см²'),
                       ('object_pressure', 'object_pressure_fact', 'Давление объекта', 'кгс/см²')]
        withdrawal = data[GAS].loc[data[GAS].kind.eq('withdrawal')]
        cumulative = withdrawal_comparison(frame, -signed_gas(withdrawal), data, result)
        result.charts.extend(cumulative)
        deviations = []
        for model_key, fact_key, title, unit in definitions:
            samples = frame[[model_key, fact_key]].dropna()
            diff = samples[fact_key] - samples[model_key]
            deviations.append({'metric': title, 'unit': unit, 'count': len(samples),
                               'mean': float(diff.mean()) if len(diff) else np.nan,
                               'mae': float(diff.abs().mean()) if len(diff) else np.nan,
                               'max_abs': float(diff.abs().max()) if len(diff) else np.nan})
            if cumulative and model_key != 'object_pressure':
                continue
            chart = Chart('balance-compare-' + model_key, title + ': факт и расчёт', Axis('Дата', scale='time'), Axis(title, unit))
            for key, name, typ in ((model_key, 'Расчёт', 'line'), (fact_key, 'Факт', 'points')):
                rows = frame.dropna(subset=[key])
                if len(rows):
                    chart.series.append(Series(name, rows.date.tolist(), rows[key].tolist(), typ, group=name))
            result.charts.append(chart)
        result.tables.append(Table('balance-deviation', 'Отклонения: факт минус расчёт', pd.DataFrame(deviations), [
            Column('metric', 'Показатель'), Column('unit', 'Единица'), Column('count', 'Пар значений', kind='number'),
            Column('mean', 'Среднее отклонение', decimals=3, kind='number'),
            Column('mae', 'Среднее абсолютное отклонение', decimals=3, kind='number'),
            Column('max_abs', 'Максимальное абсолютное отклонение', decimals=3, kind='number')]))
        # Сопоставление числа работающих скважин по двум независимым источникам.
        gas_db = data[GAS]
        wells = gas_db.groupby('date').wells.max() if 'wells' in gas_db else pd.Series(dtype=float)
        count_chart = Chart('balance-wells', 'Скважины в работе по источникам', Axis('Дата', scale='time'), Axis('Скважин', from_zero=True))
        if not wells.dropna().empty:
            values = wells.dropna()
            count_chart.series.append(Series('БД учёта газа', values.index.tolist(), values.tolist(), 'line'))
        if PROD in data:
            prod = data[PROD].copy()
            q = pd.to_numeric(prod.q, errors='coerce')
            hours = pd.to_numeric(prod.hours, errors='coerce') if 'hours' in prod else None
            active = hours.gt(0) if hours is not None else q.gt(0)
            if 'hours' in prod:
                active = active | (hours.isna() & q.gt(0))
            if '_excluded' in prod:
                active &= ~prod._excluded.fillna(False).astype(bool)
            counts = prod.loc[active].groupby('date').well.nunique()
            if not counts.empty:
                count_chart.series.append(Series('По скважинам', counts.index.tolist(), counts.tolist(), 'line'))
                paired = pd.concat([wells.rename('node'), counts.rename('wells')], axis=1).dropna()
                diff = paired['wells'] - paired['node']
                if len(diff):
                    deviations.append({'metric': 'Число работающих скважин: по скважинам минус узел учёта', 'unit': 'скв.',
                                       'count': len(diff), 'mean': float(diff.mean()), 'mae': float(diff.abs().mean()),
                                       'max_abs': float(diff.abs().max())})
        if count_chart.series:
            result.charts.append(count_chart)
        if PROD in data and PLAN in data:
            for kind, title in (('injection', 'Закачка'), ('withdrawal', 'Отбор')):
                part = compare(data[PROD], data[PLAN], data.mapping, kind, data.settings)
                if part.empty:
                    continue
                part['delta'] = part.fact - part.plan
                columns = [Column('period', 'Сезон'), Column('month', 'Месяц', kind='date'), Column('group', 'Группа'),
                           Column('plan', 'Техкарта', 'млн м³', 3, 'number'), Column('fact', 'Факт', 'млн м³', 3, 'number'),
                           Column('delta', 'Отклонение', 'млн м³', 3, 'number')]
                result.tables.append(Table('balance-plan-' + kind, title + ': техкарта и факт по месяцам и группам', part, columns))
                by_month = summed(part, 'month').sort_values('month')
                for label, delta in (('по объекту', by_month.delta), ('по группам', part.delta)):
                    delta = delta.dropna()
                    if len(delta):
                        deviations.append({'metric': f'{title}: месячный объём, {label}', 'unit': 'млн м³', 'count': len(delta),
                                           'mean': float(delta.mean()), 'mae': float(delta.abs().mean()),
                                           'max_abs': float(delta.abs().max())})
                chart = Chart('balance-month-' + kind, title + ': объём по месяцам', Axis('Месяц', scale='time'), Axis('Объём', 'млн м³'))
                for key, name in (('plan', 'Техкарта'), ('fact', 'Факт по скважинам')):
                    subset = by_month.dropna(subset=[key])
                    chart.series.append(Series(name, subset.month.tolist(), subset[key].tolist(), 'line', markers=True))
                result.charts.append(chart)
                groups_chart = Chart('balance-groups-' + kind, title + ': месячные объёмы по группам',
                                     Axis('Месяц', scale='time'), Axis('Объём', 'млн м³'))
                for group, rows in part.groupby('group', sort=True):
                    by_group = summed(rows, 'month').sort_values('month')
                    for key, name in (('plan', 'Техкарта'), ('fact', 'Факт')):
                        subset = by_group.dropna(subset=[key])
                        if not subset.empty:
                            groups_chart.series.append(Series(f'{group} · {name}', subset.month.tolist(), subset[key].tolist(),
                                                              'line', group=f'{group} · {name}', markers=True))
                if groups_chart.series:
                    result.charts.append(groups_chart)
        else:
            result.notes.append(Note('Для помесячного сравнения по группам загрузите расходы по скважинам и «План по группам».', 'warning'))
        result.notes.append(Note('Отклонение рассчитано только по датам, где доступны и факт, и расчёт; максимальное — по модулю. '
                                 'Плановое число скважин не выводится, если его нет в загруженных данных.'))
        if not cumulative:
            result.notes.append(Note('Для графика давления и суточного отбора по накопленному объёму выберите сезон отбора по техкарте.'))
        if not params.get('plan_seasons'):
            result.notes.append(Note('Расчёт ведётся на фактических расходах, поэтому отклонение расхода равно нулю. '
                                     'Для сравнения с технологическим режимом выберите сезоны по техкарте.'))
        result.tables[0].frame = pd.DataFrame(deviations)
        return result
