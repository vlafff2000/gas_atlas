"""Доступ к проектам. Пока — адаптер к хранилищу 5.8 (``atlas/engine/core/storage.py``):
те же папки, тот же формат, обе версии видят одни проекты, настройки и исключения.

Таблицы снимка читает и индексирует ``atlas.engine.core.performance.Project`` из 5.8 (тот же код, те же кэши):
диск читается один раз на снимок; вид с исключёнными точками и сезонами пересобирается при новой ревизии.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import os
import re
import threading
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any, Iterable, Mapping

import pandas as pd

from atlas.engine.core import exclusions, gis_import
from atlas.engine.core.config import DEFAULT_SETTINGS, ROOT, STORAGE, natural_key, ordered
from atlas.engine.core.history import filter_details
from atlas.engine.core.performance import Project as FrameCache
from atlas.engine.core.storage import Store
from atlas.engine.core import storage_path
from atlas import navigation
from atlas.engine.modules import response, seasons
from atlas.engine.core.config import parse_wells

from .contract import Data, MissingData, ParamError
from .domain import DatasetKind
from . import group_colors, model_source, well_filter

_CACHE_PROJECTS = 3
WARM_ROWS = 100_000     # меньшие проекты и так открываются мгновенно
KNOWN = {k.value: k for k in DatasetKind}

# Настройки, которые интерфейс 6 может менять напрямую, с проверкой значения (как поля «Настроек» 5.8).
_month = lambda v: not isinstance(v, bool) and float(v) == int(v) and 1 <= int(v) <= 12   # noqa: E731
_names = lambda v: isinstance(v, str) or (isinstance(v, list) and all(isinstance(x, (str, int)) for x in v))  # noqa: E731
def _chart_formats(v: Any) -> bool:
    from .chart_style import clean_store      # ParamError с понятным текстом уходит пользователю как есть
    clean_store(v)
    return len(json.dumps(v, ensure_ascii=False)) <= 1_000_000


EXPORT_ANY_CHARTS = 300            # «Любой график»: сколько графиков помнят свои настройки
EXPORT_ANY_BYTES = 512_000


def _export_any(v: Any) -> bool:
    """Экспорт → «Любой график»: ``{'last': {module, chart, params}, 'charts': {'раздел::график': настройки}}``.
    Сами настройки проверяются при выгрузке (``export_any.settings_of``); здесь — только форма и размер."""
    if not isinstance(v, dict) or set(v) - {'last', 'charts'}:
        return False
    last = v.get('last')
    if last is not None and not (isinstance(last, dict) and set(last) <= {'module', 'chart', 'params'}
                                 and all(isinstance(last.get(k, ''), str) for k in ('module', 'chart'))
                                 and isinstance(last.get('params', {}), dict)):
        return False
    charts = v.get('charts', {})
    if not isinstance(charts, dict) or len(charts) > EXPORT_ANY_CHARTS:
        return False
    if not all(isinstance(k, str) and len(k) <= 600 and isinstance(x, dict) for k, x in charts.items()):
        return False
    return len(json.dumps(v, ensure_ascii=False)) <= EXPORT_ANY_BYTES


EDITABLE_SETTINGS = {
    'r2_threshold': lambda v: 0 <= float(v) <= 1,
    'season_start': _month,
    'season_end': _month,
    'season_format': lambda v: v in ('dash', 'slash'),
    'legend_order': lambda v: v in ('asc', 'module'),     # порядок подписей в легенде: по возрастанию или как задал модуль
    'auto_seasons': lambda v: isinstance(v, bool),
    'gdi_confirmed_points': lambda v: isinstance(v, list) and all(isinstance(x, str) for x in v),   # подтверждённые сомнительные точки ГДИ
    'show_neutral_periods': lambda v: isinstance(v, bool),
    'season_gap_days': lambda v: not isinstance(v, bool) and float(v) == int(v) and 1 <= int(v) <= 365,
    'season_rate_share': lambda v: not isinstance(v, bool) and 0 < float(v) <= 50,
    'season_schedule': lambda v: v in (None, '') or (isinstance(v, str) and bool(sum(seasons.parse_schedule(v), []))),
    'peak_windows': lambda v: v is None or (isinstance(v, list) and all(isinstance(x, list) and len(x) == 2 for x in v)),
    'auto_peaks': lambda v: isinstance(v, bool),
    'peak_factor': lambda v: not isinstance(v, bool) and 1 < float(v) <= 20,
    'manometer_wells': _names,
    'response_auto_outliers': lambda v: isinstance(v, bool),
    # Состав меню: имена страниц 5.8 (``app/ui/navigation.PAGES``); None — меню по умолчанию.
    'visible_pages': lambda v: v is None or (isinstance(v, list) and all(navigation.ALIASES.get(x, x) in navigation.PAGES for x in v)),
    'working_horizons': lambda v: isinstance(v, list) and all(isinstance(h, str) for h in v),
    'chart_style': lambda v: isinstance(v, dict) and all(k in ('points', 'legend', 'grid', 'autoscale') and isinstance(x, bool)
                                                         for k, x in v.items()),
    # Цвета таблиц ГИС 5.4 в XLSX: вид пачки («покрышка», …) или «низкий Кг» → HEX; пустой словарь — значения по умолчанию.
    # Фильтр скважин (группы и скважины) — сквозной для всех модулей; None — фильтр снят.
    'well_filter': well_filter.valid,
    # Фильтр скважин каждой вкладки экспорта (своя выгрузка на каждой вкладке); хранится в проекте.
    'export_filters': well_filter.valid_tabs,
    # Экспорт → «Любой график»: последний выбор и настройки выгрузки каждого графика; хранится в проекте.
    'export_any': _export_any,
    # Оформление графиков проекта: тема (все графики) и типы (разделы); проверка — ``chart_style.clean_store``.
    'chart_formats': _chart_formats,
    # Общий шрифт графиков проекта: times (по умолчанию) / base / arial_narrow.
    'chart_font': lambda v: v in ('times', 'base', 'arial_narrow'),
    'an_colors': lambda v: isinstance(v, dict) and all(isinstance(k, str) and len(k) <= 40 and isinstance(x, str)
                                                       and re.fullmatch(r'#?[0-9A-Fa-f]{6}', x) for k, x in v.items()),
}
SETTING_LABELS = {'response_auto_outliers': 'Автоисключение вылетов реагирования', 'season_format': 'Вид названий сезонов', 'legend_order': 'Порядок подписей в легенде', 'r2_threshold': 'Порог R²', 'season_start': 'Первый месяц сезона отбора (1–12)',
                  'season_end': 'Последний месяц сезона отбора (1–12)', 'manometer_wells': 'Скважины с глубинными манометрами',
                  'auto_seasons': 'Определять сезоны по накопленному расходу', 'show_neutral_periods': 'Показывать нейтральные периоды в списках сезонов', 'season_gap_days': 'Минимальная пауза (нейтральный период), сут',
                  'season_rate_share': 'Порог расхода, % от типичного', 'season_schedule': 'Расписание периодов', 'peak_windows': 'Пиковые окна',
                  'auto_peaks': 'Искать пиковые режимы по расходу', 'peak_factor': 'Пик: во сколько раз выше медианы сезона',
                  'visible_pages': 'Разделы меню', 'working_horizons': 'Рабочие горизонты', 'chart_style': 'Оформление графиков',
                  'well_filter': 'Фильтр скважин', 'export_filters': 'Фильтры вкладок экспорта',
                  'export_any': 'Настройки «Любого графика»', 'chart_formats': 'Оформление графиков проекта', 'chart_font': 'Шрифт графиков'}


def _setting_value(name: str, value: Any) -> Any:
    """Значение в том виде, в каком его пишет 5.8."""
    if name == 'r2_threshold':
        return float(value)
    if name in ('season_start', 'season_end', 'season_gap_days'):
        return int(value)
    if name == 'season_schedule':      # список [дата, вид]; пустой текст снимает расписание
        return [list(x) for x in seasons.parse_schedule(value)[0]] or None if value else None
    if name == 'peak_factor':
        return float(value)
    if name == 'season_rate_share':
        return float(value)
    if name == 'manometer_wells':      # как ``parse_wells`` 5.8: «№», запятые, пробелы, естественный порядок
        return parse_wells(value if isinstance(value, str) else ', '.join(str(x) for x in value))
    if name == 'well_filter':
        return well_filter.clean(value)
    if name == 'export_filters':
        return well_filter.clean_tabs(value)
    if name == 'chart_formats':
        from .chart_style import clean_store
        return clean_store(value)
    if name == 'visible_pages':
        return list(navigation.DEFAULT) if value is None else [navigation.ALIASES.get(x, x) for x in value]
    return value


class Conflict(RuntimeError):
    """Проект изменён параллельно (например, в 5.8). Текст — для пользователя."""


class ProjectInfo:
    """Сведения о проекте для модулей «Обзор», «Исключенные точки», «История фильтра».
    Журнал и каталог читаются по запросу: другим модулям они не нужны."""

    def __init__(self, pid: str, manifest: Mapping[str, Any], store: Store, cache: FrameCache):
        self.id, self.name, self.demo = pid, manifest.get('name', ''), bool(manifest.get('demo'))
        self.tables = dict(manifest.get('tables', {}))
        self._store, self._cache = store, cache

    def history(self) -> pd.DataFrame:
        """Журнал действий 5.8: «Дата», «Действие», «Подробности» (JSON), новые сверху, до 500 записей."""
        return self._store.history(self.id)

    def catalog(self) -> dict[str, Any]:
        """Состав проекта как в 5.8 (``Project.catalog``): строки, скважины, даты по наборам."""
        return self._cache.catalog()


class Projects:
    def __init__(self, root=STORAGE, warm: bool = False):
        self.store = Store(root)
        if Path(root).resolve() == STORAGE and not os.environ.get('GAS_ATLAS_STORAGE'):
            storage_path.adopt(STORAGE, storage_path.others(STORAGE, ROOT))      # проекты второй папки хранения не теряются
        self.store.migrate_uuid_folders()
        self.warm = warm        # после открытия большого проекта готовить суточный набор «Поскважинного анализа» в фоне
        self._lock = threading.RLock()
        self._frames: OrderedDict[tuple, FrameCache] = OrderedDict()
        self._views: OrderedDict[tuple, Data] = OrderedDict()

    # --- список и создание ---
    def list(self) -> list[dict[str, Any]]:
        return [self.summary(m) for m in self.store.list()]

    @staticmethod
    def summary(m: Mapping[str, Any]) -> dict[str, Any]:
        settings = m.get('settings', {})
        return {'id': m['id'], 'name': m['name'], 'object': m.get('object') or m['name'], 'object_set': bool(m.get('object')), 'demo': bool(m.get('demo')), 'updated': m['updated'], 'version': m.get('version'),
                'revision': m.get('revision', 0), 'storage_engine': m.get('storage_engine', 'parquet'), 'tables': dict(m.get('tables', {})),
                'settings': {k: settings.get(k) for k in EDITABLE_SETTINGS},
                'menu': navigation.visible(settings),     # разделы 5.8, показанные в меню (как в боковой панели 5.8)
                'excluded': len(settings.get('excluded_points', {}))}

    def create_demo(self, large: bool = False, rows: Mapping[str, Any] | None = None) -> str:
        """Демо-объект; ``large`` — большой объём для проверки скорости (``atlas.engine.core.demo_large``)."""
        if large:
            from atlas.engine.core.demo_large import DEFAULTS, create_large_demo
            sizes = {k: int(v) for k, v in (rows or {}).items() if k in DEFAULTS and v is not None}
            return create_large_demo(self.store, **sizes)
        from atlas.engine.core import pressure_demo
        from atlas.engine.core.demo import demo_frames
        pid = self.store.create('Демонстрационный объект', demo=True)
        frames = demo_frames()
        frames['pressure_match'] = pressure_demo.frame()
        self.store.commit(pid, frames=frames, action='Демонстрационные данные')
        return pid

    def manifest(self, pid: str) -> dict[str, Any]:
        try:
            return self.store.manifest(pid)
        except (ValueError, FileNotFoundError):
            raise KeyError(f'Нет проекта {pid}') from None

    # --- данные ---
    def _cache(self, pid: str, m: Mapping[str, Any]) -> FrameCache:
        key = (pid, m.get('snapshot'))
        with self._lock:
            if key not in self._frames:
                for stale in [k for k in self._frames if k[0] == pid]:
                    self._frames.pop(stale).release()
                self._frames[key] = FrameCache(self.store.root, pid, m.get('snapshot'), tuple(m.get('tables', {})))
                while len(self._frames) > _CACHE_PROJECTS:
                    self._frames.popitem(last=False)[1].release()
            self._frames.move_to_end(key)
            return self._frames[key]

    def _raw_frames(self, pid: str, m: Mapping[str, Any]) -> dict[str, pd.DataFrame]:
        """Исходные таблицы с идентификаторами точек (``_point_id``)."""
        cache = self._cache(pid, m)
        return {n: cache.raw(n) for n in m.get('tables', {}) if n in KNOWN and m['tables'][n]}

    def data(self, pid: str) -> Data:
        m = self.manifest(pid)
        key = (pid, m.get('snapshot'), m.get('revision'))
        with self._lock:
            if key in self._views:
                self._views.move_to_end(key)
                return self._views[key]
        cache = self._cache(pid, m)
        settings = {**DEFAULT_SETTINGS, **m.get('settings', {})}
        raw = self._raw_frames(pid, m)
        combined_response = response.with_survey(raw.get('response'), raw.get('pressure_survey'))
        if combined_response is not None:
            raw['response'] = combined_response
        unit_notes: list[str] = []
        for name in ('gis_packs', 'gis_intervals', 'gis_observations', 'gis_thermobaric', 'gis_filling', 'gis_annotations'):       # проекты, собранные старой выгрузкой: «№21», доли с процентами
            if name in raw and not raw[name].empty:
                raw[name], found = gis_import.tidy(raw[name])
                unit_notes += [n for n in found if n not in unit_notes]
        # Эксплуатация готовится как в 5.8: сезоны и индексы; остальное — только исключения.
        # ЭЛПРО — сырой набор для сверки с расходами: исключённые точки отбора на него не действуют
        others = {n: d for n, d in raw.items() if n not in ('production', 'elpro')}
        prepared = exclusions.apply(others, settings)
        response_outliers = None
        if settings.get('response_auto_outliers', True) and 'response' in prepared:
            from atlas.engine.modules.response_quality import filter_outliers
            prepared['response'], response_outliers = filter_outliers(prepared['response'], set(settings.get('manometer_wells') or []))
        shown, original = dict(prepared), dict(others)
        if 'elpro' in raw:
            shown['elpro'] = original['elpro'] = raw['elpro']
        if 'production' in raw:
            shown['production'] = cache.prepared('production', settings)
            original['production'] = cache.prepared('production', {**settings, 'excluded_points': {}})
        data = Data({KNOWN[n]: d for n, d in shown.items()}, {KNOWN[n]: d for n, d in original.items()},
                    settings.get('excluded_points', {}))
        data.settings, data.revision = settings, m.get('revision')
        data.gis_notes = unit_notes
        data.response_outliers = response_outliers
        mapping = {w: dict(v) for w, v in cache.catalog()['mapping'].items()}
        for well, value in m.get('groups', {}).items():
            mapping.setdefault(well, {}).update(value)
        data.mapping = mapping
        data.group_merges = cache.catalog().get('group_merges', {})      # написания групп, сведённые автоматически (подсказка инженеру)
        group_colors.set_known_groups(v.get('group') for v in mapping.values() if v.get('group'))
        data.project = ProjectInfo(pid, m, self.store, cache)
        data.wells = ordered(cache.catalog()['wells'])
        if self.warm and len(shown.get('production', ())) >= WARM_ROWS:
            self._warm_wells(data)
        with self._lock:
            for stale in [k for k in self._views if k[0] == pid]:
                self._views.pop(stale)
            self._views[key] = data
            while len(self._views) > _CACHE_PROJECTS:
                self._views.popitem(last=False)
        return data

    @staticmethod
    def _warm_wells(data: Data) -> None:
        """Суточный набор объекта (14–16 с на 2 млн строк) строится один раз; запрос пользователя ждёт тот же кэш, а не считает заново."""
        def build():
            try:
                from atlas.engine.modules import well_analysis
                well_analysis.dataset({k.value: data[k] for k in data}, data.settings, data.mapping)
            except Exception:       # прогрев необязателен: ошибку покажет сам раздел
                pass
        threading.Thread(target=build, name='warm-wells', daemon=True).start()

    def select(self, pid: str, needs, optional=(), flt=None) -> Data:
        data = self.data(pid)
        missing = [k for k in needs if k not in data or data[k].empty]
        if missing:
            raise MissingData(missing)
        keep = (*needs, *optional)
        out = Data({k: data[k] for k in keep if k in data}, {k: data.raw[k] for k in keep if k in data.raw}, data.excluded)
        out.settings, out.revision, out.mapping, out.wells = data.settings, data.revision, data.mapping, data.wells
        out.project = data.project
        if DatasetKind.RESPONSE in out:
            out.response_outliers = data.response_outliers
        if {DatasetKind.MODEL, DatasetKind.MODEL_OBJECT, DatasetKind.MODEL_CELLS} & set(keep):
            self._add_models(out)
        return well_filter.apply(out, flt)      # фильтр скважин вкладки (у каждой вкладки свой)

    @staticmethod
    def _add_models(data: Data) -> None:
        """Выбранные модели tNavigator — набор ``model`` (читаются из папок моделей, в проект не копируются)."""
        anchors = model_source.sources_of(data.settings)
        if not anchors:
            return
        frame, notes = model_source.frame(anchors)
        data.model_notes = notes
        if frame is not None:
            data._frames[DatasetKind.MODEL] = data.raw[DatasetKind.MODEL] = frame
        if model_source.cubes_on(data.settings):
            cubes, more = model_source.cubes_frame(anchors, model_source.cubes_range(data.settings), model_source.criterion_list_of(data.settings))
            data.model_notes += more
            if cubes is not None:
                data._frames[DatasetKind.MODEL_OBJECT] = data.raw[DatasetKind.MODEL_OBJECT] = cubes
        cells, more = model_source.cells_frame(anchors, model_source.cells_of(data.settings))
        data.model_notes += more
        if cells is not None:
            data._frames[DatasetKind.MODEL_CELLS] = data.raw[DatasetKind.MODEL_CELLS] = cells

    def options(self, pid: str, dataset: DatasetKind, column: str, flt=None) -> list[str]:
        data = self.data(pid)
        frame = data.raw.get(dataset)
        if frame is None or column not in frame:
            return []
        keep = well_filter.keep_set(data, flt)
        if keep is not None and 'well' in frame:      # списки вкладки показывают только оставленные фильтром скважины
            frame = frame[frame['well'].astype(str).isin(keep)]
        values = frame[column].dropna().astype(str)
        return sorted((v for v in values.unique() if v != ''), key=natural_key)

    def wells(self, pid: str) -> list[str]:
        """Скважины проекта: отбор/закачка, ГДИ и кроссплот давлений. По ним решается, показывать ли «Показать на карте»."""
        found: set[str] = set()
        for dataset in (DatasetKind.PRODUCTION, DatasetKind.GDI, DatasetKind.PRESSURE_MATCH):
            found.update(self.options(pid, dataset, 'well'))
        return sorted(found, key=natural_key)

    # --- изменения ---
    def _commit(self, pid: str, settings: dict, expected: int | None, action: str, details=None):
        try:
            return self.store.commit(pid, settings=settings, expected=expected, action=action, details=details)
        except ValueError as e:
            if 'изменен' in str(e):
                raise Conflict('Проект изменён в другом окне (например, в версии 5.8). Обновите данные и повторите.') from None
            raise

    def update_settings(self, pid: str, values: Mapping[str, Any], expected: int | None = None) -> dict[str, Any]:
        m = self.manifest(pid)
        cfg = copy.deepcopy(m.get('settings', {}))
        for name, value in values.items():
            check = EDITABLE_SETTINGS.get(name)
            try:
                ok = check is not None and check(value)
            except (TypeError, ValueError) as e:
                ok = False
                if name == 'chart_formats' and isinstance(e, ParamError):
                    raise                     # у оформления своя понятная ошибка: какое поле и что не так
                if name == 'season_schedule' and isinstance(e, ValueError) and e.args:
                    raise ParamError(f'Расписание периодов: {e.args[0]}') from None
            if not ok:
                raise ParamError(f'Недопустимое значение настройки «{SETTING_LABELS.get(name, name)}»')
            cfg[name] = _setting_value(name, value)
            if name == 'season_schedule':      # пиковые окна пишутся из того же файла расписания
                cfg['peak_windows'] = [list(x) for x in seasons.parse_schedule(value)[1]] or None if value else None
        # Действия журнала как в 5.8: «Состав меню» (с отметкой о показанном «Кроссплоте»; сброс — без неё),
        # «Оформление графиков», иначе «Изменение правил».
        action = 'Изменение правил'
        if set(values) == {'visible_pages'}:
            action = 'Состав меню'
            if values['visible_pages'] is not None:
                cfg['pressure_module_menu_seen'] = True
        elif set(values) == {'working_horizons'}:
            action = 'Выбор рабочих горизонтов'
        elif set(values) == {'chart_style'}:
            action = 'Оформление графиков'
        elif set(values) == {'well_filter'}:
            action = 'Фильтр скважин'
        elif set(values) == {'export_filters'}:
            action = 'Фильтры экспорта'
        elif set(values) == {'chart_formats'}:
            action = 'Оформление графиков проекта'
        elif set(values) == {'export_any'}:
            action = 'Настройки «Любого графика»'
        return self.summary(self._commit(pid, cfg, expected, action, {'changed': dict(values)}))

    def change_exclusions(self, pid: str, dataset: DatasetKind, add: Iterable[str] = (), remove: Iterable[str] = (),
                          reason: str = 'Исключено вручную', metric: str | None = None,
                          expected: int | None = None) -> dict[str, Any]:
        """Как ``PointControls.change`` в 5.8: одна операция — одна запись журнала с состоянием до и после."""
        m = self.manifest(pid)
        raw = self._raw_frames(pid, m)
        if dataset is DatasetKind.RESPONSE:
            combined = response.with_survey(raw.get('response'), raw.get('pressure_survey'))
            if combined is not None:
                raw['response'] = combined
        if dataset is DatasetKind.OBJECT_PRESSURE:
            from .modules.an_report import object_pressure_of
            derived = object_pressure_of(self.data(pid))[0]
            if derived is not None:
                original = raw.get('object_pressure')
                raw['object_pressure'] = pd.concat([original, derived], ignore_index=True) if original is not None else derived
        before = m.get('settings', {})
        cfg = copy.deepcopy(before)
        items = cfg.setdefault('excluded_points', {})
        reason = (reason or '').strip()[:300] or 'Исключено вручную'
        added = []
        for identifier in dict.fromkeys(str(i) for i in add):
            if identifier in items:
                continue
            # Реагирование: показатель (уровень / давление) — в самом идентификаторе точки, как в 5.8.
            field = metric or (identifier.rsplit(':', 1)[-1] if dataset is DatasetKind.RESPONSE else None)
            if dataset is DatasetKind.GIS_THERMOBARIC and identifier.startswith('gis_thermobaric:derived:'):
                from .modules._gis_pressure import derived_point_entry
                entry = derived_point_entry(raw.get('gis_thermobaric'), identifier, reason)
            else:
                entry = exclusions.entry(raw, dataset.value, identifier, field, reason)
            if entry is None:
                raise ParamError('Точка не найдена в данных проекта. Обновите страницу.')
            added.append(entry)
        removed = [str(i) for i in dict.fromkeys(remove) if str(i) in items]
        if not added and not removed:
            return {'added': 0, 'removed': 0, 'excluded': len(items), 'revision': m.get('revision')}
        operation, stamp = uuid.uuid4().hex, dt.datetime.now(dt.timezone.utc).isoformat()
        for entry in added:
            items[entry['id']] = {**entry, 'batch': operation, 'excluded_utc': stamp}
        for identifier in removed:
            items.pop(identifier, None)
        details = filter_details(raw, before, cfg, added, removed)
        saved = self._commit(pid, cfg, expected, 'Ручной фильтр точек', details)
        return {'added': len(added), 'removed': len(removed), 'excluded': len(items), 'revision': saved['revision']}

    def undo_exclusion(self, pid: str) -> dict[str, Any]:
        """«Отменить последнее исключение»: снимает всю последнюю операцию (пакет)."""
        items = self.manifest(pid).get('settings', {}).get('excluded_points', {})
        if not items:
            return {'added': 0, 'removed': 0, 'excluded': 0}
        latest = max(items.values(), key=lambda e: e.get('excluded_utc', ''))
        batch = latest.get('batch')
        ids = [k for k, v in items.items() if batch and v.get('batch') == batch] or [latest['id']]
        dataset = KNOWN[latest.get('module', 'gdi')]
        return self.change_exclusions(pid, dataset, remove=ids)

    def assign_groups(self, pid: str, changes: Mapping[str, Mapping[str, Any]], action: str = 'Назначение групп',
                      expected: int | None = None) -> dict[str, Any]:
        """Группы и подгруппы скважин (``manifest.groups``), как страница «Группы» 5.8.

        ``changes``: скважина -> {'group'?, 'subgroup'?}. Пустая группа — «Без группы», как в 5.8.
        Остальные назначения проекта не меняются."""
        if action not in ('Назначение групп', 'Автоматические подгруппы'):
            raise ParamError('Неизвестное действие с группами')
        if not isinstance(changes, Mapping) or not changes:
            raise ParamError('Нет изменений для сохранения')
        data = self.data(pid)
        known = set(data.wells)
        unknown = [str(w) for w in changes if str(w) not in known]
        if unknown:
            raise ParamError('Нет таких скважин в проекте: ' + ', '.join(unknown[:5]) + '. Обновите страницу.')
        groups = copy.deepcopy(self.manifest(pid).get('groups', {}))
        for well, value in changes.items():
            if not isinstance(value, Mapping) or not set(value) <= {'group', 'subgroup'}:
                raise ParamError('Назначение скважины: ожидаются поля group и subgroup')
            well = str(well)
            current = {'group': data.mapping.get(well, {}).get('group', 'Без группы'),
                       'subgroup': data.mapping.get(well, {}).get('subgroup', ''), **groups.get(well, {})}
            if 'group' in value:
                current['group'] = str(value['group'] or '').strip()[:200] or 'Без группы'
            if 'subgroup' in value:
                current['subgroup'] = str(value['subgroup'] or '').strip()[:200]
            groups[well] = current
        try:
            m = self.store.commit(pid, groups=groups, expected=expected, action=action,
                                  details={'wells': len(changes)})
        except ValueError as e:
            if 'изменен' in str(e):
                raise Conflict('Проект изменён в другом окне (например, в версии 5.8). Обновите данные и повторите.') from None
            raise
        return self.summary(m)

    def assign_object_categories(self, pid: str, changes: Mapping[str, Any],
                                 expected: int | None = None) -> dict[str, Any]:
        """Категории объектов кроссплота давлений — в сохранённом виде 5.8, где их вводит раздел «Категории»."""
        from .modules.pressure import CATEGORIES_JOURNAL, with_categories
        raw = self.data(pid).raw.get(DatasetKind.PRESSURE_MATCH)
        objects = [str(o) for o in raw.object.unique()] if raw is not None and not raw.empty else []
        settings = with_categories(self.manifest(pid).get('settings', {}), objects, changes)
        return self.summary(self._commit(pid, settings, expected, CATEGORIES_JOURNAL,
                                         {'object_groups': settings['panels']['pressure_match']['object_groups']}))

    def assign_well_categories(self, pid: str, changes: Mapping[str, Any], expected: int | None = None) -> dict[str, Any]:
        """Ручные категории скважин фонда по сезонам (``settings``): инженер может поменять подсказку."""
        from .modules.wells import WELL_CATEGORIES_JOURNAL, with_well_categories
        settings = with_well_categories(self.manifest(pid).get('settings', {}), changes)
        return self.summary(self._commit(pid, settings, expected, WELL_CATEGORIES_JOURNAL, {'wells': len(changes)}))

    def assign_gis_comments(self, pid: str, changes: Mapping[str, Any], expected: int | None = None) -> dict[str, Any]:
        """Ручные комментарии к столбцам плитки ГИС (``settings``): подпись ставит инженер."""
        from .modules import gis_tiles
        settings = gis_tiles.with_comments(self.manifest(pid).get('settings', {}), changes)
        return self.summary(self._commit(pid, settings, expected, gis_tiles.COMMENTS_JOURNAL, {'comments': len(changes)}))

    def assign_wf_status(self, pid: str, changes: Mapping[str, Any], expected: int | None = None) -> dict[str, Any]:
        """Ручные ячейки таблицы ВФ (``settings``): значение инженера важнее подсказки программы."""
        from .modules import an_wf_table
        settings = an_wf_table.with_overrides(self.manifest(pid).get('settings', {}), changes)
        return self.summary(self._commit(pid, settings, expected, an_wf_table.OVERRIDES_JOURNAL, {'cells': len(changes)}))

    def well_funds(self, pid: str) -> dict[str, Any]:
        """Таблица фондов скважин: итог, подсказка с причиной, признак ручного выбора."""
        from . import well_funds as well_fund
        m = self.manifest(pid)
        cache = self._cache(pid, m)
        groups = {w: v.get('group', '') for w, v in cache.catalog()['mapping'].items()}
        for well, value in m.get('groups', {}).items():
            if isinstance(value, dict) and value.get('group'):
                groups[well] = value['group']
        rows = well_fund.table(self._raw_frames(pid, m), groups, m.get('settings', {}))
        return {'funds': [{'id': k, 'label': v} for k, v in well_fund.FUNDS], 'wells': rows, 'revision': m.get('revision')}

    def assign_well_funds(self, pid: str, changes: Mapping[str, Any], expected: int | None = None) -> dict[str, Any]:
        """Фонды скважин проекта (``settings['well_funds']``): ручной выбор инженера важнее подсказки."""
        from . import well_funds as well_fund
        settings = well_fund.with_funds(self.manifest(pid).get('settings', {}), changes)
        self._commit(pid, settings, expected, 'Фонды скважин', {'wells': len(changes)})
        return self.well_funds(pid)

    def assign_well_horizons(self, pid: str, changes: Mapping[str, Any], expected: int | None = None) -> dict[str, Any]:
        """Горизонты контрольных скважин (``settings['well_horizons']``)."""
        from . import well_funds as well_fund
        settings = well_fund.with_horizons(self.manifest(pid).get('settings', {}), changes)
        self._commit(pid, settings, expected, 'Горизонты скважин', {'wells': len(changes)})
        return self.well_funds(pid)

    def import_well_funds(self, pid: str, content: bytes, name: str, expected: int | None = None) -> dict[str, Any]:
        """Фонды и горизонты из листа «скважина, фонд, горизонт»: записываются как ручной выбор инженера."""
        from . import well_funds as well_fund
        from .engine.core.tabular import read_content
        try:
            _, tables = read_content(content, name)
        except Exception as e:  # noqa: BLE001
            raise ParamError(f'Не удалось прочитать файл: {e}') from e
        funds = horizons = notes = None
        for raw in tables.values():
            try:
                funds, horizons, notes = well_fund.parse_sheet(raw)
                break
            except ParamError as e:
                error = e
        if funds is None:
            raise error
        settings = well_fund.with_funds(self.manifest(pid).get('settings', {}), funds)
        if horizons:
            settings = well_fund.with_horizons(settings, horizons)
        self._commit(pid, settings, expected, 'Импорт фондов скважин', {'wells': len(funds), 'horizons': len(horizons)})
        return {**self.well_funds(pid), 'imported': {'wells': len(funds), 'horizons': len(horizons), 'notes': notes}}

    # --- сохранённые параметры и расчёты ---
    def saved_state(self, pid: str, module, panel_index: int = 0) -> dict[str, Any]:
        m = self.manifest(pid)
        panels = m.get('settings', {}).get('panels', {})
        panel = panels.get(module.panel_key(panel_index))
        for old in module.panel_fallbacks(panel_index):
            if panel is None:
                panel = panels.get(old)
        history = []
        if module.history_action:
            rows = self.store.history(pid)
            for _, row in rows[rows['Действие'].eq(module.history_action)].iterrows():
                try:
                    details = json.loads(row['Подробности'])
                except ValueError:
                    continue
                history.append({'date': row['Дата'], 'params': module.load_state(details)})
        return {'panel': module.load_state(panel) if panel else None, 'history': history}

    def save_state(self, pid: str, module, params: dict[str, Any], data: Data, panel_index: int = 0) -> dict[str, Any]:
        m = self.manifest(pid)
        state = module.save_state(params, data)
        cfg = copy.deepcopy(m.get('settings', {}))
        cfg.setdefault('panels', {})[module.panel_key(panel_index)] = state
        if module.history_action:
            self.store.event(pid, module.history_action, state)
        return self.summary(self._commit(pid, cfg, None, 'Сохранение фильтров', {'module': module.spec.id}))
