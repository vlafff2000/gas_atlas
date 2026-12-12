"""Сезонная диагностика по суточным объёмам выбранного фонда."""
from __future__ import annotations

import numpy as np
import pandas as pd

from atlas.engine.core.config import bounded_dates, ordered
from ..contract import Axis, Chart, Column, Data, HeatMap, ModuleSpec, Note, Option, Param, Result, Series, Stat, Table
from ._production import KINDS, PRODUCTION, ProductionBase, Selection, group_of

Q = 'тыс. м³/сут'
V = 'млн м³'
METRICS = {'volume': ('Объём', V), 'mean': ('Средний расход за дни с данными', Q),
           'coverage': ('Полнота данных', '%'), 'positive': ('Дни с расходом', '%')}


def season(frame, wells, period):
    """Одна величина на скважину и дату. Противоречивые дубли не суммируем."""
    part = bounded_dates(frame.loc[frame.period.eq(period), ['well', 'date', 'q']], period).copy()
    if part.empty:
        return None
    part['date'] = part.date.dt.normalize()
    part = part[part.well.isin(wells)]
    part = part[part.q.ge(0) & np.isfinite(part.q)]
    daily = part.groupby(['date', 'well'], observed=True).q.agg(['min', 'max'])
    conflict = daily['min'].ne(daily['max'])
    matrix = daily['min'].mask(conflict).unstack('well').reindex(columns=wells)
    return matrix, int(conflict.sum()), len(part) - len(daily)


def summarize(matrix, period, mapping):
    count = matrix.count()
    stats = pd.DataFrame({
        'period': period, 'group': [group_of(mapping, w) for w in matrix.columns],
        'days': count, 'coverage': count * 100 / len(matrix),
        'positive': matrix.gt(0).sum() * 100 / count.replace(0, np.nan),
        'volume': matrix.sum(min_count=1) / 1e6, 'mean': matrix.mean() / 1000,
        'peak': matrix.max() / 1000,
    }).rename_axis('well').reset_index()
    stats = stats.sort_values('volume', ascending=False, kind='stable')
    total = stats.volume.sum()
    stats['share'] = stats.volume * 100 / total if total else np.nan
    stats['cumulative'] = stats.share.cumsum().clip(upper=100)
    return stats


def pareto(stats, limit, period, mode):
    valid = stats.dropna(subset=['volume'])
    top = valid.head(limit)
    labels = ['№ ' + w for w in top.well]
    volumes, shares = top.volume.tolist(), top.cumulative.tolist()
    if len(valid) > limit:
        labels.append(f'Ещё {len(valid) - limit}')
        volumes.append(valid.volume.iloc[limit:].sum())
        shares.append(valid.cumulative.iloc[-1])
    series = [Series('Объём', labels, volumes, 'bar', color='#168990')]
    if sum(volumes) > 0:
        series.append(Series('Накопленная доля', labels, shares, 'line', markers=True, axis='y2', color='#e87332'))
    return Chart(f'pareto-{period}', f'{mode} · вклад скважин за {period}',
                 Axis('Скважина', scale='category', categories=labels), Axis('Объём', V, from_zero=True),
                 series, y2=Axis('Накопленная доля', '%', minimum=0, maximum=100) if len(series) > 1 else None)


def compare(result, matrices, threshold, mode):
    """Сравниваем равные отрезки и только попарно известные сутки по каждой скважине."""
    if len(matrices) < 2:
        return
    (first, a), (last, b) = matrices[-2:]
    n = min(len(a), len(b))
    a, b = [m.iloc[:n].reset_index(drop=True) for m in (a, b)]
    common = a.notna() & b.notna()
    coverage = common.mean() * 100
    x, y = [m.where(common).mean() / 1000 for m in (a, b)]
    rows = pd.DataFrame({'days': common.sum(), 'coverage': coverage, 'x': x, 'y': y,
                         'delta': y - x, 'pct': 100 * (y - x) / x.replace(0, np.nan)})
    rows = rows.rename_axis('well').reset_index().sort_values('delta')
    note = (f'Первые {n} суток от первой записи объекта в каждом сезоне. Сравниваются только совпадающие '
            f'по порядку сутки с данными в обоих сезонах. На графике полнота пар от {threshold} %. '
            'При нулевом исходном расходе относительное изменение не определено.')
    result.tables.append(Table('comparison', f'Сравнение {first} и {last}', rows, [
        Column('well', 'Скважина'), Column('days', 'Пар суток', '', 0, 'number'),
        Column('coverage', 'Полнота пар', '%', 1, 'number'), Column('x', first, Q, 3, 'number'),
        Column('y', last, Q, 3, 'number'), Column('delta', 'Изменение', Q, 3, 'number'),
        Column('pct', 'Изменение', '%', 1, 'number')], note=note))
    valid = rows[rows.coverage.ge(threshold)]
    if valid.empty:
        result.notes.append(Note('Для сравнения сезонов нет скважин с достаточной полнотой пар суток.'))
        return
    maximum = max(valid.x.max(), valid.y.max(), 0.001)
    series = [Series('Без изменения', [0, maximum], [0, maximum], 'line', dashed=True, color='#8498a7')]
    for label, subset, color in [('Рост', valid[valid.delta > 0], '#008e84'),
                                 ('Снижение', valid[valid.delta < 0], '#dc623b'),
                                 ('Совпадение', valid[valid.delta == 0], '#5271ce')]:
        if not subset.empty:
            series.append(Series(label, subset.x.tolist(), subset.y.tolist(), color=color,
                                 labels=[f'№ {r.well} · {r.days} пар суток · Δ {r.delta:+.3f} {Q}'
                                         for r in subset.itertuples()]))
    result.charts.append(Chart('paired', f'{mode} · средний расход за сопоставимые сутки',
                               Axis(first, Q, minimum=0, maximum=maximum * 1.05),
                               Axis(last, Q, minimum=0, maximum=maximum * 1.05), series, crosshair=True))


class ProductionLab(ProductionBase):
    spec = ModuleSpec(
        id='production_lab', title='Диагностика фонда', group='Эксплуатация', order=19,
        description='Сравнение сезонов, обеспеченность расхода и вклад скважин в объём выбранного фонда.',
        needs=(PRODUCTION,),
        params=(
            Param('kind', 'Режим', 'choice', default='withdrawal', options=KINDS),
            Param('groups', 'Группы', 'multi', default=[], dynamic=True, auto='all', empty='ничего'),
            Param('wells', 'Скважины', 'multi', default=[], dynamic=True, depends=('groups',), auto='all',
                  empty='ничего', prefix='№ '),
            Param('periods', 'Сезоны', 'multi', default=[], dynamic=True, depends=('kind',), auto='last:3', empty='ничего'),
            Param('metric', 'Тепловая карта', 'choice', default='volume',
                  options=tuple(Option(k, v[0]) for k, v in METRICS.items())),
            Param('limit', 'Скважин на графике', 'integer', default=15, minimum=1, maximum=50,
                  help='На карте лидеры по сумме объёмов, на диаграмме вклада — за сезон. В таблицах весь выбор.'),
            Param('pairs', 'Минимум пар суток', 'integer', default=80, minimum=1, maximum=100, unit='%',
                  help='На кроссплоте двух последних выбранных сезонов сравниваются одинаковые по порядку дни с данными в обоих сезонах.'),
            Param('coverage', 'Минимум данных за сутки', 'integer', default=100, minimum=1, maximum=100,
                  unit='%', help='Порог для кривой обеспеченности. Сумма по имеющимся записям без досчёта пропусков.'),
        ))

    def run(self, data: Data, params: dict) -> Result:
        sel = Selection(data, params)
        wells = sel.wells()
        if not wells or not sel.periods:
            return self.nothing_selected(Result())
        mode = 'Отбор' if sel.kind == 'withdrawal' else 'Закачка'
        frame = sel.df.loc[sel.df.kind.eq(sel.kind) & sel.df.period.isin(sel.periods)]
        # Границы известного периода определяем по объекту до отбора скважин.
        whole = sel.whole.loc[sel.whole.kind.eq(sel.kind) & sel.whole.period.isin(sel.periods)]
        periods = ordered(sel.periods)
        stats, days, curves, charts = [], [], [], []
        matrices = []
        conflicts = duplicates = 0
        limit = params['limit']
        result = Result()
        for period in periods:
            part = season(frame, wells, period)
            if part is None:
                continue
            matrix, bad, extra = part
            conflicts += bad
            duplicates += extra
            dates = bounded_dates(whole[whole.period.eq(period)], period).date
            calendar = pd.date_range(dates.min().normalize(), dates.max().normalize())
            matrix = matrix.reindex(calendar)
            if period in periods[-2:]:
                matrices.append((period, matrix))
            summary = summarize(matrix, period, sel.mapping)
            stats.append(summary)
            if summary.volume.notna().any():
                charts.append(pareto(summary, limit, period, mode))
            coverage = matrix.count(axis=1) * 100 / len(wells)
            q = matrix.sum(axis=1, min_count=1) / 1000
            valid = q[coverage.ge(params['coverage'])].sort_values(ascending=False, kind='stable')
            rank = valid.rank(method='max', ascending=False, pct=True) * 100
            days.append(pd.DataFrame({'period': period, 'date': calendar, 'coverage': coverage, 'q': q,
                                      'rank': rank.reindex(calendar)}))
            if len(valid):
                curves.append(Series(period, rank.tolist(), valid.tolist(), 'line', markers=len(valid) < 15 or valid.nunique() == 1,
                                     labels=valid.index.strftime('%d.%m.%Y').tolist()))
            else:
                result.notes.append(Note(f'{period} · ни одни сутки не прошли порог полноты данных.', 'warning'))
        if not stats:
            return Result(notes=[Note('Нет дат за выбранные периоды.')])
        summary, daily = pd.concat(stats, ignore_index=True), pd.concat(days, ignore_index=True)
        if duplicates:
            result.notes.append(Note(f'Лишних записей за одни сутки: {duplicates}. Совпадающие учтены один раз. '
                                     f'Скважино-суток с конфликтом исключено: {conflicts}.', 'warning'))
        if summary.volume.isna().all():
            result.notes.append(Note('Нет достоверных расходов для выбранных скважин.', 'warning'))
        else:
            metric = params['metric']
            label, unit = METRICS[metric]
            leaders = summary.groupby('well').volume.sum(min_count=1).dropna().nlargest(limit).index
            grid = summary.pivot(index='well', columns='period', values=metric).reindex(index=leaders, columns=periods)
            values = [[float(v) if pd.notna(v) else None for v in row] for row in grid.to_numpy()]
            texts = [['' if v is None else f'{v:.1f}'.replace('.', ',') for v in row] for row in values]
            heat = HeatMap(['№ ' + w for w in leaders], periods, values, texts, unit, 100 if unit == '%' else None)
            result.charts.append(Chart('season-matrix', f'{mode} · {label.lower()}, {unit}', Axis('Сезон'), Axis('Скважина'), heat=heat))
        if curves:
            result.charts.append(Chart('duration', f'{mode} · обеспеченность расхода',
                                       Axis('Доля суток с расходом не ниже указанного', '%', minimum=0, maximum=100),
                                       Axis('Суммарный расход', Q, from_zero=True), curves, crosshair=True))
        compare(result, matrices, params['pairs'], mode)
        result.charts.extend(charts)
        result.summary = [Stat('Скважин с данными', f'{summary.dropna(subset=["volume"]).well.nunique()} из {len(wells)}'),
                          Stat('Объём по записям, млн м³', f'{summary.volume.sum():.3f}'.replace('.', ',') if summary.volume.notna().any() else '—'),
                          Stat('Суток на кривых', f'{daily["rank"].count()} из {len(daily)}'),
                          Stat('Неполных суток', str(daily.coverage.lt(100).sum()))]
        result.notes.append(Note('Период ограничен первой и последней датой в данных объекта. Нули учтены, пропуски не заполнены. '
                                 'Пороги отбирают сутки для кривой обеспеченности и скважины для сравнения сезонов. При неполном покрытии объёмы и доли могут быть занижены.'))
        result.tables[0:0] = [
            Table('contribution', 'Вклад скважин', summary, [
                Column('period', 'Сезон'), Column('group', 'Группа'), Column('well', 'Скважина'),
                Column('days', 'Суток с данными', '', 0, 'number'), Column('coverage', 'Полнота', '%', 1, 'number'),
                Column('positive', 'Дни с расходом среди известных', '%', 1, 'number'),
                Column('volume', 'Объём', V, 3, 'number'), Column('mean', 'Средний расход', Q, 3, 'number'),
                Column('peak', 'Максимум', Q, 3, 'number'), Column('share', 'Доля', '%', 2, 'number'),
                Column('cumulative', 'Накопленная доля', '%', 2, 'number')]),
            Table('calendar', 'Контроль по суткам', daily, [
                Column('period', 'Сезон'), Column('date', 'Дата', kind='date'), Column('coverage', 'Полнота', '%', 1, 'number'),
                Column('q', 'Расход по записям', Q, 3, 'number'), Column('rank', 'Позиция на кривой', '%', 2, 'number')],
                collapsed=True)]
        return result
