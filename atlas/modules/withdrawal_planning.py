"""План технологического режима отбора по данным Атласа."""
from __future__ import annotations

import math
from datetime import date

import numpy as np
import pandas as pd

from atlas import limit_flow, passport_depression, withdrawal_plan as planner
from atlas.domain import DatasetKind as D
from atlas.passport_card import classify

from ..contract import Axis, Chart, Column, Module, ModuleSpec, Note, Option, Param, ParamError, Result, Series, Stat, Table
from .gdi_limits import latest_studies, sand_limits

VOLUME = 'млн м³'
RATE = 'тыс. м³/сут'
PRESSURE = 'кгс/см²'


def before(frame, day):
    if frame is None or frame.empty:
        return None
    return frame.loc[pd.to_datetime(frame.date, errors='coerce').lt(pd.Timestamp(day) + pd.Timedelta(days=1))]


def capacities(data, inputs, intervals, pressure, fallback, extrapolate):
    cutoff = min(intervals[0][1], date.today())
    gdi = latest_studies(before(data.get(D.GDI), cutoff), data.settings.get('r2_threshold', 0.95)).set_index('well')
    construction = before(data.get(D.CONSTRUCTION), cutoff)
    kinds = {}
    if construction is not None and not construction.empty:
        dates = pd.to_datetime(construction.date)
        latest = construction.loc[dates.eq(dates.groupby(construction.well).transform('max'))]
        kinds = {str(w): {classify(str(e)) for e in part.element} for w, part in latest.groupby('well')}
    sand = data.get(D.GDI_SAND)
    limits = sand_limits(before(sand, cutoff) if sand is not None and 'date' in sand else sand)
    types = {t['key']: t for t in passport_depression.types_of(data.settings)}
    manual_type = data.settings.get('well_depression_type') or {}
    rows = []
    for well, model, project_limit in inputs:
        group = (data.mapping.get(well) or {}).get('group') or 'Без группы'
        kind = passport_depression.well_type(kinds.get(well, set()), list(types.values()), manual_type.get(well))
        by_type = types.get(kind, {})
        sand_limit = limits.get(well, {})
        # При двух известных пределах применяем меньший.
        available = [(dp, src) for dp, src in ((by_type.get('limit'), by_type.get('name', '')),
                     (sand_limit.get('dp'), 'ГДИ на вынос песка')) if dp and math.isfinite(dp) and dp > 0]
        dp, source = min(available, default=(None, ''))
        study = gdi.loc[well] if well in gdi.index else None
        for month, start, end in intervals:
            source_pressure = 'По месяцу' if month in pressure else 'Плановое' if fallback else 'Из ГДИ'
            p = pressure.get(month) or fallback or (study.p_res if study is not None and pd.notna(study.p_res) else None)
            observed = study.q_observed if study is not None and pd.notna(study.q_observed) and study.q_observed > 0 else None
            gdi_limit, maximum = None, 0.
            if project_limit == 0:
                reason = 'Проектный лимит 0'
            elif group == 'Без группы':
                reason = 'Назначьте группу скважины в проекте'
            elif study is None:
                reason = 'Нет надёжного ГДИ'
            elif dp is None:
                reason = 'Нет предела депрессии'
            elif p is None and observed is not None:
                maximum = min(project_limit, observed)
                reason = 'Ориентир по измеренному Q. Предел депрессии проверит ГДМ'
            elif p is None or not math.isfinite(p) or p <= dp:
                reason = 'Нет пригодного Рпл и измеренного Q для оценки по ГДИ' if p is None else 'Проверьте Рпл и предел депрессии'
            else:
                gdi_limit = limit_flow.q_at_limit(p, study.a, study.b, dp)
                if gdi_limit is None or not math.isfinite(gdi_limit) or gdi_limit <= 0:
                    reason = 'Не удалось рассчитать расход по ГДИ'
                elif observed is None and not extrapolate:
                    reason = 'В ГДИ нет измеренного диапазона расхода'
                else:
                    maximum = min(project_limit, gdi_limit, observed if not extrapolate else math.inf)
                    reason = 'Проектный лимит' if maximum == project_limit else 'Предел депрессии'
                    if observed is not None and not extrapolate and maximum == observed:
                        reason = 'Максимальный расход ГДИ'
                    if extrapolate and (observed is None or maximum > observed):
                        reason += ' · экстраполяция ГДИ'
            rows.append(dict(well=well, model=model, group=group, month=month, start=start,
                             days=(end - start).days + 1, project=project_limit, dp=dp,
                             pressure=p, pressure_source=source_pressure if p else '', observed=observed,
                             date=study.date if study is not None else pd.NaT, limit_source=source,
                             gdi=gdi_limit, maximum=maximum, status=reason))
    frame = pd.DataFrame(rows)
    return frame.assign(capacity=frame.maximum * frame.days / 1000)


def injection_capacities(data, inputs, intervals):
    rows = []
    for well, model, limit in inputs:
        group = (data.mapping.get(well) or {}).get('group') or 'Без группы'
        available = limit if group != 'Без группы' else 0
        for month, start, end in intervals:
            days = (end - start).days + 1
            rows.append(dict(well=well, model=model, group=group, month=month, start=start, days=days,
                             project=limit, maximum=available, capacity=available * days / 1000,
                             status='Проектный лимит закачки' if group != 'Без группы' else 'Назначьте группу скважины'))
    return pd.DataFrame(rows)


def tech_map(data, groups, intervals, kind):
    months = [it[0] for it in intervals]
    result = pd.DataFrame(np.nan, index=groups, columns=months)
    plan = data.get(D.PLAN)
    if plan is None or plan.empty:
        return result
    rows = plan.loc[plan.kind.eq(kind)].copy()
    from atlas.engine.core.loader import normalize_groups
    rows['group'] = normalize_groups(rows.group)
    rows['month'] = pd.to_datetime(rows.date).dt.to_period('M').astype(str)
    days = pd.Series({m: (end - start).days + 1 for m, start, end in intervals})
    for (group, month), value in rows.groupby(['group', 'month']).plan_volume.sum(min_count=1).items():
        if group in groups and month in months and pd.notna(value) and value >= 0:
            result.loc[group, month] = value * days[month] / pd.Period(month).days_in_month
    return result


def numeric(key, label, unit='', decimals=3):
    return Column(key, label, unit, decimals, 'number')


class WithdrawalPlanning(Module):
    spec = ModuleSpec(
        id='withdrawal-planning', title='Планирование отбора и закачки газа', group='Эксплуатация', order=21,
        description='Пределы по скважинам, цели на сезон и групповой контроль в расписании тНавигатора.',
        optional=(D.GDI, D.CONSTRUCTION, D.GDI_SAND, D.PLAN),
        params=(
            Param('kind', 'Режим', 'choice', default='withdrawal', section='Сезон',
                  options=(Option('withdrawal', 'Отбор'), Option('injection', 'Закачка'))),
            Param('model_groups', 'Имена групп в модели', 'text', default='', section='Исходные данные',
                  help='На отдельных строках, например ГСП 9=GSP_9. Используйте существующие группы из WELSPECS и GRUPTREE.'),
            Param('workbook', 'Проектные расходы скважин', 'file', default='', extensions='xlsx', section='Исходные данные',
                  help='На активном листе XLSX нужны «Скважина» и «Q проектный, тыс. м³/сут». Дополнительно «Имя в модели».'),
            Param('start', 'Начало сезона', 'date', default=None, section='Сезон'),
            Param('end', 'Конец сезона включительно', 'date', default=None, section='Сезон'),
            Param('pressure_scenario', 'Уточнить предварительную оценку по заданному Рпл', 'boolean',
                  default=False, section='Расходы по ГДИ', show_if={'kind': 'withdrawal'},
                  help='По умолчанию для предварительной оценки берётся Рпл из ГДИ. Прогноз Рпл рассчитывает ГДМ.'),
            Param('pressure', 'Рпл для предварительной оценки', 'number', default=0, minimum=0, maximum=2000, unit=PRESSURE, section='Расходы по ГДИ',
                  show_if={'kind': 'withdrawal', 'pressure_scenario': True},
                  help='Абсолютное давление. При 0 берётся Рпл из последнего надёжного ГДИ скважины.'),
            Param('pressure_months', 'Рпл по месяцам', 'text', default='', section='Расходы по ГДИ',
                  show_if={'kind': 'withdrawal', 'pressure_scenario': True},
                  help='На отдельных строках ГГГГ-ММ=Рпл, например 2027-01=80. Это значение имеет приоритет.'),
            Param('extrapolate', 'Разрешить экстраполяцию за диапазон ГДИ', 'boolean', default=False, section='Расходы по ГДИ', show_if={'kind': 'withdrawal'}),
            Param('season_volume', 'Цель на сезон', 'number', default=0, minimum=0, unit=VOLUME, section='Цели',
                  help='0 — максимальный расчётный объём с учётом остальных целей.'),
            Param('group_targets', 'Цели на сезон по группам', 'text', default='', section='Цели',
                  help='На отдельных строках ГСП 9=300 (млн м³) или ГСП 4=25% от объёма сезона.'),
            Param('monthly_targets', 'Накопленные цели на конец месяца', 'text', default='', section='Цели',
                  help='На отдельных строках ГГГГ-ММ=объём с начала сезона в млн м³, например 2027-01=700 или ГСП 9|2027-01=300 для группы.'),
            Param('use_tech', 'Учитывать техкарту при распределении', 'boolean', default=False, section='Цели',
                  help='Помесячный план по группам служит ориентиром. Цели инженера и пределы скважин обязательны.'),
        ),
    )

    def run(self, data, params):
        if not params['workbook'] or not params['start'] or not params['end']:
            return Result(notes=[Note('Выберите Excel с проектными расходами и укажите даты сезона.')])
        start, end = (date.fromisoformat(params[k]) for k in ('start', 'end'))
        if not 1900 <= start.year <= end.year <= 2200 or not 0 <= (end - start).days <= 369:
            raise ParamError('Проверьте даты. Сезон должен содержать от 1 до 370 суток.')
        intervals = planner.month_intervals(start, end)
        months = [it[0] for it in intervals]
        inputs = planner.read_limits(params['workbook'])
        if data.unfiltered is not None:
            inputs = [row for row in inputs if row[0] in data.wells]
        if not inputs:
            return Result(notes=[Note('В книге нет скважин, соответствующих фильтру.')])
        kind = params['kind']
        injection = kind == 'injection'
        action = 'закачки' if injection else 'отбора'
        pressure = planner.monthly_pressures(params['pressure_months'], months) if params['pressure_scenario'] and not injection else {}
        fallback = params['pressure'] if params['pressure_scenario'] else 0
        wells = injection_capacities(data, inputs, intervals) if injection else capacities(
            data, inputs, intervals, pressure, fallback, params['extrapolate'])
        from atlas.engine.core.loader import normalize_groups
        wells['group'] = normalize_groups(wells.group)
        capacity = wells.pivot_table(index='group', columns='month', values='capacity', aggfunc='sum')[months]
        tech = tech_map(data, capacity.index, intervals, kind)
        planned = planner.allocate(capacity, tech, params)
        result = Result(notes=[Note('Целевой расход группы постоянен внутри месяца. Для неполных месяцев техкарта приведена пропорционально суткам. '
                                    'Доступный объём предполагает работу всех подходящих скважин без простоев.')])
        if params['use_tech'] and tech.isna().all().all():
            result.notes.append(Note('На даты и группы сезона в проекте нет техкарты для выбранного режима. Использованы пределы фонда.', 'warning'))
        result.notes.append(Note('Цели передаются группам модели. Расходы участвующих скважин распределяет тНавигатор '
                                 'с учётом их индивидуальных пределов и настроек модели. Проверьте состав скважин в группах модели перед прогоном.'))
        if injection:
            result.notes.append(Note('Для закачки используйте XLSX с проектными расходами закачки. '
                                     'Пределы отбора и депрессии из ГДИ к закачке не применяются.'))
        else:
            result.notes.append(Note('Пластовое давление рассчитывает ГДМ. При достижении предельной депрессии WELDRAW отбор может снизиться.'))
        group_month = pd.DataFrame({
            'group': np.repeat(capacity.index, len(months)), 'month': months * len(capacity),
            'capacity': capacity.to_numpy().ravel(), 'tech': tech.to_numpy().ravel(),
        })
        total = float(capacity.to_numpy().sum())
        result.summary = [Stat('Предел сезона, млн м³', f'{total:.3f}', '')]
        blocked = wells.groupby('well').maximum.max().eq(0).sum()
        if blocked:
            result.summary.append(Stat(f'Скважин без доступного расхода {action}', str(blocked), 'См. причины в таблице лимитов.'))
        if planned is None:
            result.notes.append(Note('Заданные цели несовместимы с пределами фонда или между собой. Сверьте месячные и сезонные цели с таблицей доступных объёмов.', 'warning'))
        else:
            group_month['volume'] = planned.ravel()
            result.summary.append(Stat('План сезона, млн м³', f'{planned.sum():.3f}', ''))
            group_month['difference'] = group_month.volume - group_month.tech
        groups = group_month.groupby('group', as_index=False).sum(numeric_only=True, min_count=1)
        monthly = group_month.groupby('month', as_index=False).sum(numeric_only=True, min_count=1)
        cols = [numeric('capacity', 'Доступно', VOLUME), numeric('tech', 'Техкарта', VOLUME)]
        if planned is not None:
            cols += [numeric('volume', f'План {action}', VOLUME), numeric('difference', 'План минус техкарта', VOLUME)]
            monthly['cumulative'] = monthly.volume.cumsum()
        days = {month: (end - start).days + 1 for month, start, end in intervals}
        group_month['daily_capacity'] = group_month.capacity * 1000 / group_month.month.map(days)
        group_month_cols = [*cols, numeric('daily_capacity', 'Сумма предельных Q', RATE)]
        if planned is not None:
            group_month['daily_target'] = group_month.volume * 1000 / group_month.month.map(days)
            group_month_cols.append(numeric('daily_target', 'Цель группы для ГДМ', RATE))
        result.tables += [
            Table('withdrawal-groups', f'Объём {action} по группам за сезон', groups, [Column('group', 'Группа'), *cols]),
            Table('withdrawal-months', f'График {action} по месяцам', monthly, [Column('month', 'Месяц'), *cols] +
                  ([numeric('cumulative', 'С начала сезона', VOLUME)] if planned is not None else [])),
            Table('withdrawal-group-month', f'Объём {action} по группам и месяцам', group_month,
                  [Column('month', 'Месяц'), Column('group', 'Группа'), *group_month_cols]),
        ]
        for frame, key, title in ((monthly, 'month', f'Объём {action} по месяцам'), (groups, 'group', f'Объём {action} по группам за сезон')):
            result.charts.append(Chart(f'withdrawal-{key}', title, Axis('Месяц' if key == 'month' else 'Группа', scale='category'),
                                       Axis('Объём', VOLUME), [Series(col.label, frame[key].tolist(), frame[col.key].tolist(), 'bar')
                                       for col in cols if col.key != 'difference' and frame[col.key].notna().any()]))
        if planned is not None:
            result.charts.append(Chart('withdrawal-cumulative', f'Накопленный объём {action} с начала сезона',
                                       Axis('Месяц', scale='category'), Axis('Объём', VOLUME),
                                       [Series('План', monthly.month.tolist(), monthly.cumulative.tolist(), 'line', markers=True)]))
        if planned is not None and planned.sum() > planner.VOLUME_TOL:
            wells = wells.merge(group_month[['group', 'month', 'capacity', 'volume']], on=['group', 'month'], suffixes=('', '_group'))
            wells['rate'] = wells.maximum * np.divide(wells.volume, wells.capacity_group,
                              out=np.zeros(len(wells)), where=wells.capacity_group.gt(0))
            wells['volume'] = wells.rate * wells.days / 1000
        well_cols = [Column('well', 'Скважина'), Column('model', 'Имя в модели'), Column('group', 'Группа'), Column('month', 'Месяц'),
                     Column('start', 'Начало шага', kind='date'), numeric('days', 'Суток', decimals=0),
                     Column('date', 'Дата ГДИ', kind='date'), numeric('pressure', 'Рпл', PRESSURE),
                     Column('pressure_source', 'Источник Рпл'), numeric('dp', 'Предел депрессии', PRESSURE),
                     Column('limit_source', 'Источник предела'), numeric('project', 'Проектный Q', RATE),
                     numeric('observed', 'Qmax в ГДИ', RATE), numeric('gdi', 'Q при предельной депрессии', RATE), numeric('maximum', 'Доступный Q', RATE),
                     numeric('capacity', 'Доступный объём', VOLUME), Column('status', 'Ограничение')]
        if injection:
            well_cols = [col for col in well_cols if col.key in wells]
        if 'rate' in wells:
            well_cols += [numeric('rate', 'Ориентир доли скважины по Q', RATE), numeric('volume', 'Ориентир объёма скважины', VOLUME)]
        result.tables.append(Table('withdrawal-wells', 'Лимиты и режим по скважинам', wells, well_cols))
        return result
