"""Импорт данных в проект (раздел 5.8 «Импорт данных» и загрузка данных «Кроссплота давлений»).

Здесь только выбор данных и порядок шагов. Чтение файлов, распознавание шапки, проверка строк, слияние
и сопоставление факта с моделью — код 5.8: ``atlas/engine/core/loader.py``, ``tabular.py``, ``import_rules.py``,
``pressure_import.py``, ``profiles.py``; запись — ``Store.commit`` с теми же действиями журнала,
что пишет 5.8 («Импорт данных», «Результат импорта», «Импорт кроссплота давлений»).

Шаги: загрузить файлы (``upload``) → посмотреть распознавание (``inspect`` / ``sheet``) →
проверить (``check``) → применить (``apply``). Загруженные файлы и проверенный результат держатся
в памяти ядра до применения.
"""
from __future__ import annotations

import hashlib
import logging
import re
import tempfile
import threading
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any

import pandas as pd

from atlas.engine.core import elpro_import as elpro
from atlas.engine.core import gas_db_import, gdi_program_import, gdi_sand_import, gis_import, krs_import, krs_plan_file_import, krs_sprav_import, survey_import, water_monthly_import, well_geo_import
from atlas.engine.core import ggh_import as ggh
from atlas.engine.core import import_rules as rules
from atlas.engine.core import pressure_import as pq
from atlas.engine.core import plan_blocks, profiles, tabular
from atlas.engine.core.config import MODULES, ROOT
from atlas.engine.core.loader import column_map, detect_layout, load_file
from atlas.engine.core import pressure_demo
from atlas.engine.modules import seasons
from atlas.engine.core.templates import input_templates
from atlas.engine.core.well_import import REQUIRED

from .contract import Column, ParamError, Table, _table_json
from . import base_model, import_fix, model_source, quality
from . import folder_check, import_checklist
from .parallel import map_jobs
from .projects import Conflict, Projects

QUALITY_ROWS = 500
MAX_FILES = 200
BINARY = (b'PK', b'\xd0\xcf\x11\xe0')
TEXT = ('.txt', '.csv', '.dat')
POLICIES = {'new': 'Добавить, совпадения заменить новыми', 'old': 'Добавить, совпадения оставить прежними',
            'replace': 'Заменить целиком только импортируемые модули'}
PRESSURE_MODES = {'add': 'Добавить / обновить объекты', 'scenarios': 'Добавить сценарии к объектам (прежние сохраняются)',
                  'replace': 'Заменить все данные давлений'}
log = logging.getLogger(__name__)

GGH_MODES = {'merge': 'Добавить; при совпадении «скважина + дата» взять новую запись',
             'replace': 'Заменить все данные ГГХ проекта'}
DUPLICATES = {'first': 'Первая запись (как в Python-скрипте)', 'last': 'Последняя запись',
              'mean': 'Среднее значение', 'error': 'Остановить импорт'}
EXAMPLES = ROOT / 'examples'
ISSUE_COLUMNS = ['Файл', 'Лист', 'Строка', 'Уровень', 'Причина']
EDITOR_REQUIRED = {'production': ['well', 'date', 'q'], 'gdi': ['well', 'date', 'q'], 'response': ['well', 'date', 'horizon'],
                   'object_pressure': ['date', 'pressure'], 'plan': ['group', 'date', 'plan_volume'], 'water_factor': ['date', 'gas_in_place'], 'groups': ['well', 'group'], 'subgroups': ['well', 'subgroup']}


def ggh_well_horizon(values) -> str:
    names = [v for v in values if v]
    return max(set(names), key=names.count) if names else ''


def looks_ggh(raw: Any) -> bool:
    """Лист ГГХ: в строке шапки скважина, дата и ещё минимум два признака пробы (газ, горизонт, состав): одной «Скважина + Дата» мало."""
    if raw is None or raw.empty:
        return False
    row = ggh.find_header(raw)
    if row is None:
        return False
    fields = {ggh._field(v) for v in raw.iloc[row].tolist()}
    return len(fields - {None, 'well', 'date'}) >= 2


SPECIAL_KINDS = {'книга КРС': 'krs', 'БД давлений по замерам': 'survey', 'программа ГДИ': 'gdi_program', 'ГДИ на вынос песка': 'gdi_sand', 'справка о выполнении плана КР': 'krs_sprav', 'план КР на год': 'krs_plan_file', 'база ЭЛПРО': 'elpro', '«БД по учету газа»': 'gas', 'газогидрохимия (ГГХ)': 'ggh'}


def special_kind(tables: dict[str, pd.DataFrame], name: str = '') -> tuple[str, str]:
    """(вид, подпись) файла со своим разбором: elpro / gas / gis / geo / water / ggh; пусто — обычная таблица."""
    text = base_book(tables, name)
    if not text and any(looks_ggh(raw) for raw in tables.values()):
        text = 'газогидрохимия (ГГХ)'
    if not text:
        return '', ''
    kind = SPECIAL_KINDS.get(text) or ('geo' if text.startswith('файл положения') else 'water' if text.startswith('замеры воды')
                                       else 'gis' if text.startswith('таблица') else 'gas')
    return kind, text


def base_book(tables: dict[str, pd.DataFrame], name: str = '') -> str:
    """«БД_ЭЛПРО» или «БД по учету газа» Базы ПХГ: у них свой разбор (``elpro_load``, ``gas_db_load``). Общий импорт
    принял бы ЭЛПРО за расходы, а учёт газа — за вынос воды по объекту. Пусто, если книга обычная."""
    def head(sheet: str) -> set[str]:
        raw = tables.get(sheet)
        return set() if raw is None or raw.empty else {str(v).strip() for v in raw.iloc[0].tolist()}
    elpro_head = head('Данные')
    if {'Дата', 'Режим', 'ГСП', 'Скважина'} <= elpro_head and any(v.lower().startswith('y кру') for v in elpro_head):
        return 'база ЭЛПРО'
    if {'Режим', 'Дата', 'Файл', 'Лист'} <= head('БД'):
        return '«БД по учету газа»'
    if any(gis_import.detect(raw.iloc[0].tolist()) for raw in tables.values() if raw is not None and not raw.empty):
        return 'таблица «База ГИС»'
    if gdi_program_import.looks_like(tables):
        return 'программа ГДИ'
    if gdi_sand_import.looks_like(tables):
        return 'ГДИ на вынос песка'
    if krs_plan_file_import.looks_like(tables):
        return 'план КР на год'
    if krs_sprav_import.looks_like(tables):
        return 'справка о выполнении плана КР'
    if krs_import.looks_like(tables):
        return 'книга КРС'
    if survey_import.looks_like(tables):
        return 'БД давлений по замерам'
    if well_geo_import.looks_like(tables, Path(name).suffix.lower() in TEXT):
        return 'файл положения и перфорации скважин'
    if water_monthly_import.looks_like(tables, name):
        return 'замеры воды по месяцам'
    return ''


def module_label(value) -> str:
    return MODULES.get(value, 'Группы') if value != 'subgroups' else 'Подгруппы'


def preview_json(raw: pd.DataFrame) -> dict[str, Any]:
    """Первые строки листа как есть: номера строк соответствуют файлу."""
    text = raw.fillna('').astype(str)
    return {'columns': [f'Колонка {j + 1}' for j in range(raw.shape[1])], 'rows': text.values.tolist()}


def frame_table(tid: str, title: str, frame: pd.DataFrame, note: str = '') -> dict[str, Any]:
    frame = frame.drop(columns=[c for c in ('_point_id',) if c in frame]).reset_index(drop=True)
    frame.columns = [str(c) for c in frame.columns]
    return _table_json(Table(tid, title, frame, note=note))



def _load_job(job):
    """load_file для процесса; ошибка возвращается значением (её запись в замечания остаётся в основном процессе)."""
    path, mode, kind, punit, gunit, sheets, encoding, delimiter, duplicates = job
    try:
        return load_file(path, mode, kind, punit, gunit, sheet_options=sheets, encoding=encoding, delimiter=delimiter, duplicates=duplicates)
    except Exception as e:          # noqa: BLE001
        return Exception(str(e))

class Upload:
    def __init__(self, name: str, content: bytes):
        self.token = uuid.uuid4().hex
        self.name = Path(name or 'Файл').name or 'Файл'
        self.content = content
        self.sha = hashlib.sha256(content + self.name.encode()).hexdigest()   # как ключ листа в 5.8

    @property
    def binary(self) -> bool:
        return self.content.startswith(BINARY)


GDI_TABLES = frozenset({
    'gdi', 'production', 'construction', 'groups', 'subgroups', 'elpro',
    'krs_works', 'krs_priority', 'krs_plan', 'gdi_program', 'gdi_sand',
})
GDI_SPECIALS = frozenset({'elpro', 'krs', 'krs_sprav', 'krs_plan_file', 'gdi_program', 'gdi_sand'})


class Imports:
    def __init__(self, projects: Projects, *, gdi_only=False):
        self.gdi_only = gdi_only
        self.projects = projects
        self.lock = threading.RLock()
        self.files: OrderedDict[str, Upload] = OrderedDict()
        self.samples: OrderedDict[tuple, tuple] = OrderedDict()
        self.full: OrderedDict[tuple, dict] = OrderedDict()
        self.parsed: OrderedDict[tuple, dict] = OrderedDict()
        self.pending: OrderedDict[str, dict] = OrderedDict()
        self.checklists: OrderedDict[tuple, list] = OrderedDict()

    # ---------- файлы ----------
    @staticmethod
    def _keep(cache: OrderedDict, key, value, size: int):
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > size:
            cache.popitem(last=False)
        return value

    def upload(self, name: str, content: bytes) -> dict[str, Any]:
        if not content:
            raise ParamError('Пустой файл')
        item = Upload(name, content)
        with self.lock:
            self._keep(self.files, item.token, item, MAX_FILES)
        out = {'token': item.token, 'name': item.name, 'bytes': len(content), 'binary': item.binary}
        if content.startswith(b'%PDF-'):
            return {**out, 'format': 'PDF', 'sheets': [],
                    'error': 'Отчёт ГИС или ГДИ загрузите на вкладке «Отчёты и записи ГИС и ГДИ».'}
        if Path(item.name).suffix.lower() in ('.txt', '.tsv', '.csv'):
            from .research_import import read_text, recorder_format
            try:
                native = recorder_format(read_text(content[:4096]))
            except ParamError:
                native = None
            if native:
                return {**out, 'format': 'TXT', 'sheets': [],
                        'error': 'Запись прибора распознана. Загрузите её на вкладке «Отчёты и записи ГИС и ГДИ».'}
        try:
            fmt, tables = self.sample(item.token)
            out.update(format=fmt, sheets=list(tables), error='',
                       plan_matrix=[n for n, t in tables.items() if plan_blocks.is_converted(t)])
        except Exception as e:        # файл принят, но не читается: сообщение — в строке таблицы
            out.update(format='?', sheets=[], error=str(e))
        return out

    def plan_xlsx(self, token: str) -> tuple[bytes, str]:
        """Длинный план, полученный из таблицы блоками («2026 РЕКОМЕНДАЦИЯ»…), как Excel: Группа, Месяц, Режим, План."""
        import io
        item = self.file(token)
        tables = tabular.read_content(item.content, item.name)[1]
        found = {n: t for n, t in tables.items() if plan_blocks.is_converted(t)}
        if not found:
            raise ParamError('В файле нет таблицы плана блоками («2026 РЕКОМЕНДАЦИЯ»).')
        out = io.BytesIO()
        with pd.ExcelWriter(out, engine='openpyxl') as xl:
            for n, t in found.items():
                f = plan_blocks.to_frame(t.values.tolist())
                f['Месяц'] = pd.to_datetime(f['Месяц'])
                f.to_excel(xl, sheet_name=re.sub(r'[\[\]:*?/\\]', '_', n)[:31], index=False)
                ws = xl.sheets[re.sub(r'[\[\]:*?/\\]', '_', n)[:31]]
                for row in ws.iter_rows(min_row=2, min_col=2, max_col=2):
                    row[0].number_format = 'DD.MM.YYYY'
                for col, w in zip('ABCD', (12, 14, 10, 16)):
                    ws.column_dimensions[col].width = w
        return out.getvalue(), 'План_по_группам.xlsx'

    def file(self, token: str) -> Upload:
        with self.lock:
            item = self.files.get(token)
        if item is None:
            raise KeyError('Файл не найден: загрузите его заново')
        return item

    def sample(self, token: str, encoding='auto', delimiter='auto'):
        """Первые 31 строка каждого листа (``import_editor.samples`` в 5.8)."""
        key = (token, encoding, delimiter)
        with self.lock:
            if key in self.samples:
                return self.samples[key]
        item = self.file(token)
        value = tabular.read_content(item.content, item.name, 31, encoding, delimiter)
        with self.lock:
            return self._keep(self.samples, key, value, 64)

    def tables(self, token: str, encoding='auto', delimiter='auto') -> dict[str, pd.DataFrame]:
        """Все строки каждого листа (``import_editor.full_tables``)."""
        key = (token, encoding, delimiter)
        with self.lock:
            if key in self.full:
                return self.full[key]
        item = self.file(token)
        value = tabular.read_content(item.content, item.name, None, encoding, delimiter)[1]
        with self.lock:
            return self._keep(self.full, key, value, 16)

    def raw(self, token, sheet, encoding='auto', delimiter='auto', pressure=False) -> pd.DataFrame:
        """Лист для редактора: как в 5.8 — образец 31 строки; для давлений — начало полного листа."""
        tables = self.tables(token, encoding, delimiter) if pressure else self.sample(token, encoding, delimiter)[1]
        if sheet not in tables:
            raise KeyError(f'В файле нет листа «{sheet}»')
        return tables[sheet].head(31) if pressure else tables[sheet]

    # ---------- редактор листа (import_editor.sheet_editor) ----------
    @staticmethod
    def editor_state(raw: pd.DataFrame, module='auto', header: int | None = None, chosen: str | None = None,
                     pressure=False, fonds=False) -> dict[str, Any]:
        """Значения по умолчанию редактора листа 5.8 при выбранной строке заголовков и типе."""
        if raw.empty or raw.shape[1] == 0:
            return {'empty': True}
        try:
            layout = ({'header': 0, 'mapping': {}, 'wide': False} if fonds else rules.pressure_layout(raw) if pressure
                      else detect_layout(raw.values.tolist(), module))
        except ValueError:
            layout = {'header': 0, 'mapping': {}, 'wide': False, 'module': None}
        detected_header = layout['header']
        top = min(31, len(raw)) - 1
        header = detected_header if header is None else max(-1, min(int(header), top))
        if header != detected_header:
            try:
                layout = (rules.pressure_layout(raw.iloc[header:].reset_index(drop=True)) if pressure and header >= 0
                          else {'mapping': column_map(list(raw.iloc[header]), raw.iloc[header + 1:header + 31].values.tolist()) if header >= 0 else {}, 'wide': False})
            except ValueError:
                layout = {'mapping': {}, 'wide': False}
        labels = list(raw.iloc[header]) if header >= 0 else ['Колонка ' + str(i + 1) for i in range(raw.shape[1])]
        labels = ['' if pd.isna(v) else str(v).strip() for v in labels]
        columns = list(range(len(labels)))
        out: dict[str, Any] = {'empty': False, 'header': header, 'detected_header': detected_header, 'max_header': top,
                               'labels': labels, 'preview': preview_json(raw)}
        if pressure:
            wide = bool(layout.get('wide', False)) and not fonds
            fields = ['date'] if wide else ['well', 'fond'] if fonds else ['date', 'well', 'value']
            out.update(module='pressure_match', effective='pressure_match', wide=wide, wide_allowed=not fonds, fields=fields)
        else:
            suggested = module if module != 'auto' else layout.get('module') or 'auto'
            chosen = chosen or suggested
            effective = layout.get('module') if chosen == 'auto' else chosen
            wide = bool(layout.get('wide', False))
            required = REQUIRED.get(effective, EDITOR_REQUIRED.get(effective, []))
            fields = ['date'] if wide else list(dict.fromkeys(list(layout.get('mapping', {})) + sorted(required)))
            out.update(module=chosen, suggested=suggested, effective=effective, wide=wide,
                       wide_allowed=effective in ('production', 'plan', None), fields=fields)
        mapping = {f: c for f, c in layout.get('mapping', {}).items() if c in columns}
        out['mapping'] = {f: mapping[f] for f in out['fields'] if f in mapping}
        out['layout_mapping'] = mapping
        datecol = mapping.get('date', 0)
        out['wellcols'] = [i for i in columns if i != datecol and labels[i] and not labels[i].startswith('Unnamed:')]
        if fonds:
            import re
            wells = [j for j, v in enumerate(labels) if re.search(r'скваж|well|^скв', v, re.I)]
            types = [j for j, v in enumerate(labels) if re.search(r'тип|type|фонд|fond', v, re.I)]
            out['fond_pairs'] = [[wells[n] if n < len(wells) else 0, types[n] if n < len(types) else min(1, len(columns) - 1)]
                                 for n in range(max(1, len(wells)))]
        else:
            out['fond_pairs'] = []
        return out

    def finish_spec(self, raw: pd.DataFrame, spec: dict, module='auto', pressure=False, fonds=False) -> dict[str, Any]:
        """Разметка листа в форме ``sheet_editor`` 5.8: проверка и итоговый тип данных."""
        if not isinstance(spec, dict):
            raise ParamError('Некорректная разметка листа')
        if not spec.get('enabled', True):
            return {'enabled': False}
        try:
            header = int(spec.get('header', 0))
            mapping = {str(f): int(c) for f, c in (spec.get('mapping') or {}).items() if c is not None and int(c) >= 0}
            wellcols = [int(c) for c in spec.get('wellcols') or []]
            pairs = [[int(a), int(b)] for a, b in spec.get('fond_pairs') or []]
        except (TypeError, ValueError):
            raise ParamError('Некорректная разметка листа') from None
        width = raw.shape[1]
        labels = list(raw.iloc[header]) if 0 <= header < len(raw) else ['Колонка ' + str(i + 1) for i in range(width)]
        labels = ['' if pd.isna(v) else str(v).strip() for v in labels]
        given = spec.get('names') or {}
        names = {str(i): str(given.get(str(i), labels[i]) or '').strip() for i in range(width)}
        wide = bool(spec.get('wide', False))
        problems = []
        if any(c >= width for c in [*mapping.values(), *wellcols, *[c for p in pairs for c in p]]):
            problems.append('Номер колонки за пределами листа.')
        if len(set(mapping.values())) != len(mapping):
            problems.append('Одной колонке назначены разные поля. Исправьте сопоставление.')
        if wide and not wellcols:
            problems.append('Выберите хотя бы одну колонку скважины.')
        if fonds and any(a == b for a, b in pairs):
            problems.append('Скважина и фонд должны быть в разных колонках.')
        if wide:
            mapping = {k: v for k, v in mapping.items() if k == 'date'}
        if pressure:
            detected = 'pressure_match'
        else:
            detected = spec.get('module') or 'auto'
            if detected == 'auto':
                detected = self.editor_state(raw, module, header).get('effective')
            if detected is None:
                if wide:
                    detected = 'production'
                else:
                    semantic = [None] * width
                    for f, c in mapping.items():
                        semantic[c] = f
                    detected = detect_layout([semantic] + raw.iloc[max(0, header + 1):].values.tolist())['module']
        return {'enabled': True, 'valid': not problems, 'module': detected, 'header': header, 'mapping': mapping,
                'wide': wide, 'datecol': mapping.get('date', 0), 'wellcols': wellcols if wide else [], 'names': names,
                'fond_pairs': pairs if fonds else [], 'problems': problems}

    @staticmethod
    def stored(spec: dict) -> dict:
        """Разметка без служебных полей 6 (в профилях и в load_file — формат 5.8)."""
        return {k: v for k, v in spec.items() if k != 'problems'}

    def sheet(self, body: dict) -> dict[str, Any]:
        token, sheet = body.get('token'), body.get('sheet')
        enc, delim = body.get('encoding') or 'auto', body.get('delimiter') or 'auto'
        pressure, fonds = bool(body.get('pressure')), bool(body.get('fonds'))
        raw = self.raw(token, sheet, enc, delim, pressure)
        header = body.get('header')
        state = self.editor_state(raw, body.get('mode') or 'auto', None if header is None else int(header),
                                  body.get('module'), pressure, fonds)
        kind = 'pressure_fond' if fonds else 'pressure' if pressure else 'general'
        state['remembered'] = profiles.find(raw, kind) is not None
        state['sheet'] = sheet
        return state

    def profile(self, body: dict) -> dict[str, Any]:
        """«Запомнить для файлов с такой же шапкой» — общий файл профилей 5.8 (storage/import_profiles.json)."""
        pressure, fonds = bool(body.get('pressure')), bool(body.get('fonds'))
        raw = self.raw(body.get('token'), body.get('sheet'), body.get('encoding') or 'auto', body.get('delimiter') or 'auto', pressure)
        spec = self.finish_spec(raw, body.get('spec'), body.get('mode') or 'auto', pressure, fonds)
        kind = 'pressure_fond' if fonds else 'pressure' if pressure else 'general'
        if not spec.get('enabled') or not spec['valid']:
            raise ParamError('Сначала исправьте разметку листа')
        if body.get('remember'):
            if not profiles.save(raw, self.stored(spec), kind):
                raise ParamError('В строке заголовков меньше двух заполненных ячеек: такую шапку нельзя запомнить.')
        else:
            profiles.forget(raw, self.stored(spec), kind)
        return {'remembered': profiles.find(raw, kind) is not None, 'profiles': profiles.count()}

    # ---------- общий импорт: распознавание ----------
    def inspect(self, body: dict) -> dict[str, Any]:
        mode = body.get('mode') or 'auto'
        if mode not in rules.MODULE_CHOICES:
            raise ParamError('Неизвестный тип таблицы')
        if body.get('view') == 'detailed':
            return {'files': [self._file_info(f, mode) for f in body.get('files') or []]}
        rows, problems, options, errors = self.simple(body.get('files') or [], mode)
        return {'rows': rows, 'problems': problems, 'errors': errors, 'blocked': self._blocked(options, problems, errors),
                'counts': {'files': len(body.get('files') or []), 'sheets': len(rows),
                           'use': sum(r['use'] for r in rows),
                           'unknown': sum(r['status'] == 'Таблица не распознана' for r in rows)}}

    def _file_info(self, f: dict, mode: str) -> dict[str, Any]:
        """Подробный режим (``import_editor.file_editor``): листы файла и признаки книги давлений."""
        item = self.file(f.get('token'))
        out = {'token': item.token, 'name': item.name, 'binary': item.binary, 'error': '', 'sheets': [], 'book': None}
        try:
            fmt, tables = self.sample(item.token, f.get('encoding') or 'auto', f.get('delimiter') or 'auto')
        except Exception as e:
            out['error'] = str(e)
            return out
        names = list(tables)
        out.update(format=fmt, sheets=names)
        fs = next((n for n in names if any(k in n.lower() for k in ('факт', 'hist', 'fact'))), None)
        ms = [n for n in names if any(k in n.lower() for k in ('модел', 'gdm', 'model'))]
        if mode == 'auto' and fs and ms:
            fonds = [n for n in names if 'fond' in n.lower() or 'фонд' in n.lower()]
            out['book'] = {'fact': fs, 'models': [n for n in ms if n != fs],
                           'fonds': [n for n in fonds if n != fs and n not in ms], 'object': Path(item.name).stem}
        return out

    def simple(self, files: list[dict], mode: str):
        """Простой режим (``general_import.simple_options`` и сборка параметров листов в ``render``)."""
        rows, problems, errors, options = [], [], [], {}
        for f in files:
            item = self.file(f.get('token'))
            enc, delim = f.get('encoding') or 'auto', f.get('delimiter') or 'auto'
            choices = f.get('choices') or {}
            try:
                fmt, tables = self.sample(item.token, enc, delim)
            except Exception as e:
                problems.append(item.name + ': ' + str(e))
                continue
            if mode == 'auto' and rules.is_pressure_book(tables):
                rows.append({'token': item.token, 'file': item.name, 'sheet': '(вся книга)', 'use': True, 'module': 'book',
                             'found': None, 'fields': '', 'book': True, 'custom': False, 'binary': item.binary,
                             'status': 'Определено: книга факта и моделей давлений (кроссплот). Проверяется и загружается вместе с остальными; '
                                       'роли листов и сценарии можно уточнить на вкладке «Данные давлений»',
                             'base': 'pressure'})
                options[item.token] = {'sheets': {}, 'encoding': enc, 'delimiter': delim, 'auto': False, 'special': 'pressure', 'table': ''}
                continue
            kind_special, special = special_kind(tables, item.name)
            if kind_special:
                rows.append({'token': item.token, 'file': item.name, 'sheet': '(вся книга)', 'use': True, 'module': 'book',
                             'found': None, 'fields': '', 'book': True, 'custom': False, 'binary': item.binary,
                             'status': f'Определено: {special}. Проверяется и загружается вместе с остальными файлами',
                             'base': kind_special})
                options[item.token] = {'sheets': {}, 'encoding': enc, 'delimiter': delim, 'auto': False, 'special': kind_special,
                                       'table': f.get('table') or ''}
                continue
            sheets, any_rows, auto_use = {}, False, False
            for sheet, raw in tables.items():
                if sheet == 'Инструкция':
                    continue
                any_rows = True
                found, fields = rules.describe(raw, mode)
                c = choices.get(sheet) or {}
                remembered = profiles.find(raw, 'general')
                override = c['spec'] if 'spec' in c else remembered
                chosen = c.get('module') or found or 'unknown'
                use = bool(c.get('use', found is not None))
                status = 'OK' if found else 'Таблица не распознана'
                if chosen != found and chosen != 'unknown':
                    try:
                        forced = rules.auto_spec(raw, chosen)
                        fields = ', '.join(rules.FIELDS.get(k, k) for k in forced['mapping']) if not forced['wide'] else 'матрица: группы × месяцы' if forced['module'] == 'plan' else 'матрица: даты × скважины'
                        status = 'OK'
                    except ValueError as e:
                        fields, status = '', 'Не подходит: ' + str(e)
                spec = None
                if override is not None:
                    spec = self.finish_spec(raw, override, mode)
                    status = 'По сохраненному профилю' if remembered else 'Настроено вручную'
                    if not spec.get('enabled', True) or spec['valid']:
                        spec = self.stored(spec)
                    else:
                        errors.append(f'{item.name} / {sheet}: ' + ' '.join(spec['problems']))
                        spec = None
                rows.append({'token': item.token, 'file': item.name, 'sheet': sheet, 'use': use, 'module': chosen,
                             'found': found, 'fields': fields, 'status': status, 'book': False,
                             'custom': override is not None, 'binary': item.binary})
                module = c.get('module') or found
                if not use:
                    sheets[sheet] = {'enabled': False}
                elif spec is None and not (module and module != found):
                    auto_use = True            # лист распознан и берётся автоматически: в параметры не записывается
                elif spec is not None:
                    sheets[sheet] = spec
                elif module and module != found:
                    try:
                        sheets[sheet] = rules.auto_spec(raw, module)
                    except ValueError as e:
                        errors.append(f'{item.name} / {sheet}: {e}')
            if any_rows:
                options[item.token] = {'sheets': sheets, 'encoding': enc, 'delimiter': delim, 'auto': auto_use}
        return rows, problems, options, errors

    @staticmethod
    def _blocked(options, problems, errors) -> bool:
        return bool(problems or errors) or not any(
            any(s.get('enabled', True) for s in o['sheets'].values()) or o.get('auto') or not o['sheets']
            for o in options.values())

    def _detailed_options(self, files: list[dict], mode: str):
        options, errors = {}, []
        for f in files:
            item = self.file(f.get('token'))
            enc, delim = f.get('encoding') or 'auto', f.get('delimiter') or 'auto'
            book = f.get('pressure_book')
            if book:
                tables = self.tables(item.token, enc, delim)
                fonds = set(book.get('fonds') or [])
                sheets = {}
                for name in [book.get('fact'), *(book.get('models') or []), *fonds]:
                    if name not in tables:
                        raise ParamError(f'{item.name}: нет листа «{name}»')
                    spec = self.finish_spec(tables[name].head(31), (book.get('sheets') or {}).get(name) or {},
                                            mode, True, name in fonds)
                    if spec.get('enabled') and not spec['valid']:
                        errors.append(f'{item.name} / {name}: ' + ' '.join(spec['problems']))
                    sheets[name] = self.stored(spec)
                duplicate = book.get('duplicate') or 'first'
                if duplicate not in DUPLICATES:
                    raise ParamError('Неизвестное правило повторов')
                options[item.token] = {'sheets': sheets, 'encoding': enc, 'delimiter': delim, 'pressure_book': True,
                                       'fact': book.get('fact'), 'models': list(book.get('models') or []),
                                       'fonds': list(book.get('fonds') or []),
                                       'object': str(book.get('object') or Path(item.name).stem), 'duplicate': duplicate}
                continue
            tables = self.sample(item.token, enc, delim)[1]
            sheets = {}
            for name, spec in (f.get('sheets') or {}).items():
                if name not in tables:
                    raise ParamError(f'{item.name}: нет листа «{name}»')
                spec = self.finish_spec(tables[name], spec, mode)
                if spec.get('enabled') and not spec['valid']:
                    errors.append(f'{item.name} / {name}: ' + ' '.join(spec['problems']))
                sheets[name] = self.stored(spec)
            options[item.token] = {'sheets': sheets, 'encoding': enc, 'delimiter': delim}
        return options, errors

    # ---------- общий импорт: проверка и применение ----------
    def check(self, pid: str, body: dict) -> dict[str, Any]:
        """«Проверить файлы»: те же load_file / parse_pressure_book, пересчёт МПа, журнал замечаний."""
        m = self.projects.manifest(pid)
        mode = body.get('mode') or 'auto'
        kind = body.get('kind') or 'withdrawal'
        punit = body.get('production_unit') or 'м³/сут'
        gunit = body.get('gdi_unit') or 'тыс. м³/сут'
        pressure_unit = body.get('pressure_unit') or 'кгс/см²'
        duplicates = body.get('production_duplicates') or 'flow'
        if duplicates not in ('flow', 'first', 'last'):
            raise ParamError('Неизвестное правило дублей суток')
        if mode not in rules.MODULE_CHOICES or kind not in ('withdrawal', 'injection', 'auto') \
                or punit not in ('м³/сут', 'тыс. м³/сут') or gunit not in ('м³/сут', 'тыс. м³/сут') \
                or pressure_unit not in ('кгс/см²', 'МПа'):
            raise ParamError('Недопустимые параметры импорта')
        files = body.get('files') or []
        if not files:
            raise ParamError('Выберите файлы')
        if body.get('view') == 'detailed':
            options, errors = self._detailed_options(files, mode)
            if errors:
                raise ParamError(' '.join(errors))
        else:
            _, problems, options, errors = self.simple(files, mode)
            if self._blocked(options, problems, errors):
                raise ParamError(' '.join(problems + errors) or 'Нет листов для загрузки: отметьте хотя бы один.')
        parsed, issues, originals, rejected, warnings = {}, [], [], 0, 0
        kept = {}                     # отклонённые строки с датой и скважиной: их можно загрузить исключёнными
        sources = []                  # к каждому замечанию: из какого загруженного файла (для правки строки)
        with tempfile.TemporaryDirectory(prefix='gas_atlas_import_') as staging:
            specials = []             # файлы со своим разбором (ЭЛПРО, ГИС, учёт газа, ГГХ…): та же проверка и та же загрузка
            todo = []                 # файлы по порядку: (файл, параметры, путь); загрузка обычных файлов идёт по ядрам
            for i, f in enumerate(files):
                item = self.file(f.get('token'))
                if item.token not in options:
                    continue
                opts = options[item.token]
                if opts.get('special'):
                    specials.append((item, opts))
                    continue
                path = Path(staging) / str(i) / item.name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(item.content)
                todo.append((item, opts, path))
            loaded = map_jobs(_load_job, [(path, mode, kind, punit, gunit, opts['sheets'], opts['encoding'], opts['delimiter'], duplicates)
                                          for _item, opts, path in todo if not opts.get('pressure_book')], 400)
            loaded = iter(loaded)
            for item, opts, path in todo:
                try:
                    if opts.get('pressure_book'):
                        r = rules.parse_pressure_book(item.content, item.name, opts,
                                                      self.tables(item.token, opts['encoding'], opts['delimiter']))
                    else:
                        r = next(loaded)
                        if isinstance(r, Exception):
                            raise r
                    if pressure_unit == 'МПа':
                        rules.to_kgf(r.frames, skip=r.by_header)
                    for module, frame in r.frames.items():
                        parsed[module] = pd.concat([parsed[module], frame], ignore_index=True) if module in parsed else frame
                    for module, frame in r.kept.items():
                        kept[module] = pd.concat([kept[module], frame], ignore_index=True) if module in kept else frame
                    issues.extend(r.issues)
                    sources.extend([item.token] * len(r.issues))
                    rejected += r.rejected
                    warnings += r.warnings
                    if r.frames or r.kept:
                        originals.append((item.name, item.content))
                except Exception as e:
                    issues.append({'Файл': item.name, 'Лист': '', 'Строка': 0, 'Уровень': 'ошибка', 'Причина': str(e)})
                    sources.append(item.token)
                    rejected += 1
        if kind == 'auto':
            cfg = m.get('settings', {})
            for store in (parsed, kept):
                frame = store.get('production')
                if frame is None or not frame.kind.astype(str).eq('auto').any():
                    continue
                parts = []
                for name, part in frame.groupby('file', sort=False):
                    part, notes = seasons.resolve_auto_kinds(part, cfg.get('season_schedule'), cfg.get('season_start', 11), cfg.get('season_end', 4))
                    parts.append(part)
                    if store is parsed:
                        for note in notes:
                            issues.append({'Файл': name, 'Лист': '', 'Строка': 0, 'Уровень': 'предупреждение', 'Причина': note})
                            sources.append(next((f.get('token') for f in files if self.file(f.get('token')).name == name), None))
                            warnings += 1
                store['production'] = pd.concat(parts, ignore_index=True)
        if self.gdi_only:
            parsed = {key: value for key, value in parsed.items() if key in GDI_TABLES}
            kept = {key: value for key, value in kept.items() if key in GDI_TABLES}
            specials = [(item, opts) for item, opts in specials if opts['special'] in GDI_SPECIALS]
            if not (parsed or kept or specials):
                raise ParamError('Нет таблиц, используемых в Атласе ГДИ.')
        loads, counts_special = [], []
        for item, opts in specials:
            kind_s = opts['special']
            try:
                r = (self._pressure_dry(pid, item) if kind_s == 'pressure'
                     else folder_check.KINDS[kind_s](item.name, item.content, opts['table']) if kind_s in ('gis', 'gdi_program', 'gdi_sand')
                     else folder_check.KINDS[kind_s](item.name, item.content))
            except Exception as e:                    # файл отклонён целиком, остальные продолжают
                issues.append({'Файл': item.name, 'Лист': '', 'Строка': 0, 'Уровень': 'ошибка', 'Причина': str(e)})
                sources.append(item.token)
                rejected += 1
                continue
            for note in r['issues']:
                issues.append({'Файл': item.name, 'Лист': '', 'Строка': 0, 'Уровень': note['level'] or 'замечание', 'Причина': note['reason']})
                sources.append(item.token)
            warnings += r['issues_count']
            counts_special.append({'module': 'special:' + kind_s, 'label': f'{item.name}: {r["message"]}', 'rows': r['rows']})
            loads.append({'name': item.name, 'content': item.content, 'kind': kind_s, 'table': opts['table']})
        pending = {'id': uuid.uuid4().hex, 'kind': 'general', 'specials': loads, 'special_counts': counts_special, 'pid': pid, 'revision': m.get('revision'),
                   'frames': parsed, 'kept': kept, 'issues': pd.DataFrame(issues, columns=ISSUE_COLUMNS), 'rejected': rejected,
                   'warnings': warnings, 'originals': originals, 'tokens': [f.get('token') for f in files],
                   'sources': sources, 'file_options': {f.get('token'): {'encoding': f.get('encoding') or 'auto',
                                                                         'delimiter': f.get('delimiter') or 'auto'} for f in files}}
        with self.lock:
            self._keep(self.pending, pending['id'], pending, 8)
        return self._pending_json(pending)

    def _pending_json(self, p: dict) -> dict[str, Any]:
        counts = [{'module': k, 'label': module_label(k), 'rows': len(v)} for k, v in p['frames'].items()] + p.get('special_counts', [])
        out = {'id': p['id'], 'counts': counts, 'rejected': p['rejected'],
               'kept': sum(len(v) for v in p.get('kept', {}).values()), 'warnings': p['warnings'],
               'policies': [{'value': k, 'label': v} for k, v in POLICIES.items()]}
        out['issues'] = frame_table('issues', 'Журнал проверки', p['issues'].head(200),
                                    note=f'Показаны первые 200 из {len(p["issues"])}. Полный журнал — в выгрузке.'
                                    if len(p['issues']) > 200 else '') if len(p['issues']) else None
        out['issues_count'] = len(p['issues'])
        out['issue_rows'] = [self._issue_source(p, i) for i in range(min(200, len(p['issues'])))]
        out['previews'] = [frame_table(k, module_label(k) + ' — предпросмотр', v.head(30),
                                       note=f'Первые 30 из {len(v)} строк.' if len(v) > 30 else '')
                           for k, v in p['frames'].items()]
        out['quality'] = self._quality_json(p)
        return out

    def _issue_source(self, p: dict, i: int) -> dict[str, Any] | None:
        """Где искать замечание: файл, лист, строка — или ``None``, если строку открыть нельзя (замечание о файле)."""
        token, issue = p['sources'][i], p['issues'].iloc[i]
        with self.lock:
            item = self.files.get(token)
        if item is None or not issue['Лист'] or int(issue['Строка']) < 1:
            return None
        return {'token': token, 'file': item.name, 'sheet': issue['Лист'], 'row': int(issue['Строка']),
                'reason': issue['Причина'], **p['file_options'].get(token, {})}

    @staticmethod
    def _quality_frame(found: pd.DataFrame) -> pd.DataFrame:
        labels = {'production': 'Эксплуатация', 'gdi': 'ГДИ', 'response': 'Реагирование'}
        return pd.DataFrame({'Набор': found.dataset.map(labels), 'Скважина': found.well,
                             'Дата': pd.to_datetime(found.date, errors='coerce').dt.strftime('%d.%m.%Y').fillna(''), 'Проверка': found.check,
                             'Уровень': found.level, 'Значение': found.value, 'Пояснение': found.details})

    @staticmethod
    def _quality_json(p: dict) -> dict[str, Any]:
        """Отчёт о качестве загруженных данных (``atlas.quality``): находки до сохранения, ничего не исключается само."""
        found = p.get('quality')
        if found is None:
            found = p['quality'] = quality.scan({k: v for k, v in p['frames'].items() if k in quality.CHECKS})
        frame = Imports._quality_frame(found.head(QUALITY_ROWS))
        errors = int(found.level.eq('ошибка').sum())
        note = f'Первые {QUALITY_ROWS} из {len(found)} находок.' if len(found) > QUALITY_ROWS else ''
        return {'errors': errors, 'attention': len(found) - errors, 'by_check': quality.summary(found).to_dict('records'),
                'table': frame_table('quality', 'Находки проверки данных', frame, note=note) if len(found) else None}

    def _take(self, pid: str, pending_id: str, kind: str) -> dict:
        with self.lock:
            p = self.pending.get(pending_id)
        if p is None or p['pid'] != pid or p['kind'] != kind:
            raise KeyError('Результат проверки устарел: проверьте файлы заново')
        return p

    def pending_table(self, pid: str, pending_id: str, table: str) -> Table:
        with self.lock:
            p = self.pending.get(pending_id)
        if p is None or p['pid'] != pid:
            raise KeyError('Результат проверки устарел: проверьте файлы заново')
        if table == 'issues':
            return Table('issues', 'import_issues', p['issues'])
        if table == 'summary' and p.get('summary') is not None:
            return Table('summary', 'Сопоставление', p['summary'])
        if table == 'quality' and p.get('quality') is not None:
            return Table('quality', 'Проверка данных', self._quality_frame(p['quality']))
        if table == 'notes':
            return Table('notes', 'Замечания сопоставления', pd.DataFrame(p.get('notes') or []))
        if table in p.get('frames', {}):
            return Table(table, module_label(table), p['frames'][table].drop(columns=['_point_id'], errors='ignore'))
        raise KeyError('Нет такой таблицы')

    def _raw_frames(self, pid: str, m: dict) -> dict[str, pd.DataFrame]:
        """Таблицы проекта, как ``raw_frames`` страницы 5.8: все таблицы снимка, с ``_point_id``."""
        cache = self.projects._cache(pid, m)
        return {n: cache.raw(n) for n in m.get('tables', {})} if m.get('snapshot') else {}

    def _commit(self, pid, frames, expected, action, details=None, **kw):
        try:
            return self.projects.store.commit(pid, frames, expected=expected, action=action, details=details, **kw)
        except ValueError as e:
            if 'изменен' in str(e):
                raise Conflict('Проект изменён в другом окне (например, в версии 5.8). Проверьте файлы заново.') from None
            raise

    def _undo(self, pid: str) -> dict[str, Any] | None:
        """Копия данных до только что сохранённого импорта: по ней работает «Откатить этот импорт»."""
        versions = self.projects.store.versions(pid)
        before = versions[0]['before'] if versions else None
        return {'snapshot': before} if before else None

    def _keep_originals(self, pid: str, originals) -> list[dict]:
        kept = []
        with tempfile.TemporaryDirectory() as tmp:
            for i, (name, content) in enumerate(originals):
                path = Path(tmp) / str(i) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
                kept.append(self.projects.store.keep_original(pid, path))
        return kept

    def apply(self, pid: str, body: dict) -> dict[str, Any]:
        """«Применить загрузку»: merge_frames по выбранному правилу, группы, исходные файлы, журнал 5.8."""
        p = self._take(pid, body.get('pending'), 'general')
        policy = body.get('policy') or 'new'
        if policy not in POLICIES:
            raise ParamError('Неизвестное правило повторов')
        keep = bool(body.get('keep_rejected')) and bool(p.get('kept'))
        specials = p.get('specials') or []
        if not p['frames'] and not keep and not specials:
            raise ParamError('Нет строк для загрузки')
        if p['rejected'] and not (body.get('accept') or keep):
            raise ParamError('Есть отклонённые строки: подтвердите загрузку корректных строк.')
        out = self._apply_general(pid, p, policy, keep) if (p['frames'] or keep) else None
        undo = out['undo'] if out else None
        notes = [out['message']] if out else []
        loaders = {'elpro': self.elpro_load, 'gas': self.gas_db_load, 'geo': self.geo_load, 'water': self.water_monthly_load,
                   'ggh': self.ggh_load, 'pressure': self.pressure_load, 'krs': self.krs_load,
                   'survey': self.survey_load, 'gdi_program': self.gdi_program_load, 'gdi_sand': self.gdi_sand_load, 'krs_sprav': self.krs_sprav_load, 'krs_plan_file': self.krs_plan_file_load}
        saved = None
        for sp in specials:                  # файлы со своим разбором: тот же шаг «Применить», отдельная запись в проект на файл
            try:
                done = (self.gis_load(pid, sp['name'], sp['content'], policy, sp['table']) if sp['kind'] == 'gis'
                        else self.gdi_program_load(pid, sp['name'], sp['content'], policy, sp['table']) if sp['kind'] == 'gdi_program'
                        else self.gdi_sand_load(pid, sp['name'], sp['content'], policy, sp['table']) if sp['kind'] == 'gdi_sand'
                        else loaders[sp['kind']](pid, sp['name'], sp['content'], policy))
            except (ParamError, Conflict) as e:
                notes.append(f"«{sp['name']}» не загружен: {e}")
                continue
            notes.append(done['message'])
            saved = done['project']
            undo = undo or done['undo']
        self._forget(p)
        if out is None:
            out = {'duplicates': 0, 'lost_exclusions': 0, 'project': saved or self.projects.summary(self.projects.manifest(pid))}
        return dict(out, message='. '.join(notes), undo=undo, project=saved or out['project'])

    def _apply_general(self, pid: str, p: dict, policy: str, keep: bool) -> dict[str, Any]:
        m = self.projects.manifest(pid)
        parsed = dict(p['frames'])
        if keep:
            for module, bad in p['kept'].items():
                good = parsed.get(module)
                if good is not None:
                    good = good.assign(_reject='')
                parsed[module] = pd.concat([good, bad], ignore_index=True) if good is not None else bad
        updated, groups, duplicates = rules.merge_import(self._raw_frames(pid, m), m.get('groups', {}), parsed, policy)
        settings, kept_rows = m.get('settings', {}), 0
        if keep:
            settings, kept_rows = rules.exclude_rejected(updated, settings)
        originals = m.get('imports', []) + self._keep_originals(pid, p['originals'])
        lost = rules.lost_exclusions(m.get('settings', {}).get('excluded_points', {}), updated, p['frames'])
        saved = self._commit(pid, updated, p['revision'], 'Импорт данных', groups=groups, imports=originals,
                             settings=settings if kept_rows else None)
        self.projects.store.event(pid, 'Результат импорта', {'removed_duplicates': duplicates, 'rejected': p['rejected'],
                                                             'lost_exclusions': lost, 'kept_rejected': kept_rows})
        self._forget(p)
        message = 'Данные сохранены'
        if kept_rows:
            message += (f'. Отклонённые строки ({kept_rows}) загружены и исключены из расчётов: они видны в разделе '
                        '«Исключенные точки», оттуда их можно вернуть после исправления.')
        if lost:
            message += (f'. Внимание: {lost} исключённых точек больше не найдены в данных (значение или единица изменились '
                        'при повторной загрузке); проверьте журнал исключений и исключите их заново.')
        return {'message': message, 'duplicates': duplicates, 'lost_exclusions': lost,
                'project': self.projects.summary(saved), 'undo': self._undo(pid)}

    def _pressure_dry(self, pid: str, item: Upload) -> dict[str, Any]:
        """Книга кроссплота: автоматическое сопоставление листов, без записи. Ошибки сопоставления — отказ файла с причиной."""
        out = self.pressure_inspect(pid, {'files': [{'token': item.token}]})
        if out['ready']:
            self.discard(out['ready']['id'])
        problems = out['bad'] + out['errors']
        if problems or not out['ready']:
            raise ParamError('; '.join(problems) or 'Сопоставление листов не получилось: уточните его на вкладке «Данные давлений».')
        return folder_check._ok('Давления (кроссплот): ' + out['ready']['text'].replace('Готово к сохранению: ', ''), out['warnings'],
                                out['counts']['sheets'])

    def pressure_load(self, pid: str, name: str, content: bytes, policy: str) -> dict[str, Any]:
        up = self.upload(name, content)
        if up['error']:
            raise ParamError(up['error'])
        shown = self.pressure_inspect(pid, {'files': [{'token': up['token']}]})
        if not shown['ready']:
            raise ParamError('; '.join(shown['bad'] + shown['errors']) or 'Сопоставление листов не получилось')
        return self.pressure_apply(pid, {'pending': shown['ready']['id'], 'mode': 'add'})

    def ggh_load(self, pid: str, name: str, content: bytes, policy: str) -> dict[str, Any]:
        """Файл ГГХ целиком (лист находится сам): проверка строк и запись с правилом «при совпадении взять новую запись»."""
        up = self.upload(name, content)
        if up['error']:
            raise ParamError(up['error'])
        shown = self.ggh_inspect(pid, {'token': up['token']})
        if not shown['ready']:
            raise ParamError(shown['error'] or 'В файле нет данных ГГХ')
        return self.ggh_apply(pid, {'pending': shown['ready']['id'], 'mode': 'merge'})

    def checklist(self, pid: str) -> list[dict[str, Any]]:
        """Чек-лист видов данных проекта с содержанием таблиц; считается один раз на ревизию проекта."""
        m = self.projects.manifest(pid)
        key = (pid, m.get('revision'))
        with self.lock:
            cached = self.checklists.get(key)
        if cached is None:
            cached = import_checklist.build(m, self._raw_frames(pid, m))
            with self.lock:
                self._keep(self.checklists, key, cached, 4)
        return cached

    def discard(self, pending_id: str) -> None:
        """Забыть проверку, которую не применяем (пробная проверка без записи в проект)."""
        with self.lock:
            p = self.pending.get(pending_id)
        if p:
            self._forget(p)

    def _forget(self, p: dict):
        with self.lock:
            self.pending.pop(p['id'], None)
            for token in p.get('tokens', []):
                self.files.pop(token, None)
            for cache in (self.samples, self.full, self.parsed):
                for key in [k for k in cache if k[0] in p.get('tokens', [])]:
                    cache.pop(key, None)

    # ---------- правка проблемных строк ----------
    def rows(self, body: dict) -> dict[str, Any]:
        """Окно листа вокруг строки из журнала проверки: чтобы посмотреть и поправить значения."""
        token, sheet = body.get('token'), body.get('sheet')
        enc, delim = body.get('encoding') or 'auto', body.get('delimiter') or 'auto'
        item = self.file(token)
        tables = self.tables(token, enc, delim)
        if sheet not in tables:
            raise KeyError(f'В файле нет листа «{sheet}»')
        fmt = self.sample(token, enc, delim)[0]
        try:
            radius = max(1, min(int(body.get('radius', 8)), 30))
            row = int(body.get('row'))
        except (TypeError, ValueError):
            raise ParamError('Неверный номер строки') from None
        out = import_fix.window(tables[sheet], row, radius)
        out.update(name=item.name, sheet=sheet, format=fmt, editable=fmt not in import_fix.NOT_EDITABLE,
                   note=import_fix.NOT_EDITABLE.get(fmt, ''))
        return out

    def fix(self, pid: str, body: dict) -> dict[str, Any]:
        """Записать исправления в файл: копия оригинала — в папку проекта, загруженный файл заменяется исправленным."""
        if not body.get('confirm'):
            raise ParamError('Подтвердите перезапись файла галочкой.')
        self.projects.manifest(pid)
        item = self.file(body.get('token'))
        enc, delim = body.get('encoding') or 'auto', body.get('delimiter') or 'auto'
        fmt = self.sample(item.token, enc, delim)[0]
        content = import_fix.rewrite(item.content, item.name, fmt, body.get('sheet'), body.get('edits') or [], enc, delim)
        stamp = pd.Timestamp.now().strftime('%Y%m%d_%H%M%S')
        backup = self.projects.store.path(pid) / 'originals' / f'до_правки_{stamp}_{item.name}'
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(item.content)
        fresh = Upload(item.name, content)
        with self.lock:
            item.content, item.sha = content, fresh.sha
            for cache in (self.samples, self.full, self.parsed):
                for key in [k for k in cache if k[0] == item.token]:
                    cache.pop(key, None)
        return {'message': 'Исправления записаны', 'name': item.name, 'bytes': len(content),
                'changed': len(body['edits']), 'backup': str(backup)}

    def content(self, token: str) -> tuple[str, bytes]:
        item = self.file(token)
        return item.name, item.content

    # ---------- данные давлений (pressure_quick_import) ----------
    def _parsed(self, token, encoding, delimiter) -> dict:
        key = (token, encoding, delimiter)
        with self.lock:
            if key in self.parsed:
                return self.parsed[key]
        item = self.file(token)
        try:
            value = pq.parse_file(item.name, item.content, encoding, delimiter)
        except Exception as e:
            value = {'format': '?', 'sheets': {}, 'error': str(e)}
        with self.lock:
            return self._keep(self.parsed, key, value, 32)

    def _pressure_batch(self, body: dict):
        files, cache, bad = {}, {}, []
        tokens = {}
        for f in body.get('files') or []:
            item = self.file(f.get('token'))
            parsed = self._parsed(item.token, f.get('encoding') or 'auto', f.get('delimiter') or 'auto')
            if parsed.get('error'):
                bad.append(item.name + ': ' + parsed['error'])
                continue
            # Копия записи листа: разметка из «тонкой настройки» не меняет общий кэш.
            parsed = {**parsed, 'sheets': {s: dict(r) for s, r in parsed['sheets'].items()}}
            for sheet, spec in ((body.get('overrides') or {}).get(item.token) or {}).items():
                record = parsed['sheets'].get(sheet)
                if record is None:
                    continue
                fonds = bool(spec.get('fonds'))
                spec = self.stored(self.finish_spec(record['raw'].head(31), spec, 'auto', True, fonds))
                if fonds:
                    record['fond_spec'] = spec
                else:
                    pq.refresh(record, spec)
            files[item.sha] = (item.name, item.content)
            cache[item.sha] = parsed
            tokens[item.sha] = item.token
        choices = {}
        for token, sheets in (body.get('choices') or {}).items():
            sha = self.file(token).sha
            for sheet, c in (sheets or {}).items():
                choices[(sha, sheet)] = {k: v for k, v in c.items() if k in ('use', 'role', 'object', 'scenario', 'shared')}
        return files, cache, tokens, choices, bad

    def pressure_inspect(self, pid: str, body: dict) -> dict[str, Any]:
        m = self.projects.manifest(pid)
        duplicate = body.get('duplicate') or 'first'
        if duplicate not in DUPLICATES:
            raise ParamError('Неизвестное правило повторов')
        files, cache, tokens, choices, bad = self._pressure_batch(body)
        out: dict[str, Any] = {'bad': bad, 'rows': [], 'errors': [], 'warnings': [], 'ready': None,
                               'duplicates': [{'value': k, 'label': v} for k, v in DUPLICATES.items()]}
        if not files:
            return out
        rows = pq.build_rows(files, cache, choices, m['name'])
        out['rows'] = [{**{k: v for k, v in r.items() if k != '_sha'}, 'token': tokens[r['_sha']],
                        'binary': files[r['_sha']][1].startswith(BINARY)} for r in rows]
        out['counts'] = {'files': len(files), 'sheets': len(rows), 'use': sum(r['Исп.'] for r in rows),
                         'objects': len({r['Объект'] for r in rows if r['Исп.'] and r['Роль'] != pq.SKIP})}
        raw = self._raw_frames(pid, m)
        existing = raw.get('pressure_match')
        try:
            data, notes, errors, warnings, summary = pq.assemble(rows, cache, duplicate, existing)
        except Exception as e:
            data, notes, errors, warnings, summary = None, [], [str(e)], [], None
        out.update(errors=errors, warnings=warnings)
        if data is None or errors:
            return out
        pending = {'id': uuid.uuid4().hex, 'kind': 'pressure', 'pid': pid, 'revision': m.get('revision'), 'data': data,
                   'notes': notes, 'summary': summary, 'originals': list(files.values()), 'tokens': list(tokens.values())}
        with self.lock:
            self._keep(self.pending, pending['id'], pending, 8)
        out['ready'] = {
            'id': pending['id'],
            'text': f'Готово к сохранению: {len(data)} пар / неполных пар · объектов {data.object.nunique()} · сценариев {data.scenario.nunique()}',
            'summary': frame_table('summary', 'Сопоставление', summary),
            'notes': frame_table('notes', f'Замечания сопоставления: {len(notes)}', pd.DataFrame(notes), ) if notes else None,
            'existing': None if existing is None else {
                'objects': int(existing.object.nunique()),
                'replaced': sorted(set(existing.object) & set(data.object))},
            'modes': [{'value': k, 'label': v} for k, v in PRESSURE_MODES.items()],
        }
        return out

    def pressure_apply(self, pid: str, body: dict) -> dict[str, Any]:
        """«Сохранить в проект»: как ``pressure_quick_import.render.commit`` в 5.8."""
        p = self._take(pid, body.get('pending'), 'pressure')
        mode = body.get('mode') or 'add'
        if mode not in PRESSURE_MODES:
            raise ParamError('Неизвестный способ сохранения')
        m = self.projects.manifest(pid)
        raw = self._raw_frames(pid, m)
        data = p['data']
        final = data
        if 'pressure_match' in raw and mode == 'add':
            old = raw['pressure_match'].drop(columns=['_point_id'], errors='ignore')
            final = pd.concat([old[~old.object.isin(data.object.unique())], data], ignore_index=True)
        elif 'pressure_match' in raw and mode == 'scenarios':
            old = raw['pressure_match'].drop(columns=['_point_id'], errors='ignore')
            replaced = old.set_index(['object', 'scenario']).index.isin(list(zip(data.object, data.scenario)))
            final = pd.concat([old[~replaced], data], ignore_index=True)
        frames = dict(raw)
        frames['pressure_match'] = final
        label = PRESSURE_MODES[mode] if 'pressure_match' in raw else PRESSURE_MODES['add']
        saved = self._commit(pid, frames, p['revision'], 'Импорт кроссплота давлений',
                             details={'rows': len(data), 'files': len(p['originals']), 'mode': label, 'diagnostics': p['notes']})
        self._keep_originals(pid, p['originals'])
        self._forget(p)
        return {'message': f'Сохранено: {len(data)} строк, объектов {data.object.nunique()}',
                'project': self.projects.summary(saved), 'undo': self._undo(pid)}

    def geo_load(self, pid: str, name: str, content: bytes, policy: str) -> dict[str, Any]:
        """Положение (X, Y), альтитуды и перфорация скважин → таблица ``well_geo``, одна строка на скважину.
        Разбор — atlas/engine/core/well_geo_import.py. Пустое значение нового файла не стирает прежнее; правило
        «оставить прежние» (``old``) сохраняет уже загруженные значения скважины, новые только заполняют пропуски."""
        if policy not in POLICIES:
            raise ParamError('Неизвестное правило повторов')
        try:
            new, warnings = well_geo_import.build(name, content)
        except (ValueError, OSError) as e:
            raise ParamError(f'«{name}»: файл не прочитан ({e})') from e
        if new.empty:
            raise ParamError(f'«{name}»: не нашлось строк «скважина, X, Y» или перфорации и альтитуд. '
                             'Нужны номер скважины и хотя бы координаты, альтитуда или интервал перфорации.')
        m = self.projects.manifest(pid)
        raw = self._raw_frames(pid, m)
        final = well_geo_import.merge(raw.get('well_geo'), new, keep_old=policy == 'old')
        frames = dict(raw)
        frames['well_geo'] = final
        have = {c: int(new[c].notna().sum()) for c in well_geo_import.VALUES}
        message = (f'Положение скважин «{name}»: скважин {len(new)} (координаты {min(have["x"], have["y"])}, '
                   f'альтитуды {have["altitude"]}, перфорация {min(have["perf_top"], have["perf_bottom"])}); '
                   f'в проекте всего {len(final)}')
        saved = self._commit(pid, frames, m['revision'], 'Импорт положения и перфорации скважин',
                             details={'file': name, 'rows': len(new)})
        self._keep_originals(pid, [(name, content)])
        return {'message': message, 'warnings': warnings, 'project': self.projects.summary(saved), 'undo': self._undo(pid)}

    # ---------- Базовая модель: параметры скважин из входных файлов модели tNavigator ----------
    def base_model_state(self, pid: str) -> dict[str, Any]:
        """Выбранная базовая модель, все модели общего списка папок tNav (для базовой нужны только входные файлы, сводка не обязательна),
        папка с .data и сверка с загруженным ``well_geo``."""
        m = self.projects.manifest(pid)
        cfg = m.get('settings', {})
        current, folder = base_model.selected(cfg), base_model.data_dir(cfg)
        out: dict[str, Any] = {'available': True, 'error': '', 'selected': current, 'data_dir': folder, 'folders': [], 'models': [],
                               'fields': [{'key': k, 'label': v} for k, v in base_model.LABELS.items()],
                               'data_files': base_model.data_files(current, folder), 'compare': None, 'notes': [], 'error_model': ''}
        try:
            _, catalog = model_source._tnav()
            out['folders'] = catalog.load_folders()
            out['models'] = [{'id': x['id'], 'name': x['name'], 'folder': x['folder']} for x in catalog.scan(out['folders'])]
        except model_source.ModelUnavailable as e:
            out.update(available=False, error=str(e))
        if current:
            try:
                model, _src, notes = base_model.read(current, folder)
                out['notes'] = notes
                out['compare'] = base_model.compare(model, self._raw_frames(pid, m).get('well_geo'))
            except base_model.BaseModelUnavailable as e:
                out['error_model'] = str(e)
        return out

    def base_model_inventory(self, pid: str) -> dict[str, Any]:
        """Чек-лист файлов и данных базовой модели (по запросу: большие include просматриваются долго)."""
        cfg = self.projects.manifest(pid).get('settings', {})
        current, folder = base_model.selected(cfg), base_model.data_dir(cfg)
        if not current and not folder:
            return {'error': 'Базовая модель не выбрана', 'files': [], 'groups': [], 'other': [], 'notes': []}
        try:
            return {'error': '', **base_model.inventory(current, folder)}
        except base_model.BaseModelUnavailable as e:
            return {'error': str(e), 'files': [], 'groups': [], 'other': [], 'notes': []}

    def base_model_choose(self, pid: str, body: dict) -> dict[str, Any]:
        """Модель (файл результатов) и/или папка с .data; пустое значение сбрасывает. Ключ в теле — только то, что меняется."""
        m = self.projects.manifest(pid)
        cfg = dict(m.get('settings', {}))
        for key, field in ((base_model.KEY, 'model'), (base_model.DATA_KEY, 'data_dir')):
            if field in body:
                value = str(body.get(field) or '').strip().strip('"')
                if value:
                    cfg[key] = value
                else:
                    cfg.pop(key, None)
        self.projects._commit(pid, cfg, m.get('revision'), 'Базовая модель', {'model': cfg.get(base_model.KEY, ''), 'data_dir': cfg.get(base_model.DATA_KEY, '')})
        return self.base_model_state(pid)

    def base_model_add_folder(self, body: dict) -> dict[str, Any]:
        """Добавить папку с моделями в общий список tNav (тот же ~/.pxg/tnav_folders.json, что читают Карты и ГДМ)."""
        path = str(body.get('folder') or '').strip().strip('"')
        if not path or not Path(path).is_dir():
            raise ParamError('Папка не найдена: укажите существующую папку с результатами модели')
        try:
            _, catalog = model_source._tnav()
        except model_source.ModelUnavailable as e:
            raise ParamError(str(e)) from e
        folders = catalog.load_folders()
        if path not in folders:
            try:
                catalog.save_folders(folders + [path])
            except OSError as e:
                raise ParamError(f'Список папок не записан: {e}') from e
        return {'folders': catalog.load_folders(), 'models': len(catalog.scan([path]))}

    def base_model_apply(self, pid: str, body: dict) -> dict[str, Any]:
        """Записать параметры базовой модели в ``well_geo`` по выбранным полям: ``fill`` — только пропуски, ``replace`` — заменить."""
        fields = [f for f in (body.get('fields') or []) if f in base_model.FIELDS]
        mode = body.get('mode') if body.get('mode') in ('fill', 'replace') else 'fill'
        if not fields:
            raise ParamError('Отметьте, какие параметры взять из модели')
        m = self.projects.manifest(pid)
        current = base_model.selected(m.get('settings', {}))
        if not current:
            raise ParamError('Сначала выберите базовую модель')
        try:
            model, _src, _notes = base_model.read(current, base_model.data_dir(m.get('settings', {})))
        except base_model.BaseModelUnavailable as e:
            raise ParamError(str(e)) from e
        raw = self._raw_frames(pid, m)
        frames = dict(raw)
        frames['well_geo'] = base_model.apply(raw.get('well_geo'), model, fields, mode)
        label = {'fill': 'дополнены пропуски', 'replace': 'значения заменены'}[mode]
        saved = self._commit(pid, frames, m['revision'], 'Параметры скважин из базовой модели',
                             details={'model': current, 'fields': fields, 'mode': mode, 'wells': len(model)})
        return {'message': f'Из модели взяты параметры {", ".join(base_model.LABELS[f] for f in fields)}: {label}, скважин в модели {len(model)}',
                'project': self.projects.summary(saved), 'undo': self._undo(pid), 'state': self.base_model_state(pid)}

    # ---------- ГГХ: газогидрохимические исследования ----------
    def ggh_inspect(self, pid: str, body: dict) -> dict[str, Any]:
        """Файл → лист с шапкой ГГХ (сам находит «Общий» или любой с «№№ скв.» и «Дата отбора») → проверка строк."""
        m = self.projects.manifest(pid)
        item = self.file(body.get('token'))
        try:
            tables = self.tables(item.token, body.get('encoding') or 'auto', body.get('delimiter') or 'auto')
        except Exception as exc:
            log.exception('Не удалось прочитать файл ГГХ %s', item.name)
            raise ParamError(f'Не удалось прочитать файл ГГХ «{item.name}»: {type(exc).__name__}: {exc}') from exc
        sheets = [n for n, t in tables.items() if t is not None and not t.empty and ggh.find_header(t) is not None]
        out: dict[str, Any] = {'sheets': sheets, 'sheet': None, 'ready': None, 'error': ''}
        sheet = body.get('sheet') if body.get('sheet') in sheets else ggh.find_sheet(tables)
        if sheet is None:
            out['error'] = ('В файле нет листа ГГХ: нужна шапка с колонками «№№ скв.» и «Дата отбора» '
                            '(лист «Общий» книги отчёта по ГГХ).')
            return out
        out['sheet'] = sheet
        try:
            data, notes = ggh.normalize(tables[sheet])
        except Exception as exc:
            log.exception('Не удалось разобрать ГГХ %s, лист %s', item.name, sheet)
            out['error'] = f'Файл «{item.name}», лист «{sheet}»: {type(exc).__name__}: {exc}'
            return out
        issues = pd.DataFrame(notes, columns=['Строка', 'Уровень', 'Причина'])
        issues.insert(0, 'Лист', sheet)
        issues.insert(0, 'Файл', item.name)
        summary = data.groupby('well', sort=False).agg(
            horizon=('horizon', lambda v: ggh_well_horizon(v)), points=('date', 'size'),
            first=('date', 'min'), last=('date', 'max'), gas=('gas', lambda v: int(v.notna().sum()))).reset_index()
        summary = summary.rename(columns={'well': 'Скважина', 'horizon': 'Горизонт', 'points': 'Замеров', 'first': 'Первый отбор',
                                          'last': 'Последний отбор', 'gas': 'С газонасыщенностью'})
        for c in ('Первый отбор', 'Последний отбор'):
            summary[c] = summary[c].dt.strftime('%d.%m.%Y')
        existing = self._raw_frames(pid, m).get('ggh')
        pending = {'id': uuid.uuid4().hex, 'kind': 'ggh', 'pid': pid, 'revision': m.get('revision'), 'data': data,
                   'issues': issues, 'summary': summary, 'originals': [(item.name, item.content)], 'tokens': [item.token]}
        with self.lock:
            self._keep(self.pending, pending['id'], pending, 8)
        out['ready'] = {
            'id': pending['id'],
            'text': f'Готово к сохранению: {len(data)} замеров, скважин {data.well.nunique()}, '
                    f'{data.date.min():%d.%m.%Y} — {data.date.max():%d.%m.%Y}',
            'summary': frame_table('summary', f'Скважины листа «{sheet}»', summary),
            'issues': frame_table('issues', f'Замечания к строкам: {len(issues)}', issues) if len(issues) else None,
            'existing': None if existing is None or existing.empty else {
                'wells': int(existing.well.nunique()), 'rows': len(existing),
                'replaced': sorted(set(existing.well.astype(str)) & set(data.well))},
            'modes': [{'value': k, 'label': v} for k, v in GGH_MODES.items()],
        }
        return out

    def ggh_apply(self, pid: str, body: dict) -> dict[str, Any]:
        p = self._take(pid, body.get('pending'), 'ggh')
        mode = body.get('mode') or 'merge'
        if mode not in GGH_MODES:
            raise ParamError('Неизвестный способ сохранения')
        m = self.projects.manifest(pid)
        raw = self._raw_frames(pid, m)
        final = ggh.merge(raw.get('ggh'), p['data'], mode)
        frames = dict(raw)
        frames['ggh'] = final
        saved = self._commit(pid, frames, p['revision'], 'Импорт ГГХ',
                             details={'rows': len(p['data']), 'wells': int(p['data'].well.nunique()), 'mode': GGH_MODES[mode],
                                      'diagnostics': p['issues'].to_dict('records')[:200]})
        self._keep_originals(pid, p['originals'])
        self._forget(p)
        return {'message': f'Сохранено: {len(p["data"])} замеров ГГХ, скважин {p["data"].well.nunique()}',
                'project': self.projects.summary(saved), 'undo': self._undo(pid)}

    def water_monthly_load(self, pid: str, name: str, content: bytes, policy: str) -> dict[str, Any]:
        """Замеры воды за месяц (старый формат Карт ГСП) → таблица ``water``: пара «скважина + месяц» из файла заменяет прежнюю.
        Разбор — atlas/engine/core/water_monthly_import.py. Пустой водный фактор (песок, ремонт) остаётся пропуском."""
        try:
            new, warnings = water_monthly_import.build(name, content)
        except ValueError as e:
            raise ParamError(f'«{name}»: {e}') from e
        m = self.projects.manifest(pid)
        raw = self._raw_frames(pid, m)
        old = raw.get('water')
        if old is not None and len(old):
            key = pd.MultiIndex.from_frame(new[['well', 'date']])
            kept = old[~pd.MultiIndex.from_frame(old[['well', 'date']]).isin(key)]
            final = pd.concat([kept, new], ignore_index=True)
        else:
            final = new
        final = final.sort_values(['well', 'date']).reset_index(drop=True)
        frames = dict(raw)
        frames['water'] = final
        month = new['date'].iloc[0]
        message = (f'Замеры воды «{name}» за {month:%m.%Y}: скважин {new["well"].nunique()}, '
                   f'пропусков по водному фактору {int(new["water_factor_l"].isna().sum())}')
        saved = self._commit(pid, frames, m['revision'], 'Импорт замеров воды по месяцам',
                             details={'file': name, 'rows': len(new)})
        self._keep_originals(pid, [(name, content)])
        return {'message': message, 'warnings': warnings, 'project': self.projects.summary(saved), 'undo': self._undo(pid)}

    def elpro_load(self, pid: str, name: str, content: bytes, policy: str) -> dict[str, Any]:
        """Файл ЭЛПРО (месячный «Параметры работы ГСП» или готовая «БД_ЭЛПРО») → таблица ``elpro``: дозапись по ключу.
        Разбор — atlas/engine/core/elpro_import.py (перенесён из all_scripts, PR #141)."""
        m = self.projects.manifest(pid)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            path.write_bytes(content)
            data, _infos, cov, warn = elpro.build([str(path)])
        if data.empty:
            raise ParamError('В файле нет данных ЭЛПРО' + (f': {warn[0]}' if warn else '.'))
        new, extra = elpro.keep_first(elpro.to_db(data))
        raw = self._raw_frames(pid, m)
        final, matched = elpro.merge(raw.get('elpro'), new, policy)
        frames = dict(raw)
        frames['elpro'] = final
        gaps = int((cov['Статус'] != 'есть').sum()) if not cov.empty else 0
        message = (f'ЭЛПРО «{name}»: строк {len(new)}, скважин {new.well.nunique()}, групп {new.group.nunique()}; '
                   f'пропусков покрытия: {gaps}' + (f'; заменено прежних строк: {matched}' if matched else '')
                   + (f'; лишних строк за сутки не учтено: {extra}' if extra else ''))
        saved = self._commit(pid, frames, m['revision'], 'Импорт ЭЛПРО',
                             details={'file': name, 'rows': len(new), 'gaps': gaps, 'extra': extra, 'warnings': warn[:50]})
        self._keep_originals(pid, [(name, content)])
        return {'message': message, 'warnings': warn, 'project': self.projects.summary(saved), 'undo': self._undo(pid)}

    def gas_db_load(self, pid: str, name: str, content: bytes, policy: str) -> dict[str, Any]:
        """«БД по учету газа» (лист «БД») → таблица ``gas_db``: суточный объём и вынос воды по объекту.
        Разбор — atlas/engine/core/gas_db_import.py. Новый файл заменяет прежние сутки того же режима с той же датой."""
        m = self.projects.manifest(pid)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            path.write_bytes(content)
            new = gas_db_import.build(path)
        if new.empty:
            raise ParamError('В «БД по учету газа» нет суток с объёмом по объекту: проверьте лист «БД».')
        raw = self._raw_frames(pid, m)
        old = raw.get('gas_db')
        if old is not None and len(old):
            key = pd.MultiIndex.from_frame(new[['kind', 'date']])
            kept = old[~pd.MultiIndex.from_frame(old[['kind', 'date']]).isin(key)]
            final = pd.concat([kept, new], ignore_index=True).sort_values(['kind', 'date']).reset_index(drop=True)
        else:
            final = new
        frames = dict(raw)
        frames['gas_db'] = final
        message = (f'БД по учету газа «{name}»: суток отбора {int((new.kind == "withdrawal").sum())}, '
                   f'закачки {int((new.kind == "injection").sum())}; в проекте всего суток {len(final)}')
        saved = self._commit(pid, frames, m['revision'], 'Импорт БД по учету газа',
                             details={'file': name, 'rows': len(new)})
        self._keep_originals(pid, [(name, content)])
        return {'message': message, 'warnings': [], 'project': self.projects.summary(saved), 'undo': self._undo(pid)}

    def krs_load(self, pid: str, name: str, content: bytes, policy: str) -> dict[str, Any]:
        """Книга КРС (КРС_для_Атласа.xlsx, atlas/engine/core/krs_import.py) → ``krs_works`` и ``krs_priority``.
        Строки нового файла заменяют записи тех же скважин за тот же год; другие годы сохраняются."""
        if policy not in POLICIES:
            raise ParamError('Неизвестное правило повторов')
        try:
            parts, warnings = krs_import.read(name, content)
        except (ValueError, OSError) as e:
            raise ParamError(f'«{name}»: файл не прочитан ({e})') from e
        if all(p.empty for p in parts.values()):
            raise ParamError(f'«{name}»: в книге КРС нет строк со скважиной.')
        m = self.projects.manifest(pid)
        raw = self._raw_frames(pid, m)
        frames = dict(raw)
        for kind, new in parts.items():
            frames[kind] = krs_import.merge(raw.get(kind), new, keep_old=policy == 'old')
        saved = self._commit(pid, frames, m['revision'], 'Импорт КРС',
                             details={'file': name, 'rows': sum(len(p) for p in parts.values())})
        self._keep_originals(pid, [(name, content)])
        return {'message': f'КРС «{name}» — ' + krs_import.summary(parts), 'warnings': warnings,
                'project': self.projects.summary(saved), 'undo': self._undo(pid)}

    def krs_sprav_load(self, pid: str, name: str, content: bytes, policy: str) -> dict[str, Any]:
        """Справка о выполнении плана КР: заменяются только записи тех же скважин за тот же год."""
        if policy not in POLICIES:
            raise ParamError('Неизвестное правило повторов')
        try:
            new, warnings = krs_sprav_import.read(name, content)
        except (ValueError, OSError) as e:
            raise ParamError(f'«{name}»: файл не прочитан ({e})') from e
        if new.empty:
            raise ParamError(f'«{name}»: в справке нет скважин.')
        m = self.projects.manifest(pid)
        raw = self._raw_frames(pid, m)
        frames = dict(raw)
        frames[krs_sprav_import.KIND] = krs_import.merge(raw.get(krs_sprav_import.KIND), new, keep_old=policy == 'old')
        saved = self._commit(pid, frames, m['revision'], 'Импорт справки КР', details={'file': name, 'rows': len(new)})
        self._keep_originals(pid, [(name, content)])
        return {'message': f'Справка КР «{name}»: ' + krs_sprav_import.summary(new), 'warnings': warnings,
                'project': self.projects.summary(saved), 'undo': self._undo(pid)}

    def krs_plan_file_load(self, pid: str, name: str, content: bytes, policy: str) -> dict[str, Any]:
        """План КР на год (Excel, atlas/engine/core/krs_plan_file_import.py) → ``krs_plan`` со ``source`` = «план». Ориентировочные даты остаются только в Атласе:
        справка о выполнении (фактические даты) не заменяется и приоритетнее, в таблицу 7.1 и выгрузки план не попадает."""
        if policy not in POLICIES:
            raise ParamError('Неизвестное правило повторов')
        try:
            new, warnings = krs_plan_file_import.read(name, content)
        except (ValueError, OSError) as e:
            raise ParamError(f'«{name}»: файл не прочитан ({e})') from e
        if new.empty:
            raise ParamError(f'«{name}»: в плане нет строк со скважиной.')
        m = self.projects.manifest(pid)
        raw = self._raw_frames(pid, m)
        frames = dict(raw)
        frames[krs_plan_file_import.KIND] = krs_plan_file_import.merge(raw.get(krs_plan_file_import.KIND), new)
        saved = self._commit(pid, frames, m['revision'], 'Импорт плана КР', details={'file': name, 'rows': len(new)})
        self._keep_originals(pid, [(name, content)])
        return {'message': f'План КР «{name}»: ' + krs_plan_file_import.summary(new) + ' (ориентировочные даты, только в Атласе)', 'warnings': warnings,
                'project': self.projects.summary(saved), 'undo': self._undo(pid)}

    def gdi_program_load(self, pid: str, name: str, content: bytes, policy: str, season: str = '') -> dict[str, Any]:
        """Программа ГДИ на сезон (Word, atlas/engine/core/gdi_program_import.py) → ``gdi_program``. Сезон: введённый вручную главнее имени файла.
        Группа скважины сверяется с проектом; новая программа заменяет прежнюю того же сезона, «оставить прежние» — добавляет только новые сезоны."""
        if policy not in POLICIES:
            raise ParamError('Неизвестное правило повторов')
        try:
            new, warnings = gdi_program_import.read(name, content, season)
        except (ValueError, OSError) as e:
            raise ParamError(f'«{name}»: файл не прочитан ({e})') from e
        if new.empty:
            raise ParamError(f'«{name}»: в программе нет скважин.')
        m = self.projects.manifest(pid)
        raw = self._raw_frames(pid, m)
        mapping = {w: v.get('group', '') for w, v in self.projects._cache(pid, m).catalog()['mapping'].items()}
        for w, v in m.get('groups', {}).items():
            if isinstance(v, dict) and v.get('group'):
                mapping[w] = v['group']
        new, notes = gdi_program_import.reconcile(new, {w: g for w, g in mapping.items() if g})
        frames = dict(raw)
        frames[gdi_program_import.KIND] = gdi_program_import.merge(raw.get(gdi_program_import.KIND), new, keep_old=policy == 'old')
        saved = self._commit(pid, frames, m['revision'], 'Импорт программы ГДИ', details={'file': name, 'rows': len(new)})
        self._keep_originals(pid, [(name, content)])
        return {'message': f'Программа ГДИ «{name}»: ' + gdi_program_import.summary(new), 'warnings': warnings + notes,
                'project': self.projects.summary(saved), 'undo': self._undo(pid)}

    def gdi_sand_load(self, pid: str, name: str, content: bytes, policy: str, date: str = '') -> dict[str, Any]:
        """Специальные ГДИ на вынос песка (Word/Excel/CSV, atlas/engine/core/gdi_sand_import.py) → ``gdi_sand``. Дата исследования: введённая вручную
        главнее имени файла. Строки правятся вручную в общей таблице данных: решает инженер."""
        if policy not in POLICIES:
            raise ParamError('Неизвестное правило повторов')
        try:
            new, warnings = gdi_sand_import.read(name, content, date)
        except (ValueError, OSError) as e:
            raise ParamError(f'«{name}»: файл не прочитан ({e})') from e
        if new.empty:
            raise ParamError(f'«{name}»: в таблице нет скважин.')
        m = self.projects.manifest(pid)
        raw = self._raw_frames(pid, m)
        frames = dict(raw)
        frames[gdi_sand_import.KIND] = gdi_sand_import.merge(raw.get(gdi_sand_import.KIND), new, keep_old=policy == 'old')
        saved = self._commit(pid, frames, m['revision'], 'Импорт ГДИ на вынос песка', details={'file': name, 'rows': len(new)})
        self._keep_originals(pid, [(name, content)])
        return {'message': f'ГДИ на вынос песка «{name}»: ' + gdi_sand_import.summary(new), 'warnings': warnings,
                'project': self.projects.summary(saved), 'undo': self._undo(pid)}

    def survey_load(self, pid: str, name: str, content: bytes, policy: str) -> dict[str, Any]:
        """«БД давлений по замерам» Базы ПХГ (atlas/engine/core/survey_import.py) → ``pressure_survey``.
        Новый файл заменяет замеры той же скважины и даты; «оставить прежние» — только добавляет новые пары."""
        if policy not in POLICIES:
            raise ParamError('Неизвестное правило повторов')
        try:
            new, warnings = survey_import.read(name, content)
        except (ValueError, OSError) as e:
            raise ParamError(f'«{name}»: файл не прочитан ({e})') from e
        if new.empty:
            raise ParamError(f'«{name}»: нет строк со скважиной и датой.')
        m = self.projects.manifest(pid)
        raw = self._raw_frames(pid, m)
        frames = dict(raw)
        frames[survey_import.KIND] = survey_import.merge(raw.get(survey_import.KIND), new, keep_old=policy == 'old')
        saved = self._commit(pid, frames, m['revision'], 'Импорт БД давлений по замерам',
                             details={'file': name, 'rows': len(new)})
        self._keep_originals(pid, [(name, content)])
        return {'message': f'БД давлений по замерам «{name}»: ' + survey_import.summary(new), 'warnings': warnings,
                'project': self.projects.summary(saved), 'undo': self._undo(pid)}

    def gis_load(self, pid: str, name: str, content: bytes, policy: str, table: str = '') -> dict[str, Any]:
        """Таблица «База ГИС» (CSV выгрузки, atlas/engine/core/gis_import.py) → gis_packs / gis_observations / gis_intervals.
        Новый файл заменяет замеры той же скважины и даты; «оставить прежние» — только добавляет даты, которых ещё нет."""
        if policy not in POLICIES:
            raise ParamError('Неизвестное правило повторов')
        try:
            parts = gis_import.read_all(name, content, table)
        except (ValueError, OSError) as e:
            raise ParamError(f'«{name}»: файл не прочитан ({e})') from e
        parts = [p for p in parts if not p[1].empty]
        if not parts:
            raise ParamError(f'«{name}»: нет строк с датой и скважиной.')
        m = self.projects.manifest(pid)
        raw = self._raw_frames(pid, m)
        frames = dict(raw)
        notes, warnings = [], []
        for kind, new, warn in parts:
            final = gis_import.merge(raw.get(kind), new, keep_old=policy == 'old')
            frames[kind] = final
            warnings += warn
            notes.append(f'{gis_import.LABELS[kind]}: строк {len(new)}, скважин {new["well"].nunique()} (в проекте {len(final)})')
        message = f'База ГИС «{name}» — ' + '; '.join(notes)
        saved = self._commit(pid, frames, m['revision'], 'Импорт базы ГИС',
                             details={'file': name, 'tables': [p[0] for p in parts], 'rows': sum(len(p[1]) for p in parts)})
        self._keep_originals(pid, [(name, content)])
        return {'message': message, 'warnings': warnings, 'project': self.projects.summary(saved), 'undo': self._undo(pid)}

    # ---------- демонстрационные варианты кроссплота (atlas/engine/core/pressure_demo.py) ----------
    @staticmethod
    def pressure_demo_variants() -> list[dict[str, Any]]:
        return pressure_demo.variants()

    @staticmethod
    def pressure_demo_book(variant: str, name: str) -> bytes:
        for book, content in pressure_demo.books(variant):
            if book == name:
                return content
        raise KeyError('Нет такой книги')

    def pressure_demo_apply(self, pid: str, body: dict) -> dict[str, Any]:
        """Вариант сразу в проект — только в демонстрационном: рабочие проекты не заполняются выдуманными замерами."""
        m = self.projects.manifest(pid)
        if not m.get('demo'):
            raise ParamError('Демонстрационные варианты загружаются только в демонстрационный проект.')
        variant = body.get('variant') or pressure_demo.DEFAULT
        label = {v['value']: v['label'] for v in pressure_demo.variants()}.get(variant)
        if label is None:
            raise ParamError('Нет такого демонстрационного варианта')
        frames = self._raw_frames(pid, m)
        frames['pressure_match'] = pressure_demo.frame(variant)
        saved = self._commit(pid, frames, m.get('revision'), 'Демонстрационные данные давлений', details={'variant': label})
        return {'message': f'Загружен вариант «{label}»', 'project': self.projects.summary(saved)}

    # ---------- шаблоны и примеры ----------
    @staticmethod
    def templates() -> list[dict[str, str]]:
        out = [{'name': n, 'kind': 'template'} for n in input_templates()]
        out += [{'name': p.name, 'kind': 'example'} for p in sorted(EXAMPLES.glob('*')) if p.suffix in ('.csv', '.xlsx', '.txt')]
        return out

    @staticmethod
    def template(name: str) -> bytes:
        made = input_templates()
        if name in made:
            return made[name]
        path = EXAMPLES / Path(name).name
        if path.suffix in ('.csv', '.xlsx', '.txt') and path.is_file():
            return path.read_bytes()
        raise KeyError('Нет такого шаблона')

    @staticmethod
    def options() -> dict[str, Any]:
        """Списки для формы: типы таблиц, поля сопоставления (подписи 5.8)."""
        from atlas.engine.core.loader import ALIASES
        return {'types': [{'value': v, 'label': rules.type_label(v)} for v in ['auto'] + rules.MODULE_CHOICES[1:]],
                'sheet_types': [{'value': v, 'label': 'Автоопределение' if v == 'auto' else module_label(v)}
                                for v in rules.MODULE_CHOICES],
                'fields': [{'value': f, 'label': rules.FIELDS[f]} for f in ALIASES],
                'pressure_fields': {f: rules.FIELDS[f] for f in ('date', 'well', 'value', 'fond')},
                'roles': pq.ROLES, 'duplicates': [{'value': k, 'label': v} for k, v in DUPLICATES.items()]}
