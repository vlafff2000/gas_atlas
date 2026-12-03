"""Сопоставление рассчитанного режима с фактами и месячным планом по группам."""
import numpy as np
import pandas as pd

from atlas.balance_model.inputs import signed_gas
from atlas.contract import Axis, Chart, Column, Data, Module, ModuleSpec, Note, Result, Series, Table
from atlas.domain import DatasetKind
from .balance_model import BalanceModelModule, PROD, PLAN, GAS
from .plan_fact import compare, summed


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
        deviations = []
        for model_key, fact_key, title, unit in definitions:
            samples = frame[[model_key, fact_key]].dropna()
            diff = samples[fact_key] - samples[model_key]
            deviations.append({'metric': title, 'unit': unit, 'count': len(samples),
                               'mean': float(diff.mean()) if len(diff) else np.nan,
                               'mae': float(diff.abs().mean()) if len(diff) else np.nan,
                               'max_abs': float(diff.abs().max()) if len(diff) else np.nan})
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
        if not params.get('plan_seasons'):
            result.notes.append(Note('Расчёт ведётся на фактических расходах, поэтому отклонение расхода равно нулю. '
                                     'Для сравнения с технологическим режимом выберите сезоны по техкарте.'))
        result.tables[0].frame = pd.DataFrame(deviations)
        return result
