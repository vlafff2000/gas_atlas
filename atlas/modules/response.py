"""Графики реагирования: уровень жидкости и приведённое пластовое давление контрольных горизонтов.

Как в 5.8 (``app/main.py``, страница «Графики реагирования»; рисунок — ``atlas.engine.modules.charts.response_chart``):
выбор горизонтов → скважин → периода; вид (уровень и давление отдельно, на двух шкалах, только одно);
построение по горизонтам, все вместе или по скважинам. Новой математики нет: здесь выбор данных и представление,
все точки остаются в результате (экранное прореживание М4 и выгрузки — atlas/thinning.py), цвета скважин — ``charts.well_colors``, идентификаторы точек —
``exclusions.point_id``. Полный перечень функций раздела — docs/parity/response.md.
"""
from __future__ import annotations

from typing import Any, Mapping

import numpy as np
import pandas as pd

from atlas.engine.core import exclusions
from atlas.engine.core.config import ordered
from atlas.engine.modules.response import (EXCESS_AXIS_LABEL, EXCESS_COLOR, EXCESS_LABEL, WELLHEAD_COLOR, WELLHEAD_LABEL, RESPONSE_FIELDS, chart_fields,
                                           has_chart, has_values, display_values, surface_transitions)
from atlas.engine.modules.charts import RESPONSE_PRESSURE_LABELS, separated_ranges, tight_axis, well_colors, well_title

from ..contract import (Axis, Chart, Column, Data, Module, ModuleSpec, Note, Option, Param, Result, Series, Source,
                        Stat, Table, TableAction)
from ..domain import UNITS, DatasetKind
from ._events import annotation_events, krs_plan_events, regime_events
from ._gis_pressure import TARGET_ABS, reduce_pressure
from .an_report import object_pressure_of

RESPONSE, OBJECT, PRODUCTION = DatasetKind.RESPONSE, DatasetKind.OBJECT_PRESSURE, DatasetKind.PRODUCTION
THERMO, FILLING, GEO, PACKS = (DatasetKind.GIS_THERMOBARIC, DatasetKind.GIS_FILLING, DatasetKind.WELL_GEO, DatasetKind.GIS_PACKS)
GIS_COLOR = '#E8890C'       # замеры ГИС на глубине приведения: отдельный ряд, не сливается с уровнем, ГДМ, пересчётом и объектом
SECTION_DATA, SECTION_VIEW = 'Выбор данных', 'Вид'
POINT_TABLE_LIMIT = 20000

VIEWS = (Option('separate', 'Уровень и давление отдельно'), Option('combined', 'Уровень + давление (две шкалы Y)'),
         Option('level', 'Уровень и Ризб'), Option('pressure', 'Давление (с уровнем при наличии Ризб)'))
SPLITS = (Option('horizon', 'Отдельно по горизонтам'), Option('all', 'Все выбранные на одной диаграмме'),
          Option('well', 'Отдельно по скважинам'))
METRIC_WORDS = {'level': 'уровень', 'pressure': 'давление', 'combined': 'уровень и давление'}

# Цвета 5.8 для графиков по скважине (горизонт с давлением): уровень — мятный, ГДМ — фиолетовый,
# пересчёт — синий, объект — красный.
LEVEL_COLOR, MANOMETER_COLOR, RECALC_COLOR, OBJECT_COLOR = '#32BDA4', '#8B5CF6', '#2563EB', '#DC3545'
LEVEL_AXIS = Axis('Уровень жидкости', 'м')
PRESSURE_AXIS = Axis('Пластовое давление', UNITS['pressure'])

VIEW_NOTE = ('При совмещении пластовое давление — слева; справа уровень ниже нуля, а Ризб и Руст выше нуля. В графиках по скважине: '
             'объект — красный, уровень — мятный, ГДМ — фиолетовый, пересчет — синий. Ризб — оливковый.')
FILTER_NOTE = ('Отметьте «Исключить» и примените изменения. Исходные значения сохраняются; снятый флажок восстанавливает '
               'точку.')


def well_order(df: pd.DataFrame, horizons: list[str]) -> list[str]:
    return ordered(df.loc[df.horizon.astype(str).isin(horizons), 'well']) if not df.empty else []


def between(df: pd.DataFrame, start: str | None, end: str | None) -> pd.DataFrame:
    if start:
        df = df[df.date >= pd.Timestamp(start)]
    if end:
        df = df[df.date <= pd.Timestamp(end)]
    return df


class Selection:
    """Выбор пользователя, приведённый к данным проекта (недопустимое отбрасывается)."""

    def __init__(self, data: Data, params: Mapping[str, Any]):
        self.df, self.raw = data[RESPONSE], data.raw[RESPONSE]
        everything = ordered(self.df.horizon)
        chosen = [h for h in params['horizons'] if h in everything]
        self.horizons = chosen or everything          # пустой список — все горизонты
        allowed = set(well_order(self.df, self.horizons))
        self.wells = [w for w in params['wells'] if w in allowed]
        self.start, self.end = params['date_from'], params['date_to']

    def frame(self, df: pd.DataFrame) -> pd.DataFrame:
        part = df[df.horizon.astype(str).isin(self.horizons) & df.well.astype(str).isin(self.wells)]
        return between(part, self.start, self.end)


def shared_date_range(sel: Selection, object_pressure: pd.DataFrame | None):
    """Единый диапазон оси X (мс UTC): заданный период, иначе от первой до последней даты всех замеров и кривой объекта."""
    dates = [sel.df.date] + ([object_pressure.date] if object_pressure is not None and not object_pressure.empty else [])
    dates = pd.concat([pd.to_datetime(d) for d in dates]).dropna()
    start = pd.Timestamp(sel.start) if sel.start else (dates.min() if len(dates) else None)
    end = pd.Timestamp(sel.end) if sel.end else (dates.max() if len(dates) else None)
    if start is None or end is None or start >= end:
        return None, None
    ms = lambda t: float(t.value // 10**6)
    return ms(start), ms(end)


GAP_DAYS = 120      # пауза между замерами, после которой кривая прерывается, сут (0 — не прерывать)


def with_gaps(dates: pd.Series, values: pd.Series, ids: list | None, labels: list, gap_days: int, break_dates=()):
    """Соединить соседние действующие замеры; при паузе больше N суток вставить разрыв. 0 — без разрывов."""
    x, y = dates.to_numpy(), values.to_numpy(float)
    keep = np.isfinite(y) & ~pd.isna(x)
    x, y = x[keep], y[keep]
    ids = None if ids is None else np.asarray(ids, dtype=object)[keep].tolist()
    labels = np.asarray(labels, dtype=object)[keep].tolist()
    if len(x) < 2:
        return x, y, ids, labels
    broken = np.zeros(len(x) - 1, dtype=bool)
    if gap_days:
        broken |= np.diff(x) / np.timedelta64(1, 'D') > gap_days
    if len(break_dates):
        dates_other = np.sort(pd.to_datetime(list(break_dates)).to_numpy(dtype='datetime64[ns]'))
        left = np.searchsorted(dates_other, x[:-1], side='right')
        right = np.searchsorted(dates_other, x[1:], side='left')
        broken |= right > left
    long = np.flatnonzero(broken) + 1
    if not len(long):
        return x, y, ids, labels
    middle = x[long - 1] + (x[long] - x[long - 1]) // 2
    return (np.insert(x, long, middle), np.insert(y, long, np.nan),
            None if ids is None else np.insert(np.array(ids, dtype=object), long, '').tolist(),
            np.insert(np.array(labels, dtype=object), long, '').tolist())


def object_pressure_for(frame: pd.DataFrame, part: pd.DataFrame) -> pd.DataFrame:
    """Кривая давления объекта для графика: один набор данных на все скважины. Если в таблице есть горизонты, берутся горизонты графика
    (нет совпадений — вся таблица); несколько значений на одну дату усредняются, чтобы кривая не пилила."""
    if 'horizon' in frame:
        sub = frame[frame.horizon.astype(str).isin(set(part.horizon.astype(str)))]
        frame = sub if not sub.empty else frame
    if frame.date.duplicated().any():
        frame = frame.groupby('date', as_index=False).pressure.mean()
    return frame


def response_chart(part: pd.DataFrame, metric: str, title: str, chart_id: str, palette: Mapping[str, str],
                   object_pressure: pd.DataFrame | None, manometer: set[str], by_well: bool,
                   pressure_horizons: set[str], level_band: str = 'auto', gap_days: int = GAP_DAYS,
                   gis: pd.DataFrame | None = None, gis_depth: float = TARGET_ABS) -> Chart:
    """Перенос ``charts.response_chart``: те же серии, цвета, маркеры и оси; точки — все (прореживает только выдача на экран)."""
    wells = ordered(part.well)
    pressure_enabled = bool(set(part.horizon).intersection(pressure_horizons)) if not part.empty else False
    fields = chart_fields(part, metric)
    surface = any(field in fields and has_values(part, field) for field in ('p_excess', 'p_wellhead'))
    pressure_axis = metric in ('pressure', 'combined') and pressure_enabled
    dual = pressure_axis and any(has_values(part, field) for field in ('level', 'p_excess', 'p_wellhead'))
    named_surface = surface or dual
    surface_axis = Axis(EXCESS_AXIS_LABEL if named_surface else LEVEL_AXIS.label, '' if named_surface else LEVEL_AXIS.unit,
                        inverse=not named_surface, from_zero=named_surface, surface=named_surface)
    y = PRESSURE_AXIS if pressure_axis else surface_axis
    chart = Chart(chart_id, title, Axis('Дата', scale='time'), y, y2=surface_axis if dual else None)
    if part.empty:
        return chart
    legends = set()
    for (h, w), g in part.groupby(['horizon', 'well'], sort=True):
        w = str(w)
        semantic = by_well and h in pressure_horizons
        breaks, links = surface_transitions(g, fields, manometer, gap_days)
        for field in fields:
            if field not in g or not g[field].notna().any():
                continue
            data = g.sort_values('date').copy()
            data[field] = display_values(data, field, manometer)
            if not data[field].notna().any():
                continue
            ids = (data['_point_id'].map(lambda v: exclusions.point_id('response', v, field)).tolist()
                   if '_point_id' in data else None)
            pressure_label = RESPONSE_PRESSURE_LABELS['manometer' if w in manometer else 'recalculated'] if field == 'pressure' else ''
            label = {'p_excess': EXCESS_LABEL, 'p_wellhead': WELLHEAD_LABEL}.get(field, pressure_label or LEVEL_AXIS.label)
            suffix = label.lower()
            color = ((LEVEL_COLOR if field == 'level' else MANOMETER_COLOR if w in manometer else RECALC_COLOR)
                     if semantic else palette[w])
            name = label if by_well and len(wells) == 1 else f'№ {w}'
            if field in ('p_excess', 'p_wellhead'):
                color = EXCESS_COLOR if field == 'p_excess' else WELLHEAD_COLOR
                name = label if len(wells) == 1 else f'{label} · № {w}'
            legend_key = (h, w, field) if by_well else (w, field) if field in ('p_excess', 'p_wellhead') else w
            x, yv, ids, labels = with_gaps(data.date, data[field], ids, [f'{h} · скв. {w} · {suffix}'] * len(data), gap_days, breaks.get(field, ()))
            chart.series.append(Series(
                name, x, yv, 'line', group=name, color=color,
                dash='solid', width=2.0, markers=True, symbol={'level': 'circle', 'pressure': 'diamond', 'p_excess': 'square', 'p_wellhead': 'triangle'}[field],
                hollow=field == 'level' and semantic, legend=legend_key not in legends,
                axis='y2' if dual and field != 'pressure' else 'y',
                labels=labels, ids=ids, dataset=RESPONSE, format_label=label))
            legends.add(legend_key)
            for (source, target), segments in links.items():
                if source != field:
                    continue
                xx, yy = [], []
                for start, a, end, b in segments:
                    xx.extend((start, end, end)); yy.extend((a, b, np.nan))
                chart.series.append(Series(name, xx, yy, 'line', group=name, color=color, dash='solid', width=2.0,
                                           legend=False, axis='y2' if dual else 'y', transition=True,
                                           format_label=label if field in ('p_excess', 'p_wellhead') else pressure_label))
    gis_on = gis is not None and not gis.empty and (metric == 'pressure' or (metric == 'combined' and (dual or surface)))
    if gis_on:
        add_gis_series(chart, gis, wells, gis_depth, gap_days, by_well)
    if pressure_enabled and metric in ('pressure', 'combined') and object_pressure is not None \
            and not object_pressure.empty:
        data = object_pressure_for(object_pressure, part).sort_values('date')
        if not data.empty:
            x, yv, ids, _ = with_gaps(data.date, data.pressure, data['_point_id'].astype(str).tolist() if '_point_id' in data else None,
                                      [''] * len(data), gap_days)
            chart.series.append(Series(
                'Пластовое давление объекта', x, yv, 'line',
                color=OBJECT_COLOR, dash='solid', width=2.0, markers=True, ids=ids, dataset=OBJECT))
    if dual:      # шкалы разнесены автоматически: кривая уровня стоит отдельной полосой, а не поверх давлений (charts.separated_ranges)
        # Функция разнесения рассчитывает обратную шкалу глубины. Для знаковой шкалы
        # сначала меняем знак, затем возвращаем границы к исходным значениям.
        apart = separated_ranges([v for s in chart.series if s.axis != 'y2' for v in s.y],
                                 [-v if v is not None else None for s in chart.series if s.axis == 'y2' for v in s.y], level_band)
        if apart:
            (p0, p1), (top, bottom) = apart
            chart.y.minimum, chart.y.maximum = p0, p1
            chart.y2.minimum, chart.y2.maximum = min(-bottom, 0), max(-top, 0)
    elif surface or metric in ('pressure', 'level'):      # одна шкала: круглые границы по данным (давление — шаги 1, 2, 5; не от нуля)
        values = [v for s in chart.series for v in s.y]
        bounds = tight_axis(values, lower=0) if pressure_axis else tight_axis(values, lower=None, mults=(1, 2, 2.5, 4, 5))
        if bounds:
            chart.y.minimum, chart.y.maximum = (min(bounds[0], 0), max(bounds[1], 0)) if named_surface else bounds
    return chart


def add_gis_series(chart: Chart, gis: pd.DataFrame, wells: list[str], depth: float, gap_days: int, by_well: bool) -> None:
    """Давление ГИС, приведённое к глубине ``depth`` (м а.о.): отдельный ряд-точки на скважину, пояснение расчёта — в подсказке каждой точки."""
    for w in wells:
        g = gis[gis.well.astype(str).eq(str(w)) & gis.pressure.notna() & ~gis['_derived_excluded']].sort_values('date')
        if g.empty:
            continue
        name = f'Рпл ГИС на {depth:g} м а.о.' + ('' if by_well and len(wells) == 1 else f' · № {w}')
        labels = [f'{r.reason} → {r.pressure:.1f} кгс/см² ({r.method}' + (f'; проверить: {r.check}' if r.check else '') + ')' for r in g.itertuples()]
        from ._gis_pressure import derived_point_id
        ids = [derived_point_id(r.well, r.date) for r in g.itertuples()]
        chart.series.append(Series(name, g.date.to_numpy(), g.pressure.to_numpy(float), 'points', group=name, color=GIS_COLOR if len(wells) == 1 else '',
                                   symbol='triangle', hollow=False, labels=labels, ids=ids, dataset=THERMO,
                                   facets={'Источник': 'Замеры ГИС (термобарика)'}))


def gis_pressure_table(table: pd.DataFrame, depth: float) -> Table | None:
    """Что программа подставила на график и почему: две опорные точки, глубина, плотность, пометки «проверить»."""
    if table is None or table.empty:
        return None
    d = table.sort_values(['date', 'well'], ascending=[False, True], kind='stable').head(POINT_TABLE_LIMIT).reset_index(drop=True)
    columns = [Column('well', 'Скважина'), Column('date', 'Дата', kind='date'), Column('pressure', f'Рпл на {depth:g} м а.о.', UNITS['pressure'], 1, 'number'),
               Column('method', 'Способ'), Column('check', 'Проверить'), Column('reason', 'Как получено'),
               Column('depth1', 'Точка 1, м а.о.', decimals=1, kind='number'), Column('p1', 'Р точки 1', UNITS['pressure'], 1, 'number'),
               Column('depth2', 'Точка 2, м а.о.', decimals=1, kind='number'), Column('p2', 'Р точки 2', UNITS['pressure'], 1, 'number'),
               Column('rho', 'Плотность, г/см³', decimals=2, kind='number'), Column('fill', 'Заполнение')]
    # Нет рассчитанного значения — нечего исключать, но строка с объяснением остаётся в таблице.
    d['_point_id'] = d['_point_id'].where(d.pressure.notna(), '')
    return Table('gis-pressure', f'Ручной фильтр · давление ГИС на {depth:g} м а.о.', d, columns,
                 note='Флажок исключает или восстанавливает только приведённую точку на графике. '
                      'Исходные глубинные замеры сохраняются; их можно редактировать отдельно в фильтре термобарики.',
                 collapsed=True, action=TableAction('exclude', THERMO, '_point_id', 'Применить ручной фильтр',
                                                    checked_column='_derived_excluded'))


def gis_point_table(raw: pd.DataFrame | None, excluded: Mapping[str, dict]) -> Table | None:
    """Ручной фильтр исходных точек термобарики: исключённая точка не участвует в интерполяции."""
    if raw is None or raw.empty or '_point_id' not in raw or 'pressure_kgs' not in raw:
        return None
    part = raw[pd.to_numeric(raw.pressure_kgs, errors='coerce').gt(0)]
    if part.empty:
        return None
    part = part.sort_values(['date', 'well'], ascending=[False, True], kind='stable').head(POINT_TABLE_LIMIT)
    part = part.assign(_excluded=part['_point_id'].isin(excluded),
                       _reason=part['_point_id'].map(lambda i: (excluded.get(i) or {}).get('reason', ''))).reset_index(drop=True)
    columns = [Column('well', 'Скважина'), Column('date', 'Дата', kind='date'), Column('depth_m', 'Глубина MD, м', decimals=1, kind='number'),
               Column('depth_abs_m', 'Глубина а.о. (отчёт), м', decimals=1, kind='number'), Column('pressure_kgs', 'Давление', UNITS['pressure'], 1, 'number'),
               Column('depth_kind', 'Пометка к глубине')]
    columns = [c for c in columns if c.key in part]
    for key, label in (('confidence', 'Уверенность'), ('file', 'Файл'), ('source', 'Таблица')):
        if key in part:
            columns.append(Column(key, label))
    columns.append(Column('_reason', 'Причина исключения'))
    return Table('points-gis', 'Ручной фильтр точек · термобарика ГИС', part, columns, note=FILTER_NOTE, collapsed=True,
                 action=TableAction('exclude', THERMO, '_point_id', 'Применить ручной фильтр', checked_column='_excluded'))


def gis_for(data: Data, wells: list[str], depth: float) -> pd.DataFrame:
    """Давление ГИС на глубине приведения для выбранных скважин (пусто, если термобарики в проекте нет)."""
    if THERMO not in data:
        return pd.DataFrame()
    result = reduce_pressure(data[THERMO], data[FILLING] if FILLING in data else None, data[GEO] if GEO in data else None,
                             data[PACKS] if PACKS in data else None, depth, wells)
    if not result.empty:
        from ._gis_pressure import derived_point_id
        result['_point_id'] = [derived_point_id(r.well, r.date) for r in result.itertuples()]
        result['_derived_excluded'] = result['_point_id'].isin(data.excluded)
    return result


def chart_title(wells: list[str], label: str, split: str) -> str:
    """``charts.response_title``."""
    return f'Горизонт {label}' if split == 'horizon' else well_title(wells)


# ---------- таблицы ----------

def measurements_table(f: pd.DataFrame) -> Table:
    """«Выбранные замеры · CSV» из 5.8: действующие значения (исключённые — пусто)."""
    d = exclusions.public_table(f).reset_index(drop=True)
    columns = [Column('well', 'Скважина'), Column('date', 'Дата', kind='date'), Column('horizon', 'Горизонт')]
    for key, label, unit in (('level', 'Уровень жидкости', 'м'), ('pressure', 'Рпл привед.', UNITS['pressure']), ('p_excess', EXCESS_LABEL, UNITS['pressure']), ('p_wellhead', WELLHEAD_LABEL, UNITS['pressure'])):
        if key in d:
            columns.append(Column(key, label, unit, 2, 'number'))
    for key, label in (('group', 'Группа'), ('subgroup', 'Подгруппа'), ('file', 'Файл'), ('sheet', 'Лист'),
                       ('_row', 'Строка')):
        if key in d:
            columns.append(Column(key, label, kind='number' if key == '_row' else 'text'))
    return Table('measurements', 'Выбранные замеры', d, columns, collapsed=True)


def limited(part: pd.DataFrame, note: str) -> tuple[pd.DataFrame, str]:
    total = len(part)
    part = part.sort_values(['date', 'well'], ascending=[False, True], kind='stable').head(POINT_TABLE_LIMIT)
    if total > POINT_TABLE_LIMIT:
        note += (f' Показаны {POINT_TABLE_LIMIT:,} самых свежих точек из {total:,}: сузьте выбор, '
                 'чтобы увидеть остальные.').replace(',', ' ')
    return part, note


def point_table(original: pd.DataFrame, field: str, excluded: Mapping[str, dict]) -> Table | None:
    """Ручной фильтр 5.8 (``PointControls.tools('response')``) для одного показателя."""
    if field not in original or '_point_id' not in original:
        return None
    part = original[original[field].notna()]
    if part.empty:
        return None
    part, note = limited(part, FILTER_NOTE + ' Показатели одного замера исключаются раздельно.')
    ids = part['_point_id'].map(lambda v: exclusions.point_id('response', v, field))
    part = part.assign(_id=ids, _excluded=ids.isin(excluded),
                       _reason=ids.map(lambda i: (excluded.get(i) or {}).get('reason', ''))).reset_index(drop=True)
    word, label = {'level': ('уровень жидкости', 'Уровень'),
                   'pressure': ('приведенное давление', 'Рпл привед.'),
                   'p_excess': ('избыточное устьевое давление', EXCESS_LABEL),
                   'p_wellhead': ('устьевое давление', WELLHEAD_LABEL)}[field]
    columns = [Column('well', 'Скважина'), Column('date', 'Дата', kind='date'), Column('horizon', 'Горизонт'),
               Column(field, label,
                      'м' if field == 'level' else UNITS['pressure'], 2, 'number')]
    for key, label in (('file', 'Файл'), ('sheet', 'Лист'), ('_row', 'Строка')):
        if key in part:
            columns.append(Column(key, label, kind='number' if key == '_row' else 'text'))
    columns.append(Column('_reason', 'Причина исключения'))
    return Table(f'points-{field}', f'Ручной фильтр точек · {word}', part, columns, note=note, collapsed=True,
                 action=TableAction('exclude', RESPONSE, '_id', 'Применить ручной фильтр', checked_column='_excluded'))


def object_point_table(raw: pd.DataFrame, excluded: Mapping[str, dict]) -> Table | None:
    """Ручной фильтр 5.8 · давление объекта."""
    if raw is None or raw.empty or '_point_id' not in raw or 'pressure' not in raw:
        return None
    part = raw.sort_values('date', ascending=False, kind='stable').head(POINT_TABLE_LIMIT)
    part = part.assign(_excluded=part['_point_id'].isin(excluded),
                       _reason=part['_point_id'].map(lambda i: (excluded.get(i) or {}).get('reason', '')))
    columns = [Column('date', 'Дата', kind='date'), Column('pressure', 'Пластовое давление', UNITS['pressure'], 2, 'number')]
    for key, label in (('file', 'Файл'), ('sheet', 'Лист'), ('_row', 'Строка')):
        if key in part:
            columns.append(Column(key, label, kind='number' if key == '_row' else 'text'))
    columns.append(Column('_reason', 'Причина исключения'))
    return Table('points-object', 'Ручной фильтр точек · давление объекта', part.reset_index(drop=True), columns,
                 note=FILTER_NOTE, collapsed=True,
                 action=TableAction('exclude', OBJECT, '_point_id', 'Применить ручной фильтр', checked_column='_excluded'))


def outlier_table(part: pd.DataFrame) -> Table:
    labels = {'level': 'Уровень жидкости', 'pressure': 'Приведённое пластовое давление',
              'p_excess': EXCESS_LABEL, 'p_wellhead': WELLHEAD_LABEL}
    rows = part.assign(metric=part.field.map(labels), unit=np.where(part.field.eq('level'), 'м', UNITS['pressure']))
    return Table('response-outliers', 'Автоматически исключённые замеры', rows.sort_values('date', ascending=False), [
        Column('well', 'Скважина'), Column('horizon', 'Горизонт'), Column('date', 'Дата', kind='date'),
        Column('metric', 'Показатель'), Column('unit', 'Единица'),
        Column('value', 'Замер', decimals=2, kind='number'), Column('expected', 'По соседним замерам', decimals=2, kind='number'),
        Column('limit', 'Порог отклонения', decimals=2, kind='number')],
        note='Одиночный скачок с возвратом к прежнему уровню. Исходные замеры доступны в ручном фильтре. '
             'Чтобы показать их на графиках, выключите автоисключение.', collapsed=True)


class ResponseModule(Module):
    spec = ModuleSpec(
        id='response',
        title='Графики реагирования',
        group='Контроль горизонтов',
        description='Сравнение скважин внутри горизонта: уровень жидкости, избыточное устьевое и приведённое пластовое давление.',
        needs=(RESPONSE,),
        optional=(DatasetKind.PRESSURE_SURVEY, DatasetKind.GIS_ANNOTATIONS, DatasetKind.KRS_PLAN, PRODUCTION, THERMO, FILLING, GEO, PACKS),      # эксплуатация — отметки смены режима; ГИС и положение скважин — замеры давления на глубине приведения
        order=40,
        save_label='Сохранить параметры графиков',
        params=(
            Param('working', 'Рабочие горизонты', 'multi', default=[], source=Source(RESPONSE, 'horizon'),
                  setting='working_horizons', empty='ничего', section=SECTION_DATA,
                  help='Общая настройка проекта: сохраняется сразу и видна в версии 5.8'),
            Param('horizons', 'Показывать горизонты', 'multi', default=[], source=Source(RESPONSE, 'horizon'),
                  section=SECTION_DATA),
            Param('wells', 'Скважины', 'multi', default=[], dynamic=True, depends=('horizons',), auto='first:10',
                  empty='ничего', prefix='№ ', section=SECTION_DATA),
            Param('date_from', 'Период с', 'date', default=None, section=SECTION_DATA,
                  help='Пусто — с первого замера'),
            Param('date_to', 'по', 'date', default=None, section=SECTION_DATA, help='Пусто — до последнего замера'),
            Param('view', 'Вид графиков', 'choice', default='separate', options=VIEWS, section=SECTION_VIEW, chart_kind=True),
            Param('split', 'Построение', 'choice', default='horizon', options=SPLITS, section=SECTION_VIEW),
            Param('gis_pressure', 'Замеры давления ГИС', 'boolean', default=True, section=SECTION_VIEW,
                  help='Давление из термобарики отчётов ГИС, приведённое к глубине приведения: отдельный ряд, подсказка программы. Нужны термобарика и альтитуды скважин'),
            Param('gis_depth', 'Глубина приведения, м а.о.', 'number', default=TARGET_ABS, minimum=-3000, maximum=500, unit='м', section=SECTION_VIEW,
                  help='Одна для всех скважин ПХГ; ниже моря — со знаком минус'),
            Param('response_auto_outliers', 'Автоматически исключать вылеты', 'boolean', default=True,
                  setting='response_auto_outliers', section='Контроль замеров',
                  help='Общее правило проекта для реагирования и экспорта. Исключаются одиночные скачки на фоне соседних замеров. Исходная БД сохраняется.'),
            Param('gap_days', 'Прерывать кривую при паузе более', 'integer', default=GAP_DAYS, minimum=0, maximum=3650,
                  unit='сут', section=SECTION_VIEW,
                  help='Если между замерами прошло больше суток, чем здесь, кривая прерывается, а не тянется линией. 0 — не прерывать'),
        ),
    )

    def options(self, name: str, data: Data, params: dict[str, Any]) -> list[str]:
        if name == 'wells':
            df = data[RESPONSE]
            everything = ordered(df.horizon)
            horizons = [h for h in params.get('horizons') or [] if h in everything] or everything
            return well_order(df, horizons)
        return super().options(name, data, params)

    def run(self, data: Data, params: dict[str, Any]) -> Result:
        sel = Selection(data, params)
        result = Result()
        f, original = sel.frame(sel.df), sel.frame(sel.raw)
        if not sel.wells:
            result.notes.append(Note('Выберите скважины.'))
        elif f.empty:
            result.notes.append(Note('Нет замеров в выбранном диапазоне.'))
        else:
            level = int(f.level.notna().sum()) if 'level' in f else 0
            pressure = int(f.pressure.notna().sum()) if 'pressure' in f else 0
            excluded = sum(int((original['_point_id'] + ':' + m).isin(data.excluded).sum())
                           for m in RESPONSE_FIELDS if m in original) if data.excluded and '_point_id' in original else 0
            result.summary = [
                Stat('Горизонтов', str(f.horizon.nunique())), Stat('Скважин', str(f.well.nunique())),
                Stat('Период', f'{f.date.min():%d.%m.%Y} – {f.date.max():%d.%m.%Y}'),
                Stat('Действующих уровней', str(level)), Stat('Замеров давления', str(pressure)),
                Stat('Исключено точек', str(excluded), 'Показатели одного замера считаются отдельно')]
            if 'p_excess' in f:
                result.summary.append(Stat('Замеров Ризб', str(int(f.p_excess.notna().sum()))))
            result.notes.append(Note(VIEW_NOTE))
            gis_depth = params['gis_depth'] if params['gis_depth'] is not None else TARGET_ABS
            gis = gis_for(data, sel.wells, gis_depth) if params['gis_pressure'] else pd.DataFrame()
            if not gis.empty:
                gis = between(gis, sel.start, sel.end)
                result.summary.append(Stat('Замеров ГИС на глубине приведения', str(int((gis.pressure.notna() & ~gis['_derived_excluded']).sum())),
                                           'Подсказка программы: две ближайшие по глубине точки термобарики, см. таблицу'))
            result.charts.extend(self.charts(data, sel, f, params['view'], params['split'], gap_days=params['gap_days'], gis=gis, gis_depth=gis_depth))
            result.tables.append(measurements_table(f))
            table = gis_pressure_table(gis, gis_depth)
            if table is not None:
                result.tables.append(table)
        if data.response_outliers is not None and not data.response_outliers.empty:
            removed = sel.frame(data.response_outliers)
            if not removed.empty:
                result.summary.append(Stat('Автоматически исключено', str(len(removed))))
                result.tables.append(outlier_table(removed))
        for field in RESPONSE_FIELDS:
            table = point_table(original, field, data.excluded)
            if table is not None:
                result.tables.append(table)
        if THERMO in data.raw and params['gis_pressure']:
            table = gis_point_table(data.raw[THERMO], data.excluded)
            if table is not None:
                result.tables.append(table)
        return result

    @staticmethod
    def charts(data: Data, sel: Selection, f: pd.DataFrame, view: str, split: str, level_band: str = 'auto', gap_days: int = GAP_DAYS,
               gis: pd.DataFrame | None = None, gis_depth: float = TARGET_ABS) -> list[Chart]:
        raw = sel.raw
        pressure_horizons = set(ordered(raw.loc[raw.pressure.notna(), 'horizon'])) if 'pressure' in raw else set()
        palette = well_colors(sel.df.well)
        manometer = {str(w) for w in data.settings.get('manometer_wells', [])}
        # Давление объекта считается по всему проекту, независимо от фильтра скважин вкладки.
        object_pressure = object_pressure_of(data.unfiltered or data)[0]
        if object_pressure is not None:
            object_pressure = between(object_pressure, sel.start, sel.end)
        column = 'horizon' if split == 'horizon' else 'well'
        sets = ({'Все выбранные': f} if split == 'all' else    # естественный порядок: 31, 45, 132
                {label: f[f[column].astype(str).eq(label)] for label in ordered(f[column])})
        out = []
        lo, hi = shared_date_range(sel, object_pressure)
        production = data[PRODUCTION] if PRODUCTION in data else None
        events = regime_events(production, f.date.min(), f.date.max()) if not f.empty else []
        for label, part in sets.items():
            for metric in (['level', 'pressure'] if view == 'separate' else [view]):
                with_gis = metric == 'pressure' and gis is not None and not gis.empty and gis.pressure.notna().any() \
                    and gis.well.astype(str).isin(set(part.well.astype(str))).any()
                if metric != 'combined' and not with_gis and not has_chart(part, metric, view):
                    continue
                title = chart_title(ordered(part.well), label, split) + ' · ' + METRIC_WORDS[metric]
                chart = response_chart(part, metric, title, f'response-{split}-{label}-{metric}', palette,
                                       object_pressure, manometer, split == 'well', pressure_horizons, level_band, gap_days, gis, gis_depth)
                part_wells = part.well.astype(str).unique()
                chart.events = sorted(events + annotation_events(data.get(DatasetKind.GIS_ANNOTATIONS), part_wells, f.date.min(), f.date.max())
                                      + krs_plan_events(data.get(DatasetKind.KRS_PLAN), part_wells, f.date.min(), f.date.max()),
                                      key=lambda e: pd.Timestamp(e.x))
                if lo is not None:
                    chart.x.minimum, chart.x.maximum = lo, hi      # один диапазон дат у всех графиков; вручную — окно «Формат»
                out.append(chart)
        return out

    # --- сохранённый вид: формат 5.8 (settings.panels.response) ---
    def save_state(self, params: dict[str, Any], data: Data) -> dict[str, Any]:
        sel = Selection(data, params)
        df = data.raw[RESPONSE]
        start = params['date_from'] or (df.date.min().strftime('%Y-%m-%d') if not df.empty else None)
        end = params['date_to'] or (df.date.max().strftime('%Y-%m-%d') if not df.empty else None)
        return {'wells': sel.wells, 'horizons': sel.horizons, 'working': params['working'],
                'dates': [d for d in (start, end) if d], 'view': params['view'], 'split': params['split']}

    def load_state(self, state: Mapping[str, Any]) -> dict[str, Any]:
        out = {k: state[k] for k in ('wells', 'horizons', 'view', 'split') if state.get(k) is not None}
        dates = list(state.get('dates') or [])
        if len(dates) == 2:
            out['date_from'], out['date_to'] = (pd.Timestamp(d).strftime('%Y-%m-%d') for d in dates)
        return out
