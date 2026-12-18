"""Рабочее место ГИС и ГДИ на данных открытого проекта."""
from __future__ import annotations

import json

import pandas as pd

from atlas.engine.modules import gdi as calculation

from ..contract import Column, Module, ModuleSpec, Note, Option, Param, ParamError, Result, Stat, Table, plain
from ..domain import DatasetKind as D
from .gdi import GdiModule, coefficient_columns, study_key, well_key
from .gis import GisModule
from . import _research_stability as stability
from . import _research_diagnostics as diagnostics, _research_fit_comparison as fit_comparison
from . import _research_regime_pressure as regime_pressure, _research_signals as signals, gis_an_tables


def studies(frame, params):
    if frame is None or frame.empty:
        return
    rows = calculation.prepare(frame)
    if params['well']:
        rows = rows[rows.well.astype(str).eq(params['well'])]
    if params['season']:
        rows = rows[rows.season.eq(params['season'])]
    for key, group in rows.sort_values('date', ascending=False, kind='stable').groupby(
            calculation.KEYS, sort=False, dropna=False):
        well, date, method, study = key
        if pd.isna(date):
            continue
        yield study_key(key), group


def selected(raw, params):
    options = dict(studies(raw, params))
    key = params['research'] or next(iter(options), '')
    return key, options.get(key)


def last_accepted(data, key, action):
    saved = data.settings.get('panels', {}).get('research') or {}
    if saved.get('research') == key and saved.get('accepted'):
        return saved
    if data.project is not None:
        history = data.project.history()
        for details in history.loc[history['Действие'].eq(action), 'Подробности']:
            try:
                entry = json.loads(details)
            except ValueError:
                continue
            if isinstance(entry, dict) and entry.get('research') == key and entry.get('accepted'):
                return entry
    return {}


def mode_audit(rows, excluded, coefficients):
    frame = rows.reset_index(drop=True).copy()
    frame['mode'] = frame.index + 1
    frame['excluded_note'] = frame['_point_id'].map(lambda key: (excluded.get(key) or {}).get('reason', ''))
    frame['dp2_pressure'] = float('nan')
    if {'p_res', 'p_bh'} <= set(frame):
        valid = frame.p_res.gt(frame.p_bh) & frame.p_bh.gt(0)
        frame.loc[valid, 'dp2_pressure'] = frame.loc[valid, 'p_res']**2 - frame.loc[valid, 'p_bh']**2
    frame['arithmetic_delta'] = frame['dp2_pressure'] - frame.dp2
    valid_q = frame.q.where(frame.q.gt(0))
    for label in ('db', 'calc'):
        a, b = plain(coefficients[f'a_{label}']), plain(coefficients[f'b_{label}'])
        frame[f'dp2_{label}'] = float('nan') if a is None or b is None else a * valid_q + b * valid_q**2
        frame[f'error_{label}'] = (frame[f'dp2_{label}'] - frame.dp2) / frame.dp2.where(frame.dp2.gt(0)) * 100
    return Table('research-modes-audit', 'Сверка каждого режима', frame, [
        Column('mode', 'Строка режима', kind='number'), Column('q', 'Q', 'тыс. м³/сут', 3, 'number'),
        Column('dp2', 'ΔP² в БД', decimals=3, kind='number'),
        Column('dp2_pressure', 'Рпл² − Рзаб² по давлениям БД', decimals=3, kind='number'),
        Column('arithmetic_delta', 'Расхождение ΔP²', decimals=3, kind='number'),
        Column('dp2_db', 'По коэффициентам отчёта', decimals=3, kind='number'),
        Column('error_db', 'Отклонение отчёта', '%', 2, 'number'),
        Column('dp2_calc', 'По подбору', decimals=3, kind='number'),
        Column('error_calc', 'Отклонение подбора', '%', 2, 'number'),
        Column('excluded_note', 'Причина исключения')],
        note='Арифметическая сверка использует давления из БД. ΔP² выражено в (кгс/см²)². '
             'Знак отклонения показывает направление разницы относительно ΔP² из БД.')


def documents(data, well):
    entries = []
    for kind, label in ((D.GDI_REPORT, ''), (D.GIS_REPORT, 'ГИС · ')):
        frame = data.raw.get(kind)
        if frame is None:
            continue
        if well:
            frame = frame.loc[frame.well.astype(str).eq(well)]
        for row in frame.itertuples():
            key = f'{label}№ {row.well} · {row.date:%d.%m.%Y} · {row.file} [{row.sha256[:8]}]'
            entries.append((key, row))
    return sorted(entries, key=lambda item: item[1].date, reverse=True)


def pdf_report(data, params):
    found = dict(documents(data, params['well']))
    row = found.get(params['report'] or next(iter(found), ''))
    if row is None:
        return Result(notes=[Note('Загрузите отчёт ГИС или ГДИ в блоке «Загрузить файлы исследования».')])
    details = json.loads(row.details)
    result = Result(notes=[Note(f"{row.file} · скважина {row.well} · {details['started'].replace('T', ' ')} · {details['source']}.")])
    for key, issue in details['issues']:
        result.notes.append(Note(f'{key} — {issue}', level='warning'))
    if details.get('counts'):
        result.tables.append(Table('research-report-counts', 'Подготовленные таблицы ГИС', pd.DataFrame(details['counts']), [
            Column('label', 'Таблица'), Column('extracted', 'Распознано строк', kind='number'),
            Column('added', 'Новых на момент предпросмотра', kind='number')]))
    if details['comparisons']:
        result.notes.append(Note('Сверка с проектом сохранена на момент импорта.'))
        frame = pd.DataFrame(details['comparisons'])
        for key in ('report', 'project'):
            frame[key] = frame[key].map(lambda v: ', '.join('–'.join(map(str, pair)) for pair in v) if isinstance(v, list) else v)
        result.tables.append(Table('research-report-comparison', 'Сверка с проектом', frame, [
            Column('parameter', 'Параметр'), Column('report', 'По отчёту'), Column('project', 'По проекту'),
            Column('unit', 'Единица'), Column('source', 'Источник'), Column('status', 'Результат')]))
    static = next((mode for mode in details.get('regimes', ()) if mode['n'] == 0), {})
    static_cells = static.get('cells', {})
    readings = [
        ('Трубное давление', static_cells.get('p_tube')),
        ('Затрубное давление', static_cells.get('p_ann')),
        ('Давление манометра', static_cells.get('p_gauge')),
        ('Давление на интервале притока', static.get('p_ip')),
    ]
    measured = [dict(parameter=label, pressure=value) for label, value in readings if value is not None]
    if measured:
        result.tables.append(Table('research-report-static', 'Статические замеры из отчёта ГДИ', pd.DataFrame(measured), [
            Column('parameter', 'Параметр'), Column('pressure', 'Давление', 'кгс/см²', 3, 'number')],
            note='Значения из строки «Статика». Пластовое давление из результатов обработки приведено отдельно в распознанных таблицах.'))
    if details['fields']:
        result.tables.append(Table('research-report-values', 'Распознанные таблицы', pd.DataFrame(details['fields']), [
            Column('section', 'Раздел'), Column('label', 'Параметр'), Column('row', 'Строка или режим'),
            Column('unit', 'Единица'), Column('value', 'Значение'), Column('method', 'Метод')]))
    if details['pages']:
        result.tables.append(Table('research-report-text', 'Распознанный текст по страницам',
                                   pd.DataFrame({'page': range(1, len(details['pages']) + 1), 'text': details['pages']}),
                                   [Column('page', 'Страница', kind='number'), Column('text', 'Текст')], collapsed=True))
    return result


TRACE_VIEWS = ['trace', 'buildup', 'pressure_trace']
SIGNAL_VIEWS = [*TRACE_VIEWS, 'las']


class ResearchModule(Module):
    history_action = 'Принятая интерпретация ГДИ'
    spec = ModuleSpec(
        id='research', title='Рабочее место ГИС и ГДИ', group='Исследования скважин', order=29,
        description='Реестр ГДИ, сверка интерпретации и планшет ГИС по данным выбранного проекта.',
        optional=(D.GDI, D.GDI_TRACE, D.GDI_REPORT, D.GIS_REPORT, D.GIS_LAS, D.GIS_PACKS, D.GIS_INTERVALS,
                  D.WELL_GEO, D.GIS_ANNOTATIONS, D.CONSTRUCTION),
        save_label='Принять вариант ГДИ',
        params=(
            Param('view', 'Раздел', 'choice', 'gdi', chart_kind=True,
                  options=(Option('gdi', 'Карточка ГДИ'), Option('trace', 'ГДИ по манометрам'),
                           Option('pressure_trace', 'Пересчёт давления'), Option('buildup', 'КВД'),
                           Option('reports', 'Отчёты'), Option('las', 'Кривые LAS'), Option('gis', 'Планшет ГИС'))),
            Param('well', 'Скважина', 'choice', '', dynamic=True, depends=('view',), empty='Все скважины'),
            Param('record', 'Запись', 'choice', '', dynamic=True, depends=('view', 'well'),
                  show_if={'view': SIGNAL_VIEWS}, empty='Первая доступная запись'),
            Param('las_curves', 'Кривые', 'multi', [], dynamic=True, depends=('view', 'well', 'record'),
                  show_if={'view': 'las'}),
            Param('las_passes', 'Дополнительные проходы той же скважины', 'multi', [], dynamic=True,
                  depends=('view', 'well', 'record'), section='Совмещение LAS', show_if={'view': 'las'}, empty='без совмещения'),
            Param('las_same_datum', 'Тип и начало отсчёта глубин совпадают', 'boolean', False,
                  section='Совмещение LAS', show_if={'view': 'las'}),
            Param('las_from', 'Глубина от, м', 'text', '', section='Совмещение LAS', show_if={'view': 'las'}),
            Param('las_to', 'Глубина до, м', 'text', '', section='Совмещение LAS', show_if={'view': 'las'}),
            Param('trace_overlay', 'Совместить записи давления за тот же период', 'boolean', True,
                  show_if={'view': 'trace'}, help='Другие записи той же скважины с общим временем и одинаковым отсчётом давления.'),
            Param('report', 'Отчёт', 'choice', '', dynamic=True, depends=('well',),
                  show_if={'view': 'reports'}, empty='Последний отчёт'),
            Param('regime_mode', 'Разметка режимов', 'choice', 'auto', section='Разметка', show_if={'view': 'trace'},
                  options=(Option('file', 'Метки из файла'), Option('auto', 'Предложить границы'),
                           Option('manual', 'Задать интервалы вручную'))),
            Param('regime_windows', 'Интервалы UTC', 'text', '', section='Разметка',
                  show_if={'view': 'trace', 'regime_mode': 'manual'},
                  help='На каждой строке: название; начало UTC; конец UTC. Формат времени: ГГГГ-ММ-ДД ЧЧ:ММ:СС.'),
            Param('regime_pressure_delta', 'Минимальный скачок P', 'number', .5, minimum=.001, maximum=100,
                  unit='бар', section='Поиск границ ступеней', show_if={'view': ['trace', 'gdi', 'buildup']}),
            Param('regime_min_minutes', 'Минимальная длительность режима', 'number', 5, minimum=.01, maximum=1440,
                  unit='мин', section='Поиск границ ступеней', show_if={'view': ['trace', 'gdi', 'buildup']}),
            Param('regime_tail_min', 'Интервал в конце режима', 'number', 5, minimum=.01, maximum=1440,
                  unit='мин', section='Проверка стабилизации', show_if={'view': ['trace', 'gdi']}),
            Param('regime_max_slope', 'Допустимый модуль тренда', 'number', .1, minimum=0, maximum=100,
                  unit='бар/ч', section='Проверка стабилизации', show_if={'view': ['trace', 'gdi']}),
            Param('regime_max_range', 'Допустимый размах давления', 'number', .2, minimum=0, maximum=100,
                  unit='бар', section='Проверка стабилизации', show_if={'view': ['trace', 'gdi']}),
            Param('trace_convert', 'Пересчитать на глубину', 'boolean', False, show_if={'view': 'trace'}),
            Param('trace_rates', 'Дебиты по режимам (отбор)', 'text', '', section='Индикаторная диаграмма',
                  show_if={'view': 'trace', 'trace_convert': True, 'regime_mode': 'manual'},
                  help='На строке название из разметки и Q через точку с запятой, например Режим 1; 250. В тыс. м³/сут. Введите только рабочие интервалы. Конец интервала не включается. Пустое поле оставляет обычный пересчёт.'),
            Param('trace_pr', 'Общее Рпл, абсолютное', 'number', 0, minimum=0, maximum=3000, unit='бар',
                  section='Индикаторная диаграмма', show_if={'view': 'trace', 'trace_convert': True, 'regime_mode': 'manual'}),
            Param('trace_recovery', 'Есть КВД', 'boolean', False, show_if={'view': 'trace'}),
            Param('trace_depth_recovery', 'КВД на глубине по сухому неподвижному столбу', 'boolean', False,
                  show_if={'view': 'trace', 'trace_recovery': True, 'trace_convert': True},
                  help='Подтвердите отсутствие потока и жидкости на всём участке КВД. Результат расчётный.'),
            Param('shut_in', 'Остановка (UTC)', 'text', '', show_if=({'view': 'buildup'}, {'view': 'trace', 'trace_recovery': True}),
                  help='Введите дату и время по журналу в формате ГГГГ-ММ-ДД ЧЧ:ММ:СС.'),
            Param('shut_end', 'До (UTC)', 'text', '', show_if=({'view': 'buildup'}, {'view': 'trace', 'trace_recovery': True}),
                  help='При повторном пуске ограничьте интервал КВД временем до пуска.'),
            Param('use_horner', 'Хорнер по псевдодавлению', 'boolean', False, show_if=({'view': 'buildup'}, {'view': 'trace', 'trace_recovery': True}),
                  section='Интерпретация КВД'),
            Param('horner_method', 'Дебит до остановки', 'choice', 'constant', section='Интерпретация КВД',
                  show_if=({'view': 'buildup', 'use_horner': True}, {'view': 'trace', 'trace_recovery': True, 'use_horner': True}), options=(
                      Option('constant', 'Постоянный (Хорнер)'), Option('variable', 'Переменный (суперпозиция)'))),
            Param('horner_rate_history', 'История ступеней дебита', 'text', '', section='Интерпретация КВД',
                  show_if=({'view': 'buildup', 'use_horner': True, 'horner_method': 'variable'}, {'view': 'trace', 'trace_recovery': True, 'use_horner': True, 'horner_method': 'variable'}),
                  help='На строке: секунды до остановки; новый Q в тыс. м³/сут при 20 °C, 1,01325 бар и Z=1. '
                       'От начала отбора, когда до первого события Q был нулевым. Остановка задаётся отдельно.'),
            Param('flow_hours', 'До остановки при постоянном Q', 'number', 0, minimum=0, maximum=1000000,
                  unit='ч', section='Интерпретация КВД', show_if=({'view': 'buildup', 'use_horner': True, 'horner_method': 'constant'}, {'view': 'trace', 'trace_recovery': True, 'use_horner': True, 'horner_method': 'constant'})),
            Param('horner_from_s', 'Участок подбора от', 'number', 0, minimum=0, maximum=315000000,
                  unit='с', section='Интерпретация КВД', show_if=({'view': 'buildup', 'use_horner': True}, {'view': 'trace', 'trace_recovery': True, 'use_horner': True})),
            Param('horner_to_s', 'Участок подбора до', 'number', 0, minimum=0, maximum=315000000,
                  unit='с', section='Интерпретация КВД', show_if=({'view': 'buildup', 'use_horner': True}, {'view': 'trace', 'trace_recovery': True, 'use_horner': True})),
            Param('horner_pvt', 'PVT: P абс., μ, Z', 'text', '', section='Интерпретация КВД',
                  help='Одна строка на давление: бар; мПа·с; безразмерное Z. Вставляйте числа без шапки.',
                  show_if=({'view': 'buildup', 'use_horner': True}, {'view': 'trace', 'trace_recovery': True, 'use_horner': True})),
            Param('horner_q', 'Расход перед остановкой для kh', 'number', 0, minimum=0, maximum=10000,
                  unit='тыс. м³/сут', section='Интерпретация КВД', show_if=({'view': 'buildup', 'use_horner': True, 'horner_method': 'constant'}, {'view': 'trace', 'trace_recovery': True, 'use_horner': True, 'horner_method': 'constant'}),
                  help='Положительный дебит отбора при 20 °C, 1,01325 бар, Z=1. Ноль оставляет только подбор Хорнера.'),
            Param('horner_temperature', 'Температура пласта для kh', 'number', None, minimum=-80, maximum=300,
                  unit='°C', section='Интерпретация КВД', show_if=({'view': 'buildup', 'use_horner': True}, {'view': 'trace', 'trace_recovery': True, 'use_horner': True})),
            Param('horner_thickness', 'Известная эффективная толщина', 'number', 0, minimum=0, maximum=1000,
                  unit='м', section='Интерпретация КВД', show_if=({'view': 'buildup', 'use_horner': True}, {'view': 'trace', 'trace_recovery': True, 'use_horner': True})),
            Param('horner_confirm', 'Подтверждён радиальный участок после отбора', 'boolean', False,
                  section='Интерпретация КВД', show_if=({'view': 'buildup', 'use_horner': True}, {'view': 'trace', 'trace_recovery': True, 'use_horner': True})),
            Param('skin_enabled', 'Оценивать кажущийся скин', 'boolean', False, section='Скин',
                  show_if=({'view': 'buildup', 'use_horner': True, 'horner_method': 'constant'}, {'view': 'trace', 'trace_recovery': True, 'use_horner': True, 'horner_method': 'constant'})),
            Param('skin_confirm', 'Подтверждён радиальный приток до остановки', 'boolean', False, section='Скин',
                  show_if=({'view': 'buildup', 'use_horner': True, 'horner_method': 'constant', 'skin_enabled': True}, {'view': 'trace', 'trace_recovery': True, 'use_horner': True, 'horner_method': 'constant', 'skin_enabled': True}),
                  help='Используйте измеренное забойное давление в конце постоянного отбора. Проверьте влияние ствола, жидкости и границ.'),
            Param('skin_pwf', 'Забойное давление перед остановкой, абс.', 'number', 0, minimum=0, maximum=3000,
                  unit='бар', section='Скин', show_if=({'view': 'buildup', 'use_horner': True, 'horner_method': 'constant', 'skin_enabled': True}, {'view': 'trace', 'trace_recovery': True, 'use_horner': True, 'horner_method': 'constant', 'skin_enabled': True})),
            Param('skin_porosity', 'Пористость', 'number', 0, minimum=0, maximum=1,
                  section='Скин', show_if=({'view': 'buildup', 'use_horner': True, 'horner_method': 'constant', 'skin_enabled': True}, {'view': 'trace', 'trace_recovery': True, 'use_horner': True, 'horner_method': 'constant', 'skin_enabled': True})),
            Param('skin_ct', 'Общая сжимаемость системы', 'number', 0, minimum=0, maximum=1,
                  unit='бар⁻¹', section='Скин', show_if=({'view': 'buildup', 'use_horner': True, 'horner_method': 'constant', 'skin_enabled': True}, {'view': 'trace', 'trace_recovery': True, 'use_horner': True, 'horner_method': 'constant', 'skin_enabled': True})),
            Param('skin_radius', 'Радиус скважины', 'number', 0, minimum=0, maximum=10,
                  unit='м', section='Скин', show_if=({'view': 'buildup', 'use_horner': True, 'horner_method': 'constant', 'skin_enabled': True}, {'view': 'trace', 'trace_recovery': True, 'use_horner': True, 'horner_method': 'constant', 'skin_enabled': True})),
            Param('pressure_flow_record', 'Запись в рабочих режимах', 'choice', '', dynamic=True, depends=('well', 'season', 'research'),
                  section='Давления по режимам', show_if={'view': 'gdi', 'variant': 'trace'}, empty='Выберите запись'),
            Param('pressure_reservoir_source', 'Рпл для всего исследования', 'choice', 'report', section='Давления по режимам',
                  show_if={'view': 'gdi', 'variant': 'trace'}, options=(
                      Option('report', 'Из отчёта / БД ГДИ'), Option('static', 'По одному интервалу статики'))),
            Param('pressure_static_record', 'Запись статики', 'choice', '', dynamic=True, depends=('well', 'season', 'research'),
                  section='Давления по режимам', show_if={'view': 'gdi', 'variant': 'trace', 'pressure_reservoir_source': 'static'},
                  empty='Та же запись'),
            # Старые параметры проекта могут содержать список пауз по режимам.
            Param('pressure_rests', 'Прежние интервалы остановок', 'text', '', show_if={'view': []}),
            Param('pressure_static_window', 'Интервал статики (UTC)', 'text', '', section='Давления по режимам',
                  show_if={'view': 'gdi', 'variant': 'trace', 'pressure_reservoir_source': 'static'},
                  help='Одна строка: начало остановки; конец остановки. Рабочие интервалы задаются в «Диагностика ГДИ».'),
            Param('pressure_static_confirm', 'Подтверждены остановка и восстановление давления', 'boolean', False,
                  section='Давления по режимам', show_if={'view': 'gdi', 'variant': 'trace', 'pressure_reservoir_source': 'static'},
                  help='Сверьте закрытие и достаточное восстановление по журналу и кривой давления. Программа проверит конец интервала.'),
            Param('pressure_method', 'Метод', 'choice', 'static', section='Путь давления и параметры газа', show_if=({'view': 'pressure_trace'}, {'view': 'trace', 'trace_convert': True}, {'view': 'gdi', 'variant': 'trace'}), options=(
                  Option('static', 'Статическое затрубье'), Option('two_sections', 'Поток в НКТ или от патрубка')),
                  help='Для рабочей записи НКТ всегда учитывается трение. Для затрубья выберите путь, соответствующий конструкции. Данные забойного прибора используются напрямую.'),
            Param('port_tvd', 'Вертикальная глубина патрубка', 'number', 0, minimum=0, maximum=10000,
                  unit='м', section='Путь давления и параметры газа', show_if=({'view': 'pressure_trace', 'pressure_method': 'two_sections'}, {'view': 'trace', 'trace_convert': True, 'pressure_method': 'two_sections'}, {'view': 'gdi', 'variant': 'trace', 'pressure_method': 'two_sections'})),
            Param('pipe_length', 'Длина пути от патрубка', 'number', 0, minimum=0, maximum=20000,
                  unit='м', section='Путь давления и параметры газа', show_if=({'view': 'pressure_trace', 'pressure_method': 'two_sections'}, {'view': 'trace', 'trace_convert': True, 'pressure_method': 'two_sections'}, {'view': 'gdi', 'variant': 'trace'})),
            Param('diameter_mm', 'Внутренний диаметр пути', 'number', 0, minimum=0, maximum=2000,
                  unit='мм', section='Путь давления и параметры газа', show_if=({'view': 'pressure_trace', 'pressure_method': 'two_sections'}, {'view': 'trace', 'trace_convert': True, 'pressure_method': 'two_sections'}, {'view': 'gdi', 'variant': 'trace'})),
            Param('roughness_mm', 'Абсолютная шероховатость', 'number', 0, minimum=0, maximum=10,
                  unit='мм', section='Путь давления и параметры газа', show_if=({'view': 'pressure_trace', 'pressure_method': 'two_sections'}, {'view': 'trace', 'trace_convert': True, 'pressure_method': 'two_sections'}, {'view': 'gdi', 'variant': 'trace'})),
            Param('viscosity_mpas', 'Динамическая вязкость газа', 'number', 0, minimum=0, maximum=1,
                  unit='мПа·с', section='Путь давления и параметры газа', show_if=({'view': 'pressure_trace', 'pressure_method': 'two_sections'}, {'view': 'trace', 'trace_convert': True, 'pressure_method': 'two_sections'}, {'view': 'gdi', 'variant': 'trace'})),
            Param('signed_q_thousand', 'Q (отбор +, закачка −)', 'number', 0, minimum=-10000, maximum=10000,
                  unit='тыс. м³/сут', show_if=({'view': 'pressure_trace', 'pressure_method': 'two_sections'}, {'view': 'trace', 'trace_convert': True, 'pressure_method': 'two_sections'}),
                  help='Постоянный расход на выбранном интервале, приведённый к 20 °C, 1,01325 бар и Z=1.'),
            Param('flow_from', 'Начало режима (UTC)', 'text', '',
                  show_if=({'view': 'pressure_trace', 'pressure_method': 'two_sections'}, {'view': 'trace', 'trace_convert': True, 'pressure_method': 'two_sections'})),
            Param('flow_to', 'Конец режима (UTC)', 'text', '',
                  show_if=({'view': 'pressure_trace', 'pressure_method': 'two_sections'}, {'view': 'trace', 'trace_convert': True, 'pressure_method': 'two_sections'})),
            Param('flow_confirm', 'Подтверждён путь и постоянный расход в каждой ступени', 'boolean', False,
                  section='Путь давления и параметры газа', show_if=({'view': 'pressure_trace', 'pressure_method': 'two_sections'}, {'view': 'trace', 'trace_convert': True, 'pressure_method': 'two_sections'}, {'view': 'gdi', 'variant': 'trace'})),
            Param('depth_tvd', 'Вертикальный перепад', 'number', 0, minimum=0, maximum=10000,
                  unit='м', section='Путь давления и параметры газа', show_if=({'view': 'pressure_trace'}, {'view': 'trace', 'trace_convert': True}, {'view': 'gdi', 'variant': 'trace'})),
            Param('gas_gravity', 'Плотность газа по воздуху', 'number', 0, minimum=0, maximum=2,
                  section='Путь давления и параметры газа', show_if=({'view': 'pressure_trace'}, {'view': 'trace', 'trace_convert': True}, {'view': 'gdi', 'variant': 'trace'})),
            Param('z_factor', 'Коэффициент Z', 'number', 0, minimum=0, maximum=2,
                  section='Путь давления и параметры газа', show_if=({'view': 'pressure_trace'}, {'view': 'trace', 'trace_convert': True}, {'view': 'gdi', 'variant': 'trace'})),
            Param('temperature', 'Температура газового столба', 'number', 20, minimum=-80, maximum=300,
                  unit='°C', section='Путь давления и параметры газа', show_if=({'view': 'pressure_trace'}, {'view': 'trace', 'trace_convert': True}, {'view': 'gdi', 'variant': 'trace'})),
            Param('atmosphere', 'Атмосферное давление для Ризб', 'number', 0, minimum=0, maximum=2,
                  unit='бар', section='Путь давления и параметры газа', show_if=({'view': ['pressure_trace', 'buildup', 'trace']}, {'view': 'gdi', 'variant': 'trace'})),
            Param('hydrostatic_confirm', 'Подтверждены сухой газ и связь с интервалом притока', 'boolean', False,
                  section='Путь давления и параметры газа', show_if=({'view': 'pressure_trace'}, {'view': 'trace', 'trace_convert': True}, {'view': 'gdi', 'variant': 'trace'})),
            Param('season', 'Сезон ГДИ', 'choice', '', dynamic=True, depends=('well',), show_if={'view': 'gdi'}, empty='Все сезоны'),
            Param('research', 'Исследование', 'choice', '', dynamic=True, depends=('well', 'season'),
                  show_if={'view': 'gdi'}, empty='Последнее исследование'),
            Param('diagnosis_order', 'Порядок строк проверен по журналу ГДИ', 'boolean', False, section='Диагностика ГДИ',
                  show_if={'view': 'gdi'}, help='Подтвердите, только если строки базы идут в порядке испытания. '
                  'Если заданы интервалы всех строк, порядок берётся из времени начала режимов.'),
            Param('diagnosis_windows', 'Связать режимы с исходными записями', 'text', '', section='Диагностика ГДИ',
                  show_if={'view': 'gdi'}, help='Одна строка на режим: номер из таблицы; начало UTC; конец UTC. '
                  'Время: ГГГГ-ММ-ДД ЧЧ:ММ:СС. Подойдут загруженные записи этой скважины с пересечением по времени.'),
            Param('diagnosis_journal', 'Журнал границ режимов', 'text', '', section='Диагностика ГДИ',
                  show_if={'view': 'gdi'}, help='Вставьте журнал: номер режима по отчёту; начало UTC; конец UTC. '
                  'Для БД без номеров отчёта используйте номера строк диагностики. Время: ГГГГ-ММ-ДД ЧЧ:ММ:СС.'),
            Param('diagnosis_steady', 'Подтверждён метод установившихся отборов', 'boolean', False,
                  section='Диагностика ГДИ', show_if={'view': 'gdi'},
                  help='Нужно для оценки ранней ступени без повторного дебита, если метод не распознан по БД.'),
            Param('diagnosis_dp2_pct', 'Значимое различие ΔP²', 'number', 10., minimum=1, maximum=50, unit='%',
                  section='Диагностика ГДИ', show_if={'view': 'gdi'},
                  help='Рабочий порог подсказки. Уточните по точности замеров. Близкие дебиты различаются не более чем на 7 %.'),
            Param('input_mode_threshold', 'Порог отклонения режима ΔP²', 'number', 25., minimum=1, maximum=100, unit='%',
                  section='Диагностика ГДИ', show_if={'view': 'gdi'},
                  help='Рабочий порог входного контроля. Обратный ход отмечается при подтверждённом порядке строк или заданных интервалах.'),
            Param('variant', 'Вариант для принятия', 'choice', 'calculated', section='Режимы для ГДМ', show_if={'view': 'gdi'},
                  options=(Option('calculated', 'Подбор по действующим точкам'), Option('report', 'Коэффициенты отчёта'),
                           Option('screened', 'По входному контролю'), Option('screened_all', 'Все кондиционные'),
                           Option('recommended', 'Подбор с учётом диагностики записей'), Option('manual', 'По выбранным режимам'),
                           Option('huber', stability.LABEL), Option('trace', 'Рзаб по записям, общее Рпл'))),
            Param('huber_pct', 'Порог Хьюбера', 'number', 5., minimum=0.1, maximum=50, unit='%',
                  section='Режимы для ГДМ', show_if={'view': 'gdi', 'variant': 'huber'},
                  help='Доля от медианы по ступеням медианных ΔP²/Q. Выше порога влияние отклонения ограничено. '
                       'Каждая ступень имеет одинаковый суммарный вес. Минимум четыре ступени, для проверки устойчивости пять.'),
            Param('diagnosis_eval_q', 'Рабочие дебиты для сравнения', 'text', '', section='Режимы для ГДМ',
                  show_if={'view': 'gdi'}, unit='тыс. м³/сут',
                  help='Через пробел или точку с запятой. Пусто — минимум, медиана и максимум измеренных Q.'),
            Param('diagnosis_modes', 'Номера режимов для подбора', 'text', '', section='Режимы для ГДМ',
                  show_if={'view': 'gdi', 'variant': ['manual', 'trace']},
                  help='Введите номера из таблицы «Диагностика режимов», например 2, 3, 5. При пересчёте пустой список берёт все рабочие режимы.'),
            Param('gis_seasons', 'Сезоны на планшете', 'multi', [], dynamic=True, depends=('well',),
                  show_if={'view': 'gis'}),
            Param('depth_axis', 'Шкала глубины', 'choice', 'md', show_if={'view': 'gis'},
                  options=(Option('md', 'MD, м'), Option('abs', 'Абсолютная отметка, м'))),
            Param('planshet_gvk', 'Линии ГВК', 'boolean', True, show_if={'view': 'gis'}),
            Param('planshet_kg_labels', 'Газонасыщенность интервалов, %', 'boolean', True, show_if={'view': 'gis'}),
        ),
    )

    def options(self, name, data, params):
        view = params.get('view', 'gdi')
        kind = (D.GIS_LAS if view == 'las' else D.GDI_TRACE if view in TRACE_VIEWS else
                D.GIS_PACKS if view == 'gis' else D.GDI_REPORT if view == 'reports' else D.GDI)
        if name == 'report':
            return ['', *(label for label, _ in documents(data, params['well']))]
        if name in ('pressure_flow_record', 'pressure_static_record'):
            _, original = selected(data.raw.get(D.GDI), params)
            return ['', *regime_pressure.trace_choices(data, str(original.well.iloc[0]))] if original is not None else ['']
        if name == 'record':
            return ['', *(label for label, _ in signals.records(data, kind, params['well']))]
        if name == 'las_passes':
            found = dict(signals.records(data, kind, params['well']))
            key = params['record'] or next(iter(found), '')
            main = found.get(key)
            return [other for other, frame in found.items() if other != key and frame.well.iloc[0] == main.well.iloc[0]] if main is not None else []
        if name == 'las_curves':
            found = dict(signals.records(data, kind, params['well']))
            frame = found.get(params['record'] or next(iter(found), ''))
            return frame.curve.unique().tolist() if frame is not None else []
        if name == 'well':
            if view == 'reports':
                return ['', *sorted({str(row.well) for _, row in documents(data, '')}, key=well_key)]
            frame = data.raw.get(kind)
            wells = sorted(frame.well.dropna().astype(str).unique(), key=well_key) if frame is not None else []
            return wells if params['view'] == 'gis' else ['', *wells]
        if name == 'season':
            frame = data.raw.get(D.GDI)
            if frame is None or 'season' not in frame:
                return []
            if params['well']:
                frame = frame[frame.well.astype(str).eq(params['well'])]
            return ['', *sorted(set(frame.season.dropna().astype(str)) - {''}, reverse=True)]
        if name == 'gis_seasons':
            frame = data.get(D.GIS_INTERVALS)
            if frame is not None and params['well']:
                frame = frame[frame.well.astype(str).eq(params['well'])]
            return gis_an_tables.available(frame, keep=True)
        if name == 'research':
            return ['', *(key for key, _ in studies(data.raw.get(D.GDI), params))]
        return super().options(name, data, params)

    def run(self, data, params):
        if params['view'] == 'las':
            return signals.las(data, params)
        if params['view'] == 'reports':
            return pdf_report(data, params)
        if params['view'] in TRACE_VIEWS:
            return signals.temporal(data, params)
        if params['view'] == 'gis':
            wells = self.options('well', data, params)
            well = params['well'] or next(iter(wells), '')
            return GisModule.run_well(data, {**params, 'view': 'planshet',
                                            'wells': [well] if well else [],
                                            'seasons': params['gis_seasons']})
        result = Result()
        raw = data.raw.get(D.GDI)
        if raw is None or raw.empty:
            result.notes.append(Note('В проекте нет ГДИ. Загрузите PDF в блоке «Загрузить файлы исследования» или готовую таблицу через «Импорт данных».'))
            return result
        entries = list(studies(raw, params))
        rows = []
        for key, group in entries:
            head = group.iloc[0]
            rows.append(dict(research=key, well=head.well, date=head.date, method=head.method, study=head.study,
                             season=head.season, modes=len(group), measured=int(group.dp2.notna().sum())))
        if not rows:
            result.notes.append(Note('По выбранным условиям исследований нет.'))
            return result
        result.tables.append(Table('research-register', 'Реестр исследований', pd.DataFrame(rows), [
            Column('research', 'Карточка исследования'), Column('well', 'Скважина'), Column('date', 'Дата', kind='date'),
            Column('method', 'Метод'), Column('study', 'Номер'), Column('season', 'Сезон'),
            Column('modes', 'Строк в БД', kind='number'), Column('measured', 'Строк с ΔP²', kind='number')]))
        key = params['research'] or entries[0][0]
        original = dict(entries).get(key)
        if original is None:
            result.notes.append(Note('Выберите исследование из текущей выборки.'))
            return result
        result.summary.append(Stat('Исследование', key.rsplit(' [', 1)[0]))
        points = original[~original['_point_id'].isin(data.excluded)]
        threshold = data.settings.get('r2_threshold', .95)
        modes = GdiModule.point_table(original, data.excluded)
        modes.title = 'Режимы и источники замеров'
        modes.collapsed = False
        result.tables.append(modes)
        if points.empty:
            result.notes.append(Note('Все точки исследования исключены. Их можно восстановить в таблице режимов.'))
            return result
        fit = calculation.analyze(points, threshold)
        diagnosis = diagnostics.diagnose(original, data, params)
        diagnosis.add_tables(result, threshold)
        context = diagnostics.construction_context(data, str(original.iloc[0].well), original.iloc[0].date)
        if context:
            result.notes.append(Note(context))
        preview = None
        if params['variant'] in ('recommended', 'manual', 'screened', 'screened_all') or diagnosis.candidates and params['variant'] == 'calculated':
            try:
                scope = params if params['variant'] != 'calculated' else {'variant': 'recommended'}
                preview = diagnosis.selection(scope, threshold)
            except ParamError as exc:
                if params['variant'] != 'calculated':
                    result.notes.append(Note(str(exc), 'warning'))
        if preview is not None:
            picked, model = preview
            result.tables.append(Table('research-selected-fit', 'Подбор по выбранным режимам', pd.DataFrame([{
                'modes': ', '.join(map(str, picked.index)), 'a': model['a_calc'], 'b': model['b_calc'], 'r2': model['r2_calc'],
            }]), [Column('modes', 'Номера режимов'), Column('a', 'a', kind='number'),
                  Column('b', 'b', kind='number'), Column('r2', 'R²', kind='number')]))
        result.tables.append(Table('research-fit', 'Коэффициенты и качество', fit, coefficient_columns()))
        comparison = []
        row = fit.iloc[0]
        fit_choices = fit_comparison.variants(diagnosis, params, row, threshold)
        if params['variant'] in ('screened', 'screened_all') and preview is not None:
            picked, screened_fit = preview
            label = 'По входному контролю' if params['variant'] == 'screened' else 'Все кондиционные'
            fit_choices.append(('screened', label, picked, screened_fit, 'Можно утвердить'))
        if params['variant'] == 'trace':
            try:
                corrected, audit, segments = regime_pressure.calculate(data, diagnosis, params)
                regime_pressure.add_results(result, audit, segments, key.rsplit('[', 1)[-1].rstrip(']'))
                model = regime_pressure.fit(corrected, audit, threshold)
                fit_choices.append(('trace', 'По пересчитанным давлениям', corrected, model, 'По исходным записям'))
            except ParamError as exc:
                result.notes.append(Note(str(exc), 'warning'))
        stability.review(result, diagnosis, params, threshold, fit_choices)
        fit_comparison.add_comparison(result, fit_choices, params)
        result.tables.append(mode_audit(original, data.excluded, row))
        for label, field in (('a', 'a'), ('b', 'b'), ('R²', 'r2')):
            reference, computed = plain(row[f'{field}_db']), plain(row[f'{field}_calc'])
            delta = computed - reference if reference is not None and computed is not None else None
            comparison.append(dict(parameter=label, report=reference, calculated=computed, delta=delta,
                                   relative=100 * delta / abs(reference) if delta is not None and reference else None))
        result.tables.append(Table('research-comparison', 'Сверка отчёта и расчёта по точкам', pd.DataFrame(comparison), [
            Column('parameter', 'Параметр'), Column('report', 'Отчёт', kind='number'),
            Column('calculated', 'Расчёт', kind='number'), Column('delta', 'Разница', kind='number'),
            Column('relative', 'Разница', '%', kind='number')]))
        well = str(original.iloc[0].well)
        study_id = key.rsplit('[', 1)[-1].rstrip(']')
        for orientation, title in (('standard', 'ΔP² от Q'), ('linear', 'ΔP²/Q от Q')):
            chart = GdiModule.chart(points, fit, original, well, dict(orientation=orientation, crosshair=True,
                                      curves=True, db_curves=True, show_excluded=True))
            chart.id = f'research-{study_id}-{orientation}'
            chart.title = f'Скважина {well} · {title}'
            diagnosis.decorate(chart, orientation)
            fit_comparison.decorate_variants(chart, orientation, fit_choices)
            result.charts.append(chart)
        result.charts.extend(diagnosis.trace_charts(study_id))
        saved = last_accepted(data, key, self.history_action)
        accepted = saved.get('accepted')
        if accepted:
            result.tables.append(Table('research-accepted', 'Последний принятый вариант', pd.DataFrame([{
                'variant': {'huber': stability.LABEL, 'calculated': 'Подбор по точкам', 'report': 'Коэффициенты отчёта',
                            'screened': 'По входному контролю', 'screened_all': 'Все кондиционные', 'recommended': 'Подбор с учётом диагностики', 'manual': 'По выбранным режимам',
                            'trace': ('Рзаб по записям, общее Рпл' if accepted.get('pressure_reservoir_source')
                                      else 'Ранее принятые Рпл по режимам')}.get(saved.get('variant'), ''),
                'a': accepted['a'], 'b': accepted['b'], 'r2': accepted['r2'],
                'revision': accepted['source_revision'], 'points': len(accepted['included_points']),
            }]), [Column('variant', 'Вариант'), Column('a', 'a', kind='number'), Column('b', 'b', kind='number'),
                  Column('r2', 'R²', kind='number'), Column('revision', 'Ревизия данных', kind='number'),
                  Column('points', 'Строк в выборке', kind='number')],
                note='Снимок на момент принятия. Текущие коэффициенты и точки показаны в отдельных таблицах.'))
            legacy_pressure = saved.get('variant') == 'trace' and not accepted.get('pressure_reservoir_source')
            if legacy_pressure:
                result.notes.append(Note('Ранее был принят пересчёт с отдельными Рпл по режимам. Выберите источник общего Рпл '
                                         'и заново примите вариант для выгрузки в ГДМ.', level='warning'))
            elif accepted.get('gdm_modes'):
                result.tables.append(Table('research-gdm', 'Принятые режимы для ГДМ',
                                           pd.DataFrame(accepted['gdm_modes']).assign(date=lambda f: pd.to_datetime(f.date)), [
                    Column('well', 'well'), Column('date', 'date', kind='date'),
                    Column('wbp', 'wbp', kind='number'), Column('bhp', 'bhp', kind='number'),
                    Column('Q', 'Q', kind='number'), Column('A', 'A', kind='number'), Column('B', 'B', kind='number')]))
                result.notes.append(Note('Таблица «Принятые режимы для ГДМ»: давление в барах, Q в м³/сут, '
                                         'коэффициенты A и B для расхода в тыс. м³/сут.'))
            else:
                message = accepted.get('gdm_note') or 'Для передачи режимов в ГДМ нужны положительный Q и пара давлений Рпл > Рзаб.'
                result.notes.append(Note(message))
            if accepted.get('mode_review'):
                decisions = pd.DataFrame(accepted['mode_review'])
                decisions['findings'] = decisions['findings'].map('; '.join)
                decisions['included'] = decisions['included'].map({True: 'Да', False: 'Нет'})
                result.tables.append(Table('research-decisions', 'Утверждённый отбор режимов', decisions, [
                    Column('mode', 'Строка режима', kind='number'), Column('included', 'В подборе'),
                    Column('findings', 'Наблюдения на момент принятия')]))
        if row.by_coef:
            result.notes.append(Note('Для исследования есть коэффициенты отчёта. Подбор по замерам недоступен.'))
        return result

    def save_state(self, params, data):
        if params['view'] != 'gdi':
            raise ParamError('Откройте исследование ГДИ для принятия варианта.')
        key, original = selected(data.raw.get(D.GDI), params)
        if original is None:
            raise ParamError('Выберите исследование.')
        points = original[~original['_point_id'].isin(data.excluded)]
        if points.empty:
            raise ParamError('Все точки исследования исключены.')
        threshold = data.settings.get('r2_threshold', .95)
        diagnostic = params['variant'] in ('recommended', 'manual', 'screened', 'screened_all')
        diagnosis = diagnostics.diagnose(original, data, params)
        from_traces = params['variant'] == 'trace'
        if from_traces:
            points, audit, _ = regime_pressure.calculate(data, diagnosis, params)
            fit = regime_pressure.fit(points, audit, threshold, approve=True)
        elif params['variant'] == 'huber':
            points, fit = stability.robust_selection(diagnosis, params, threshold, approve=True)
        elif diagnostic:
            points, fit = diagnosis.selection(params, threshold)
        else:
            fit = calculation.analyze_study(points, threshold)
        suffix = 'db' if params['variant'] == 'report' else 'calc'
        a, b = plain(fit['a_' + suffix]), plain(fit['b_' + suffix])
        if a is None or b is None:
            raise ParamError('У выбранного варианта нет коэффициентов.')
        gdm_modes = []
        if {'p_res', 'p_bh'} <= set(points):
            bar = diagnostics.BAR
            for point in points.itertuples():
                q, reservoir, bottom = map(plain, (point.q, point.p_res, point.p_bh))
                if q is None or reservoir is None or bottom is None or q <= 0 or not reservoir > bottom > 0:
                    continue
                gdm_modes.append({'well': str(point.well), 'date': point.date.date().isoformat(),
                                  'wbp': reservoir * bar, 'bhp': bottom * bar, 'Q': q * 1000,
                                  'A': a * bar**2, 'B': b * bar**2})
        accepted = {'a': a, 'b': b, 'r2': plain(fit['r2_' + suffix]), 'included_points': points['_point_id'].tolist(),
                    'gdm_modes': gdm_modes, 'source_revision': data.revision, 'method': 'Двучленное уравнение ΔP² = aQ + bQ²'}
        if params['variant'] == 'huber':
            accepted['method'] = stability.LABEL
            accepted['huber_pct'] = params['huber_pct']
        if from_traces:
            accepted['pressure_reservoir_source'] = params['pressure_reservoir_source']
            accepted['pressure_estimates'] = json.loads(audit.to_json(orient='records', date_format='iso'))
        if not diagnostic and not from_traces and (diagnosis.unresolved or diagnosis.special or diagnosis.blocked.intersection(diagnosis.active)
                               or not diagnosis.comparable) and gdm_modes:
            accepted['gdm_modes'] = []
            accepted['gdm_note'] = ('Исходный вариант сохранён для сверки. Для ГДМ проверьте противоречивые режимы '
                                    'и примите подбор с учётом диагностики или по выбранным режимам.')
        if diagnostic:
            input_audit = {mode.number: mode for mode in diagnosis.input_review} if params['variant'].startswith('screened') else {}
            accepted['mode_review'] = []
            for n, point in diagnosis.rows.iterrows():
                audit = input_audit.get(n)
                accepted['mode_review'].append({
                    'mode': n, 'included': n in points.index, 'point_id': point['_point_id'],
                    'findings': [*diagnosis.signs[n], *(audit.notes if audit else [])],
                    **({'branch': audit.branch, 'residual_pct': audit.residual_pct} if audit else {}),
                })
        return {**params, 'research': key, 'accepted': accepted}
