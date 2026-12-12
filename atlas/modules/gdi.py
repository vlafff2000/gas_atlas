"""ГДИ: индикаторные диаграммы, коэффициенты, сравнения, выбросы, ручной фильтр точек.

Математика не переписана: подбор a, b, R², Qсв, сравнения и подсказки выбросов — ``atlas.engine.modules.gdi`` из 5.8.
Здесь только выбор данных и представление. Полный перечень функций раздела — docs/parity/gdi.md.
"""
from __future__ import annotations

from typing import Any, Mapping
from hashlib import sha256
import json

import numpy as np
import pandas as pd

from atlas.engine.core.config import COLORS, natural_key
from atlas.engine.modules.charts import KRS_PAIR, pair_role
from atlas.engine.modules import gdi as legacy
from atlas.engine.modules import well_analysis

from ..contract import (Axis, Chart, Column, Data, Module, ModuleSpec, Note, Option, Param, Result, Series, Source,
                        Stat, Table, TableAction)
from ..domain import UNITS, DatasetKind

GDI = DatasetKind.GDI
CURVE_POINTS = 80
SYMBOLS = ('circle', 'square', 'diamond', 'triangle')
SUSPECT_COLOR = '#ff1744'           # сомнительные точки в режиме поиска выбросов: яркий красный
CONFIRMED_KEY = 'gdi_confirmed_points'   # настройка проекта: точки, которые инженер подтвердил двойным щелчком
EXCLUDED_COLOR = '#969da5'

QUALITY_NOTE = ('Qmax наблюд. — максимальный измеренный расход. Qсв — формальная экстраполяция при Рзаб = 0 '
                'в принятой системе давлений, не допустимый режим эксплуатации. Он не выводится без Рпл или при плохом '
                'качестве подбора. Две точки не дают независимой проверки качества модели.')
COMPARISON_NOTE = ('Сравнение по точкам выполняется в общем диапазоне расходов при совпадающем методе и номере '
                   'исследования. Порог изменения ΔP² — 10 %. Причины изменения по этим данным автоматически не устанавливаются.')
OUTLIER_NOTE = ('Кривая по остальным точкам сравнивается с проверяемой точкой. Это рекомендация для проверки инженером; '
                'исключение применяется только после вашего подтверждения.')
PRODUCTIVITY_NOTE = ('Для каждого исследования берутся коэффициенты a и b (БД или расчет, как в таблице выше) и считается расход Q '
                     'при одном опорном ΔP² — наибольшем, достигнутом во всех исследованиях скважины, поэтому без экстраполяции. '
                     'Рост Q при том же ΔP² означает рост продуктивности. Метод, номер исследования и число точек не требуются: '
                     'нужны только давления и расходы, достаточно двух разных расходов на исследование.')
SECTION_PERIOD = 'Период сравнения'
VERDICT_UP, VERDICT_SAME, VERDICT_DOWN, VERDICT_FEW = 'Улучшение', 'Без изменений', 'Ухудшение', 'Недостаточно надёжных'
VERDICT_ORDER = (VERDICT_UP, VERDICT_SAME, VERDICT_DOWN, VERDICT_FEW)
GROUPS_NOTE = ('Справка по надёжным исследованиям: R² не ниже порога, не менее трёх разных расходов, a и b не отрицательны. '
               'Сравниваются первое и последнее надёжное исследование скважины в выбранном периоде при одном опорном ΔP². '
               'Список скважин — по порогу изменения из раздела «Период сравнения». Причины изменения здесь не устанавливаются.')
FILTER_NOTE = 'Отметьте «Исключить» и примените изменения. Исходные значения сохраняются; снятый флажок восстанавливает точку.'


def select(df: pd.DataFrame, wells: list[str], seasons: list[str], last_n: int) -> pd.DataFrame:
    """То же, что ``legacy.select_studies``, но пустой список скважин означает «все»."""
    d = legacy.prepare(df[df.well.isin(wells)] if wells else df)
    if seasons:
        d = d[d.season.isin(seasons)]
    if last_n:
        # Последние N дат по скважине; разные методы и исследования этих дат остаются раздельными.
        chosen = d[['well', 'date']].drop_duplicates().sort_values('date').groupby('well').tail(last_n)
        d = d.merge(chosen, on=['well', 'date'], how='inner')
    return d


def comparison_hints(chosen: pd.DataFrame, no_pairs: bool, no_triples: bool, last_n: int, by_seasons: bool) -> list[Note]:
    """Почему таблицы сравнения пусты. Сравниваются только даты с одним и тем же методом и номером исследования."""
    if not (no_pairs or no_triples):
        return []
    d = legacy.prepare(chosen)
    longest = d.groupby(['well', 'method', 'study'], dropna=False).date.nunique()
    dates = d.groupby('well').date.nunique()
    notes = []
    if no_pairs:
        if dates.max() < 2:
            hint = []
            if last_n and last_n < 2:
                hint.append('«Последние даты исследований» не меньше 2')
            if by_seasons:
                hint.append('снимите или расширьте выбор сезонов')
            notes.append(Note('Сравнивать не с чем: по каждой скважине выбрана одна дата исследования. '
                              + (f'Выберите {" и ".join(hint)}.' if hint else 'В данных нет более ранних исследований.'),
                              'warning'))
        else:
            split = int(((dates >= 2) & (longest.groupby('well').max() < 2)).sum())
            notes.append(Note('Сравнение с предыдущим исследованием пусто: даты скважины различаются методом или номером '
                              f'исследования (скважин: {split}), а сравниваются только исследования с совпадающими методом и номером. '
                              'Проверьте колонки «Метод» и «Исследование» в исходном файле.', 'warning'))
    if no_triples and not no_pairs:
        why = 'выбрано меньше трех дат' if last_n and last_n < 3 else 'нужно не менее трех дат с одним методом и номером исследования'
        notes.append(Note(f'Динамика трех последних исследований пуста: {why}.'))
    elif no_triples and dates.max() >= 3:
        notes.append(Note('Динамика трех последних исследований пуста: нужно не менее трех дат с одним методом и номером исследования.'))
    return notes


def study_label(date, method: str = '', study: str = '') -> str:
    label = pd.Timestamp(date).strftime('%d.%m.%Y')
    for part in (method, study):
        if part:
            label += f', {part}'
    return label


def study_key(key):
    """Единый ключ карточки и перехода из сводной проверки, включая исследования одной даты."""
    well, date, method, study = key
    digest = sha256(json.dumps([str(v) for v in key], ensure_ascii=False).encode()).hexdigest()[:16]
    return f'№ {well} · {study_label(date, method, study)} [{digest}]'


def well_key(well) -> tuple:
    return tuple((0, p, '') if isinstance(p, int) else (1, 0, p) for p in natural_key(well))


def natural_order(table: pd.DataFrame, by=('date', 'method', 'study'), ascending=True) -> pd.DataFrame:
    """Скважины в естественном порядке (31, 45, 132), внутри — по ``by``."""
    if table.empty:
        return table.reset_index(drop=True)
    by = [c for c in by if c in table]
    return (table.assign(_k=table.well.map(well_key))
            .sort_values(['_k', *by], ascending=[True, *[ascending] * len(by)], kind='stable')
            .drop(columns='_k').reset_index(drop=True))


def coefficient_columns() -> list[Column]:
    q, p = UNITS['q_gdi'], UNITS['pressure']
    return [
        Column('well', 'Скважина'), Column('date', 'Дата', kind='date'),
        Column('method', 'Метод'), Column('study', 'Исследование'),
        Column('a', 'a', decimals=5, kind='number'), Column('b', 'b', decimals=7, kind='number'),
        Column('r2', 'R²', decimals=4, kind='number'), Column('source', 'Выбрано'),
        Column('a_calc', 'a расчет', decimals=5, kind='number'), Column('b_calc', 'b расчет', decimals=7, kind='number'),
        Column('r2_calc', 'R² расчет', decimals=4, kind='number'),
        Column('a_db', 'a БД', decimals=5, kind='number'), Column('b_db', 'b БД', decimals=7, kind='number'),
        Column('r2_db', 'R² БД', decimals=4, kind='number'),
        Column('points', 'Всего точек', kind='number'), Column('fit_points', 'Точек подбора', kind='number'),
        Column('q_observed', 'Qmax наблюд.', q, 1, 'number'), Column('q_free', 'Qсв при Рзаб=0', q, 1, 'number'),
        Column('p_res', 'Рпл', p, 2, 'number'), Column('note', 'Замечания'),
    ]


BY_COEF_SUFFIX = 'по коэффициентам'
BY_COEF_TIP = 'По коэффициентам интерпретатора, без замеров давлений'
DEFAULT_WELLS = 5          # сколько скважин показывать, если не выбрана ни одна


NO_SEASON = 'без сезона'


def in_period(frame: pd.DataFrame, params) -> pd.DataFrame:
    """Исследования внутри «Период с — по». Пустые границы — без ограничения."""
    d = frame
    if params.get('date_from'):
        d = d[d.date >= pd.Timestamp(params['date_from'])]
    if params.get('date_to'):
        d = d[d.date <= pd.Timestamp(params['date_to'])]
    return d


def _productivity_rows(part: pd.DataFrame, studies: pd.DataFrame, threshold: float) -> pd.DataFrame:
    """Строки динамики: опорный ΔP² общий для скважины, расход при нем, изменения к предыдущему и первому исследованию."""
    valid = part[part.q.gt(0) & part.dp2.gt(0) & np.isfinite(part.q) & np.isfinite(part.dp2)]
    top = valid.groupby(legacy.KEYS, dropna=False).dp2.max().rename('dp2_max').reset_index()
    reliable = well_analysis.gdi_history(part, threshold)[legacy.KEYS + ['reliable']] if not part.empty else None
    t = studies.merge(top, on=legacy.KEYS, how='left')
    if reliable is not None and len(reliable):
        t = t.merge(reliable, on=legacy.KEYS, how='left')
    t['reliable'] = t.get('reliable', pd.Series(False, index=t.index)).fillna(False).astype(bool)
    t['by_coef'] = t.get('by_coef', pd.Series(False, index=t.index)).fillna(False).astype(bool)
    t['fit'] = t.a.notna() & t.b.notna()
    rows = []
    for well in sorted(t.well.unique(), key=well_key):
        g = t[t.well.eq(well)].sort_values(['date', 'method', 'study'], kind='stable')
        usable = g[g.fit & g.dp2_max.notna()]
        ref = float(usable.dp2_max.min()) if len(usable) else None
        first = previous = None
        for r in g.itertuples(index=False):
            q = legacy.free_flow(r.a, r.b, np.sqrt(ref)) if ref and r.fit else None
            change_prev = (q / previous - 1) * 100 if q is not None and previous else None
            change_first = (q / first - 1) * 100 if q is not None and first else None
            if q is not None:
                previous = q
                first = q if first is None else first
            rows.append({'well': well, 'date': r.date, 'method': r.method, 'study': r.study, 'ref': ref, 'q_ref': q,
                         'to_previous': change_prev, 'to_first': change_first, 'source': r.source,
                         'reliable': 'да' if r.reliable else 'нет', 'by_coef': 'да' if r.by_coef else '',
                         'mode': 'нет коэффициентов' if not r.fit else ''})
    return pd.DataFrame(rows, columns=['well', 'date', 'method', 'study', 'ref', 'q_ref', 'to_previous', 'to_first', 'source',
                                       'reliable', 'by_coef', 'mode'])


def _verdicts(rows: pd.DataFrame, wells: list[str], limit: float, season) -> list[dict]:
    """Вердикт по каждой скважине: первое и последнее надёжное исследование с расходом при опорном ΔP²."""
    ok = rows[rows.reliable.eq('да') & rows.q_ref.notna()]
    out = []
    for well in wells:
        g = ok[ok.well.eq(well)]
        item = {'well': well, 'season': season, 'verdict': VERDICT_FEW, 'change': np.nan}
        if len(g) >= 2 and g.q_ref.iloc[0]:
            change = (g.q_ref.iloc[-1] / g.q_ref.iloc[0] - 1) * 100
            item['change'] = change
            item['verdict'] = VERDICT_UP if change > limit else VERDICT_DOWN if change < -limit else VERDICT_SAME
        out.append(item)
    return out


def _groups_table(verdicts: list[dict], by_season: bool) -> pd.DataFrame:
    """Разбивка скважин по группам (и по сезонам, если они выбраны отдельно): список номеров через запятую."""
    if not verdicts:
        return pd.DataFrame(columns=['season', 'verdict', 'count', 'wells'])
    frame = pd.DataFrame(verdicts)
    rows = []
    for season, g in frame.groupby('season', sort=False, dropna=False):
        for verdict in VERDICT_ORDER:
            wells = [w for w in g[g.verdict.eq(verdict)].well]
            if not wells:
                continue
            row = {'verdict': verdict, 'count': len(wells), 'wells': ', '.join(sorted(wells, key=well_key))}
            if by_season:
                row['season'] = season
            rows.append(row)
    return pd.DataFrame(rows)


class GdiModule(Module):
    history_action = 'Расчет ГДИ'
    spec = ModuleSpec(
        id='gdi',
        title='Газодинамические исследования',
        group='Исследования скважин',
        description='ΔP² = Рпл² − Рзаб² = aQ + bQ². Коэффициенты БД и расчетные значения доступны для сравнения.',
        needs=(GDI,),
        order=30,
        save_label='Сохранить расчет в историю',
        params=(
            Param('wells', 'Скважины', 'multi', default=[], source=Source(GDI, 'well'), section='Выбор данных',
                  empty='первые 5', wells_picker=True, help='Не выбрано ничего — показаны первые пять скважин по номеру: график на каждую '
                  'скважину тяжёлый, сотни графиков браузер не показывает быстро. Выберите нужные скважины в списке.'),
            Param('last_n', 'Последние даты исследований', 'choice', default=3, section='Выбор данных',
                  options=(Option(1, '1'), Option(2, '2'), Option(3, '3'), Option(0, 'Все'))),
            Param('seasons', 'Сезоны из исходного файла', 'multi', default=[], source=Source(GDI, 'season'),
                  section='Выбор данных'),
            Param('season_wells', 'Только скважины с исследованиями в сезоне', 'boolean', default=False,
                  section='Выбор данных',
                  help='Сезон задает только состав скважин: берутся скважины, исследованные в выбранных сезонах, и по каждой '
                       'последние исследования по всем датам, включая свежайшее вне сезона. Работает, когда выбран хотя бы один сезон.'),
            Param('threshold', 'Порог R²', 'number', default=0.95, minimum=0.0, maximum=1.0, step=0.01,
                  setting='r2_threshold', section='Выбор данных',
                  help='Общая настройка проекта: действует во всех разделах и в версии 5.8. Исследование с R² ниже порога '
                       'помечается как низкого качества, Qсв для него не определяется.',
                  formula='R² = 1 − Σ(ΔP² − aQ − bQ²)² / Σ(ΔP² − среднее ΔP²)²',
                  example='R² = 0,97 при пороге 0,95 — подбор принят; R² = 0,91 — исследование помечено «низкое качество».'),
            Param('period', 'Сравнивать', 'choice', default='together', section=SECTION_PERIOD, options=(
                Option('together', 'Все даты вместе'), Option('season', 'Отдельно по каждому сезону')),
                  help='«Отдельно по сезонам»: первое и последнее надёжное исследование ищутся внутри каждого сезона, и каждый '
                       'сезон получает свою справку. Так ремонт летом и замер осенью оцениваются самостоятельно. «Все даты вместе» — '
                       'одна оценка за весь выбранный период.'),
            Param('date_from', 'Период с', 'date', default=None, section=SECTION_PERIOD,
                  help='Пусто — с первого исследования. Задает период, относительно которого смотрим изменение.'),
            Param('date_to', 'по', 'date', default=None, section=SECTION_PERIOD, help='Пусто — до последнего исследования.'),
            Param('change_threshold', 'Порог изменения', 'number', default=1.0, minimum=0, maximum=50, step=0.5, unit='%',
                  section=SECTION_PERIOD,
                  help='Изменение расхода при опорном ΔP² меньше порога — «без изменений». Значение 1 % совпадает с прежней '
                       'сводкой раздела; при погрешности давлений порог стоит поднять.',
                  formula='изменение = (Q последнего надёжного − Q первого надёжного) / Q первого × 100%',
                  example='Q было 180, стало 153: −15% — при пороге 5% это «Ухудшение».'),
            Param('orientation', 'Оси', 'choice', default='standard', section='Вид', options=(
                Option('standard', 'X = Q, Y = ΔP²'), Option('swapped', 'X = ΔP², Y = Q'),
                Option('linear', 'X = Q, Y = ΔP²/Q')),
                  help='«X = Q, Y = ΔP²/Q» — линейная форма уравнения притока: ΔP²/Q = a + b·Q. По прямой видны коэффициенты: '
                       'a — отрезок на оси Y, b — наклон. Линии — подсказка по расчёту и БД; лишние точки исключает инженер.'),
            Param('curves', 'Расчетные кривые', 'boolean', default=True, section='Вид'),
            Param('db_curves', 'Кривые по коэффициентам БД', 'boolean', default=True, section='Вид'),
            Param('crosshair', 'Перекрестная линейка', 'boolean', default=True, section='Вид'),
            Param('show_excluded', 'Показывать исключенные точки', 'boolean', default=True, section='Вид'),
            Param('stability', 'Проверить устойчивость по ступеням', 'boolean', default=False, section='Проверка точек',
                  help='Пересчитывает кривую без каждой группы близких расходов. В рейтинг входят только внутренние ступени.'),
            Param('stability_pct', 'Допуск прогноза', 'number', default=10, minimum=1, maximum=50, unit='%',
                  section='Проверка точек', show_if={'stability': True}),
            Param('outliers', 'Искать возможные выбросы', 'boolean', default=False, section='Проверка точек'),
            Param('outlier_threshold', 'Порог отклонения', 'number', default=15, minimum=5, maximum=100, step=5,
                  unit='%', section='Проверка точек',
                  help='Точка предлагается к исключению, только если отклонение не меньше порога и втрое больше обычного '
                       'разброса остальных точек. Решение — за инженером: ничего не исключается само.',
                  formula='отклонение = |ΔP² точки − (aQ + bQ²)| / (aQ + bQ²) × 100%, где a и b подобраны по остальным точкам',
                  example='Точка ΔP² = 600 при расчётном 500 по остальным точкам: отклонение 20% — при пороге 15% будет предложена.'),
        ),
    )

    # --- расчёт ---
    def run(self, data: Data, params: dict[str, Any]) -> Result:
        wells, seasons, n = params['wells'], params['seasons'], int(params['last_n'])
        result = Result()
        source = in_period(data[GDI], params)
        known = sorted(source.well.astype(str).unique(), key=well_key)
        if seasons and params['season_wells']:
            wells = self.season_wells(source, wells, seasons, n, result)
            seasons = []
        elif not wells:
            wells = known[:DEFAULT_WELLS]
            if len(known) > DEFAULT_WELLS:
                result.notes.append(Note(f'Скважины не выбраны: показаны первые {DEFAULT_WELLS} из {len(known)} по номеру. '
                                         'Выберите нужные скважины в списке «Скважины».'))
        # Пустой список скважин в select означает «все», поэтому без скважин выборка пуста.
        chosen = select(source, wells, seasons, n) if wells else source.iloc[:0]
        original = select(in_period(data.raw[GDI], params), wells, seasons, n) if wells else data.raw[GDI].iloc[:0]
        if chosen.empty:
            result.notes.append(Note('Под выбранные условия не попало ни одного исследования. Выберите скважины с данными.',
                                     'warning'))
        else:
            table = natural_order(legacy.analyze(chosen, params['threshold']))
            suspicious = self.suspicious(chosen, params, data)
            suspect_ids = frozenset(suspicious['id'].astype(str)) if not suspicious.empty else frozenset()
            for well in sorted(chosen.well.unique(), key=well_key):
                result.charts.append(self.chart(chosen[chosen.well.eq(well)], table[table.well.eq(well)],
                                                original[original.well.eq(well)], well, params, suspect_ids))
            result.tables.append(Table('studies', 'Коэффициенты и качество', table, coefficient_columns(),
                                       note=QUALITY_NOTE))
            weak = int((table.r2.isna() | (table.r2 < params['threshold'])).sum())
            excluded = int(original['_point_id'].isin(data.excluded).sum()) if '_point_id' in original else 0
            result.summary = [
                Stat('Скважин', str(chosen.well.nunique())), Stat('Исследований', str(len(table))),
                Stat('Точек', str(len(chosen))),
                Stat('Период', f'{chosen.date.min():%d.%m.%Y} – {chosen.date.max():%d.%m.%Y}'),
                Stat(f'R² ниже {params["threshold"]:g}', str(weak), 'Или без подбора коэффициентов'),
                Stat('Исключено точек', str(excluded), 'В выбранных исследованиях')]
            if weak:
                result.notes.append(Note(f'Исследований с R² ниже {params["threshold"]:g} или без подбора: '
                                         f'{weak} из {len(table)}.', 'warning'))
            self.productivity(result, chosen, table, params)
            self.comparisons(result, chosen, int(params['last_n']), bool(params['seasons']))
            if params.get('stability'):
                from ._research_stability import screen
                screen(result, chosen, params['stability_pct'])
            if params['outliers']:
                self.outliers(result, suspicious)
        if not original.empty:
            result.tables.append(self.point_table(original, data.excluded))
        return result

    @staticmethod
    def season_wells(frame: pd.DataFrame, wells: list[str], seasons: list[str], n: int, result: Result) -> list[str]:
        """Скважины с исследованием в выбранных сезонах (среди выбранных, если они заданы). Исследования по ним берутся
        по датам без фильтра по сезону, поэтому «последние N» могут выйти за пределы сезона."""
        d = legacy.prepare(frame)
        in_season = sorted(d.loc[d.season.isin(seasons), 'well'].astype(str).unique(), key=well_key)
        picked = [w for w in wells if w in in_season] if wells else in_season
        label = ', '.join(seasons)
        if picked:
            result.notes.append(Note(f'Сезон {label}: скважин с исследованиями {len(in_season)}, в выборке {len(picked)}. '
                                     f'По каждой взяты последние {n or "все"} исследований по всем датам, включая вне сезона.'))
        else:
            result.notes.append(Note(f'В сезоне {label} нет исследований по выбранным скважинам. '
                                     'Снимите «Только скважины с исследованиями в сезоне» или выберите другой сезон.', 'warning'))
        return picked

    @staticmethod
    def productivity(result: Result, chosen: pd.DataFrame, studies: pd.DataFrame, params) -> None:
        """Динамика продуктивности по зависимостям ΔP² = aQ + bQ² всех выбранных исследований скважины.

        Метод и номер исследования не нужны: исследования идут по датам. Без числа точек и общего диапазона —
        сравнивается расход при одном опорном ΔP² (наибольшем, достигнутом во всех исследованиях скважины).
        Справка (вердикты) считается только по надёжным исследованиям, отдельно по каждому периоду сравнения.
        """
        d = legacy.prepare(chosen)
        d['season'] = d.season.replace('', NO_SEASON)
        keys = d[legacy.KEYS + ['season']].drop_duplicates(legacy.KEYS)
        studies = studies.merge(keys, on=legacy.KEYS, how='left')
        by_season = params['period'] == 'season'
        periods = [(s, d[d.season.eq(s)], studies[studies.season.eq(s)]) for s in sorted(d.season.unique())] \
            if by_season else [(None, d, studies)]
        threshold, limit = params['threshold'], float(params['change_threshold'])
        rows, verdicts = [], []
        for season, part, part_studies in periods:
            found = _productivity_rows(part, part_studies, threshold)
            found['season'] = season
            rows.append(found)
            verdicts.extend(_verdicts(found, sorted(part_studies.well.unique(), key=well_key), limit, season))
        table = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()
        columns = [Column('well', 'Скважина'), Column('date', 'Дата', kind='date'),
                   Column('method', 'Метод'), Column('study', 'Исследование')]
        if by_season:
            columns.append(Column('season', 'Сезон'))
        columns += [
            Column('reliable', 'Надёжное'), Column('by_coef', 'По коэффициентам (без замеров)'),
            Column('ref', 'Опорный ΔP²', UNITS['dp2'], 1, 'number'),
            Column('q_ref', 'Q при опорном ΔP²', UNITS['q_gdi'], 1, 'number'),
            Column('to_previous', 'К предыдущему', '%', 1, 'number'), Column('to_first', 'К первому', '%', 1, 'number'),
            Column('source', 'Коэффициенты'), Column('mode', 'Замечание')]
        result.tables.append(Table('productivity', 'Динамика продуктивности по исследованиям', table, columns,
                                   note=PRODUCTIVITY_NOTE))
        groups = _groups_table(verdicts, by_season)
        result.tables.append(Table('groups', 'Справка: улучшение, без изменений, ухудшение', groups, [
            *([Column('season', 'Сезон')] if by_season else []),
            Column('verdict', 'Группа'), Column('count', 'Скважин', kind='number', decimals=0),
            Column('wells', 'Скважины')], note=GROUPS_NOTE))
        counts = pd.Series([v['verdict'] for v in verdicts], dtype=object).value_counts()
        if verdicts:
            scope = 'Скважин в каждом сезоне отдельно' if by_season else 'Скважин'
            result.summary += [
                Stat('Улучшение продуктивности', str(int(counts.get(VERDICT_UP, 0))), f'{scope}: надёжное исследование выше первого'),
                Stat('Ухудшение продуктивности', str(int(counts.get(VERDICT_DOWN, 0))), f'{scope}: надёжное исследование ниже первого')]

    @staticmethod
    def comparisons(result: Result, chosen: pd.DataFrame, last_n: int = 0, by_seasons: bool = False) -> None:
        compare = legacy.comparisons(chosen)
        compare = natural_order(compare.rename(columns={'Скважина': 'well'}), by=('Метод', 'Исследование'))
        if compare.empty:
            compare = pd.DataFrame(columns=['well', 'Метод', 'Исследование', 'Новое', 'Предыдущее',
                                            'Изменение ΔP², %', 'Результат'])
        result.tables.append(Table('comparison', 'Сравнение с предыдущим исследованием', compare, [
            Column('well', 'Скважина'), Column('Метод', 'Метод'), Column('Исследование', 'Исследование'),
            Column('Новое', 'Новое', kind='date'), Column('Предыдущее', 'Предыдущее', kind='date'),
            Column('Изменение ΔP², %', 'Изменение ΔP²', '%', 1, 'number'), Column('Результат', 'Результат'),
        ], note=COMPARISON_NOTE))
        three = legacy.compare_three(chosen)
        three = natural_order(three.rename(columns={'Скважина': 'well'}), by=('Метод', 'Исследование'))
        names = ['Метод', 'Исследование', 'Раннее', 'Среднее', 'Последнее', 'Последнее / среднее',
                 'Среднее / раннее', 'Последнее / раннее', 'Динамика']
        if three.empty:
            three = pd.DataFrame(columns=['well', *names])
        result.tables.append(Table('compare_three', 'Динамика трех последних исследований', three, [
            Column('well', 'Скважина'),
            *(Column(c, c, kind='date' if c in ('Раннее', 'Среднее', 'Последнее') else 'text') for c in names)],
            collapsed=not three.empty))
        if not compare.empty:
            counts = compare['Результат'].value_counts()
            result.summary += [Stat('Улучшение ΔP²', str(int(counts.get('Улучшение', 0))), 'Сравнение с предыдущим исследованием'),
                               Stat('Ухудшение ΔP²', str(int(counts.get('Ухудшение', 0))), 'Рост ΔP² более чем на 10 %')]
        result.notes += comparison_hints(chosen, compare.empty, three.empty, last_n, by_seasons)

    @staticmethod
    def suspicious(chosen: pd.DataFrame, params, data: Data) -> pd.DataFrame:
        """Подсказки выбросов без точек, которые инженер подтвердил (двойной щелчок): они остаются в расчётах."""
        if not params['outliers']:
            return pd.DataFrame()
        found = legacy.outlier_suggestions(chosen, params['outlier_threshold'])
        if found.empty:
            return found
        confirmed = {str(i) for i in (data.settings.get(CONFIRMED_KEY) or [])}
        return found[~found['id'].astype(str).isin(confirmed)]

    @staticmethod
    def outliers(result: Result, found: pd.DataFrame) -> None:
        if found.empty:
            result.notes.append(Note('Точек, соответствующих критериям подсказки выбросов, не найдено или все подтверждены.'))
            return
        found = natural_order(found, by=('date', 'q'))
        result.tables.append(Table('outliers', 'Подсказки выбросов', found, [
            Column('well', 'Скважина'), Column('date', 'Дата', kind='date'),
            Column('method', 'Метод'), Column('study', 'Исследование'),
            Column('q', 'Q', UNITS['q_gdi'], 3, 'number'), Column('dp2', 'ΔP²', decimals=3, kind='number'),
            Column('expected_dp2', 'ΔP² по остальным точкам', decimals=3, kind='number'),
            Column('deviation_percent', 'Отклонение', '%', 1, 'number'),
            Column('r2_without_point', 'R² без точки', decimals=4, kind='number'),
        ], note=OUTLIER_NOTE, action=TableAction('exclude', GDI, 'id', 'Исключить подтвержденные точки',
                                                  reason='Подсказка выброса подтверждена инженером',
                                                  reason_editable=False)))

    @staticmethod
    def point_table(original: pd.DataFrame, excluded: Mapping[str, dict]) -> Table:
        """Как ручной фильтр 5.8: новые даты сверху, внутри даты — скважины по порядку."""
        d = original.assign(_excluded=original['_point_id'].isin(excluded),
                            _reason=original['_point_id'].map(lambda i: (excluded.get(i) or {}).get('reason', '')),
                            _k=original.well.map(well_key))
        d = d.sort_values(['date', '_k'], ascending=[False, True], kind='stable').drop(columns='_k').reset_index(drop=True)
        columns = [Column('well', 'Скважина'), Column('date', 'Дата', kind='date'), Column('method', 'Метод'),
                   Column('study', 'Исследование'), Column('q', 'Q', UNITS['q_gdi'], 3, 'number'),
                   Column('dp2', 'ΔP²', decimals=3, kind='number')]
        for key, label, unit, decimals, kind in (('p_res', 'Рпл', UNITS['pressure'], 2, 'number'),
                                                 ('p_bh', 'Рзаб', UNITS['pressure'], 2, 'number'),
                                                 ('file', 'Файл', '', None, 'text'), ('sheet', 'Лист', '', None, 'text'),
                                                 ('_row', 'Строка', '', None, 'number')):
            if key in d:
                columns.append(Column(key, label, unit, decimals, kind))
        columns.append(Column('_reason', 'Причина исключения'))
        return Table('points', 'Ручной фильтр точек', d, columns, note=FILTER_NOTE, collapsed=True,
                     action=TableAction('exclude', GDI, '_point_id', 'Применить ручной фильтр',
                                        checked_column='_excluded'))

    @staticmethod
    def chart(points: pd.DataFrame, studies: pd.DataFrame, original: pd.DataFrame, well: str, params,
              suspect_ids: frozenset = frozenset()) -> Chart:
        """Как ``atlas.engine.modules.charts.gdi_chart``: цвет по дате (последняя — красная), маркер по исследованию."""
        swapped = params['orientation'] == 'swapped'
        linear = params['orientation'] == 'linear'
        q_axis = Axis('Q', UNITS['q_gdi'], from_zero=True)
        dp_axis = Axis('ΔP²/Q', f"{UNITS['dp2']}/{UNITS['q_gdi']}", from_zero=True) if linear \
            else Axis('ΔP²', UNITS['dp2'], from_zero=True)
        chart = Chart(f'gdi-{well}', f'Скважина {well}', *(dp_axis, q_axis) if swapped else (q_axis, dp_axis),
                      crosshair=params['crosshair'])
        pair = params.get('pair')           # две даты: ИД до и после КРС (красный и зелёный), как в выгрузке раздела «ГДИ»
        if pair:
            points = points[points.date.map(lambda x: pair_role(x, pair) is not None)]
            original = original[original.date.map(lambda x: pair_role(x, pair) is not None)] if len(original) else original
        dates = sorted(points.date.unique(), reverse=True)
        palette = {d: COLORS[i % len(COLORS)] for i, d in enumerate(dates)}
        coefficients = {(r.date, r.method, r.study): r for r in studies.itertuples(index=False)}

        def xy(q, y):
            return (y, q) if swapped else (q, y)

        if linear:
            # точки с Q ≤ 0 в координатах ΔP²/Q не определены
            points = points[(points.q > 0) | points.dp2.isna()]
            original = original[(original.q > 0) | original.dp2.isna()]

        qv = points.q[points.dp2.notna()]
        well_qmax = float(qv.max()) if len(qv) else 0.0
        # серии идут по дате по возрастанию: так же порядок в легенде (экран и экспорт)
        for i, (key, g) in enumerate(points.sort_values(['date', 'method', 'study'], kind='stable')
                                     .groupby(legacy.KEYS, sort=False, dropna=False)):
            _, date, method, study = key
            row = coefficients[(date, method, study)]
            role = pair_role(date, pair)
            label = (KRS_PAIR[role][0] + ' · ' if role else '') + study_label(date)
            color = KRS_PAIR[role][1] if role else palette[date]
            age = dates.index(date)      # 0 — самая свежая дата: по нему палитра «по свежести» (Формат → График)
            if row.by_coef:
                # Без замеров давлений: только кривая по a и b интерпретатора, линия «точка-тире» (стиль меняется в окне «Формат»)
                qmax = float(g.q.max()) if g.q.notna().any() else well_qmax
                if not qmax or not np.isfinite(qmax):
                    qmax = legacy.free_flow(row.a, row.b, row.p_res) or 0.0   # Q не указан: до свободного дебита по Рпл
                if not qmax or not np.isfinite(qmax):
                    continue
                grid = np.linspace(0, qmax * 1.05, CURVE_POINTS)
                a, b = float(row.a), float(row.b)
                chart.series.append(Series(f'{label}, {BY_COEF_SUFFIX}', *xy(grid, a + b * grid if linear else a * grid + b * grid * grid),
                                           'line', group=label, color=color, age=age, dash='dashdot',
                                           tooltip=f'{BY_COEF_TIP}: a = {a:.6g}, b = {b:.6g}'))
                rates = np.sort(g.q[g.q.gt(0)].unique().astype(float))
                if len(rates):
                    # расходы есть, давлений нет: режимы сажаем на кривую (ΔP² по a, b, не замер)
                    chart.series.append(Series(f'{label}, режимы по Q', *xy(rates, a + b * rates if linear else a * rates + b * rates * rates),
                                               'points', group=label, color=color, age=age, symbol=SYMBOLS[i % len(SYMBOLS)], hollow=True,
                                               legend=False, tooltip=f'Измерен только Q; ΔP² — по кривой a, b (не замер)'))
                continue
            chart.series.append(Series(label, *xy(g.q.to_numpy(float), (g.dp2 / g.q if linear else g.dp2).to_numpy(float)), 'points',
                                       group=label,
                                       color=color, age=age, symbol=SYMBOLS[i % len(SYMBOLS)],
                                       ids=g['_point_id'].tolist() if '_point_id' in g else None, dataset=GDI))
            grid = np.linspace(0, max(float(g.q.max()), 1.0) * 1.05, CURVE_POINTS)
            curves = []
            if params['curves']:
                curves.append(('расчет', row.a_calc, row.b_calc, row.r2_calc, False))
            if params['db_curves']:
                curves.append(('БД', row.a_db, row.b_db, row.r2_db, True))
            for suffix, a, b, r2, dashed in curves:
                if a is None or b is None or not np.isfinite(a + b):
                    continue
                tip = f'a = {a:.6g}, b = {b:.6g}' + (f', R² = {r2:.4f}' if r2 is not None and np.isfinite(r2) else '')
                chart.series.append(Series(f'{label}, {suffix}', *xy(grid, a + b * grid if linear else a * grid + b * grid * grid), 'line',
                                           group=label, color=color, age=age, dashed=dashed, legend=False, tooltip=tip))
        flagged = points[points['_point_id'].astype(str).isin(suspect_ids)] if suspect_ids and '_point_id' in points else points.iloc[:0]
        if not flagged.empty:
            # поверх основных точек: красная подсветка сомнительных, двойной щелчок их подтверждает
            chart.series.append(Series('Сомнительные точки', *xy(flagged.q.to_numpy(float),
                                                 (flagged.dp2 / flagged.q if linear else flagged.dp2).to_numpy(float)),
                                       'points', group='Сомнительные точки', color=SUSPECT_COLOR, symbol='circle',
                                       ids=flagged['_point_id'].tolist(), dataset=GDI, suspect=True,
                                       tooltip='Сомнительная точка: двойной щелчок — подтвердить, одинарный — исключить'))
        if params['show_excluded'] and '_point_id' in original and '_point_id' in points:
            gone = original[~original['_point_id'].isin(points['_point_id'])]
            if not gone.empty:
                chart.series.append(Series('Исключенные точки', *xy(gone.q.to_numpy(float),
                                                  (gone.dp2 / gone.q if linear else gone.dp2).to_numpy(float)),
                                           'points', color=EXCLUDED_COLOR, hollow=True,
                                           tooltip='Исключено из расчета'))
        return chart

    # --- сохранённые параметры: формат 5.8 (settings.panels.gdi и событие «Расчет ГДИ») ---
    def save_state(self, params: dict[str, Any], data: Data) -> dict[str, Any]:
        wells = params['wells'] or sorted(data.raw[GDI].well.dropna().astype(str).unique(), key=natural_key)
        return {'wells': wells, 'n': int(params['last_n']), 'orientation': params['orientation'],
                'curves': params['curves'], 'db_curves': params['db_curves'], 'crosshair': params['crosshair'],
                'seasons': params['seasons'], 'show_excluded': params['show_excluded'], 'threshold': params['threshold'],
                'season_wells': params['season_wells']}

    def load_state(self, state: Mapping[str, Any]) -> dict[str, Any]:
        mapping = (('wells', 'wells'), ('n', 'last_n'), ('orientation', 'orientation'), ('curves', 'curves'),
                   ('db_curves', 'db_curves'), ('crosshair', 'crosshair'), ('seasons', 'seasons'),
                   ('show_excluded', 'show_excluded'), ('season_wells', 'season_wells'))
        return {new: state[old] for old, new in mapping if state.get(old) is not None}
