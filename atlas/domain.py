"""Доменная модель ПХГ: единый словарь для всех модулей.

Канонические имена колонок совпадают с теми, что пишет импорт 5.8 (``atlas/engine/core/loader.py``),
поэтому проекты 5.8 читаются без преобразований.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class WellFund(str, Enum):
    PRODUCTION = 'production'        # эксплуатационная
    OBSERVATION = 'observation'      # наблюдательная
    CONTROL = 'control'              # контрольная

    @property
    def label(self) -> str:
        return {'production': 'Эксплуатационная', 'observation': 'Наблюдательная',
                'control': 'Контрольная'}[self.value]


class DatasetKind(str, Enum):
    """Вид набора данных. Значение — имя таблицы в проекте (parquet)."""
    PRODUCTION = 'production'            # отбор и закачка, суточные
    GDI_TRACE = 'gdi_trace'
    GDI_REPORT = 'gdi_report'
    GIS_REPORT = 'gis_report'
    GIS_LAS = 'gis_las'
    GDI = 'gdi'                          # газодинамические исследования
    RESPONSE = 'response'                # реагирование контрольных горизонтов
    OBJECT_PRESSURE = 'object_pressure'
    OPERATIONS = 'operations'            # суточная эксплуатация
    WATER = 'water'
    WATER_FACTOR = 'water_factor'        # вынос воды и водный фактор по объекту: одна таблица по датам, без скважин
    BOTTOM = 'bottom'                    # замеры забоя
    CONSTRUCTION = 'construction'
    PRESSURE_MATCH = 'pressure_match'    # кроссплот давлений: факт / модель
    PLAN = 'plan'                        # плановые объёмы отбора и закачки по группам и месяцам
    GGH = 'ggh'                          # газогидрохимические исследования: состав водорастворённого газа
    ANNULUS = 'annulus'                  # межколонные давления и расход из МКП по скважинам и датам (База межколонок)
    ELPRO = 'elpro'                      # ЭЛПРО: суточные P, T, Y КРУ, Q по скважинам (сырые данные, без исключений)
    WELL_GEO = 'well_geo'                # положение и перфорация скважин: x, y, альтитуда, верх и низ перфорации (одна строка на скважину)
    GIS_PACKS = 'gis_packs'              # «База ГИС»: пачки по замерам (ГВК, hг эф, Кг ср.взв, этаж), одна строка на пачку
    GIS_OBSERVATIONS = 'gis_observations'  # «База ГИС»: замеры по скважине и дате со статусом наблюдения
    GIS_INTERVALS = 'gis_intervals'      # «База ГИС»: интервалы замера (от, до, Кп, Кг, hэф)
    GIS_THERMOBARIC = 'gis_thermobaric'  # «База ГИС»: термобарика отчётов (глубина, давление, температура по скважине и дате)
    GIS_FILLING = 'gis_filling'          # «База ГИС»: заполнение ствола (газ/жидкость в интервале, плотность флюида)
    PRESSURE_SURVEY = 'pressure_survey'  # сырая БД давлений по замерам (из месячных отчётов): Руст, Рпл, уровень по скважинам и датам
    GIS_ANNOTATIONS = 'gis_annotations'  # «База ГИС»: пометки отчётов (виды, текст, интервал) по замеру и пачке; только подсказки
    KRS_WORKS = 'krs_works'              # КРС: проведённые капитальные ремонты (год, тип), одна строка на ремонт
    KRS_PRIORITY = 'krs_priority'        # КРС: приоритет КР по скважине (подсказка, 1 — срочно), одна строка на скважину
    KRS_PLAN = 'krs_plan'                # КРС: план капремонта по справке о выполнении (скважина × год: шифры, даты, состояние), одна строка на скважину и ремонт
    GDI_PROGRAM = 'gdi_program'          # программа ГДИ на сезон: скважина, этап, причина (в том числе КР в сезоне закачки), одна строка на скважину
    GDI_SAND = 'gdi_sand'                # специальные ГДИ на вынос песка: предельная депрессия по затрубу, расход, КРУ; одна строка на скважину и исследование
    MODEL = 'model'                      # векторы скважин модели tNavigator (в проекте не хранится, читается из папок моделей)
    MODEL_OBJECT = 'model_object'        # показатели объекта по кубам модели (по датам рестарта); читаются по запросу
    MODEL_CELLS = 'model_cells'          # ячейки куба модели на выбранные даты (для кроссплотов); читаются по запросу
    GAS_DB = 'gas_db'                    # «БД по учету газа» Базы ПХГ: суточный объём по объекту, вынос воды по объекту

    @property
    def label(self) -> str:
        return LABELS[self]


LABELS = {
    DatasetKind.PRODUCTION: 'Отбор и закачка',
    DatasetKind.GDI: 'ГДИ',
    DatasetKind.GDI_TRACE: 'ГДИ: исходные временные ряды',
    DatasetKind.GDI_REPORT: 'ГДИ: отчёты PDF',
    DatasetKind.GIS_REPORT: 'ГИС: отчёты PDF и Word',
    DatasetKind.GIS_LAS: 'ГИС: кривые LAS',
    DatasetKind.RESPONSE: 'Реагирование горизонтов',
    DatasetKind.OBJECT_PRESSURE: 'Давление объекта',
    DatasetKind.OPERATIONS: 'Суточная эксплуатация',
    DatasetKind.WATER: 'Контроль воды',
    DatasetKind.WATER_FACTOR: 'Вынос воды по объекту',
    DatasetKind.BOTTOM: 'Замеры забоя',
    DatasetKind.CONSTRUCTION: 'Конструкция скважин',
    DatasetKind.PRESSURE_MATCH: 'Кроссплот давлений',
    DatasetKind.PLAN: 'План по группам',
    DatasetKind.GGH: 'ГГХ',
    DatasetKind.ANNULUS: 'Межколонные давления',
    DatasetKind.ELPRO: 'ЭЛПРО',
    DatasetKind.GAS_DB: 'БД по учету газа',
    DatasetKind.WELL_GEO: 'Положение и перфорация скважин',
    DatasetKind.GIS_PACKS: 'ГИС: пачки',
    DatasetKind.GIS_OBSERVATIONS: 'ГИС: замеры',
    DatasetKind.GIS_INTERVALS: 'ГИС: интервалы',
    DatasetKind.GIS_THERMOBARIC: 'ГИС: термобарика',
    DatasetKind.GIS_FILLING: 'ГИС: заполнение ствола',
    DatasetKind.GIS_ANNOTATIONS: 'ГИС: пометки отчётов',
    DatasetKind.PRESSURE_SURVEY: 'БД давлений по замерам',
    DatasetKind.KRS_WORKS: 'КРС: проведённые КР',
    DatasetKind.KRS_PRIORITY: 'КРС: приоритет КР',
    DatasetKind.KRS_PLAN: 'КРС: план и выполнение КР',
    DatasetKind.GDI_PROGRAM: 'Программа ГДИ на сезон',
    DatasetKind.GDI_SAND: 'ГДИ на вынос песка',
    DatasetKind.MODEL: 'Модель ГДМ',
    DatasetKind.MODEL_OBJECT: 'Модель ГДМ: кубы',
    DatasetKind.MODEL_CELLS: 'Модель ГДМ: ячейки',
}

# Обязательные колонки каждого набора (как после импорта 5.8).
REQUIRED_COLUMNS: dict[DatasetKind, tuple[str, ...]] = {
    DatasetKind.PRODUCTION: ('well', 'date', 'q', 'kind'),
    DatasetKind.GDI: ('well', 'date', 'q', 'dp2'),
    DatasetKind.GDI_TRACE: ('well', 'date', 'record', 'pressure_bar'),
    DatasetKind.GDI_REPORT: ('well', 'date', 'sha256', 'details'),
    DatasetKind.GIS_REPORT: ('well', 'date', 'sha256', 'details'),
    DatasetKind.GIS_LAS: ('well', 'record', 'depth_m', 'curve', 'value'),
    DatasetKind.RESPONSE: ('well', 'date', 'horizon'),
    DatasetKind.OBJECT_PRESSURE: ('date',),
    DatasetKind.OPERATIONS: ('well', 'date'),
    DatasetKind.WATER: ('well', 'date'),
    DatasetKind.WATER_FACTOR: ('date', 'gas_in_place'),
    DatasetKind.BOTTOM: ('well', 'date'),
    DatasetKind.CONSTRUCTION: ('well',),
    DatasetKind.PRESSURE_MATCH: ('well', 'date'),
    DatasetKind.PLAN: ('group', 'date', 'plan_volume', 'kind'),
    DatasetKind.GGH: ('well', 'date'),
    DatasetKind.ANNULUS: ('well', 'date', 'q', 'p'),
    DatasetKind.ELPRO: ('well', 'date', 'q', 'kind'),
    DatasetKind.GAS_DB: ('date', 'kind', 'gas'),
    DatasetKind.WELL_GEO: ('well',),
    DatasetKind.GIS_PACKS: ('well', 'date', 'pack'),
    DatasetKind.GIS_OBSERVATIONS: ('well', 'date'),
    DatasetKind.GIS_INTERVALS: ('well', 'date', 'pack', 'from_m', 'to_m'),
    DatasetKind.GIS_THERMOBARIC: ('well', 'date', 'depth_m', 'pressure_kgs'),
    DatasetKind.GIS_FILLING: ('well', 'date', 'fill'),
    DatasetKind.GIS_ANNOTATIONS: ('well', 'date', 'kind', 'text'),
    DatasetKind.PRESSURE_SURVEY: ('well', 'date'),
    DatasetKind.KRS_WORKS: ('well', 'year'),
    DatasetKind.KRS_PRIORITY: ('well',),
    DatasetKind.KRS_PLAN: ('well', 'year'),
    DatasetKind.GDI_PROGRAM: ('well', 'season'),
    DatasetKind.GDI_SAND: ('well', 'dp_annulus', 'q'),
    DatasetKind.MODEL: ('well', 'date', 'model'),
    DatasetKind.MODEL_OBJECT: ('date', 'model'),
    DatasetKind.MODEL_CELLS: ('date', 'model', 'k'),
}

# Подписи колонок для таблиц и подсказок.
COLUMN_LABELS = {
    'well': 'Скважина', 'date': 'Дата', 'q': 'Q', 'dp2': 'ΔP²', 'p_res': 'Рпл', 'p_bh': 'Рзаб',
    'horizon': 'Горизонт', 'group': 'Группа', 'subgroup': 'Подгруппа', 'season': 'Сезон',
    'method': 'Метод', 'study': 'Исследование', 'level': 'Уровень', 'pressure': 'Рпл привед.',
}

UNITS = {
    'q_gdi': 'тыс. м³/сут',
    'pressure': 'кгс/см²',
    'dp2': 'кгс²/см⁴',
}


@dataclass(frozen=True)
class Well:
    id: str
    fund: WellFund | None = None
    group: str = ''
    subgroup: str = ''
    horizon: str = ''
