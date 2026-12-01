"""ГИС и ГВК: динамика ГВК, hг эф и Кг ср.взв по скважинам и пачкам (данные — «База ГИС», таблица gis_packs).

На каждую скважину — три графика (ГВК а.о., hг эф, Кг ср.взв): линия на пачку, цвет пачки общий с легендой, весенние замеры
отмечены треугольником, осенние кругом. Свод по пачкам — ГВК всех выбранных скважин на одном графике. Таблица — изменение
ГВК от первого замера к последнему. Всё строится на общем ядре графиков (Series/Axis/Chart), как в остальных разделах.
Автоматических исключений нет: точки можно исключить по щелчку, как в других разделах (слово за инженером).
"""
from __future__ import annotations

from typing import Any

import pandas as pd

from atlas.engine.core.config import ordered
from atlas.engine.modules import gis_hikg

from ..contract import Axis, Chart, Column, Data, Module, ModuleSpec, Note, Option, Param, ParamError, Result, Series, Stat, Table
from .. import passport_card, well_funds
from ..domain import DatasetKind
from . import gis_an_tables, gis_cons_compare, gis_tiles, gis_well

GIS = DatasetKind.GIS_PACKS
INTERVALS = DatasetKind.GIS_INTERVALS
OBSERVATIONS = DatasetKind.GIS_OBSERVATIONS
ANNOTATIONS = DatasetKind.GIS_ANNOTATIONS
SECTION = 'Выбор данных'
SPRING = 'весна'
# метрика → (колонка, подпись, единица, название графика)
METRICS = {
    'gvk': ('gvk_abs_m', 'ГВК а.о.', 'м', 'ГВК, абсолютная отметка'),
    'h_eff': ('h_eff_m', 'hг эф', 'м', 'Эффективная газонасыщенная толщина'),
    'kg': ('kg_avg', 'Кг ср.взв', 'д.ед.', 'Средневзвешенная газонасыщенность'),
}


def _packs(df: pd.DataFrame, wells: list[str], packs: list[str], start: str, end: str) -> pd.DataFrame:
    part = df[df['well'].astype(str).isin(wells)].copy()
    part['pack'] = part['pack'].astype(object).where(part['pack'].notna(), 'без пачки').astype(str)
    if packs:
        part = part[part['pack'].astype(str).isin(packs)]
    if start:
        part = part[part['date'] >= pd.Timestamp(start)]
    if end:
        part = part[part['date'] <= pd.Timestamp(end)]
    return part.sort_values(['well', 'pack', 'date'])


def _annotate(part: pd.DataFrame, annotations: pd.DataFrame | None) -> pd.DataFrame:
    """Колонка ``_note`` — пометки отчётов ГИС на дату замера (по скважине; пометка без пачки относится ко всем пачкам). Только подсказка."""
    part = part.copy()
    part['_note'] = ''
    if annotations is None or annotations.empty:
        return part
    ann = annotations.copy()
    ann['well'] = ann['well'].astype(str)
    ann['pack'] = ann['pack'].astype(object).where(ann['pack'].notna() & (ann['pack'].astype(str) != ''), None)
    by_key: dict[tuple[str, Any], list[tuple[Any, str]]] = {}
    for _, row in ann.iterrows():
        text = str(row['kind']).strip()
        top, bottom = gis_an_tables._num(row.get('from_m')), gis_an_tables._num(row.get('to_m'))
        if top == top:
            text += f' {gis_an_tables._meters(top)}–{gis_an_tables._meters(bottom)} м' if bottom == bottom and bottom != top else f' {gis_an_tables._meters(top)} м'
        by_key.setdefault((row['well'], row['date']), []).append((row['pack'], text))
    notes = []
    for _, row in part.iterrows():
        items = [t for pack, t in by_key.get((str(row['well']), row['date']), []) if pack is None or str(pack) == str(row['pack'])]
        notes.append('; '.join(dict.fromkeys(items)))
    part['_note'] = notes
    return part


def _labels(frame: pd.DataFrame, column: str) -> list[str]:
    """Подсказка точки: значение и, если есть, пометки отчётов ГИС."""
    notes = frame['_note'] if '_note' in frame else [''] * len(frame)
    return [f'{v:g}' + (f' · {n}' if n else '') for v, n in zip(frame[column], notes)]


def _note_marks(frame: pd.DataFrame, column: str, group: str = '') -> list[Series]:
    """Полые ромбы на точках с пометками отчётов: видно, где у замера есть причина или оговорка."""
    if '_note' not in frame:
        return []
    marked = frame[(frame['_note'] != '') & frame[column].notna()]
    if marked.empty:
        return []
    return [Series('Пометки ГИС', list(marked['date']), marked[column].tolist(), 'points', group=group, symbol='diamond', hollow=True,
                   legend=False, labels=_labels(marked, column))]


def comments_table(annotations: pd.DataFrame | None, wells: list[str]) -> Table | None:
    """Таблица «Комментарии ГИС по скважинам»: пометки отчётов по замерам выбранных скважин, свежие сверху. Подсказка, правит инженер."""
    if annotations is None or annotations.empty:
        return None
    d = annotations[annotations['well'].astype(str).isin(wells)].copy()
    if d.empty:
        return None
    rows = []
    for _, r in d.sort_values(['well', 'date'], ascending=[True, False], kind='stable').iterrows():
        top, bottom = gis_an_tables._num(r.get('from_m')), gis_an_tables._num(r.get('to_m'))
        span = '' if top != top else (f'{gis_an_tables._meters(top)}–{gis_an_tables._meters(bottom)}' if bottom == bottom and bottom != top else gis_an_tables._meters(top))
        pack = r.get('pack')
        rows.append({'well': str(r['well']), 'date': r['date'], 'pack': '' if pack is None or pd.isna(pack) else str(pack), 'kind': str(r['kind']).strip(),
                     'span': span, 'text': '' if pd.isna(r.get('text')) else str(r.get('text')),
                     'confidence': '' if pd.isna(r.get('confidence', None)) else str(r.get('confidence'))})
    columns = [Column('well', '№ скв.'), Column('date', 'Дата замера', kind='date'), Column('pack', 'Пачка'), Column('kind', 'Вид пометки'),
               Column('span', 'Интервал', 'м'), Column('text', 'Текст отчёта'), Column('confidence', 'Уверенность')]
    return Table('gis-well-comments', 'Комментарии ГИС по скважинам', pd.DataFrame(rows), columns,
                 note='Пометки из отчётов ГИС: только подсказки, в расчёты не входят. Пустая пачка — пометка по всему замеру.')


class GisModule(Module):
    spec = ModuleSpec(
        id='gis',
        title='ГИС и ГВК: динамика',
        group='Исследования скважин',
        description='Динамика ГВК, эффективной толщины и Кг ср.взв по скважинам и пачкам из «Базы ГИС».',
        needs=(GIS,),
        optional=(INTERVALS, OBSERVATIONS, ANNOTATIONS, DatasetKind.CONSTRUCTION, DatasetKind.BOTTOM, DatasetKind.WELL_GEO),
        order=75,
        builder_layouts=True,    # макеты «Конструктора графиков» графиками после основных
        params=(
            Param('wells', 'Скважины', 'multi', default=[], dynamic=True, empty='ничего', auto='first:3', section=SECTION),
            Param('packs', 'Пачки', 'multi', default=[], dynamic=True, empty='все', section=SECTION),
            Param('seasons', 'Сезоны', 'multi', default=[], dynamic=True, empty='все', section=SECTION),
            Param('view', 'График', 'choice', default='all', section='Вид', chart_kind=True, options=(
                Option('all', 'Все три'), *(Option(k, v[3]) for k, v in METRICS.items()),
                Option('combo', 'Кривая hэф и столбцы Кг'), Option('svod', 'Свод по пачкам, все скважины'),
                Option('tile', 'Плитка ГНТ и Кг по скважинам'), Option('hikg', 'Σ hi × Кг по исследованиям'), Option('an', 'Таблицы главы 5 АН (5.4–5.8)'),
                Option('construction', 'Конструкция скважины'), Option('cons_compare', 'Сравнение конструкций с другим файлом'),
                Option('planshet', 'Планшет ГИС'))),
            Param('gis_notes', 'Пометки отчётов ГИС на графиках', 'boolean', default=True, section='Вид',
                  help='Подсказка точки замера дополняется пометками из отчётов (ремонт, ГВК не достигнут, заглинизированный прослой), на точке — полый ромб. '
                       'Это только подсказка: на расчёты и значения не влияет. Выключите, чтобы скрыть.'),
            Param('planshet_gvk', 'Показывать линии ГВК', 'boolean', default=True, section='Вид',
                  show_if={'view': 'planshet'}),
            Param('planshet_kg_labels', 'Подписывать газонасыщенность интервалов, %', 'boolean', default=False, section='Вид',
                  show_if={'view': 'planshet'}, help='Подпись находится внутри столбика; для тонких интервалов увеличьте масштаб планшета.'),
            Param('depth_axis', 'Глубина по оси', 'choice', default='md', section=SECTION, show_if={'view': 'planshet'}, options=(
                Option('md', 'MD, м от стола'), Option('abs', 'а.о., м (альтитуда − MD)')),
                  help='MD — метры от стола, как в таблицах ГИС. а.о. — абсолютная отметка со знаком минус; нужна альтитуда скважины '
                       '(из «Базы ГИС» или «Положения и перфорации»), без неё остаётся MD.'),
            Param('cons_dates', 'Даты конструкции', 'multi', default=[], dynamic=True, empty='последняя', section='Схема скважины', depends=('wells',),
                  show_if={'view': 'construction'},
                  help='Конструкция скважины на дату исследования (из файла «Конструкции из Word» или шаблона «Конструкция»). Пусто — самая '
                       'поздняя. Несколько дат — схемы рядом для сравнения; если у скважины нет снимка на дату, она пропускается.'),
            Param('cons_other', 'Другой файл конструкций', 'file', default='', extensions='xlsx', section='Сравнение конструкций',
                  show_if={'view': 'cons_compare'},
                  help='Excel в формате шаблона конструкции (например, из «Работы с исходными данными»). Сверяется с конструкцией проекта по скважине и элементу: берётся самая свежая конструкция скважины в каждой базе, '
                       'даты не сопоставляются. Свести две базы в одну можно там же: «Сведение баз конструкций».'),
            Param('cons_tol', 'Допуск глубин, м', 'number', default=0.5, section='Сравнение конструкций', show_if={'view': 'cons_compare'}),
            Param('perf_depth', 'Перфорация задана в', 'choice', default='abs', section=SECTION, show_if={'view': ['construction', 'planshet']},
                  options=(Option('abs', 'а.о. (отметка ниже моря)'), Option('md', 'MD (метры от стола)')), aliases={'auto': 'abs'},
                  help='Перфорация из «Базы ГИС» и «Положения и перфорации» задана в а.о. (как в файле «Глубины_перфораций»): положительное '
                       'число без знака минус тоже а.о. Пересчёт в MD — альтитуда − а.о. Если в вашем файле метры от стола, выберите MD. '
                       'Выбор запоминается в проекте для этого раздела.'),
            Param('scheme_detail', 'Состав схемы', 'choice', default='full', section='Схема скважины', show_if={'view': 'construction'},
                  options=tuple(Option(k, v) for k, v in passport_card.DETAILS),
                  help='Подробная — все элементы конструкции из отчётов и свода (пакеры, переводники, патрубки, клапаны, зумпф, надфильтровые трубы). '
                       'Упрощённая — только эксплуатационная колонна, НКТ, фильтры, перфорация и искусственный забой; проверки конструкции всё равно идут по всем элементам.'),
            Param('scheme_break_m', 'Сжимать пустые участки длиннее, м', 'number', default=50, section='Схема скважины', show_if={'view': 'construction'},
                  help='Участки без фильтра, перфорации, пакера, пласта и забоя длиннее этого значения сжимаются на схеме, подписи остаются реальными. 0 — не сжимать.'),
            Param('scheme_artificial', 'Искусственный забой на схеме', 'boolean', default=True, section='Схема скважины', show_if={'view': 'construction'},
                  help='Пробка (искусственный забой) из конструкции: фиолетовая линия с глубиной от стола. Отбитый забой по замеру выводится всегда. Выключите, если пробка не нужна на схеме.'),
            Param('scheme_gis', 'Пачки ГИС на схеме', 'boolean', default=True, section='Схема скважины', show_if={'view': 'construction'},
                  help='Показать на схеме интервалы пачек (последний замер каждой пачки) из «Базы ГИС» (кровля и подошва). Выключите, чтобы остались только колонна, НКТ, фильтр и перфорация.'),
            Param('an_base', 'Новый сезон', 'choice', default='', dynamic=True, auto='last:1', section='Таблицы АН', show_if={'view': 'an'},
                  help='Сезон, от которого смотрим данные: по нему подбираются сезоны таблиц и считаются подписи. '
                       'По умолчанию самый поздний сезон с замерами.'),
            Param('an_seasons', 'Сезоны в таблицах', 'multi', default=[], dynamic=True, empty='ничего', section='Таблицы АН',
                  show_if={'view': 'an'}, help='Любое число сезонов. Пусто — автоматически до четырёх сезонов, считая от нового; '
                  'отмеченные вручную берутся все, как отмечены.'),
            Param('an_wells', 'Скважины таблиц', 'multi', default=[], dynamic=True, empty='все', section='Таблицы АН',
                  show_if={'view': 'an'}),
            Param('an_hg_mode', 'Нг в таблице 5.4', 'choice', default='pack', section='Таблицы АН', show_if={'view': 'an'},
                  options=(Option('pack', 'Одна ячейка на всё исследование (как в отчёте)'), Option('interval', 'Отдельно для каждого интервала')),
                  help='Нг (hг эф) пачки в объединённой ячейке на весь блок строк или в строке каждого интервала (hэф интервала из базы ГИС).'),
            Param('an_last_two', 'Δ только для двух последних сезонов', 'boolean', default=True, section='Таблицы АН',
                  show_if={'view': 'an'}, help='Как в отчёте (табл. 5.6, 5.8). Выключите, чтобы Δ были у каждого сезона.'),
            Param('gnt_min', 'Ось ГНТ, м: от', 'text', default='', section='Оси плитки', show_if={'view': 'tile'},
                  help='Пусто — границы подбираются автоматически (подсказка), число — задаёте вы.'),
            Param('gnt_max', 'Ось ГНТ, м: до', 'text', default='', section='Оси плитки', show_if={'view': 'tile'}),
            Param('kg_min', 'Ось Кг, %: от', 'text', default='', section='Оси плитки', show_if={'view': 'tile'}),
            Param('kg_max', 'Ось Кг, %: до', 'text', default='', section='Оси плитки', show_if={'view': 'tile'}),
            Param('start', 'С даты', 'date', default='', section=SECTION),
            Param('end', 'По дату', 'date', default='', section=SECTION),
        ),
    )

    def options(self, name: str, data: Data, params: dict[str, Any]) -> list[str]:
        if name in ('an_base', 'an_seasons'):
            return gis_an_tables.available(data.get(GIS), data.get(INTERVALS))
        if name == 'an_wells':
            return ordered(df_w for df_w in data[GIS]['well'].astype(str).unique()) if GIS in data else []
        if name == 'seasons':
            if params.get('view') == 'tile':
                return gis_an_tables.available(data.get(GIS), keep=True)
            if params.get('view') == 'planshet':
                return gis_an_tables.available(data.get(INTERVALS), keep=True)
            if INTERVALS not in data or data[INTERVALS].empty:
                return []
            return gis_hikg.season_order(gis_hikg.prepare(data[INTERVALS])['season'].dropna().astype(str).unique())
        if name == 'cons_dates':
            cons = data.get(DatasetKind.CONSTRUCTION)
            if cons is None or cons.empty:
                return []
            wells = {str(w) for w in params.get('wells') or []}
            part = cons[cons['well'].astype(str).isin(wells)] if wells else cons.iloc[0:0]          # даты только выбранных скважин
            return [f'{d:%d.%m.%Y}' for d in sorted(part['date'].dropna().unique(), reverse=True)]
        df = data[GIS]
        if name == 'wells':
            return ordered(df['well'].astype(str).unique())
        if name == 'packs':
            return ordered(df['pack'].dropna().astype(str).unique())
        return super().options(name, data, params)

    def run(self, data: Data, params: dict[str, Any]) -> Result:
        result = self.run_view(data, params)
        for text in getattr(data, 'gis_notes', None) or []:      # единица Кг определена по данным автоматически — инженер видит это
            result.notes.append(Note(text + '. Проверьте единицу в исходной таблице.', 'warning'))
        return result

    def run_view(self, data: Data, params: dict[str, Any]) -> Result:
        result = Result()
        if params['view'] == 'an':
            return self.run_an(data, params)
        if params['view'] == 'tile':
            return self.run_tile(data, params)
        if params['view'] == 'cons_compare':
            return self.run_cons_compare(data, params)
        if params['view'] in ('construction', 'planshet'):
            return self.run_well(data, params)
        if params['view'] == 'hikg':
            return self.run_hikg(data, params)
        if GIS not in data or data[GIS].empty:
            result.notes.append(Note('В данных нет «Базы ГИС». Загрузите таблицу пачек через «Источники» или «Импорт данных».'))
            return result
        wells = [w for w in params['wells'] if w in set(data[GIS]['well'].astype(str))]
        if not wells:
            result.notes.append(Note('Выберите скважины.'))
            return result
        part = _packs(data[GIS], wells, params['packs'], params['start'], params['end'])
        if part.empty:
            result.notes.append(Note('За выбранные скважины, пачки и даты замеров нет.'))
            return result
        if params.get('gis_notes', True):
            part = _annotate(part, data.get(ANNOTATIONS))
        for well in wells:
            frame = part[part['well'].astype(str) == well]
            if frame.empty:
                continue
            for key in [k for k in METRICS if params['view'] in ('all', k)]:
                result.charts.append(self.chart(well, frame, key))
            if params['view'] in ('all', 'combo'):
                for pack, pack_frame in frame.groupby('pack', sort=True):
                    result.charts.append(self.chart_combo(well, str(pack), pack_frame))
        if params['view'] in ('all', 'svod'):
            for key in METRICS:
                for pack in sorted(part['pack'].astype(str).unique()):
                    result.charts.append(self.chart_pack(key, pack, part))
        result.tables.append(self.change_table(part))
        names = params.get('builder_layouts') or []
        if names:
            from .. import builder_library
            builder_library.add_layout_charts(result, data, names, wells)
        result.summary = [Stat('Скважин', str(len(wells))), Stat('Замеров', str(len(part)))]
        result.notes.append(Note('Треугольник — весенний замер (после отбора), круг — осенний (после закачки). Замеры без сезона '
                                 'показаны кругом. Точку можно исключить щелчком, как в других разделах.'))
        return result

    @staticmethod
    def run_cons_compare(data: Data, params: dict[str, Any]) -> Result:
        """Конструкции проекта против другого файла: таблица расхождений, без правки данных."""
        from atlas.engine.core import loader
        result = Result()
        cons = data.get(DatasetKind.CONSTRUCTION)
        if cons is None or cons.empty:
            result.notes.append(Note('В проекте нет конструкции скважин: загрузите её (Импорт данных) и выберите файл для сравнения.'))
            return result
        path = (params.get('cons_other') or '').strip()
        if not path:
            result.notes.append(Note('Выберите другой файл конструкций для сравнения.'))
            return result
        try:
            other = loader.load_file(path).frames.get('construction')
        except (ValueError, OSError) as err:
            result.notes.append(Note(f'Файл не прочитан: {err}', level='warning'))
            return result
        if other is None or other.empty:
            result.notes.append(Note('В файле не найдена таблица конструкции (шаблон «Конструкция»).', level='warning'))
            return result
        diff = gis_cons_compare.compare(cons, other, float(params.get('cons_tol') or 0.5), list(params['wells']) or None)
        if diff.empty:
            result.notes.append(Note('Конструкции совпадают в пределах допуска.'))
            return result
        counts = diff['Расхождение'].value_counts()
        result.notes.append(Note('Расхождений: ' + ', '.join(f'{k} — {v}' for k, v in counts.items()) + '. Это подсказка: какая база верна, решает инженер. '
                                 'Свести базы в одну — «Работа с исходными данными» → «Сведение баз конструкций».', level='warning'))
        result.tables.append(Table('cons-compare', 'Расхождения конструкций', diff))
        return result

    @staticmethod
    def run_well(data: Data, params: dict[str, Any]) -> Result:
        """Схема скважины (как в паспорте) или планшет ГИС по глубине: рисунок на скважину, расчёт — ``gis_well``."""
        result = Result()
        if GIS not in data or data[GIS].empty:
            result.notes.append(Note('В данных нет «Базы ГИС». Загрузите таблицу пачек через «Источники» или «Импорт данных».'))
            return result
        wells = [w for w in params['wells'] if w in set(data[GIS]['well'].astype(str))]
        if not wells:
            result.notes.append(Note('Выберите скважины.'))
            return result
        if params['view'] == 'construction':
            cons = data.get(DatasetKind.CONSTRUCTION)
            if cons is None or cons.empty:
                result.notes.append(Note('Нет конструкции скважин: загрузите шаблон «Конструкция» (Импорт данных). '
                                         'Без неё на схеме будут только пачки ГИС.', level='warning'))
            wanted = [pd.to_datetime(x, format='%d.%m.%Y') for x in params.get('cons_dates') or []]
            for well in wells:
                have = set(cons[cons['well'].astype(str) == well]['date']) if cons is not None and not cons.empty else set()
                dates = sorted(d for d in wanted if d in have) if wanted else [None]
                if wanted and not dates:
                    result.notes.append(Note(f'Скважина {well}: нет конструкции ни на одну из выбранных дат.', level='warning'))
                    continue
                for date in dates:
                    result.charts.append(gis_well.construction_chart(well, cons, data.get(DatasetKind.BOTTOM), data[GIS], bool(params['scheme_gis']),
                                                                      data.get(DatasetKind.WELL_GEO), params.get('perf_depth', 'abs'), date,
                                                                      artificial=bool(params.get('scheme_artificial', True)),
                                                                      break_m=float(params.get('scheme_break_m', 50) or 0),
                                                                      detail=str(params.get('scheme_detail') or 'full'),
                                                                      intervals=data.get(INTERVALS), filling=data.get(DatasetKind.GIS_FILLING),
                                                                      annotations=data.get(ANNOTATIONS)))
            result.notes.extend(Note(n) for n in dict.fromkeys(c.figure.data['perf_note'] for c in result.charts if c.figure.data['perf_note']))
            result.notes.append(Note('Схема забоя та же, что в паспорте скважины: показаны эксплуатационная колонна, НКТ, фильтр, перфорация, '
                                     'расширка, пакер и забой. Ширина условная, диаметры — в подписях.'))
            return result
        if INTERVALS not in data or data[INTERVALS].empty:
            result.notes.append(Note('Планшету нужна таблица интервалов ГИС (от, до, Кг): загрузите её вместе с «Базой ГИС».'))
            return result
        prepared = gis_an_tables.seasoned(data[INTERVALS], keep=True)
        labels = gis_an_tables.order(params['seasons']) if params['seasons'] else gis_an_tables.order(prepared['season'].unique())
        if not params['seasons']:
            labels = labels[-gis_well.MAX_TRACKS:]
        if not labels:
            result.notes.append(Note('В таблице интервалов нет замеров с датой.'))
            return result
        for well in wells:
            chart = gis_well.planshet_chart(well, data[INTERVALS], data[GIS], data.get(DatasetKind.WELL_GEO), labels, params.get('depth_axis', 'md'), params.get('perf_depth', 'abs'),
                                             data.get(ANNOTATIONS) if params.get('gis_notes', True) else None,
                                             show_gvk=bool(params.get('planshet_gvk', True)),
                                             show_kg_labels=bool(params.get('planshet_kg_labels', False)))
            if chart is not None:
                result.charts.append(chart)
        if not result.charts:
            result.notes.append(Note('За выбранные скважины и сезоны интервалов нет.'))
            return result
        comments = comments_table(data.get(ANNOTATIONS), wells)
        if comments is not None:
            result.tables.append(comments)
        result.notes.extend(Note(n, level='warning' if 'не показана' in n else 'info')
                            for n in dict.fromkeys(c.figure.data['perf_note'] for c in result.charts if c.figure.data['perf_note']))
        if params.get('depth_axis', 'md') == 'abs':
            lacking = [c.figure.data['well'] for c in result.charts if c.figure.data['axis'] != 'abs']
            if lacking:
                result.notes.append(Note('Нет альтитуды, ось осталась в MD: скважины ' + ', '.join(lacking) + '.', level='warning'))
        result.notes.append(Note(f'Трек — один сезон (последний замер скважины в сезоне); без выбора показаны последние {gis_well.MAX_TRACKS}. '
                                 f'Серый — интервал с Кг не выше {gis_well.KG_CUTOFF:g}; линия — ГВК пачки; слева — перфорация. Глубины: ' + ('а.о. (альтитуда − MD).' if params.get('depth_axis') == 'abs' else 'MD, метры от стола.')))
        return result

    @staticmethod
    def _funds(data: Data) -> dict[str, str]:
        """Назначение скважины = фонд проекта (``well_funds``): ручной выбор главнее подсказки; нет признаков — пусто."""
        obs = data.get(OBSERVATIONS)
        if obs is None or obs.empty or 'methods' not in obs:
            return {}
        raw = getattr(data, 'raw', None) or dict(data)
        frames = {k.value if isinstance(k, DatasetKind) else str(k): v for k, v in raw.items()}
        groups = {w: (m or {}).get('group', '') for w, m in (getattr(data, 'mapping', None) or {}).items()}
        rows = well_funds.table(frames, groups, getattr(data, 'settings', None) or {})
        return {r['well']: well_funds.LABEL.get(r['fund'], '') for r in rows}

    @staticmethod
    def run_an(data: Data, params: dict[str, Any]) -> Result:
        """Таблицы 5.4–5.8 главы 5 «Авторского надзора» (``gis_an_tables``): сезоны подписываются от нового сезона."""
        result = Result()
        if GIS not in data or data[GIS].empty:
            result.notes.append(Note('В данных нет «Базы ГИС». Загрузите таблицу пачек через «Источники» или «Импорт данных».'))
            return result
        colors = (getattr(data, 'settings', None) or {}).get('an_colors') or {}
        tables, labels, base, notes = gis_an_tables.build({'packs': data[GIS], 'intervals': data.get(INTERVALS), 'observations': data.get(OBSERVATIONS), 'annotations': data.get(ANNOTATIONS),
                                                           'funds': GisModule._funds(data)}, {**params, 'colors': colors})
        result.tables.extend(tables)
        result.notes.extend(Note(n, level='warning') for n in notes)
        if labels:
            kinds = gis_an_tables.palette(colors)
            pack_kinds = '; '.join(f'{k}: #{kinds[k]}' if k in kinds else k for k in gis_an_tables.pack_kinds(data[GIS]['pack'].dropna()))
            result.summary = [Stat('Новый сезон', gis_an_tables.name_of(base)), Stat('Сезонов', str(len(labels))),
                              Stat('Виды пачек (цвет в XLSX)', pack_kinds)]
            result.notes.append(Note('Сезоны таблиц: ' + '; '.join(gis_an_tables.name_of(x) for x in labels)
                                     + '. Список — подсказка: отметьте нужные сезоны вручную, и в таблицах будут именно они.'))
        return result

    @staticmethod
    def run_tile(data: Data, params: dict[str, Any]) -> Result:
        """Плитка «ГНТ и Кг»: график на скважину и пачку и таблица с Δ. Расчёт — ``gis_tiles``."""
        result = Result()
        if GIS not in data or data[GIS].empty:
            result.notes.append(Note('В данных нет «Базы ГИС». Загрузите таблицу пачек через «Источники» или «Импорт данных».'))
            return result
        wells = [w for w in params['wells'] if w in set(data[GIS]['well'].astype(str))]
        if not wells:
            result.notes.append(Note('Выберите скважины.'))
            return result
        labels = gis_an_tables.order(params['seasons']) if params['seasons'] else gis_an_tables.available(data[GIS], keep=True)
        if not labels:
            result.notes.append(Note('В базе ГИС нет замеров с сезоном (осень — после закачки, весна — после отбора).'))
            return result
        try:
            for prefix, label in (('gnt', 'ГНТ'), ('kg', 'Кг')):
                gis_tiles.axis_range(params, prefix, label)
        except ValueError as exc:
            raise ParamError(str(exc)) from None
        values = gis_tiles.season_values(data[GIS], wells, params['packs'], labels)
        if values.empty:
            result.notes.append(Note('За выбранные скважины, пачки и сезоны замеров нет.'))
            return result
        comments = dict(data.settings.get(gis_tiles.COMMENTS_KEY) or {}) if hasattr(data, 'settings') else {}
        for (well, pack), frame in values.groupby(['well', 'pack'], sort=True):
            result.charts.append(gis_tiles.chart(str(well), str(pack), frame, labels, params, comments))
        result.tables.append(gis_tiles.table(values, labels))
        gaps = gis_tiles.comment_rows(values, labels, comments)
        if len(gaps):
            result.tables.append(gis_tiles.comments_table(gaps))
        result.summary = [Stat('Скважин', str(values['well'].nunique())), Stat('Сезонов', str(len(labels)))]
        result.notes.append(Note('Столбцы: голубой — закачка (замер после закачки), красный — отбор (после отбора). В сезоне берётся '
                                 'последний замер пачки. Границы осей: пусто — автоматически, число — вручную.'))
        return result

    @staticmethod
    def run_hikg(data: Data, params: dict[str, Any]) -> Result:
        """Σ(hi × Кг) по каждому исследованию и пачке: таблица и график по скважинам. Расчёт — atlas/engine/modules/gis_hikg.py."""
        result = Result()
        if INTERVALS not in data or data[INTERVALS].empty:
            result.notes.append(Note('Нет интервалов ГИС: загрузите таблицу интервалов через «Импорт данных» («База ГИС»).'))
            return result
        raw = data[INTERVALS]
        wells = [w for w in params['wells'] if w in set(raw['well'].astype(str))]
        if not wells:
            result.notes.append(Note('Выберите скважины.'))
            return result
        prepared = gis_hikg.prepare(raw)
        part = prepared[prepared['well'].astype(str).isin(wells)]
        if params['packs']:
            part = part[part['pack'].astype(str).isin(params['packs'])]
        if params['seasons']:
            part = part[part['season'].isin(params['seasons'])]
        if params['start']:
            part = part[part['date'] >= pd.Timestamp(params['start'])]
        if params['end']:
            part = part[part['date'] <= pd.Timestamp(params['end'])]
        if part.empty:
            result.notes.append(Note('За выбранные скважины, сезоны и даты интервалов нет.'))
            return result
        table = gis_hikg.sums(part)
        result.tables.append(GisModule.hikg_table(table))
        changes = gis_hikg.season_changes(table)
        if not changes.empty:
            result.tables.append(GisModule.hikg_changes_table(changes))
        for well, frame in table.groupby(table['well'].astype(str), sort=True):
            result.charts.append(GisModule.hikg_chart(well, frame))
        missed = gis_hikg.skipped(part)
        if missed:
            result.notes.append(Note(f'Не вошли в расчёт интервалы без hi или Кг: {missed}. Их можно посмотреть в «Импорт данных».',
                                     level='warning'))
        result.notes.append(Note('Σ hi × Кг: по каждому интервалу с Кг выше нуля и hэф не ноль (заглинизированные с hэф = 0 не входят), сумма по пачке и '
                                 'исследованию. Точку можно исключить щелчком, как в других разделах.'))
        result.summary = [Stat('Скважин', str(len(wells))), Stat('Исследований', str(table[['well', 'date']].drop_duplicates().shape[0]))]
        return result

    @staticmethod
    def hikg_table(table: pd.DataFrame) -> Table:
        return Table('gis-hikg', 'Σ(hi × Кг) по исследованиям и пачкам', table,
                     [Column('well', 'Скважина'), Column('season', 'Сезон'), Column('date', 'Дата', kind='date'),
                      Column('investigation', 'Исследование'), Column('pack', 'Пачка'), Column('intervals', 'Интервалов'),
                      Column('hikg', 'Σ hi×Кг, м', decimals=2)],
                     note='Интервалы с Кг выше нуля: hi × Кг, сумма по пачке и исследованию.')

    @staticmethod
    def hikg_changes_table(changes: pd.DataFrame) -> Table:
        return Table('gis-hikg-changes', 'Изменение Σ hi × Кг между соседними сезонами', changes,
                     [Column('well', 'Скважина'), Column('pack', 'Пачка'), Column('from', 'Сезон было'),
                      Column('to', 'Сезон стало'), Column('v_from', 'Σ было', decimals=2), Column('v_to', 'Σ стало', decimals=2),
                      Column('delta', 'Δ, м', decimals=2), Column('pct', 'Δ, %', decimals=1)],
                     note='Значение сезона — среднее по его исследованиям. Δ — разность соседних сезонов по времени.')

    @staticmethod
    def hikg_chart(well: str, frame: pd.DataFrame) -> Chart:
        chart = Chart(f'gis-hikg-{well}', f'Скважина №{well}: Σ hi × Кг по исследованиям', Axis('Дата', scale='time'),
                      Axis('Σ hi × Кг', 'м'), crosshair=True)
        for pack, part in frame.groupby(frame['pack'].astype(str), sort=True):
            chart.series.append(Series(pack, list(part['date']), part['hikg'].tolist(), 'line', group=pack, markers=True,
                                       labels=[f'{v:.2f}' for v in part['hikg']]))
        return chart

    @staticmethod
    def _series(frame: pd.DataFrame, column: str, label: str) -> list[Series]:
        """Линия на пачку, цвет по пачке; весенние точки поверх — треугольниками без линии."""
        out: list[Series] = []
        for pack, part in frame.groupby('pack', sort=True):
            part = part[part[column].notna()]
            if part.empty:
                continue
            ids = part['_point_id'].tolist() if '_point_id' in part else None
            out.append(Series(str(pack), list(part['date']), part[column].tolist(), 'line', group=str(pack), markers=True,
                              labels=_labels(part, column), ids=ids, dataset=GIS if ids else None))
            out += _note_marks(part, column, str(pack))
            spring = part[part['season'].astype(str) == SPRING] if 'season' in part else part.iloc[0:0]
            if len(spring):
                out.append(Series(f'{pack}: весна', list(spring['date']), spring[column].tolist(), 'points', group=str(pack),
                                  symbol='triangle', legend=False, labels=[f'{v:g}' for v in spring[column]],
                                  ids=spring['_point_id'].tolist() if '_point_id' in spring else None,
                                  dataset=GIS if '_point_id' in spring else None))
        return out

    @staticmethod
    def chart(well: str, frame: pd.DataFrame, key: str) -> Chart:
        column, label, unit, title = METRICS[key]
        chart = Chart(f'gis-{key}-{well}', f'Скважина №{well}: {title.lower()}', Axis('Дата', scale='time'),
                      Axis(label, unit), crosshair=True)
        chart.series = GisModule._series(frame, column, label)
        return chart

    @staticmethod
    def chart_pack(key: str, pack: str, part: pd.DataFrame) -> Chart:
        """Свод по пачке: метрика всех выбранных скважин на одном графике, цвет — скважина."""
        column, label, unit, title = METRICS[key]
        chart = Chart(f'gis-pack-{key}-{pack}', f'Пачка «{pack}», все скважины: {title.lower()}', Axis('Дата', scale='time'),
                      Axis(label, unit), crosshair=True)
        for well, frame in part[part['pack'].astype(str) == pack].groupby('well', sort=True):
            frame = frame[frame[column].notna()]
            if frame.empty:
                continue
            ids = frame['_point_id'].tolist() if '_point_id' in frame else None
            chart.series.append(Series(f'скв. {well}', list(frame['date']), frame[column].tolist(), 'line', group=str(well),
                                       markers=True, labels=_labels(frame, column), ids=ids,
                                       dataset=GIS if ids else None))
            chart.series += _note_marks(frame, column, str(well))
        return chart

    @staticmethod
    def chart_combo(well: str, pack: str, frame: pd.DataFrame) -> Chart:
        """Кг ср.взв столбцами по замерам пачки (слева) и hг эф кривой (справа)."""
        frame = frame.sort_values('date')
        chart = Chart(f'gis-combo-{well}-{pack}', f'Скважина №{well}, пачка «{pack}»: Кг ср.взв (столбцы) и hг эф (кривая)',
                      Axis('Дата', scale='time'), Axis('Кг ср.взв', 'д.ед.'), crosshair=True, y2=Axis('hг эф', 'м'))
        kg = frame[frame['kg_avg'].notna()]
        if len(kg):
            chart.series.append(Series('Кг ср.взв', list(kg['date']), kg['kg_avg'].tolist(), 'bar', axis='y',
                                       labels=[f'{v:g}' for v in kg['kg_avg']]))
        heff = frame[frame['h_eff_m'].notna()]
        if len(heff):
            ids = heff['_point_id'].tolist() if '_point_id' in heff else None
            chart.series.append(Series('hг эф', list(heff['date']), heff['h_eff_m'].tolist(), 'line', markers=True,
                                       axis='y2', labels=[f'{v:g}' for v in heff['h_eff_m']], ids=ids,
                                       dataset=GIS if ids else None))
        return chart

    @staticmethod
    def change_table(part: pd.DataFrame) -> Table:
        """Изменение ГВК от первого замера пачки к последнему; скорость — м/год по календарным годам."""
        rows = []
        for (well, pack), frame in part[part['gvk_abs_m'].notna()].groupby(['well', 'pack']):
            first, last = frame.iloc[0], frame.iloc[-1]
            years = (last['date'] - first['date']).days / 365.25
            delta = last['gvk_abs_m'] - first['gvk_abs_m']
            rows.append({'well': str(well), 'pack': str(pack), 'n': len(frame),
                         'd0': first['date'], 'g0': first['gvk_abs_m'], 'd1': last['date'], 'g1': last['gvk_abs_m'],
                         'delta': delta, 'rate': delta / years if years > 0 else float('nan')})
        frame = pd.DataFrame(rows, columns=['well', 'pack', 'n', 'd0', 'g0', 'd1', 'g1', 'delta', 'rate'])
        return Table('gis-change', 'Изменение ГВК от первого замера к последнему', frame,
                     [Column('well', 'Скважина'), Column('pack', 'Пачка'), Column('n', 'Замеров'),
                      Column('d0', 'Первый', kind='date'), Column('g0', 'ГВК первый, м', decimals=2),
                      Column('d1', 'Последний', kind='date'), Column('g1', 'ГВК последний, м', decimals=2),
                      Column('delta', 'Δ, м', decimals=2), Column('rate', 'м/год', decimals=2)],
                     note='Скорость — изменение, делённое на число лет между первым и последним замером пачки.')
