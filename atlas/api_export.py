"""Раздел «Экспорт» 5.8 в API ядра 6: массовая выгрузка графиков и таблиц (архив ZIP по модулю), отчёт Word,
предпросмотр, шаблоны параметров и «Взять параметры из вкладок просмотра».

Форма экспорта хранит поля под теми же именами, что виджеты 5.8 (``app/ui/export_panel.py``: ``gdi_n``,
``production_periods_withdrawal``, ``caption_template_gdi`` …), поэтому шаблоны экспорта общие у 5.8 и 6.
Перечень графиков, их построение, архивы и Word — код 5.8 без изменений: ``atlas.engine.core.reporting.plan``,
``atlas.engine.core.bulk_export.export_plan`` / ``export_word`` / ``bundle_exports``.
"""
from __future__ import annotations

import copy
import datetime as dt
import itertools
import json
import logging
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Mapping, Optional
from urllib.parse import quote

import pandas as pd
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from atlas.engine.core import reporting
from atlas.engine.core.bulk_export import bundle_exports, export_plan, migrate_preset
from atlas.engine.core.config import MODULES, VERSION as VERSION_58, ordered
from .modules._production import visible_periods
from atlas.engine.core.documents import DEFAULT_CAPTIONS, grid_pdf, report_docx
from atlas.engine.core.export import figure_bytes

from . import VERSION, chart_format, chart_labels, export_memory, render_pool, word_export
from .contract import Data, ParamError
from .modules._elpro_series import EXTRAS as ELPRO_EXTRAS
from .projects import Conflict, Projects

log = logging.getLogger(__name__)

ORDER = ('production', 'histograms', 'gdi', 'response', 'object_pressure', 'well_dashboard',
         'operations', 'water', 'bottom', 'construction', 'pressure_match', 'waterfactor', 'gis_tiles')
WATERFACTOR = 'waterfactor'      # «Вынос воды и водный фактор» (модуль Атласа 6, в 5.8 его не было)
GIS_TILES = 'gis_tiles'          # «ГИС и ГВК: плитка ГНТ и Кг» (график на скважину и пачку; модуль Атласа 6)
EXTRA_MODULES = {WATERFACTOR: 'Вынос воды и водный фактор', GIS_TILES: 'ГИС и ГВК: плитка ГНТ и Кг'}
EXTRA_CAPTIONS = {WATERFACTOR: {'section': '11', 'start': 1,
                                'template': 'Рисунок {раздел}.{номер} - Вынос воды и водный фактор: {период}'},
                 GIS_TILES: {'section': '12', 'start': 1,
                             'template': 'Рисунок {раздел}.{номер} - ГНТ и Кг по сезонам, скважина №{скважина}, пачка {период}'}}
DEFAULT_MODULES = ('production', 'gdi', 'response', 'object_pressure')
STYLE_FIELDS = (('points', 'Экспорт: точки'), ('legend', 'Экспорт: легенда'), ('grid', 'Экспорт: сетка'))
GDI_DASHBOARD = (('n', 'n'), ('orientation', 'orientation'), ('curves', 'curves'), ('db', 'db_curves'),
                 ('crosshair', 'crosshair'), ('excluded', 'show_excluded'), ('seasons', 'seasons'))
# Поля, которые 5.8 кладёт в шаблон экспорта (``export_panel``: «Сохранить шаблон экспорта»).
PRESET_FIELDS = ('look', 'modules', 'formats', 'dpi', 'width', 'height', 'font', 'font_size', 'exclusions', 'raw', 'auto')
PRESET_PREFIXES = ('ggh_', 'production_', 'histograms_', 'gdi_', 'response_', 'dashboard_', 'pressure_', 'periods_', 'caption_', 'style_', 'pack_', 'word_', 'label_', 'fmt_', 'waterfactor_', 'gis_tiles_')


# Пакет графиков по фонду («Приложение»): режим → (раздел, слово в подписи).
PACK_KINDS = {'withdrawal': ('П4', 'отборе', 'Отбор'), 'injection': ('П5', 'закачке', 'Закачка')}
PACK_TEMPLATE = 'Рисунок {раздел}.{номер} - Производительность скважины №{скважина} при {режим} газа за {годы} гг.'
PACK_FIELDS = ('раздел', 'номер', 'скважина', 'режим', 'годы')
PACK_PER_PAGE = 6
# графиков на листе → (колонок, размер графика в мм): график занимает всю ячейку листа A4 под подписью
PACK_LAYOUTS = {2: (1, (170, 108)), 4: (2, (84, 100)), 6: (2, (84, 68))}
PACK_DPI = 200
GGH_NAME = 'ГГХ_графики_для_отчёта.docx'
GIS_NAME = 'ГИС_графики_для_отчёта.docx'
GIS_HIKG_NAME = 'ГИС_hi_Кг_по_исследованиям.xlsx'


class Failure(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def error(status: int, message: str) -> JSONResponse:
    return JSONResponse({'error': message}, status_code=status)


# ---------- данные проекта в виде, который ждёт код 5.8 ----------

def frames_of(data: Data, apply_exclusions: bool = True) -> tuple[dict, dict]:
    """(``frames``, ``raw_frames``) как в 5.8: ключи — имена таблиц; без исключений — исходные таблицы
    (эксплуатация — подготовленная, но без исключённых точек, как ``Frames(..., excluded_points={})``)."""
    raw = {k.value: d for k, d in data.raw.items()}
    shown = {k.value: d for k, d in data.items()} if apply_exclusions else dict(raw)
    return shown, raw


def available(raw: Mapping[str, pd.DataFrame]) -> list[str]:
    """Вкладки модулей экспорта — тот же отбор, что в 5.8."""
    water = 'water_factor' in raw or ('production' in raw and ('water' in raw or 'operations' in raw))
    return [m for m in ORDER if (m == 'histograms' and 'production' in raw) or (m == WATERFACTOR and water) or (m == GIS_TILES and 'gis_packs' in raw)
            or (m == 'well_dashboard' and any(k != 'object_pressure' for k in raw)) or m in raw]


def group_of(mapping, well) -> str:
    return mapping.get(well, {}).get('group', 'Без группы')


def well_choices(module: str, raw: Mapping[str, pd.DataFrame]) -> list[str]:
    real = 'production' if module == 'histograms' else module
    if real == 'well_dashboard':
        return ordered(w for k, d in raw.items() if k not in ('ggh', 'gis_packs') and 'well' in d for w in d.well.dropna().unique())
    d = raw.get(real)
    return ordered(d.well.dropna()) if d is not None and 'well' in d else []


def wells_key(module: str) -> str:
    return ('dashboard' if module == 'well_dashboard' else module) + '_wells'


def latest_date(raw: Mapping[str, pd.DataFrame]):
    ends = [pd.to_datetime(d.date).max() for d in raw.values() if 'date' in d and not d.empty]
    ends = [e for e in ends if pd.notna(e)]
    return max(ends) if ends else pd.Timestamp.today().normalize()


def dashboard_periods(source, settings, mapping) -> dict[str, list[str]]:
    from atlas.engine.modules import well_analysis
    try:
        daily = well_analysis.dataset(source, settings, mapping)['daily']
    except Exception:      # нет эксплуатации — нет периодов
        log.debug('Нет данных для периодов анализа', exc_info=True)
        return {'withdrawal': [], 'injection': []}
    if daily.empty:
        return {'withdrawal': [], 'injection': []}
    return {kind: visible_periods(ordered(daily.loc[daily.kind.eq(kind), 'period']), settings) for kind in ('withdrawal', 'injection')}


def choices(data: Data, apply_exclusions: bool = True) -> dict[str, Any]:
    """Списки для формы: скважины и группы модулей, периоды, сезоны ГДИ, горизонты, даты, подписи Word."""
    from atlas.engine.modules import well_charts
    source, raw = frames_of(data, apply_exclusions)
    settings, mapping = data.settings, data.mapping
    mods = available(raw)
    out: dict[str, Any] = {'modules': [{'id': m, 'label': EXTRA_MODULES.get(m) or MODULES[m]} for m in mods],
                           'default_modules': [m for m in DEFAULT_MODULES if m in raw],
                           'wells': {}, 'groups': {}, 'mapping': {w: group_of(mapping, w) for w in well_choices('well_dashboard', raw)}}
    for m in mods:
        if m in ('object_pressure', 'pressure_match', WATERFACTOR, GIS_TILES):
            continue
        wells = well_choices(m, raw)
        out['wells'][m] = wells
        out['groups'][m] = ordered(group_of(mapping, w) for w in wells)
    if 'production' in source:
        d = source['production']
        out['periods'] = {k: visible_periods(ordered(d.loc[d.kind.eq(k), 'period']), settings) for k in ('withdrawal', 'injection')}
    if 'gdi' in source:
        g = source['gdi']
        out['gdi_seasons'] = ordered(g.season[g.season.ne('')]) if 'season' in g else []
        out['gdi_methods'] = ordered(g.method) if 'method' in g else []
        from atlas.modules import gdi_summary
        rep = gdi_summary.repairs(raw.get('krs_works'), raw.get('krs_plan'))
        out['gdi_krs_years'] = sorted({str(int(y)) for y in rep.year.dropna()}) if not rep.empty else []
        out['gdi_krs_periods'] = list(gdi_summary.SLICES)
    if 'response' in source:
        r = source['response']
        out['horizons'] = ordered(r.horizon)
        out['working'] = [h for h in settings.get('working_horizons', []) if h in out['horizons']]
        out['response_dates'] = [str(r.date.min().date()), str(r.date.max().date())] if not r.empty else []
    if 'well_dashboard' in mods:
        out['dashboard_periods'] = dashboard_periods(source, settings, mapping)
        out['asof'] = str(pd.Timestamp(latest_date(raw)).date())
        out['dashboard_charts'] = [{'id': k, 'label': v} for k, v in well_charts.LABELS.items()]
    if 'ggh' in raw and len(raw['ggh']):
        from .modules._ggh import well_horizon, wells_of
        g = raw['ggh']
        out['ggh'] = {'wells': wells_of(g, None, 1), 'horizon_of': {w: well_horizon(p) for w, p in g.assign(well=g.well.astype(str)).groupby('well')},
                      'points': {w: int(n) for w, n in g.well.astype(str).value_counts().items()}}
    if 'gis_packs' in raw and len(raw['gis_packs']):
        out['gis'] = {'wells': ordered(raw['gis_packs']['well'].astype(str).unique())}
    if 'gis_intervals' in raw and len(raw['gis_intervals']):
        from .engine.modules import gis_hikg
        out.setdefault('gis', {'wells': ordered(raw['gis_intervals']['well'].astype(str).unique())})
        out['gis']['seasons'] = gis_hikg.season_order(gis_hikg.prepare(raw['gis_intervals'])['season'].dropna().astype(str).unique())
    panels = settings.get('panels', {})
    out['two_panels'] = {'production': bool(panels.get('prod_1')), 'histograms': bool(panels.get('hist_1'))}
    out['has_elpro'] = 'elpro' in raw       # ряды ЭЛПРО в разделе «Производительность» — только при загруженной БД ЭЛПРО
    if WATERFACTOR in mods:
        from .modules.water import WaterModule
        out['water'] = {'periods': WaterModule().options('periods', data, {})}
    if GIS_TILES in mods:
        from .modules import gis_an_tables
        packs = raw['gis_packs']
        out['gis_tiles'] = {'wells': ordered(packs['well'].astype(str).unique()), 'packs': ordered(packs['pack'].dropna().astype(str).unique()),
                            'seasons': gis_an_tables.available(packs, keep=True)}
    out['captions'] = {m: EXTRA_CAPTIONS.get(m) or DEFAULT_CAPTIONS.get(m, DEFAULT_CAPTIONS['well_dashboard']) for m in mods}
    out['presets'] = {name: migrate_preset(v) for name, v in (settings.get('export_presets') or {}).items()}
    out['style'] = {f: settings.get('chart_style', {}).get(f, True) for f, _ in STYLE_FIELDS}
    return out


# ---------- форма (поля 5.8) → options для reporting.plan ----------

def _date(value) -> str:
    return str(pd.Timestamp(value).date())


def options_from(form: Mapping[str, Any], data: Data) -> tuple[dict, dict, dict]:
    """Повторяет сборку ``options`` в ``export_panel.render`` 5.8. Не заданное поле — значение виджета 5.8
    по умолчанию (списки — «все»). Возвращает (options, frames, raw_frames)."""
    from atlas.engine.modules import well_charts
    apply_exclusions = bool(form.get('exclusions', True))
    source, raw = frames_of(data, apply_exclusions)
    settings, mapping = data.settings, data.mapping
    current = settings.get('panels', {})
    mods_available = available(raw)
    wanted = form.get('modules')
    wanted = [m for m in DEFAULT_MODULES if m in raw] if wanted is None else list(wanted)
    style = {f: bool(form.get('style_' + f, settings.get('chart_style', {}).get(f, True))) for f, _ in STYLE_FIELDS}
    options: dict[str, Any] = {'modules': [], 'wells': [], 'raw': bool(form.get('raw', False)),
                               'apply_exclusions': apply_exclusions, 'style': style}
    mods, selected = [], set()

    def pick(field, values, default=None):
        value = form.get(field)
        chosen = list(values if default is None else default) if value is None else [v for v in map(str, value) if v in values]
        return ordered(chosen) if field.endswith('_wells') else chosen      # скважины — по возрастанию номера, в порядке выбора в форме не важно

    for module in [m for m in mods_available if m in wanted]:
        mods.append(module)
        if module == 'object_pressure':
            options[module] = {}
            continue
        if module == WATERFACTOR:
            options[module] = water_cfg(form, data)
            continue
        if module == GIS_TILES:
            options[module] = gis_tiles_cfg(form, raw)
            continue
        if module == 'pressure_match':
            options[module] = cfg = pressure_cfg(form, data)
            selected.update(cfg['wells'] or ordered(raw['pressure_match'].well))
            continue
        wells = well_choices(module, raw)
        groups = ordered(group_of(mapping, w) for w in wells)
        gs = pick(module + '_groups', groups)
        wells = [w for w in wells if group_of(mapping, w) in gs]
        ws = pick(wells_key(module), wells)
        selected.update(ws)
        cfg: dict[str, Any] = {'wells': ws, 'groups': gs}
        if module in ('production', 'histograms'):
            d = source['production']
            periods = {}
            for kind in ('withdrawal', 'injection'):
                values = visible_periods(ordered(d.loc[d.kind.eq(kind), 'period']), settings)
                periods[kind] = pick(f'{module}_periods_{kind}', values)
            view = 'hist' if module == 'histograms' else form.get('production_view', 'curve')
            split = form.get(module + '_split', 'well')
            direction = form.get(module + '_direction', 'number')
            cfg.update(periods=periods, view=view, split=split, direction=direction, season_titles=True)
            prefix = 'hist' if module == 'histograms' else 'prod'
            if form.get(module + '_panels') and current.get(prefix + '_1'):
                cfg['panels'] = [{**cfg, 'panels': None, 'wells': v.get('wells', ws), 'periods': {v['kind']: v['periods']},
                                  'view': v.get('view', view), 'direction': v.get('direction', direction),
                                  'histaxis': v.get('histaxis', 'well'), 'hist_size': v.get('hist_size', 'Авто'), 'split': 'all'}
                                 for v in [current.get(prefix + '_0'), current.get(prefix + '_1')] if v]
            elpro = [key for key, _ in ELPRO_EXTRAS if form.get('production_elpro_' + key)] if module == 'production' else []
            if elpro:
                cfg['elpro'] = elpro
            if split == 'group_total':
                cfg['metric'] = form.get('production_metric', 'daily')
                cfg['overlay'] = pick('production_overlay', ws, [])
            if split == 'subgroup':
                cfg['group_mode'] = form.get(module + '_groupmode', 'manual')
                cfg['size'] = int(form.get(module + '_size', 8))
            if module == 'histograms':
                cfg['histaxis'] = form.get('histograms_histaxis', 'well')
                cfg['hist_size'] = str(form.get('histograms_hist_size', 'Авто'))
        elif module == 'gdi':
            cfg['n'] = int(form.get('gdi_n', 3))
            cfg['orientation'] = form.get('gdi_orientation', 'standard')
            for field in ('curves', 'db_curves', 'crosshair', 'show_excluded'):
                cfg[field] = bool(form.get('gdi_' + field, True))
            g = source['gdi']
            seasons = ordered(g.season[g.season.ne('')]) if 'season' in g else []
            cfg['seasons'] = pick('gdi_seasons', seasons, []) if seasons else []
            if form.get('gdi_krs_pairs'):      # ИД двух исследований: «до КРС» красным и «после КРС» зелёным (подсказка по справке КРС + ручной выбор)
                cfg['krs_pairs'] = krs_pairs_cfg(data, ws, str(form.get('gdi_krs_pairs_manual') or ''), cfg['seasons'],
                                                 [str(y) for y in form.get('gdi_krs_years') or []], [str(v) for v in form.get('gdi_krs_periods') or []])
        elif module == 'response':
            r = source['response']
            hs = ordered(r.horizon)
            cfg['horizons'] = pick('response_horizons', hs)
            cfg['working'] = pick('response_working', hs, [h for h in settings.get('working_horizons', []) if h in hs])
            dates = form.get('response_dates') or ([r.date.min(), r.date.max()] if not r.empty else [])
            cfg['dates'] = [_date(v) for v in dates]
            if form.get('response_dates'):
                cfg['dates_explicit'] = True
            cfg['view'] = form.get('response_view', 'separate')
            cfg['split'] = form.get('response_split', 'horizon')
            try:
                cfg['gap_days'] = max(0, min(3650, int(form.get('response_gap_days', 120))))
            except (TypeError, ValueError):
                raise Failure(400, 'Пауза между замерами должна быть числом от 0 до 3650 суток') from None
            cfg['level_band'] = 'auto'      # ≈ 5.8: уровень на двух шкалах стоит отдельной полосой, положение подбирается по данным
            if form.get('response_mode', 'all') != 'all':      # выгрузка контрольных и/или рабочих горизонтов (нового в 5.8 нет)
                cfg['mode'] = form['response_mode']
                cfg['working_view'] = form.get('response_working_view', 'combined')
        elif module == 'well_dashboard':
            kind = form.get('dashboard_kind', 'withdrawal')
            periods = dashboard_periods(source, settings, mapping)[kind]
            cfg.update(kind=kind, periods=pick('dashboard_periods', periods, []) or None)
            cfg['method'] = form.get('dashboard_method')
            cfg['delta'] = float(form.get('dashboard_delta', 500.)) if form.get('dashboard_fixed') else None
            cfg['asof'] = _date(form.get('dashboard_asof') or latest_date(raw))
            cfg['threshold'] = float(form.get('dashboard_threshold', 10.))
            cfg['alignment'] = form.get('dashboard_alignment', 'well')
            gdi_saved = current.get('well_dashboard', {}).get('gdi', {})
            g = source.get('gdi')
            seasons = ordered(g.season[g.season.ne('')]) if g is not None and 'season' in g else []
            gcfg = {'n': 0, 'orientation': 'standard', 'curves': True, 'db_curves': True, 'crosshair': True,
                    'show_excluded': True, 'seasons': []}
            for name, field in GDI_DASHBOARD:
                value = form.get('dashboard_gdi_' + name, gdi_saved.get(field, gcfg[field]))
                gcfg[field] = [s for s in map(str, value or []) if s in seasons] if field == 'seasons' else value
            cfg['gdi'] = gcfg
            cfg['charts'] = pick('dashboard_charts', list(well_charts.LABELS))
        options[module] = cfg
    options['modules'] = mods
    options['wells'] = ordered(selected)
    return options, source, raw


def krs_pairs_cfg(data: Data, wells: list[str], manual: str, seasons: list[str] | None = None,
                  years: list[str] | None = None, periods: list[str] | None = None) -> list[dict[str, Any]]:
    """Пары дат ИД для выгрузки: по одной на ремонт выбранных сезонов (``seasons`` — год начала сезона = год ремонта; пусто — все ремонты) и выбранных скважин:
    [{'well', 'before', 'after', 'year'}]. ``years`` — годы ремонтов явно (главнее сезонов: подпись сезона у ГДИ лета может не совпасть с годом ремонта);
    ``periods`` — период (отбор / закачка / нейтральный) ГДИ после ремонта, как в справке; пусто — любой. Подсказка — последнее надёжное ГДИ до ремонта и первое надёжное после (справка КРС); ручные пары главнее."""
    from atlas.domain import DatasetKind
    from atlas.modules import gdi_summary
    if DatasetKind.GDI not in data:
        return []
    rows = gdi_summary.study_rows(data[DatasetKind.GDI], float(data.settings.get('r2_threshold', .95)))
    rep = gdi_summary.repairs(data.get(DatasetKind.KRS_WORKS), data.get(DatasetKind.KRS_PLAN))
    chosen = {int(y) for y in years or [] if str(y).isdigit()} or gdi_summary.season_years(seasons)
    pairs = gdi_summary.krs_pairs(rows, rep, chosen, gdi_summary.parse_pairs(manual), wells or None)
    if periods:
        cfg = data.settings
        keep = {gdi_summary.normalize_slice(v) for v in periods}
        pairs = [x for x in pairs if not x['year'] or gdi_summary.period_of(pd.Timestamp(x['after']), cfg.get('season_schedule'),
                                                                           *(cfg.get('season_start', 11), cfg.get('season_end', 4))) in keep]
    return [{'well': x['well'], 'before': _date(x['before']), 'after': _date(x['after']), 'year': x['year']} for x in pairs]


def water_cfg(form: Mapping[str, Any], data: Data) -> dict[str, Any]:
    """«Вынос воды и водный фактор»: те же параметры, что у раздела (сезоны, старт, график, ось X, направление оси)."""
    from .modules.water import WaterModule
    module = WaterModule()
    seasons = module.options('periods', data, {})
    chosen = form.get('waterfactor_periods')
    params = {'periods': seasons[-5:] if chosen is None else [str(p) for p in chosen if str(p) in seasons],
              'start': form.get('waterfactor_start', 0.0), 'metric': form.get('waterfactor_metric', 'all'),
              'xaxis': form.get('waterfactor_xaxis', 'volume'), 'inverse': form.get('waterfactor_inverse', True)}
    return module.spec.coerce(params)


def gis_tiles_cfg(form: Mapping[str, Any], raw: Mapping[str, pd.DataFrame]) -> dict[str, Any]:
    """«ГИС и ГВК: плитка»: параметры вида ``tile`` раздела (скважины, пачки, сезоны, ручные границы осей ГНТ и Кг).
    Скважины не выбраны ни разу — первые три, как на экране; выбор есть, но пуст — ничего (решает инженер)."""
    from .modules.gis import GisModule
    wells = ordered(raw['gis_packs']['well'].astype(str).unique())
    chosen = form.get('gis_tiles_wells')
    params = {'view': 'tile', 'wells': wells[:3] if chosen is None else [str(w) for w in chosen if str(w) in wells],
              'packs': [str(p) for p in form.get('gis_tiles_packs') or []], 'seasons': [str(p) for p in form.get('gis_tiles_seasons') or []]}
    for key in ('gnt_min', 'gnt_max', 'kg_min', 'kg_max'):
        params[key] = form.get('gis_tiles_' + key, '')
    return GisModule.spec.coerce(params)


def with_gis_tiles(plan, data: Data, options: Mapping[str, Any]):
    """Графики плитки «ГНТ и Кг» добавляются к плану 5.8 (его код о них не знает): тот же расчёт, что на экране раздела."""
    from functools import partial
    from atlas.engine.core.reporting import FigureJob
    from .modules.gis import GisModule
    from .render import to_plotly
    if GIS_TILES not in options['modules']:
        return plan
    try:
        result = GisModule().run(data, options[GIS_TILES])
    except ParamError as exc:
        raise Failure(400, str(exc)) from None

    def figure(chart, well, pack):
        fig = to_plotly(chart)
        fig.update_layout(meta={'module': GIS_TILES, 'wells': [well], 'periods': [pack]})
        return fig
    style = options.get('style', {})
    for chart in result.charts:
        rest = chart.id.removeprefix('gis-tile-')      # id = «скважина-пачка»; номер скважины может содержать дефис, поэтому сверяем со списком
        well = next((w for w in sorted(options[GIS_TILES]['wells'], key=len, reverse=True) if rest.startswith(w + '-')), rest.split('-', 1)[0])
        pack = rest[len(well) + 1:]
        plan.jobs.append(FigureJob('ГИС · ' + chart.title, partial(figure, chart, well, pack), style, GIS_TILES))
    for table in result.tables:
        name = 'ГИС_плитка_' + table.id
        plan.tables[name] = table.frame
        plan.module_tables.setdefault(GIS_TILES, {})[name] = table.frame
    return plan


def with_water(plan, data: Data, options: Mapping[str, Any]):
    """Графики и таблица «Выноса воды» добавляются к плану 5.8: их строит модуль Атласа 6 (код 5.8 о нём не знает)."""
    from functools import partial
    from atlas.engine.core.reporting import FigureJob
    from .modules.water import WaterModule
    from .render import to_plotly
    if WATERFACTOR not in options['modules']:
        return plan
    params = options[WATERFACTOR]
    result = WaterModule().run(data, params)

    def figure(chart):
        fig = to_plotly(chart)
        fig.update_layout(meta={'module': WATERFACTOR, 'wells': [], 'periods': [s.facets.get('Сезон', s.name) for s in chart.series]})
        return fig
    style = options.get('style', {})
    plan.jobs.extend(FigureJob('Вынос воды · ' + chart.title, partial(figure, chart), style, WATERFACTOR) for chart in result.charts)
    for table in result.tables:
        name = 'Вынос_воды_' + table.id
        plan.tables[name] = table.frame
        plan.module_tables.setdefault(WATERFACTOR, {})[name] = table.frame
    return plan


def with_elpro(plan, data: Data, options: Mapping[str, Any]):
    """Суточные графики скважин «Производительность» с выбранными рядами ЭЛПРО — по одному на скважину и режим.
    Тот же модуль Атласа 6, что на экране: 5.8 рядов ЭЛПРО не знает."""
    from functools import partial
    from atlas.engine.core.reporting import FigureJob
    from .modules.production import ProductionModule
    from .render import to_plotly
    from . import legend_order
    cfg = options.get('production') or {}
    if not cfg.get('elpro') or 'production' not in options['modules'] or 'elpro' not in data:
        return plan
    module = ProductionModule()

    def figure(chart, well, periods):
        fig = to_plotly(chart)
        fig.update_layout(meta={'module': 'production', 'wells': [well], 'periods': periods})
        return fig
    mode = legend_order.mode_of(data.settings)
    for kind, values in cfg['periods'].items():
        for well in ordered(cfg['wells']) if values else []:
            params = module.spec.coerce({'mode': 'individual', 'kind': kind, 'groups': cfg['groups'], 'wells': [well],
                                         'periods': values, 'elpro': cfg['elpro'], 'view': 'curve',
                                         'direction': cfg.get('direction', 'number')})
            result = module.run(data, params)
            plan.jobs.extend(FigureJob(f'Производительность с рядами ЭЛПРО · скважина № {well} · {kind_name(kind)}',
                                       partial(figure, chart, well, values), options.get('style', {}), 'production')
                             for chart in (legend_order.apply(c, mode) for c in result.charts) if chart.id == 'production-curve')
    return plan


def kind_name(kind: str) -> str:
    return 'Отбор' if kind == 'withdrawal' else 'Закачка'


def pressure_cfg(form: Mapping[str, Any], data: Data) -> dict[str, Any]:
    """Кроссплот давлений: параметры сохранённого вида раздела (формат 5.8) и «Построение при экспорте»."""
    from .domain import DatasetKind
    from .modules import pressure
    saved = pressure.saved_panel(data.settings)
    raw = data.raw[DatasetKind.PRESSURE_MATCH]
    cfg = copy.deepcopy(dict(saved)) if saved else pressure.config(pressure.PressureModule.spec.coerce({}), raw, data.settings)
    cfg['split'] = form.get('pressure_pm_export_split', 'all')
    return cfg


def pack_options(form: Mapping[str, Any], data: Data) -> dict[str, Any]:
    """Форма «Пакет по фонду»: все скважины фонда, все периоды, график «Производительность» по каждой скважине."""
    kinds = [k for k in form.get('pack_kinds', list(PACK_KINDS)) if k in PACK_KINDS]
    if not kinds:
        raise Failure(400, 'Выберите отбор или закачку')
    base = {'modules': ['production'], 'production_view': 'curve', 'production_split': 'well',
            'exclusions': form.get('exclusions', True)}
    base.update({k: v for k, v in form.items() if k.startswith('style_')})
    # Свой фильтр вкладки: группы и скважины пакета передаются модулю добычи (не заданные — все скважины фонда).
    for part in ('groups', 'wells'):
        if form.get('pack_' + part) is not None:
            base['production_' + part] = list(form['pack_' + part])
    for kind in PACK_KINDS:
        if kind not in kinds:
            base['production_periods_' + kind] = []
        elif form.get('pack_periods_' + kind) is not None:
            if not form['pack_periods_' + kind]:
                raise Failure(400, 'Выберите сезоны, по которым строить кривые (%s)' % PACK_KINDS[kind][2].lower())
            base['production_periods_' + kind] = list(form['pack_periods_' + kind])
    return base


def optimized_png(png: bytes, colors: int = 48) -> bytes:
    """Палитровый PNG без дизеринга: линии и текст на белом остаются чёткими, файл в 3–4 раза легче."""
    import io

    from PIL import Image
    with Image.open(io.BytesIO(png)) as image:
        out = io.BytesIO()
        image.convert('RGB').quantize(colors=colors, method=Image.MEDIANCUT, dither=Image.NONE).save(out, 'PNG', optimize=True)
        return out.getvalue()


def _word_meta(job, _params, _payload) -> dict:
    """Описание графика (модуль, скважины, периоды) для подписи — в процессе-исполнителе."""
    return dict(job.render().layout.meta or {})


def _word_png(job, params, caption_h) -> tuple:
    """(PNG, ширина, высота в мм) графика в размер на листе — в процессе-исполнителе."""
    lay, font, font_size, look = params
    return word_export.render_png(job.render(), lay, caption_h, font, font_size, look)


def _archive_work(job, params, _payload) -> list:
    """[(формат, байты, ошибка)] графика во всех форматах архива — в процессе-исполнителе; сбой построения — исключение."""
    formats, dpi, width_mm, height_mm, font, font_size, look = params
    figure = job.render()
    out = []
    for fmt in formats:
        try:
            out.append((fmt, figure_bytes(figure, fmt, dpi, width_mm, height_mm, font=font, font_size=font_size, look=look), None))
        except Exception as e:
            out.append((fmt, None, str(e)))
    return out


def _quality_work(job, params, _payload) -> list:
    """Находки проверки качества одного графика (``atlas/chart_qc.py``) — в процессе-исполнителе: тот же рисунок, что уйдёт в файл
    (ширина, шрифты и вид архива), PNG 150 DPI только ради сцены; сам график и файлы не меняются."""
    from atlas import chart_qc
    width_mm, height_mm, font, font_size, look = params
    scene: list = []
    figure_bytes(job.render(), 'png', 150, width_mm, height_mm, font=font, font_size=font_size, look=look, scene=scene)
    return [{k: f[k] for k in ('key', 'code', 'level', 'text')} for f in chart_qc.check(scene) if not f.get('skipped')]


def _pack_work(job, params, _payload) -> bytes:
    """PNG графика пакета (в процессе-исполнителе)."""
    dpi, image_w, image_h, font, font_size, look = params
    return optimized_png(figure_bytes(job.render(), 'png', dpi, image_w, image_h, compact=True, font=font, font_size=font_size, look=look))

def pack_label(template: str, section: str, number: int, well: str, kind: str, years: str) -> str:
    return template.format_map({'раздел': section, 'номер': number, 'скважина': well, 'режим': PACK_KINDS[kind][1], 'годы': years})


def years_of(d: pd.DataFrame, kind: str, periods) -> str:
    """«2020–2025»: годы первой и последней даты режима в выбранных периодах."""
    part = d[d.kind.eq(kind) & d.period.isin(periods)]
    dates = pd.to_datetime(part.date).dropna()
    if dates.empty:
        return ''
    a, b = int(dates.min().year), int(dates.max().year)
    return str(a) if a == b else f'{a}–{b}'


def captions_from(form: Mapping[str, Any], modules) -> dict[str, dict]:
    out = {}
    for m in modules:
        default = EXTRA_CAPTIONS.get(m) or DEFAULT_CAPTIONS.get(m, DEFAULT_CAPTIONS['well_dashboard'])
        out[m] = {'section': str(form.get('caption_section_' + m, default['section'])),
                  'start': int(form.get('caption_start_' + m, default['start'])),
                  'template': str(form.get('caption_template_' + m, default['template']))[:500]}
    return out


PACK_PREFIX = 'Пакет · '


def pack_form(form: Mapping[str, Any]) -> dict[str, Any]:
    """Форма для пакета по фонду: свои оформление и подписи пакета (``fmt_pack_*``, ``label_pack_*``) заменяют настройки «Производительности»."""
    out = dict(form)
    out.pop('fmt_production_doc', None)
    for key, value in form.items():
        for prefix in ('fmt_', 'label_'):
            if key.startswith(prefix + 'pack_') and value not in (None, ''):
                out[prefix + 'production_' + key[len(prefix) + 5:]] = value
    return out


def ggh_style(form: Mapping[str, Any], font_size, well: str | None = None) -> dict[str, Any]:
    """Оформление графика ГГХ: наборы данных и оси (``fmt_ggh_*``), подписи (``label_ggh_*``), шрифт и вид."""
    from .chart_style import merge_formats
    individual = chart_format.chart_documents(form)
    doc = chart_format.branch_formats(form).get('ggh')
    if well is not None:
        doc = merge_formats(doc, individual.get('ГГХ · ' + well))
    return {**chart_format.for_module(chart_format.configs(form), 'ggh'), 'labels': chart_labels.configs(form).get('ggh', {}),
            'font_size': font_size, 'look': look_from(form), 'doc': doc, 'individual': individual if well is None else {}}


def font_from(form: Mapping[str, Any]) -> tuple[str, Any]:
    """Шрифт и его размер (пт) из формы выгрузки; без них — стандартный шрифт и размер по умолчанию."""
    from atlas.engine.core.fonts import check
    try:
        return check(form.get('font'), form.get('font_size'))
    except ValueError as e:
        raise Failure(400, str(e)) from None


def files_from(form: Mapping[str, Any]) -> tuple[list[str], int, int]:
    formats = list(form.get('formats', ['svg', 'pdf']))
    if any(f not in ('svg', 'pdf', 'png', 'xlsx', 'csv') for f in formats):
        raise Failure(400, 'Форматы графиков: svg, pdf, png, xlsx, csv')
    try:
        dpi, width = int(form.get('dpi', 300)), int(form.get('width', 220))
    except (TypeError, ValueError):
        raise Failure(400, 'Разрешение и ширина должны быть числами') from None
    if dpi not in (300, 600, 1200):
        raise Failure(400, 'Разрешение PNG: 300, 600 или 1200 DPI')
    if not 80 <= width <= 300:
        raise Failure(400, 'Ширина графика: от 80 до 300 мм')
    return formats, dpi, width


def look_from(form: Mapping[str, Any]) -> str:
    """Вид графиков: ``excel`` — как диаграммы Excel (``figure_bytes(look='excel')``), иначе обычный."""
    look = form.get('look') or 'default'
    if look not in ('default', 'excel'):
        raise Failure(400, 'Вид графиков: обычный или как в Excel')
    return look


def height_from(form: Mapping[str, Any]) -> Optional[int]:
    """Высота графика, мм. Не задана (или 0) — подбирается по ширине и легенде, как в 5.8."""
    raw = form.get('height')
    if raw in (None, '', 0):
        return None
    try:
        height = int(raw)
    except (TypeError, ValueError):
        raise Failure(400, 'Высота должна быть числом') from None
    if not 40 <= height <= 400:
        raise Failure(400, 'Высота графика: от 40 до 400 мм')
    return height


def preset_values(form: Mapping[str, Any]) -> dict[str, Any]:
    """Поля формы, которые 5.8 сохраняет в шаблон (тот же отбор по именам)."""
    out = {}
    for field, value in form.items():
        if (field in PRESET_FIELDS or field.startswith(PRESET_PREFIXES)) and not field.endswith('__checklist'):
            if isinstance(value, (str, int, float, bool, list, tuple, dict)):
                try:
                    out[field] = json.loads(json.dumps(value, default=str))
                except (TypeError, ValueError):
                    pass
    return out


def sync_form(settings: Mapping[str, Any], prod_mode: str = 'curves') -> dict[str, Any]:
    """«Взять параметры из вкладок просмотра»: поля формы из сохранённых видов разделов (как в 5.8).
    Значение ``None`` — сбросить поле к умолчанию (в 5.8 поле удаляется из состояния)."""
    current = settings.get('panels', {})
    out: dict[str, Any] = {}
    for module in ('gdi', 'response', 'well_dashboard', 'pressure_match'):
        cfg = current.get(module, {})
        if module == 'well_dashboard':
            for name, _ in GDI_DASHBOARD:
                out['dashboard_gdi_' + name] = None
        if module == 'pressure_match':
            continue      # кроссплот берёт сохранённый вид раздела сам (см. pressure_cfg)
        target = 'dashboard' if module == 'well_dashboard' else module
        for field, value in cfg.items():
            out[target + '_' + field] = [_date(v) for v in value] if field == 'dates' else value
        if module == 'well_dashboard' and isinstance(cfg.get('gdi'), dict):
            for name, field in GDI_DASHBOARD:     # 5.8 подставляет их из dashboard_gdi при следующем показе
                if field in cfg['gdi']:
                    out['dashboard_gdi_' + name] = cfg['gdi'][field]
    for module, panel in (('production', 'prod_0'), ('histograms', 'hist_0')):
        cfg = current.get('group_totals' if module == 'production' and prod_mode == 'groups' else panel, {})
        for field, value in cfg.items():
            if field == 'periods' and isinstance(value, dict):
                for kind, chosen in value.items():
                    out[f'{module}_periods_{kind}'] = chosen
            elif field == 'periods' and isinstance(value, list):
                out[f"{module}_periods_{cfg.get('kind', 'withdrawal')}"] = value
            else:
                out[module + '_' + field] = value
    for field, value in settings.get('chart_style', {}).items():
        out['style_' + field] = value
    return out


# ---------- маршруты ----------

class Plans:
    """Последние планы выгрузки: предпросмотр и формирование не пересобирают перечень графиков."""

    def __init__(self, size=4):
        self.size, self.items, self.lock = size, OrderedDict(), threading.Lock()

    def get(self, key, build):
        with self.lock:
            if key in self.items:
                self.items.move_to_end(key)
                return self.items[key]
        value = build()
        with self.lock:
            self.items[key] = value
            while len(self.items) > self.size:
                self.items.popitem(last=False)
        return value


def routes(projects: Projects, *, gdi_only=False) -> list[Route]:
    plans = Plans()
    memory_file = "gdi_export_form.json" if gdi_only else export_memory.FILE

    def endpoint(work):
        async def handler(request: Request):
            try:
                raw = await request.body() if request.method == 'POST' else b''
                body = json.loads(raw) if raw.strip() else {}
            except ValueError:
                return error(400, 'Тело запроса должно быть JSON')
            if not isinstance(body, dict):
                return error(400, 'Тело запроса должно быть объектом JSON')
            try:
                out = await run_in_threadpool(work, request, body)
            except Failure as e:
                return error(e.status, str(e))
            except (ParamError, ValueError) as e:
                if 'изменен' in str(e):
                    return error(409, 'Проект изменён в другом окне (например, в версии 5.8). Обновите данные и повторите.')
                return error(400, str(e))
            except Conflict as e:
                return error(409, str(e))
            except KeyError as e:
                return error(404, str(e.args[0]) if e.args else 'Не найдено')
            except Exception:
                log.exception('Сбой экспорта %s', request.url.path)
                return error(500, 'Экспорт не завершен: внутренняя ошибка. Уже сохраненные файлы доступны в разделе «Проекты». '
                                  'Подробности в журнале.')
            return out if isinstance(out, Response) else JSONResponse(out)
        return handler

    def form_of(body) -> dict:
        form = body.get('form') or {}
        if not isinstance(form, dict):
            raise Failure(400, 'Параметры экспорта должны быть объектом')
        if gdi_only:
            selected = form.get('modules')
            form = {**form, 'modules': ['gdi'] if selected is None or (isinstance(selected, list) and 'gdi' in selected) else [],
                    'gis_enabled': False}
        return form

    def prepared(pid: str, form: dict):
        data = projects.data(pid)
        key = (pid, data.revision, json.dumps({k: v for k, v in form.items() if k not in ('width', 'height') and k != 'look' and not k.startswith(('word_', 'label_', 'fmt_'))}, sort_keys=True, ensure_ascii=False, default=str))

        def build():
            options, source, raw = options_from(form, data)
            if not options['modules'] or (not options['wells'] and not {'object_pressure', WATERFACTOR, GIS_TILES} & set(options['modules'])):
                return options, None, data
            if 'response' in options['modules']:
                from .domain import DatasetKind
                from .modules.an_report import object_pressure_of

                # У этой ветки тот же отфильтрованный источник, что у интерактивного раздела.
                source['response'] = data[DatasetKind.RESPONSE]
                source['response_object_pressure'] = object_pressure_of(data)[0]
            return options, with_elpro(with_gis_tiles(with_water(reporting.plan(source, data.mapping, data.settings, options, raw), data, options), data, options), data, options), data
        return plans.get(key, build)

    def need_plan(pid, form):
        options, plan, data = prepared(pid, form)
        if plan is None:
            raise Failure(400, 'Выберите модуль и хотя бы одну скважину для выгрузки.')
        return options, chart_labels.labelled(plan, form), data

    def metadata(pid, data, options, form):
        formats, dpi, width = files_from(form)
        m = projects.manifest(pid)
        return {'project': m['name'], 'version': VERSION_58, 'atlas': VERSION, 'revision': data.revision, 'options': options,
                'settings': data.settings, 'labels': {k: v for k, v in form.items() if k.startswith(('label_', 'fmt_'))}, 'formats': formats, 'dpi': dpi, 'width_mm': width, 'height_mm': height_from(form),
                **dict(zip(('font', 'font_size'), font_from(form))), 'look': look_from(form),
                'created_utc': dt.datetime.now(dt.timezone.utc).isoformat()}

    def result_json(result):
        return {'files': [p.name for p in map(_path, result.paths)], 'planned': result.planned, 'completed': result.completed,
                'chart_files': result.files, 'errors': result.errors}

    # --- запросы ---
    def form_choices(request, body):
        pid = request.path_params['pid']
        projects.manifest(pid)
        options = choices(projects.data(pid), request.query_params.get('exclusions', '1') != '0')
        if gdi_only:
            options['modules'] = [item for item in options['modules'] if item['id'] == 'gdi']
            options['default_modules'] = ['gdi'] if options['modules'] else []
            options.pop('ggh', None)
            options.pop('gis', None)
        return options

    def memory_get(request, body):
        pid = request.path_params['pid']
        projects.manifest(pid)
        return export_memory.read(projects.store.path(pid), filename=memory_file)

    def memory_save(request, body):
        pid = request.path_params['pid']
        projects.manifest(pid)
        return export_memory.write(projects.store.path(pid), body.get('form'), body.get('tab'), filename=memory_file)

    def memory_reset(request, body):
        pid = request.path_params['pid']
        projects.manifest(pid)
        export_memory.reset(projects.store.path(pid), filename=memory_file)
        return {'form': {}, 'tab': None}

    def plan_view(request, body):
        options, plan, _ = prepared(request.path_params['pid'], form_of(body))
        if plan is None:
            return {'modules': options['modules'], 'charts': [], 'tables': [],
                    'note': 'Выберите модуль и хотя бы одну скважину для выгрузки.'}
        return {'modules': options['modules'], 'charts': [{'name': j.name, 'module': j.module} for j in plan.jobs],
                'tables': list(plan.tables),
                'note': '' if plan.jobs else 'Нет графиков в этом выборе; расчетные таблицы доступны для экспорта.'}

    def preview_result(content, scene, form, name):
        if scene is None:
            return Response(content, media_type='image/png')
        import base64
        from . import chart_qc

        doc = chart_format.chart_documents(form).get(name, {})
        return {'image': 'data:image/png;base64,' + base64.b64encode(content).decode('ascii'),
                'scene': [e for e in scene if not e.get('missing')],
                'missing': [e['id'] for e in scene if e.get('missing')],
                'checks': chart_qc.check(scene, skip=doc.get('checks', {}).get('skip', ()))}

    def preview(request, body):
        form = form_of(body)
        _, plan, _ = need_plan(request.path_params['pid'], form)
        job = next((j for j in plan.jobs if j.name == body.get('chart')), None)
        if job is None:
            raise Failure(404, 'График не найден. Обновите предпросмотр.')
        _, _, width = files_from(form)
        font, font_size = font_from(form)
        scene = [] if body.get('scene') is True else None
        content = figure_bytes(job.render(), 'png', 150, width, height_from(form), font=font, font_size=font_size,
                               look=look_from(form), scene=scene)
        return preview_result(content, scene, form, job.name)

    def chart(request, body):
        """Тот же график предпросмотра как интерактивный: щелчок по точке исключает её (как в 5.8)."""
        from .contract import _chart_json
        from .axis_auto import auto_chart
        from .export_chart import to_chart
        pid, form = request.path_params['pid'], form_of(body)
        name = str(body.get('chart') or '')
        for_format = body.get('for_format') is True
        if for_format:
            form = {k: v for k, v in form.items() if not (k.startswith('fmt_') and (k.endswith('_doc') or k == 'fmt_chart_docs'))}
        if gdi_only and body.get('module') in ('ggh', 'pack'):
            raise Failure(404, 'Раздел экспорта недоступен в Атласе ГДИ.')
        if body.get('module') == 'ggh':
            from .ggh_report import format_figure
            well = name.removeprefix('ГГХ · ')
            frames = ggh_items(pid, form)
            if well not in frames:
                raise Failure(404, 'График не найден. Обновите предпросмотр.')
            return _chart_json(to_chart(format_figure(frames[well], well, ggh_style(form, None, well)), 'export-ggh', format_keys=True))
        if body.get('module') == 'pack':
            plan = pack_plan(pid, form)
            name = name.removeprefix(PACK_PREFIX)
        else:
            _, plan, _ = need_plan(pid, form)
        job = next((j for j in plan.jobs if j.name == name), None)
        if job is None:
            raise Failure(404, 'График не найден. Обновите предпросмотр.')
        fitted_response = job.module == 'response' and not for_format
        rendered = job.render(fit=fitted_response)
        result = to_chart(rendered, 'export-' + str(job.module or 'chart'), drawn_only=job.module == 'response', format_keys=for_format)
        if for_format and job.module == 'response' and form.get('response_zero_y2', True) is True and result.y2 is not None:
            result.y2.minimum = result.y2.maximum = result.y2.step = None
            result.y2.from_zero = True
            result.y2.style['fit'] = 'zero'
        return _chart_json(result if fitted_response else auto_chart(result))

    def series(request, body):
        """Названия наборов данных в графиках каждого модуля — подсказки для правил оформления (по первым графикам модуля)."""
        import re
        from .engine.modules.charts import RESPONSE_PRESSURE_LABELS
        from .engine.modules.response import EXCESS_LABEL, WELLHEAD_LABEL

        def series_names(figure):
            for trace in figure.data:
                if trace.visible is False:
                    continue
                meta = trace.meta if isinstance(trace.meta, dict) else {}
                name = meta.get('response_format_label') or trace.name or ''
                text = re.sub(r'^(№\s*\d+[^\s]*\s*·\s*|№\s*\d+\s*$)', '', str(name)).strip()
                if text:
                    yield text

        form = {k: v for k, v in form_of(body).items() if not k.startswith(('fmt_', 'label_'))}
        try:
            _, plan, _ = need_plan(request.path_params['pid'], form)
            jobs = plan.jobs
        except Failure:
            jobs = []
        found: dict = {}
        seen: dict = {}
        labels: dict = {}      # названия графика и осей первого графика каждого модуля — шаблон для полей «Подписи»
        for job in jobs:
            module = getattr(job, 'module', '') or ''
            if seen.get(module, 0) >= 2:
                continue
            seen[module] = seen.get(module, 0) + 1
            try:
                figure = job.render()
            except Exception:
                continue
            if module not in labels:
                lay = figure.layout
                wells = ', '.join(map(str, (lay.meta or {}).get('wells', []))) if isinstance(lay.meta, dict) else ''
                title = str(lay.title.text or '')
                labels[module] = {
                    'title': title.replace(wells, '{скважина}') if wells and wells in title else title,
                    'x': str(lay.xaxis.title.text or ''), 'y': str(lay.yaxis.title.text or ''),
                    'y2': str(lay.yaxis2.title.text or '') if 'yaxis2' in lay else ''}
            names = found.setdefault(module, [*RESPONSE_PRESSURE_LABELS.values(), EXCESS_LABEL, WELLHEAD_LABEL] if module == 'response' else [])
            names.extend(name for name in dict.fromkeys(series_names(figure)) if name not in names)
        own = []         # наборы данных выбранного графика (для вкладки «Отдельные графики»)
        job = next((j for j in jobs if j.name == body.get('chart')), None) if body.get('chart') else None
        if job is not None:
            own = list(dict.fromkeys(series_names(job.render())))
        from .modules._ggh import GAS, PARAMS
        found['ggh'] = [label for label, _, _ in PARAMS.values()] + [GAS[1]]
        return {'series': {m: v[:40] for m, v in found.items() if v}, 'labels': labels, 'chart': own[:40]}

    def archive(request, body):
        pid, form = request.path_params['pid'], form_of(body)
        options, plan, data = need_plan(pid, form)
        meta = metadata(pid, data, options, form)
        params = (meta['formats'], meta['dpi'], meta['width_mm'], meta.get('height_mm'), meta.get('font', 'times'), meta.get('font_size'), meta.get('look', 'default'))
        # один пул на весь план: графики модулей в том порядке, в каком их берёт export_plan
        groups: dict = {}
        for job in plan.jobs:
            groups.setdefault(getattr(job, 'module', '') or 'results', []).append(job)
        stream = render_pool.iter_run([j for js in groups.values() for j in js], _archive_work, params)
        try:
            result = export_plan(plan, projects.store, pid, meta['formats'], meta['dpi'], meta['width_mm'], meta, height_mm=meta.get('height_mm'),
                                 renderer=lambda jobs: itertools.islice(stream, len(jobs)))
        finally:
            stream.close()
        projects.store.event(pid, 'Экспорт', meta)
        return result_json(result)

    def quality(request, body):
        """Проверка качества всех графиков плана перед выгрузкой: что на файлах читается плохо. Только отчёт, файлы не создаются."""
        pid, form = request.path_params['pid'], form_of(body)
        options, plan, data = need_plan(pid, form)
        meta = metadata(pid, data, options, form)
        params = (meta['width_mm'], meta.get('height_mm'), meta.get('font', 'times'), meta.get('font_size'), meta.get('look', 'default'))
        jobs = list(plan.jobs)
        charts, failed = [], []
        for job, (found, error) in zip(jobs, render_pool.run(jobs, _quality_work, params)):
            if error is not None:
                failed.append({'График': job.name, 'Ошибка': error})
            else:
                charts.append({'name': job.name, 'module': getattr(job, 'module', ''), 'findings': found})
        bad = [c for c in charts if c['findings']]
        return {'checked': len(charts), 'with_findings': len(bad), 'charts': bad, 'errors': failed}

    def word_groups(plan, layout):
        """Графики по модулям (один документ на модуль) или все вместе, если выбран один документ."""
        from atlas.engine.core.config import MODULES
        if layout.merge:
            return [('all', 'Графики', list(plan.jobs))]
        groups: dict = {}
        for job in plan.jobs:
            groups.setdefault(getattr(job, 'module', '') or 'results', []).append(job)
        return [(m, EXTRA_MODULES.get(m) or MODULES.get(m, 'Результаты'), jobs) for m, jobs in groups.items()]

    def word_caption(figure, captions, counters, template_default=None):
        """(текст до номера, номер, текст после): номер вставляется полем Word, поэтому он выделен меткой."""
        from atlas.engine.core.documents import caption_for
        module = (figure.layout.meta or {}).get('module', 'gdi')
        cfg = {**captions.get(module, {})}
        if cfg.get('template'):
            cfg['template'] = cfg['template'].replace('{номер}', word_export.NUMBER_MARK)
        number = counters.get(module, int(cfg.get('start', 1)))
        text = caption_for(figure, '', {module: cfg}, counters)
        before, mark, after = word_export.caption_split(text)
        return before, (None if mark is None else number), after

    def word_items_pooled(jobs, lay, captions, font, font_size, look, progress=None):
        """То же, что ``word_items`` без ``only``, но графики строятся процессами: сначала у каждого берётся описание
        (по нему подписи и их нумерация подряд), затем в размер на листе рисуется сам график."""
        from types import SimpleNamespace
        cell = lay.cell()
        metas = render_pool.run(jobs, _word_meta)
        counters, errors, todo, caps = {}, [], [], {}
        for k, (job, (meta, failed)) in enumerate(zip(jobs, metas)):
            try:
                if failed is not None:
                    raise ValueError(failed)
                before, number, after = word_caption(SimpleNamespace(layout=SimpleNamespace(meta=meta)), captions, counters)
                item = word_export.Item(job.name, before, number, after, module=getattr(job, 'module', ''))
                caps[k] = word_export.caption_height(lay, item.text, cell)
                todo.append((k, item))
            except Exception as e:
                errors.append({'График': job.name, 'Формат': 'docx', 'Ошибка': str(e)})
        items = []
        drawn = render_pool.iter_run(jobs, _word_png, (lay, font, font_size, look), payloads=[caps.get(k) for k in range(len(jobs))], indices=[k for k, _ in todo])
        for n, ((k, item), (result, failed)) in enumerate(zip(todo, drawn), 1):
            if failed is None:
                item.png, item.w, item.h = result
                items.append(item)
            else:
                errors.append({'График': item.name, 'Формат': 'docx', 'Ошибка': failed})
            if progress:
                progress(n)
        return items, errors

    def word_sizes(jobs, lay, captions, font, font_size, look):
        """Подписи и размеры всех графиков без их рисования (предпросмотр): описания берутся процессами, размер всех — по первому графику."""
        from types import SimpleNamespace
        cell, counters, items, shape = lay.cell(), {}, [], None
        for job, (meta, failed) in zip(jobs, render_pool.run(jobs, _word_meta)):
            if failed is not None:
                raise ValueError(failed)
            before, number, after = word_caption(SimpleNamespace(layout=SimpleNamespace(meta=meta)), captions, counters)
            item = word_export.Item(job.name, before, number, after, module=getattr(job, 'module', ''))
            cap_h = word_export.caption_height(lay, item.text, cell)
            if shape is None:
                item.png, item.w, item.h = word_export.render_png(job.render(), lay, cap_h, font, font_size, look)
                shape = (item.h / item.w, cap_h)
            else:
                item.w, item.h = word_export.fit(lay, shape[0], cap_h)
            items.append(item)
        return items

    def word_items(jobs, layout, captions, font, font_size, dpi=None, look='default', only=None, progress=None):
        """Готовые к вёрстке графики. ``only`` (предпросмотр) — какие строить по-настоящему; остальные берут размеры у первого."""
        from dataclasses import replace
        lay = replace(layout, dpi=dpi) if dpi else layout
        if only is None:
            return word_items_pooled(jobs, lay, captions, font, font_size, look, progress)
        counters, items, errors, shape = {}, [], [], None
        cell = lay.cell()
        for k, job in enumerate(jobs):
            real = only is None or k in only or shape is None
            try:
                figure = job.render()
                before, number, after = word_caption(figure, captions, counters)
                item = word_export.Item(job.name, before, number, after, module=getattr(job, 'module', ''))
                cap_h = word_export.caption_height(lay, item.text, cell)
                if real:
                    item.png, item.w, item.h = word_export.render_png(figure, lay, cap_h, font, font_size, look)
                    shape = shape or (item.h / item.w, cap_h)
                else:
                    item.w, item.h = word_export.fit(lay, shape[0], cap_h)
                items.append(item)
            except Exception as e:
                if only is not None:
                    raise
                errors.append({'График': job.name, 'Формат': 'docx', 'Ошибка': str(e)})
            if progress:
                progress(k + 1)
        return items, errors

    def word(request, body):
        from atlas.engine.core.export import safe_name
        pid, form = request.path_params['pid'], form_of(body)
        options, plan, data = need_plan(pid, form)
        if not plan.jobs:
            raise Failure(400, 'Нет графиков для Word-отчета')
        layout = word_export.layout_from(form)
        captions = captions_from(form, options['modules'])
        for template in (c['template'] for c in captions.values()):
            _check_caption(template)
        font, font_size = font_from(form)
        meta = {**metadata(pid, data, options, form), 'captions': captions, 'word': {k: v for k, v in form.items() if k.startswith('word_')}}
        name = projects.manifest(pid)['name']
        paths, errors, done, checks = [], [], 0, []
        exports = projects.store.path(pid) / 'exports'
        exports.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='pending_word_', dir=str(exports)) as tmp:
            for module, label, jobs in word_groups(plan, layout):
                items, local = word_items(jobs, layout, captions, font, font_size, look=look_from(form))
                errors.extend(local)
                if not items:
                    continue
                checks.extend(word_export.check_layout(layout, items))
                target = Path(tmp) / 'document.docx'
                word_export.build_docx(items, layout, name + ' · ' + label, local, target=target)
                done += len(items)
                paths.append(projects.store.save_export_file(pid, safe_name(label) + '.docx', target, {**meta, 'module': module, 'errors': local}))
        if not paths:
            raise Failure(400, 'Word не создан: ни один график не построился. ' + (errors[0]['Ошибка'] if errors else ''))
        return {'files': [p.name for p in map(_path, paths)], 'planned': len(plan.jobs), 'completed': done, 'chart_files': len(paths), 'errors': errors,
                'layout_checks': word_export.merge_checks(checks)}

    def word_preview(request, body):
        """Лист будущего документа картинкой: тот же расчёт, что у ``word``; строятся только графики показанного листа."""
        import base64
        pid, form = request.path_params['pid'], form_of(body)
        options, plan, data = need_plan(pid, form)
        if not plan.jobs:
            raise Failure(400, 'Нет графиков для предпросмотра')
        layout = word_export.layout_from(form)
        captions = captions_from(form, options['modules'])
        for template in (c['template'] for c in captions.values()):
            _check_caption(template)
        font, font_size = font_from(form)
        groups = word_groups(plan, layout)
        doc = min(max(int(body.get('doc') or 0), 0), len(groups) - 1)
        module, label, jobs = groups[doc]
        # размеры по первому графику, затем уточняются для графиков показанного листа
        from dataclasses import replace
        lay150, look = replace(layout, dpi=200), look_from(form)      # переменная историческая: предпросмотр строится в 200 DPI, чтобы лист был чёток при 100 % и выше
        items = word_sizes(jobs, lay150, captions, font, font_size, look)
        page = max(1, int(body.get('page') or 1))
        rows = word_export.paginate(layout, items)
        shown = [i for row in rows[min(page, len(rows)) - 1] for i in row]
        for k in shown:         # рисуются только графики показанного листа; подписи и размеры остальных уже известны
            cap_h = word_export.caption_height(lay150, items[k].text, lay150.cell())
            items[k].png, items[k].w, items[k].h = word_export.render_png(jobs[k].render(), lay150, cap_h, font, font_size, look)
        image, pages = word_export.preview_png(layout, items, page, {i: items[i].png for i in shown if items[i].png},
                                           scale=min(max(float(body.get('scale') or 3.0), 2.0), 9.0),
                                           project=projects.manifest(pid)['name'] + ' · ' + label)
        pw, ph = layout.page()
        return {'layout_checks': word_export.check_layout(layout, items),
                'documents': [{'id': m, 'label': lb, 'charts': len(js)} for m, lb, js in groups], 'doc': doc, 'page': min(page, pages), 'pages': pages,
                'exact': bool(layout.per_page), 'page_mm': [pw, ph], 'image_mm': [round(items[shown[0]].w), round(items[shown[0]].h)] if shown else [0, 0],
                'png': 'data:image/png;base64,' + base64.b64encode(image).decode('ascii')}

    def save_frames(pid, tmp, stem, frames, info):
        """Данные графиков Word-отчёта (строки, по которым они построены) одной таблицей в exports."""
        name_, content = data_file(stem, frames=frames)
        target = Path(tmp) / name_
        target.write_bytes(content)
        return projects.store.save_export_file(pid, name_, target, info)

    def pack(request, body):
        """Один щелчок: Word и PDF «6 графиков на листе A4» отдельно для отбора и закачки по всем скважинам фонда."""
        from atlas.engine.core.export import figure_bytes
        from atlas.engine.modules import production
        pid, form = request.path_params['pid'], form_of(body)
        data = projects.data(pid)
        template = str(form.get('pack_template') or PACK_TEMPLATE)[:500]
        _check_caption(template, PACK_FIELDS)
        formats = [f for f in form.get('pack_formats', ['docx', 'pdf']) if f in ('docx', 'pdf', 'xlsx')]
        try:
            per_page = int(form.get('pack_per_page', PACK_PER_PAGE))
            dpi = int(form.get('pack_dpi', PACK_DPI))
        except (TypeError, ValueError):
            raise Failure(400, 'Число графиков на листе и разрешение должны быть числами') from None
        if per_page not in PACK_LAYOUTS:
            raise Failure(400, 'Графиков на листе: 2, 4 или 6')
        if dpi not in (150, 200, 250, 300):
            raise Failure(400, 'Разрешение графиков пакета: 150, 200, 250 или 300 DPI')
        columns, (image_w, image_h) = PACK_LAYOUTS[per_page]
        if not formats:
            raise Failure(400, 'Выберите Word, PDF или данные графиков')
        options, source, raw = options_from(pack_options(form, data), data)
        if not options['wells']:
            raise Failure(400, 'В проекте нет скважин с эксплуатацией для пакета графиков.')
        plan = chart_labels.labelled(reporting.plan(source, data.mapping, data.settings, options, raw), pack_form(form), prefix=PACK_PREFIX)     # подписи и оформление, как у остальных графиков
        d = production.periods(source['production'], data.settings['season_start'], data.settings['season_end'])
        meta = metadata(pid, data, options, {})
        pack_font, pack_font_size = font_from(form)
        name = projects.manifest(pid)['name']
        paths, errors, planned, done = [], [], 0, 0
        by_kind = {kind: [j for j in plan.jobs if j.name.startswith(label + ' · ')] for kind, (_, _, label) in PACK_KINDS.items()}
        every = [j for jobs in by_kind.values() for j in jobs]
        # графики независимы: рисуем процессами на всех ядрах (PXG_WORKERS, лимит по памяти); результат тот же, что подряд
        rendered = render_pool.iter_run(every, _pack_work, (dpi, image_w, image_h, pack_font, pack_font_size, look_from(form)))
        for kind, (section_default, _, label) in PACK_KINDS.items():
            jobs = by_kind[kind]
            if not jobs:
                continue
            planned += len(jobs)
            section = str(form.get('pack_section_' + kind) or section_default)
            years = years_of(d, kind, options['production']['periods'][kind])
            entries = []
            for job in jobs:
                well = job.name.split(' · ', 1)[1]
                png, failed = next(rendered)
                if failed is None:
                    entries.append((png, pack_label(template, section, len(entries) + 1, well, kind, years)))
                else:
                    errors.append({'График': job.name, 'Формат': 'pack', 'Ошибка': failed})
            done += len(entries)
            if not entries:
                continue
            stem = 'Приложение_' + {'withdrawal': 'отбор', 'injection': 'закачка'}[kind]
            exports = projects.store.path(pid) / 'exports'
            exports.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='pending_pack_', dir=str(exports)) as tmp:
                info = {**meta, 'module': 'pack', 'kind': kind, 'charts': len(entries), 'per_page': per_page}
                if 'docx' in formats:
                    class Items:
                        def __len__(self):
                            return len(entries)

                        def items(self):
                            return ((text, png) for png, text in entries)
                    target = Path(tmp) / (stem + '.docx')
                    report_docx(Items(), name, per_page=per_page, image_mm=(image_w, image_h), title=False, columns=columns,
                                labeler=lambda png, text: text, render=lambda png: png, target=target)
                    paths.append(projects.store.save_export_file(pid, stem + '.docx', target, info))
                if 'pdf' in formats:
                    target = grid_pdf(entries, Path(tmp) / (stem + '.pdf'), columns, per_page // columns,
                                      {'Title': stem.replace('_', ' '), 'Author': 'Газовый атлас'})
                    paths.append(projects.store.save_export_file(pid, stem + '.pdf', target, info))
                if 'xlsx' in formats:
                    name_, content = data_file(stem + '_данные', figures=[(j.name, j.render()) for j in jobs])
                    target = Path(tmp) / name_
                    target.write_bytes(content)
                    paths.append(projects.store.save_export_file(pid, name_, target, info))
        if not paths:
            raise Failure(400, 'Нет графиков для пакета: в выбранном режиме нет данных.')
        projects.store.event(pid, 'Экспорт', {**meta, 'module': 'pack'})
        return {'files': [p.name for p in map(_path, paths)], 'planned': planned, 'completed': done,
                'chart_files': len(paths), 'errors': errors}

    def ggh(request, body):
        """Word с графиками ГГХ: страница на скважину — график, таблица, подпись (``atlas/ggh_report.py``)."""
        from . import ggh_report
        from .domain import DatasetKind
        from .modules._ggh import MIN_POINTS, well_horizon, wells_of
        pid, form = request.path_params['pid'], form_of(body)
        data = projects.data(pid)
        if DatasetKind.GGH not in data or data[DatasetKind.GGH].empty:
            raise Failure(400, 'В проекте нет данных ГГХ: загрузите их в разделе «Импорт данных» → «ГГХ».')
        frame = data[DatasetKind.GGH]
        try:
            start, dpi = int(form.get('ggh_start', 1)), int(form.get('ggh_dpi', PACK_DPI))
        except (TypeError, ValueError):
            raise Failure(400, 'Первый номер рисунка и качество графиков должны быть числами') from None
        if not 1 <= start <= 100000:
            raise Failure(400, 'Первый номер рисунка: от 1 до 100000')
        if dpi not in (150, 200, 250, 300):
            raise Failure(400, 'Качество графиков: 150, 200, 250 или 300 DPI')
        section = str(form.get('ggh_section') or 'В').strip()[:12] or 'В'
        horizons = [str(h) for h in form.get('ggh_horizons') or []]
        wanted = [str(w) for w in form.get('ggh_wells') or []]
        pool = wells_of(frame, horizons or None, 1)
        wells = [w for w in pool if not wanted or w in set(wanted)]
        if not wells:
            raise Failure(400, 'Нет скважин для выгрузки: выберите скважины или горизонты с данными ГГХ.')
        errors, items = [], []
        for w in wells:
            part = frame[frame.well.astype(str) == w]
            if len(part) < MIN_POINTS:
                errors.append({'График': 'Скважина ' + w, 'Формат': 'docx', 'Ошибка': 'Замеров меньше двух: график не строится'})
                continue
            items.append({'well': w, 'frame': part, 'horizon': well_horizon(part)})
        if not items:
            raise Failure(400, 'У выбранных скважин меньше двух замеров ГГХ: графики не строятся.')
        font, font_size = font_from(form)
        style = ggh_style(form, font_size)
        content = ggh_report.build_docx(items, start=start, section=section, dpi=dpi, font=font if font != 'default' else 'times', style=style)
        exports = projects.store.path(pid) / 'exports'
        exports.mkdir(exist_ok=True)
        info = {'module': 'ggh', 'charts': len(items), 'section': section, 'start': start, 'dpi': dpi}
        with tempfile.TemporaryDirectory(prefix='pending_ggh_', dir=str(exports)) as tmp:
            target = Path(tmp) / GGH_NAME
            target.write_bytes(content)
            saved = projects.store.save_export_file(pid, GGH_NAME, target, info)
            saved_all = [saved]
            if form.get('ggh_data'):
                saved_all.append(save_frames(pid, tmp, Path(GGH_NAME).stem + '_данные', [i['frame'] for i in items], info))
        projects.store.event(pid, 'Экспорт', info)
        return {'files': [_path(p).name for p in saved_all], 'planned': len(wells), 'completed': len(items), 'chart_files': len(saved_all), 'errors': errors}

    def gis(request, body):
        """Word «ГИС и ГВК»: страница на скважину — рисунок и таблица изменения ГВК (``atlas/gis_report.py``)."""
        from . import gis_report
        from .domain import DatasetKind
        from .engine.core.config import ordered
        pid, form = request.path_params['pid'], form_of(body)
        data = projects.data(pid)
        if DatasetKind.GIS_PACKS not in data or data[DatasetKind.GIS_PACKS].empty:
            raise Failure(400, 'В проекте нет таблицы пачек «Базы ГИС»: загрузите её через «Импорт данных».')
        frame = data[DatasetKind.GIS_PACKS]
        try:
            start, dpi = int(form.get('gis_start', 1)), int(form.get('gis_dpi', PACK_DPI))
        except (TypeError, ValueError):
            raise Failure(400, 'Первый номер рисунка и качество графиков должны быть числами') from None
        if not 1 <= start <= 100000:
            raise Failure(400, 'Первый номер рисунка: от 1 до 100000')
        if dpi not in (150, 200, 250, 300):
            raise Failure(400, 'Качество графиков: 150, 200, 250 или 300 DPI')
        wanted = {str(w) for w in form.get('gis_wells') or []}
        names = frame['well'].astype(str)
        items = [{'well': w, 'frame': frame[names == w]} for w in ordered(names.unique()) if not wanted or w in wanted]
        items = [item for item in items if item['frame']['gvk_abs_m'].notna().any()]
        if not items:
            raise Failure(400, 'Нет скважин для выгрузки: у выбранных нет замеров ГВК в «Базе ГИС».')
        content = gis_report.build_docx(items, start=start, dpi=dpi, title=form.get('fmt_title') != 'hide')
        exports = projects.store.path(pid) / 'exports'
        exports.mkdir(exist_ok=True)
        info = {'module': 'gis', 'charts': len(items), 'start': start, 'dpi': dpi}
        with tempfile.TemporaryDirectory(prefix='pending_gis_', dir=str(exports)) as tmp:
            target = Path(tmp) / GIS_NAME
            target.write_bytes(content)
            saved_all = [projects.store.save_export_file(pid, GIS_NAME, target, info)]
            if form.get('gis_data'):
                saved_all.append(save_frames(pid, tmp, Path(GIS_NAME).stem + '_данные', [i['frame'] for i in items], info))
        projects.store.event(pid, 'Экспорт', info)
        return {'files': [_path(p).name for p in saved_all], 'planned': len(items), 'completed': len(items), 'chart_files': len(saved_all), 'errors': []}

    def gis_sums(request, body):
        """Excel «Σ hi × Кг»: интервалы выбранных сезонов и скважин, все числа — формулы (``atlas/gis_xlsx.py``)."""
        from . import gis_xlsx
        from .domain import DatasetKind
        from .engine.modules import gis_hikg
        pid, form = request.path_params['pid'], form_of(body)
        data = projects.data(pid)
        if DatasetKind.GIS_INTERVALS not in data or data[DatasetKind.GIS_INTERVALS].empty:
            raise Failure(400, 'В проекте нет таблицы интервалов «Базы ГИС»: загрузите её через «Импорт данных».')
        part = gis_hikg.prepare(data[DatasetKind.GIS_INTERVALS])
        wanted = {str(w) for w in form.get('gis_wells') or []}
        seasons = {str(s) for s in form.get('gis_seasons') or []}
        if wanted:
            part = part[part['well'].astype(str).isin(wanted)]
        if seasons:
            part = part[part['season'].isin(seasons)]
        if part.empty:
            raise Failure(400, 'За выбранные скважины и сезоны нет интервалов ГИС: проверьте выбор.')
        content = gis_xlsx.build(part)
        exports = projects.store.path(pid) / 'exports'
        exports.mkdir(exist_ok=True)
        info = {'module': 'gis', 'kind': 'hikg', 'seasons': sorted(seasons), 'wells': len(wanted) or 'все'}
        with tempfile.TemporaryDirectory(prefix='pending_gis_hikg_', dir=str(exports)) as tmp:
            target = Path(tmp) / GIS_HIKG_NAME
            target.write_bytes(content)
            saved = projects.store.save_export_file(pid, GIS_HIKG_NAME, target, info)
        projects.store.event(pid, 'Экспорт', info)
        return {'files': [_path(saved).name], 'planned': len(part), 'completed': len(part), 'chart_files': 0, 'errors': []}

    def bundle(request, body):
        pid = request.path_params['pid']
        names = body.get('files') or []
        known = {p.name: p for p in projects.store.exports(pid)}
        missing = [n for n in names if n not in known]
        if not names or missing:
            raise Failure(400, 'Нет созданных файлов для общего скачивания.' if not names else 'Файл не найден: ' + missing[0])
        path = bundle_exports(projects.store, pid, [known[n] for n in names], {'version': VERSION_58})
        return {'file': _path(path).name}

    def save_preset(request, body):
        pid = request.path_params['pid']
        name = str(body.get('name') or '').strip()
        if not name:
            raise Failure(400, 'Введите название шаблона')
        m = projects.manifest(pid)
        cfg = copy.deepcopy(m.get('settings', {}))
        cfg.setdefault('export_presets', {})[name] = preset_values(form_of(body))
        expected = body.get('revision') if isinstance(body.get('revision'), int) else None
        saved = projects.store.commit(pid, settings=cfg, expected=expected, action='Шаблон экспорта')
        return projects.summary(saved)

    def sync(request, body):
        pid = request.path_params['pid']
        return sync_form(projects.data(pid).settings)

    def pack_plan(pid, form):
        from atlas.engine.modules import production
        data = projects.data(pid)
        options, source, raw = options_from(pack_options(form, data), data)
        if not options['wells']:
            raise Failure(400, 'В проекте нет скважин с эксплуатацией для пакета графиков.')
        return chart_labels.labelled(reporting.plan(source, data.mapping, data.settings, options, raw), pack_form(form), prefix=PACK_PREFIX)

    def ggh_items(pid, form):
        from .domain import DatasetKind
        from .modules._ggh import MIN_POINTS, well_horizon, wells_of
        data = projects.data(pid)
        if DatasetKind.GGH not in data or data[DatasetKind.GGH].empty:
            raise Failure(400, 'В проекте нет данных ГГХ: загрузите их в разделе «Импорт данных» → «ГГХ».')
        frame = data[DatasetKind.GGH]
        horizons = [str(h) for h in form.get('ggh_horizons') or []]
        wanted = {str(w) for w in form.get('ggh_wells') or []}
        wells = [w for w in wells_of(frame, horizons or None, 1) if not wanted or w in wanted]
        return {w: frame[frame.well.astype(str) == w] for w in wells if len(frame[frame.well.astype(str) == w]) >= MIN_POINTS}

    def extras(request, body):
        """Перечень графиков «Пакета по фонду» и «ГГХ» для предпросмотра (если они включены в выгрузку)."""
        pid, form = request.path_params['pid'], form_of(body)
        wanted = form.get('modules') or []
        charts = []
        if 'pack' in wanted:
            charts += [{'name': PACK_PREFIX + j.name, 'module': 'pack'} for j in pack_plan(pid, form).jobs]
        if 'ggh' in wanted:
            charts += [{'name': 'ГГХ · ' + w, 'module': 'ggh'} for w in ggh_items(pid, form)]
        return {'charts': charts}

    def extras_preview(request, body):
        """Картинка одного графика пакета или ГГХ в том виде, как он попадёт в файл (150 DPI)."""
        from . import ggh_report
        pid, form = request.path_params['pid'], form_of(body)
        name = str(body.get('chart') or '')
        font, font_size = font_from(form)
        scene = [] if body.get('scene') is True else None
        if name.startswith('ГГХ · '):
            frames = ggh_items(pid, form)
            well = name.split(' · ', 1)[1]
            if well not in frames:
                raise Failure(404, 'График не найден. Обновите предпросмотр.')
            style = ggh_style(form, font_size, well)
            content = ggh_report.figure_png(frames[well], well, 150, font if font != 'default' else 'times', style, scene)
            return preview_result(content, scene, form, name)
        job = next((j for j in pack_plan(pid, form).jobs if PACK_PREFIX + j.name == name), None)
        if job is None:
            raise Failure(404, 'График не найден. Обновите предпросмотр.')
        try:
            per_page = int(form.get('pack_per_page', PACK_PER_PAGE))
        except (TypeError, ValueError):
            per_page = PACK_PER_PAGE
        _, (image_w, image_h) = PACK_LAYOUTS.get(per_page, PACK_LAYOUTS[PACK_PER_PAGE])
        content = figure_bytes(job.render(), 'png', 150, image_w, image_h, compact=True, font=font,
                               font_size=font_size, look=look_from(form), scene=scene)
        return preview_result(content, scene, form, name)

    E = endpoint
    base = '/api/projects/{pid}/export'
    routes = [
        Route(base + '/form', E(form_choices)),
        Route(base + '/memory', E(memory_get)),
        Route(base + '/memory', E(memory_save), methods=['POST']),
        Route(base + '/memory/reset', E(memory_reset), methods=['POST']),
        Route(base + '/plan', E(plan_view), methods=['POST']),
        Route(base + '/preview', E(preview), methods=['POST']),
        Route(base + '/chart', E(chart), methods=['POST']),
        Route(base + '/series', E(series), methods=['POST']),
        Route(base + '/archive', E(archive), methods=['POST']),
        Route(base + '/word', E(word), methods=['POST']),
        Route(base + '/word-preview', E(word_preview), methods=['POST']),
        Route(base + '/extras', E(extras), methods=['POST']),
        Route(base + '/extras-preview', E(extras_preview), methods=['POST']),
        Route(base + '/pack', E(pack), methods=['POST']),
        Route(base + '/ggh', E(ggh), methods=['POST']),
        Route(base + '/gis', E(gis), methods=['POST']),
        Route(base + '/gis-hikg', E(gis_sums), methods=['POST']),
        Route(base + '/bundle', E(bundle), methods=['POST']),
        Route(base + '/quality', E(quality), methods=['POST']),
        Route(base + '/presets', E(save_preset), methods=['POST']),
        Route(base + '/sync', E(sync)),
    ]
    if gdi_only:
        excluded = {'extras', 'extras-preview', 'pack', 'ggh', 'gis', 'gis-hikg'}
        routes = [route for route in routes if route.path.rsplit('/', 1)[-1] not in excluded]
    return routes



XLSX_ROWS = 1_048_575


def data_file(stem: str, figures=None, frames=None) -> tuple[str, bytes]:
    """(имя, содержимое) книги XLSX с данными графиков; если строк больше лимита Excel — CSV."""
    from .engine.core.export import csv_bytes, xlsx_bytes
    from .engine.core.figure_data import figure_table
    table = pd.concat([figure_table(f, name) for name, f in figures], ignore_index=True) if figures is not None else pd.concat(frames, ignore_index=True)
    if len(table) > XLSX_ROWS:
        return stem + '.csv', csv_bytes(table)
    return stem + '.xlsx', xlsx_bytes({'Данные': table})


def _path(p) -> Path:
    return Path(p)


def _check_caption(template: str, allowed=('раздел', 'номер', 'скважина', 'горизонт', 'период', 'модуль')):
    """Неизвестное поле подписи — понятная ошибка до формирования (тот же разбор, что ``caption_for``)."""
    import string
    try:
        fields = [f for _, f, s, c in string.Formatter().parse(template) if f is not None and (f not in allowed or s or c)]
    except ValueError:
        raise Failure(400, 'Шаблон подписи: незакрытая фигурная скобка') from None
    if fields:
        raise Failure(400, 'Неизвестное поле подписи: ' + str(fields[0]) + '. Допустимы: ' + ', '.join('{' + v + '}' for v in allowed))


def attachment(content: bytes, name: str, mime: str) -> Response:
    return Response(content, media_type=mime, headers={'Content-Disposition': f"attachment; filename*=UTF-8''{quote(name)}"})
