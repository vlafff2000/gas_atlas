"""Рабочее место ГИС и ГДИ на данных открытого проекта."""
from __future__ import annotations

import json
from hashlib import sha256

import pandas as pd

from atlas.engine.modules import gdi as calculation

from ..contract import Column, Module, ModuleSpec, Note, Option, Param, ParamError, Result, Table, plain
from ..domain import DatasetKind as D
from .gdi import GdiModule, coefficient_columns, study_label, well_key
from .gis import GisModule
from . import gis_an_tables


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
        label = f'№ {well} · {study_label(date, method, study)}'
        # Метка может совпасть у двух записей одного дня, идентификатор — нет.
        digest = sha256(json.dumps([str(v) for v in key], ensure_ascii=False).encode()).hexdigest()[:16]
        yield f'{label} [{digest}]', group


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


class ResearchModule(Module):
    history_action = 'Принятая интерпретация ГДИ'
    spec = ModuleSpec(
        id='research', title='Рабочее место ГИС и ГДИ', group='Исследования скважин', order=29,
        description='Реестр ГДИ, сверка интерпретации и планшет ГИС по данным выбранного проекта.',
        optional=(D.GDI, D.GIS_PACKS, D.GIS_INTERVALS, D.WELL_GEO, D.GIS_ANNOTATIONS),
        save_label='Принять вариант ГДИ',
        params=(
            Param('view', 'Раздел', 'choice', 'gdi', chart_kind=True,
                  options=(Option('gdi', 'Исследования ГДИ'), Option('gis', 'Планшет ГИС'))),
            Param('well', 'Скважина', 'choice', '', dynamic=True, depends=('view',), empty='Все скважины'),
            Param('season', 'Сезон ГДИ', 'choice', '', dynamic=True, depends=('well',), show_if={'view': 'gdi'}, empty='Все сезоны'),
            Param('research', 'Исследование', 'choice', '', dynamic=True, depends=('well', 'season'),
                  show_if={'view': 'gdi'}, empty='Последнее исследование'),
            Param('variant', 'Вариант для принятия', 'choice', 'calculated', show_if={'view': 'gdi'},
                  options=(Option('calculated', 'Подбор по точкам'), Option('report', 'Коэффициенты отчёта'))),
            Param('gis_seasons', 'Сезоны на планшете', 'multi', [], dynamic=True, depends=('well',),
                  show_if={'view': 'gis'}),
            Param('depth_axis', 'Шкала глубины', 'choice', 'md', show_if={'view': 'gis'},
                  options=(Option('md', 'MD, м'), Option('abs', 'Абсолютная отметка, м'))),
            Param('planshet_gvk', 'Линии ГВК', 'boolean', True, show_if={'view': 'gis'}),
            Param('planshet_kg_labels', 'Газонасыщенность интервалов, %', 'boolean', True, show_if={'view': 'gis'}),
        ),
    )

    def options(self, name, data, params):
        if name == 'well':
            frame = data.raw.get(D.GIS_PACKS if params['view'] == 'gis' else D.GDI)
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
        if params['view'] == 'gis':
            wells = self.options('well', data, params)
            well = params['well'] or next(iter(wells), '')
            return GisModule.run_well(data, {**params, 'view': 'planshet',
                                            'wells': [well] if well else [],
                                            'seasons': params['gis_seasons']})
        result = Result()
        raw = data.raw.get(D.GDI)
        if raw is None or raw.empty:
            result.notes.append(Note('В проекте нет ГДИ. Загрузите исследования через «Импорт данных».'))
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
        result.tables.append(Table('research-fit', 'Коэффициенты и качество', fit, coefficient_columns()))
        comparison = []
        row = fit.iloc[0]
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
            result.charts.append(chart)
        saved = last_accepted(data, key, self.history_action)
        accepted = saved.get('accepted')
        if accepted:
            result.tables.append(Table('research-accepted', 'Последний принятый вариант', pd.DataFrame([{
                'variant': 'Подбор по точкам' if saved.get('variant') == 'calculated' else 'Коэффициенты отчёта',
                'a': accepted['a'], 'b': accepted['b'], 'r2': accepted['r2'],
                'revision': accepted['source_revision'], 'points': len(accepted['included_points']),
            }]), [Column('variant', 'Вариант'), Column('a', 'a', kind='number'), Column('b', 'b', kind='number'),
                  Column('r2', 'R²', kind='number'), Column('revision', 'Ревизия данных', kind='number'),
                  Column('points', 'Строк в выборке', kind='number')],
                note='Снимок на момент принятия. Текущие коэффициенты и точки показаны в отдельных таблицах.'))
            if accepted.get('gdm_modes'):
                result.tables.append(Table('research-gdm', 'Принятые режимы для ГДМ',
                                           pd.DataFrame(accepted['gdm_modes']).assign(date=lambda f: pd.to_datetime(f.date)), [
                    Column('well', 'well'), Column('date', 'date', kind='date'),
                    Column('wbp', 'wbp', kind='number'), Column('bhp', 'bhp', kind='number'),
                    Column('Q', 'Q', kind='number'), Column('A', 'A', kind='number'), Column('B', 'B', kind='number')]))
                result.notes.append(Note('Таблица «Принятые режимы для ГДМ»: давление в барах, Q в м³/сут, '
                                         'коэффициенты A и B для расхода в тыс. м³/сут.'))
            else:
                result.notes.append(Note('Для передачи режимов в ГДМ нужны положительный Q и пара давлений Рпл > Рзаб.'))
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
        fit = calculation.analyze_study(points, data.settings.get('r2_threshold', .95))
        suffix = 'calc' if params['variant'] == 'calculated' else 'db'
        a, b = plain(fit['a_' + suffix]), plain(fit['b_' + suffix])
        if a is None or b is None:
            raise ParamError('У выбранного варианта нет коэффициентов.')
        gdm_modes = []
        if {'p_res', 'p_bh'} <= set(points):
            bar = .980665  # кгс/см² → бар
            for point in points.itertuples():
                q, reservoir, bottom = map(plain, (point.q, point.p_res, point.p_bh))
                if q is None or reservoir is None or bottom is None or q <= 0 or not reservoir > bottom > 0:
                    continue
                gdm_modes.append({'well': str(point.well), 'date': point.date.date().isoformat(),
                                  'wbp': reservoir * bar, 'bhp': bottom * bar, 'Q': q * 1000,
                                  'A': a * bar**2, 'B': b * bar**2})
        return {**params, 'research': key, 'accepted': {'a': a, 'b': b, 'r2': plain(fit['r2_' + suffix]),
                 'included_points': points['_point_id'].tolist(), 'gdm_modes': gdm_modes, 'source_revision': data.revision,
                 'method': 'Двучленное уравнение ΔP² = aQ + bQ²'}}
