"""Двухзонная балансовая модель с фиксированной калибровкой исходной книги."""
from dataclasses import asdict
from pathlib import Path
from zipfile import BadZipFile

import numpy as np
import pandas as pd
from openpyxl.utils.exceptions import InvalidFileException

from atlas.balance_model import calculate
from atlas.balance_model.access import allowed
from atlas.balance_model.inputs import apply_monthly_plan, build_daily
from atlas.balance_model.workbook import read_case
from atlas.contract import Axis, Chart, Column, Data, Module, ModuleSpec, Note, Param, ParamError, Result, Series, Table
from atlas.domain import DatasetKind
from .an_report import object_pressure_of

GAS, SURVEY, PLAN, PROD = DatasetKind.GAS_DB, DatasetKind.PRESSURE_SURVEY, DatasetKind.PLAN, DatasetKind.PRODUCTION


def whole_pressure(data: Data):
    if SURVEY not in data:
        return None
    frame = data[SURVEY]
    if not {'date', 'well', 'p_res'} <= set(frame.columns):
        return None
    d = frame[['date', 'well', 'p_res']].dropna(subset=['date', 'p_res']).copy()
    if d.empty:
        return None
    # Каждая скважина учитывается один раз на дату, включая наблюдательные.
    return d.groupby(['date', 'well'], as_index=False).p_res.mean().groupby('date', as_index=False).p_res.mean().rename(columns={'p_res': 'pressure'})


def line_chart(identifier, title, unit, rows, series):
    c = Chart(identifier, title, Axis('Дата', scale='time'), Axis(title, unit))
    for key, name, style in series:
        values = rows.dropna(subset=[key])
        if not values.empty:
            c.series.append(Series(name, values.date.tolist(), values[key].tolist(), style,
                                   group=name, markers=style == 'points'))
    return c


class BalanceModelModule(Module):
    spec = ModuleSpec(id='balance-model', title='Балансовая модель', group='Балансовая модель', order=10,
                      description='Расчёт двух зон с калибровкой из исходной книги и фактическими данными проекта.',
                      needs=(GAS,), optional=(SURVEY, PLAN, PROD), auto_run=False,
                      params=(Param('workbook', 'Исходная настроенная книга модели', 'file', default='', extensions='xlsm xlsx', section='Исходные данные'),
                              Param('access', 'Доступ', 'json', default=None, section='Исходные данные'),
                              Param('plan_seasons', 'Сезоны по техкарте', 'multi', default=[], dynamic=True, empty='все по факту', section='Режим расчёта',
                                    help='В выбранных сезонах расход берётся из месячного плана по группам; в остальных — из БД учёта.')))

    def options(self, name: str, data: Data, params: dict) -> list[str]:
        if name == 'plan_seasons':
            if PROD not in data or PLAN not in data:
                return []
            from .plan_fact import plan_periods
            plan = data[PLAN].copy()
            plan['period'] = plan_periods(data[PROD], plan, data.settings)
            return sorted(set(plan.kind.map({'injection': 'Закачка', 'withdrawal': 'Отбор'}).fillna(plan.kind) + ' · ' + plan.period.astype(str)))
        return super().options(name, data, params)

    def run(self, data: Data, params: dict) -> Result:
        result = Result()
        access = params.get('access')
        if not allowed(access.get('token', '') if isinstance(access, dict) else ''):
            result.notes.append(Note('Для работы с балансовой моделью введите пароль.', 'warning'))
            return result
        path = str(params.get('workbook') or '').strip()
        if not path:
            result.notes.append(Note('Выберите исходную настроенную книгу балансовой модели.', 'warning'))
            return result
        data = data.unfiltered or data
        try:
            calibration, initial, original, _ = read_case(Path(path))
            inner, _, _ = object_pressure_of(data)
            whole = whole_pressure(data)
            plan = data[PLAN] if PLAN in data else None
            prod = data[PROD] if PROD in data else None
            gas = apply_monthly_plan(data[GAS], prod, plan, data.settings, params.get('plan_seasons') or [])
            daily = build_daily(initial, original, gas, inner, whole)
            values = calculate(calibration, initial, daily)
        except (ValueError, OSError, KeyError, BadZipFile, InvalidFileException) as exc:
            raise ParamError(f'Балансовая модель: {exc}') from exc
        rows = pd.DataFrame([asdict(v) for v in values])
        rows['date'] = pd.to_datetime(rows.date)
        # Начальное давление — заданное условие, а не независимый контрольный замер.
        rows.loc[0, ['inner_pressure_fact', 'object_pressure_fact']] = np.nan
        rows['z_inner'] = rows.inner_pressure.map(calibration.z)
        rows['z_outer'] = rows.outer_pressure.map(calibration.z)
        rows['z_fact'] = rows.inner_pressure_fact.map(lambda p: calibration.z(p) if pd.notna(p) else np.nan)
        rows['pore_volume'] = rows.inner_pore_volume + rows.outer_pore_volume
        result.notes.append(Note('Расход БД учёта: закачка положительная, отбор отрицательный. Даты без расхода БД заполняются исходной книгой, '
                                 'остальные пропущенные дни не считаются простоем. '
                                 'Факт по эксплуатационной зоне — среднее по скважинам с ГСП; факт по объекту — среднее по всем скважинам с замером.'))
        if params.get('plan_seasons'):
            result.notes.append(Note('В выбранных сезонах месячный объём плана равномерно распределён по дням режима из расписания проекта.'))
        result.charts += [
            line_chart('balance-pressure-inner', 'Пластовое давление эксплуатационной зоны', 'кгс/см²', rows,
                       [('inner_pressure', 'Модель', 'line'), ('inner_pressure_fact', 'Факт', 'points')]),
            line_chart('balance-pressure-whole', 'Пластовое давление объекта', 'кгс/см²', rows,
                       [('object_pressure', 'Модель', 'line'), ('object_pressure_fact', 'Факт', 'points')]),
            line_chart('balance-pore-volume', 'Газонасыщенный поровый объём', 'млн м³', rows,
                       [('pore_volume', 'Всего', 'line'), ('inner_pore_volume', 'Эксплуатационная зона', 'line'), ('outer_pore_volume', 'Внешняя зона', 'line')]),
            line_chart('balance-gas-inventory', 'Объём газа в пласте', 'млн м³', rows,
                       [('gas_inventory', 'Всего', 'line'), ('inner_gas', 'Эксплуатационная зона', 'line'), ('outer_gas', 'Внешняя зона', 'line')]),
            line_chart('balance-z', 'Коэффициент сверхсжимаемости Z', '', rows,
                       [('z_inner', 'Эксплуатационная зона', 'line'), ('z_outer', 'Внешняя зона', 'line'),
                        ('z_fact', 'По фактическому давлению', 'points')]),
            line_chart('balance-rate', 'Суточный расход газа', 'млн м³/сут', rows, [('gas_rate', 'Режим расчёта', 'line')]),
        ]
        # Лист Z исходной книги: P/Z от накопленного по сезону объёма газа.
        for kind, mode, positive in (('Закачка', 'injection', True), ('Отбор', 'withdrawal', False)):
            rate = rows.gas_rate.fillna(0)
            mask = rate.gt(0) if positive else rate.lt(0)
            c = Chart('balance-pz-' + ('inj' if positive else 'prod'), f'{kind}: P/Z от накопленного объёма',
                      Axis('Накопленный объём', 'млн м³', from_zero=True), Axis('P/Z', 'кгс/см²'))
            from atlas.engine.modules.production import periods_for
            selected = rows[mask].copy()
            if selected.empty:
                continue
            selected['kind'] = mode
            selected['q'] = selected.gas_rate.abs() * 1e6
            selected = periods_for(selected, data.settings)
            for period, group in selected.groupby('period', sort=False):
                qty = group.gas_rate.abs().cumsum()
                c.series.append(Series(f'{kind} · {period}', qty.tolist(),
                                       (group.inner_pressure / group.z_inner).tolist(), 'line',
                                       labels=[f'{d:%d.%m.%Y}' for d in group.date]))
                fact = group[group.inner_pressure_fact.notna() & group.z_fact.gt(0)]
                if not fact.empty:
                    c.series.append(Series(f'{kind} · {period} · факт', qty.loc[fact.index].tolist(),
                                           (fact.inner_pressure_fact / fact.z_fact).tolist(), 'points',
                                           labels=[f'{d:%d.%m.%Y}' for d in fact.date]))
            if c.series:
                result.charts.append(c)
        columns = [('date', 'Дата', '', 'date'), ('gas_rate', 'Расход газа', 'млн м³/сут', 'number'),
                   ('inner_pressure', 'Рпл модель, эксплуатационная зона', 'кгс/см²', 'number'),
                   ('inner_pressure_fact', 'Рпл факт, эксплуатационная зона', 'кгс/см²', 'number'),
                   ('object_pressure', 'Рпл модель, объект', 'кгс/см²', 'number'),
                   ('object_pressure_fact', 'Рпл факт, объект', 'кгс/см²', 'number'),
                   ('gas_inventory', 'Объём газа', 'млн м³', 'number'), ('inner_pore_volume', 'ГПО эксплуатационной зоны', 'млн м³', 'number'),
                   ('outer_pore_volume', 'ГПО внешней зоны', 'млн м³', 'number'), ('z_inner', 'Z эксплуатационной зоны', '', 'number'),
                   ('z_outer', 'Z внешней зоны', '', 'number')]
        result.tables.append(Table('balance-results', 'Результаты расчёта', rows[[c[0] for c in columns]],
                                   [Column(k, label, unit, 3 if kind == 'number' else None, kind) for k, label, unit, kind in columns]))
        return result
