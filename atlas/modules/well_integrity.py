"""Журнал технических заключений ГИС и их сопоставление с МКД и расходом из МКП."""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from ..contract import Axis, Chart, Column, Event, Module, ModuleSpec, Note, Param, ParamError, Result, Series, Stat, Table
from ..domain import DatasetKind as D
from ..engine.core.gis_import import clean_well
from .gdi import well_key

GAS = 'Скопление газа: за колонной'
YES, NO, MIXED = 'Выявлено', 'Не выявлено', 'Есть положительные и отрицательные записи'
PRESSURE, RATE = 'кгс/см²', 'м³/сут'
TECH = re.compile(r'^(?:скоплени[еяй] газа|заколонн\w* переток|дефект\w*\b|нарушени\w* герметичности|негерметичност\w*|толщина стенки|изменение нгк из-за конструкции)', re.I)
NEGATIVE = re.compile(r'\s*[—–-]\s*не выявлено\s*$', re.I)
RESERVOIR_GAS = re.compile(r'^скоплени[еяй] газа.*в пласте.коллекторе', re.I)


def well_number(value):
    return re.sub(r'^0+(?=\d)', '', clean_well(value)).upper()


def project_wells(data):
    names = {well_number(well) for well in data.wells}
    for kind in (D.GIS_ANNOTATIONS, D.ANNULUS):
        frame = data.get(kind)
        if frame is not None:
            names.update(frame.well.dropna().map(well_number))
    return sorted(names - {''}, key=well_key)


def dated(frame, columns):
    out = (frame if frame is not None else pd.DataFrame()).reindex(columns=columns).copy()
    out['well'] = out.well.fillna('').map(well_number)
    out['date'] = pd.to_datetime(out.date, errors='coerce', format='mixed', dayfirst=True).astype('datetime64[ns]').dt.normalize()
    return out[out.well.ne('') & out.date.notna()]


def findings(frame):
    out = dated(frame, ['well', 'date', 'kind', 'text', 'from_m', 'to_m', 'file', 'source', 'confidence'])
    out['kind'] = out.kind.fillna('').astype(str).str.strip()
    lower = out.kind.str.lower()
    out = out.loc[lower.str.match(TECH.pattern) & ~lower.str.match(RESERVOIR_GAS.pattern)].copy()
    out['found'] = ~out.kind.str.lower().str.contains(NEGATIVE.pattern)
    out['problem'] = out.kind.str.replace(NEGATIVE.pattern, '', case=False, regex=True)
    behind = out.problem.str.lower().str.match(r'^скоплени[еяй] газа\s*[:—–-]?\s*(?:за колонн|заколонн)')
    out.loc[behind, 'problem'] = GAS
    out.loc[out.problem.str.startswith('Толщина стенки'), 'problem'] = out.problem.str.extract(
        r'^(Толщина стенки[^:(]*)', expand=False).str.strip()
    out['observation'] = np.where(out.problem.str.startswith(('Толщина стенки', 'Изменение НГК')), 'Измерение / пояснение',
                                  np.where(out.found, YES, NO))
    for column in ('from_m', 'to_m'):
        out[column] = pd.to_numeric(out[column], errors='coerce')
    return out.drop_duplicates(['well', 'date', 'kind', 'from_m', 'to_m', 'text']).sort_values(['well', 'date'], kind='stable')


def measurements(frame):
    out = dated(frame, ['well', 'date', 'p', 'q', 'p_measured', 'q_measured'])
    for key in ('p', 'q'):
        values = pd.to_numeric(out[key], errors='coerce')
        measured = out[key + '_measured']
        # В старой базе нули могли быть подставлены вместо пропусков.
        has_value = measured.eq(True) | (measured.isna() & values.gt(0))
        out[key] = values.where(has_value & np.isfinite(values) & values.ge(0))
    return out.dropna(subset=['p', 'q'], how='all').groupby(['well', 'date'], as_index=False)[['p', 'q']].max()


def per_day(rows):
    states = rows.assign(yes=rows.observation.eq(YES), no=rows.observation.eq(NO))
    days = states.groupby(['well', 'date', 'problem'], as_index=False)[['yes', 'no']].max()
    days['observation'] = np.select([days.yes & days.no, days.yes, days.no], [MIXED, YES, NO], default='Измерение / пояснение')
    return days.sort_values('date', kind='stable')


def period(frame, start, end):
    return frame.loc[frame.date.between(start or pd.Timestamp.min, end or pd.Timestamp.max)]


def paired(gas, annulus, params):
    out = gas.sort_values('date', kind='stable').copy()
    for key in ('p', 'q'):
        stamp = key + '_date'
        samples = annulus.dropna(subset=[key]).rename(columns={'date': stamp}).sort_values(stamp, kind='stable')
        out = pd.merge_asof(out, samples[['well', stamp, key]], left_on='date', right_on=stamp,
                            by='well', direction='nearest', tolerance=pd.Timedelta(days=params['match_days']))
        out[key + '_lag'] = (out[stamp] - out.date).dt.days
        out[key + '_hit'] = out[key].gt(params[key + '_threshold'])
    out['comparison'] = np.select([
        out.p.isna() & out.q.isna(),
        out.p_hit & out.q_hit & out.p_date.eq(out.q_date),
        out.p_hit & out.q_hit, out.p_hit, out.q_hit, out.p.isna() | out.q.isna(),
    ], ['Нет замеров в окне', 'МКД и расход из МКП', 'МКД и МКП на разных датах', 'МКД', 'Расход из МКП',
        'Один показатель измерен и не превышает порог'], default='Оба показателя в пределах порогов')
    return out.sort_values(['date', 'well'], ascending=[False, True])


def from_annulus(annulus, gas, params):
    readings = annulus.loc[annulus.p.gt(params['p_threshold']) | annulus.q.gt(params['q_threshold'])].sort_values('date')
    observations = gas[['well', 'date', 'observation']].rename(columns={'date': 'gis_date'}).sort_values('gis_date')
    out = pd.merge_asof(readings, observations, left_on='date', right_on='gis_date', by='well',
                        direction='nearest', tolerance=pd.Timedelta(days=params['match_days']))
    out['gis_lag'] = (out.gis_date - out.date).dt.days
    out['observation'] = out.observation.fillna('В окне нет заключения о газе за колонной')
    return out.sort_values(['date', 'well'], ascending=[False, True])


def overview(wells, days, matches, annulus):
    records = []
    by_well = dict(tuple(days.groupby('well', sort=False)))
    gas_by_well = dict(tuple(matches.loc[matches.yes].groupby('well', sort=False)))
    readings = annulus.groupby('well')[['p', 'q']].max()
    for well in wells:
        hist = by_well.get(well, days.iloc[:0])
        gas = gas_by_well.get(well, matches.iloc[:0])
        positive = hist.loc[hist.yes]
        records.append(dict(well=well, dates=hist.date.nunique(), issue_types='; '.join(sorted(positive.problem.unique())),
                            last_found=positive.date.max(), gas=len(gas), paired_p=int(gas.p_hit.sum()), paired_q=int(gas.q_hit.sum()),
                            paired_both=int((gas.p_hit & gas.q_hit & gas.p_date.eq(gas.q_date)).sum()),
                            no_match=int((gas.p.isna() & gas.q.isna()).sum()),
                            max_p=readings.at[well, 'p'] if well in readings.index else None,
                            max_q=readings.at[well, 'q'] if well in readings.index else None))
    return pd.DataFrame(records)


def change_history(days):
    groups = days.groupby(['well', 'problem'], sort=False)
    return groups.agg(first_note=('date', 'min'), last_note=('date', 'max'), positive_days=('yes', 'sum'),
                      negative_days=('no', 'sum'), last_status=('observation', 'last')).reset_index()


def charts(well, days, annulus):
    history = days.loc[days.well.eq(well)]
    readings = annulus.loc[annulus.well.eq(well)].sort_values('date')
    made = []
    if not readings.empty:
        series, axes = [], []
        for key, label, unit, color in [('p', 'Давление МКД', PRESSURE, '#3266a8'), ('q', 'Расход из МКП', RATE, '#0f8363')]:
            samples = readings.dropna(subset=[key])
            if not samples.empty:
                series.append(Series(label, samples.date, samples[key], 'points', color=color, axis='y2' if series else 'y'))
                axes.append(Axis(label, unit, from_zero=True, color=color))
        events = [Event(row.date, f'Газ за колонной · {row.observation.lower()}', 'gis', well)
                  for row in history.loc[history.problem.eq(GAS)].itertuples()]
        made.append(Chart(f'integrity-annulus-{well}', f'Скважина №{well} · МКД и расход из МКП',
                          Axis('Дата', scale='time'), axes[0], series, crosshair=True,
                          y2=axes[1] if len(axes) > 1 else None, events=events))
    if not history.empty:
        axis = Axis('', scale='category', categories=sorted(history.problem.unique()))
        series = []
        for label, color, shape in [(YES, '#a8472a', 'circle'), (NO, '#1b7966', 'square'),
                                    (MIXED, '#8252a8', 'diamond'), ('Измерение / пояснение', '#54739c', 'triangle')]:
            part = history.loc[history.observation.eq(label)]
            if not part.empty:
                series.append(Series(label, part.date, part.problem, symbol=shape, color=color))
        made.append(Chart(f'integrity-gis-{well}', f'Скважина №{well} · Хронология заключений ГИС',
                          Axis('Дата', scale='time'), axis, series, crosshair=True))
    return made


SUMMARY = [
    Column('well', 'Скважина'), Column('dates', 'Дат с техническими записями ГИС', kind='number'),
    Column('issue_types', 'Выявленные признаки'), Column('last_found', 'Последняя находка', kind='date'),
    Column('gas', 'Дат с газом за колонной', kind='number'), Column('paired_p', 'Из них с МКД выше порога', kind='number'),
    Column('paired_q', 'Из них с расходом из МКП выше порога', kind='number'),
    Column('paired_both', 'МКД и расход выше порогов в один день', kind='number'), Column('no_match', 'Из них без замеров в окне', kind='number'),
    Column('max_p', 'Макс. МКД за период', PRESSURE, 2, 'number'), Column('max_q', 'Макс. расход из МКП за период', RATE, 2, 'number'),
]


class WellIntegrityModule(Module):
    spec = ModuleSpec(
        id='well_integrity', title='Техсостояние скважин: ГИС и МКД/МКП', group='Исследования скважин', order=30,
        description='Скопления газа, заколонные перетоки и дефекты из отчётов ГИС. Сопоставление по датам с межколонным давлением и расходом из МКП.',
        optional=(D.GIS_ANNOTATIONS, D.ANNULUS),
        params=(
            Param('wells', 'Скважины', 'multi', [], dynamic=True, empty='Все скважины'),
            Param('chart_well', 'Скважина на графиках', 'choice', '', dynamic=True, depends=('wells',), empty='Первая по выборке'),
            Param('date_from', 'Период с', 'date', None),
            Param('date_to', 'Период по', 'date', None),
            Param('match_days', 'Окно сопоставления ±', 'integer', 30, minimum=0, maximum=365, unit='сут',
                  section='Сопоставление', help='Для МКД и расхода отдельно берётся ближайшее известное измерение. При одинаковом расстоянии берётся более раннее.'),
            Param('p_threshold', 'Порог МКД', 'number', 0, minimum=0, maximum=1000, unit=PRESSURE, section='Сопоставление',
                  help='МКД считается отмеченным при значении строго выше порога. Учитывайте отсчёт давления в БД.'),
            Param('q_threshold', 'Порог расхода из МКП', 'number', 0, minimum=0, maximum=1000000, unit=RATE, section='Сопоставление'),
        ),
    )

    def options(self, name, data, params):
        if name in ('wells', 'chart_well'):
            wells = project_wells(data)
            if name == 'chart_well':
                selected = {well_number(well) for well in params['wells']}
                return ['', *(w for w in wells if not params['wells'] or w in selected)]
            return wells
        return super().options(name, data, params)

    def run(self, data, params):
        notes = findings(data.get(D.GIS_ANNOTATIONS))
        annulus = measurements(data.get(D.ANNULUS))
        start, end = [pd.Timestamp(params[key]) if params[key] else None for key in ('date_from', 'date_to')]
        if start is not None and end is not None and start > end:
            raise ParamError('Начало периода должно быть раньше окончания.')
        selected = {well_number(well) for well in params['wells']}
        if selected:
            notes = notes.loc[notes.well.isin(selected)]
            annulus = annulus.loc[annulus.well.isin(selected)]
        all_days = per_day(notes)
        notes = period(notes, start, end)
        days = period(all_days, start, end)
        displayed = period(annulus, start, end)
        wells = sorted(set(notes.well) | set(displayed.well), key=well_key)
        if not wells:
            available = ', '.join(sorted(selected, key=well_key))
            subject = f'Скважины {available}. ' if available else ''
            return Result(notes=[Note(subject + 'За выбранный период нет технических пометок ГИС или замеров МКД/МКП. '
                                      'Загрузите отчёты ГИС, таблицу «Аннотации» Базы ГИС или Базу межколонок.')])
        match = paired(days.loc[days.problem.eq(GAS)], annulus, params)
        positive = match.loc[match.yes]
        criteria = (f'Окно ±{params["match_days"]} сут. МКД > {params["p_threshold"]:g} {PRESSURE}, '
                    f'расход из МКП > {params["q_threshold"]:g} {RATE}.')
        result = Result(
            summary=[Stat('Скважин', str(len(wells))), Stat('Скважин с газом за колонной', str(positive.well.nunique())),
                     Stat('Дат находок с МКД или МКП выше порога', str(int((positive.p_hit | positive.q_hit).sum())))],
            notes=[Note(criteria + ' При поиске ближайшей записи учитываются и даты за границей выбранного периода в пределах окна. Близость дат сама по себе не устанавливает причину.')],
        )
        if annulus.empty:
            result.notes.append(Note('Нет доступных замеров из Базы межколонок. Заключения ГИС показаны отдельно.'))
        if notes.empty:
            result.notes.append(Note('В этом периоде нет технических пометок ГИС. Показаны доступные замеры МКД и расхода из МКП.'))
        result.tables.append(Table('integrity-overview', 'Сводка технического состояния для отчёта', overview(wells, days, match, displayed),
                                  SUMMARY, note=criteria + ' Повторы одного признака за сутки учтены один раз. Пустое значение означает отсутствие данных.',
                                  header=[[('', 1), ('Технические заключения ГИС', 4), ('Сопоставление с МКД/МКП', 4),
                                           ('Максимумы периода', 2)]]))
        if not match.empty:
            result.tables.append(Table('integrity-match', 'Газ за колонной и ближайшие замеры МКД/МКП', match, [
                Column('well', 'Скважина'), Column('date', 'Дата ГИС', kind='date'), Column('observation', 'Заключение ГИС'),
                Column('p_date', 'Дата МКД', kind='date'), Column('p_lag', 'От ГИС до МКД', 'сут', kind='number'),
                Column('p', 'МКД', PRESSURE, 2, 'number'), Column('q_date', 'Дата замера МКП', kind='date'),
                Column('q_lag', 'От ГИС до МКП', 'сут', kind='number'), Column('q', 'Расход из МКП', RATE, 2, 'number'),
                Column('comparison', 'Сопоставление')],
                note='Отрицательное смещение означает замер до ГИС. Старые нули без признака выполненного замера считаются отсутствующими.'))
        reverse = from_annulus(displayed, all_days.loc[all_days.problem.eq(GAS)], params)
        if not reverse.empty:
            result.tables.append(Table('integrity-reverse', 'МКД/МКП и ближайшее заключение о газе за колонной', reverse, [
                Column('well', 'Скважина'), Column('date', 'Дата МКД/МКП', kind='date'),
                Column('p', 'МКД', PRESSURE, 2, 'number'), Column('q', 'Расход из МКП', RATE, 2, 'number'),
                Column('gis_date', 'Дата ГИС', kind='date'), Column('gis_lag', 'От МКД/МКП до ГИС', 'сут', kind='number'),
                Column('observation', 'Заключение ГИС')],
                note='Отсутствие записи о газе за колонной означает, что подтверждения в загруженных заключениях не найдено.',
                collapsed=True))
        if not notes.empty:
            result.tables.append(Table('integrity-history', 'Динамика признаков по скважинам', change_history(days), [
                Column('well', 'Скважина'), Column('problem', 'Признак'), Column('first_note', 'Первая запись', kind='date'),
                Column('last_note', 'Последняя запись', kind='date'), Column('positive_days', 'Дат с находкой', kind='number'),
                Column('negative_days', 'Дат с «не выявлено»', kind='number'), Column('last_status', 'Последнее заключение')],
                note='Отрицательная пометка относится к обследованному интервалу. Глубины и формулировки приведены в журнале.'))
            result.tables.append(Table('integrity-log', 'Журнал технических заключений ГИС', notes.sort_values('date', ascending=False), [
                Column('well', 'Скважина'), Column('date', 'Дата ГИС', kind='date'), Column('kind', 'Вид'),
                Column('observation', 'Заключение'), Column('from_m', 'От', 'м', 2, 'number'), Column('to_m', 'До', 'м', 2, 'number'),
                Column('text', 'Текст отчёта'), Column('confidence', 'Уверенность'), Column('file', 'Файл'), Column('source', 'Источник')],
                collapsed=True))
        focus = params['chart_well'] or (positive.well.iloc[0] if not positive.empty else wells[0])
        plot_readings = pd.concat([displayed, annulus.merge(
            pd.concat([match[['well', 'p_date']].rename(columns={'p_date': 'date'}),
                       match[['well', 'q_date']].rename(columns={'q_date': 'date'})]).dropna().drop_duplicates(),
            on=['well', 'date'])]).drop_duplicates(['well', 'date'])
        plots = charts(well_number(focus), days, plot_readings)
        if not plots:
            result.notes.append(Note(f'Скважина №{focus}. За выбранный период нет данных для графиков.'))
        result.charts.extend(plots)
        return result
