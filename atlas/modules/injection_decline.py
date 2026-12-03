"""Спад пластового давления в конце сезонов закачки: наложение сезонов, суточная закачка, хвост сезона, таблица и связь темпа со спадом.

Для любого объекта и группы проекта: данные — суточная закачка (как в «Сезонных показателях») и давление объекта
(столбец «Давление объекта», иначе опорная сетка). Границы сезона, дата максимума и окно последнего месяца берутся автоматически
и показываются с основанием в таблице; параметр «Вручную» (JSON по сезонам) их заменяет — последнее слово за инженером.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from ..contract import Axis, Chart, Column, Data, Module, ModuleSpec, Note, Option, Param, ParamError, Result, Series, Stat, Table
from ..domain import DatasetKind
from .. import balance_bridge
from . import _seasonal as S
from ._rows import rows_of
from ._production import PRODUCTION
from .an_report import object_pressure_of, pressure_sample_near

P_UNIT = 'кгс/см²'
Q_UNIT = 'тыс. м³/сут'
SECTION_DATA, SECTION_CALC, SECTION_VIEW, SECTION_MANUAL = 'Выбор данных', 'Расчёт', 'Вид', 'Вручную'
END_WINDOW_DAYS = 3        # максимум в последние дни сезона — подсказка «проверьте границу»
AFTER_END_DAYS = 4         # давление на конец закачки: замер в первые 4 суток после её окончания
NOTE = ('Сезоны закачки; объём и темп — по суткам с расходом, как в «Сезонных показателях». Давление — абсолютное. '
        'Подсказки: границы сезона — из проекта («Настройки → Расписание периодов» или автоопределение); максимум — наибольший '
        'замер внутри сезона; давление на конец закачки — замер на ближайшую дату после её окончания (1–4 сут), иначе ближайший '
        'замер в пределах 30 суток. Границы для фактических данных берутся из проекта; даты балансовой модели задаются отдельно.')
MANUAL_HELP = ('JSON по сезонам, ключ — название сезона: {"2023": {"tech_end": "2023-10-15", '
               '"max_date": "2023-10-12", "last_from": "2023-09-19", "fit": false}}. Можно задать любые '
               'поля; остальное — автоматически. "fit": false — не брать сезон в связь.')
NEUTRAL_COLUMNS = [Column('period', 'Сезон закачки'), Column('end', 'Конец закачки', kind='date'),
                   Column('w_start', 'Начало следующего отбора', kind='date'),
                   Column('neutral_days', 'Нейтральный период, сут', kind='number'),
                   Column('p_w', 'Давление до первого дня отбора', P_UNIT, 1, 'number'),
                   Column('p_w_date', 'Дата замера до отбора', kind='date'),
                   Column('fall_neutral', 'Падение за нейтральный период (от конца закачки)', P_UNIT, 1, 'number'),
                   Column('fall_w_max', 'Падение от максимума до отбора', P_UNIT, 1, 'number'),
                   Column('basis', 'Основание')]
HOLD_COLUMNS = [Column('period', 'Сезон'), Column('pmax', 'Максимум давления', P_UNIT, 1, 'number'),
                Column('mean_season', 'Фактический темп сезона', Q_UNIT, 1, 'number'),
                Column('last_mean', 'Фактический темп последнего месяца', Q_UNIT, 1, 'number'),
                Column('rate_req', 'Темп, нужный для удержания максимума', Q_UNIT, 1, 'number'),
                Column('gap_last', 'Нужный темп минус темп последнего месяца', Q_UNIT, 1, 'number'),
                Column('in_fit', 'В связи «давление — темп»')]
COLUMNS = [Column('period', 'Сезон'), Column('start', 'Начало', kind='date'), Column('end', 'Конец', kind='date'),
           Column('tech_end', 'Конец по технологическому режиму', kind='date'),
           Column('max_date', 'Дата максимума', kind='date'), Column('pmax', 'Максимум давления', P_UNIT, 1, 'number'),
           Column('p_end', 'Давление на конец закачки', P_UNIT, 1, 'number'),
           Column('fall', 'Спад от максимума', P_UNIT, 1, 'number'),
           Column('since_max', 'Суток от максимума до конца', kind='number'),
           Column('volume', 'Объём сезона', 'млн м³', 2, 'number'),
           Column('last_volume', 'Закачка за последний месяц', 'млн м³', 2, 'number'),
           Column('last_mean', 'Темп последнего месяца', Q_UNIT, 1, 'number'),
           Column('last_share', 'Темп последнего месяца к среднему за сезон', '%', 1, 'number'),
           Column('basis', 'Основание границ и подсказок')]


def _manual_for(manual: dict[str, Any] | None, period: str) -> dict[str, Any]:
    entry = (manual or {}).get(period) or {}
    if not isinstance(entry, dict):
        raise ParamError(f'«Вручную»: сезон {period} задан не объектом')
    return entry


def _date(entry: dict[str, Any], key: str, period: str, fallback: pd.Timestamp | None) -> pd.Timestamp | None:
    if not entry.get(key):
        return fallback
    try:
        return pd.Timestamp(entry[key]).normalize()
    except (TypeError, ValueError):
        raise ParamError(f'«Вручную»: сезон {period}, поле «{key}»: дата не распознана') from None


def _nearest_pressure(pressure: pd.DataFrame | None, when: pd.Timestamp | None) -> tuple[pd.Timestamp, float] | None:
    """Ближайшее давление с любой стороны, при равном расстоянии — более раннее."""
    if when is None or pressure is None or pressure.empty:
        return None
    valid = pressure.dropna(subset=['date', 'pressure']).sort_values('date', kind='stable')
    if valid.empty:
        return None
    row = valid.iloc[int((valid.date - when).abs().argmin())]
    return row.date, float(row.pressure)


def _season(df: pd.DataFrame, row: Any, pressure: pd.DataFrame | None, last_days: int, manual: dict[str, Any] | None,
            withdrawal_start: pd.Timestamp | None = None) -> dict[str, Any]:
    """Один сезон закачки: суточный ряд, давление, максимум, конец закачки, окно последнего месяца и основания подсказок."""
    entry = _manual_for(manual, row.period)
    start, end = row.start, row.end
    tech_end = _date(entry, 'tech_end', row.period, None)
    daily = S._daily(rows_of(df, 'injection', row.period))
    daily = daily[(daily.index >= start) & (daily.index <= end)]
    flow = daily[daily > 0]
    # Максимум — только внутри сезона; на графики идут и замеры в первые сутки после окончания закачки.
    shown = pressure[pressure.date.between(start, end + pd.Timedelta(days=AFTER_END_DAYS))].dropna(subset=['pressure']) \
        if pressure is not None else None
    press = shown[shown.date <= end] if shown is not None else None
    basis = []
    basis.append('граница: проект')
    max_sample = None
    if press is not None and not press.empty:
        if entry.get('max_date'):
            max_date = _date(entry, 'max_date', row.period, None)
            max_sample = pressure_sample_near(pressure, max_date)
            basis.append('максимум: вручную')
            if max_sample is not None and max_sample[0] != max_date:
                basis.append(f'замер максимума {max_sample[0]:%d.%m.%Y}')
        else:
            top = press.loc[press.pressure.idxmax()]
            max_date = top.date
            max_sample = max_date, float(top.pressure)
            basis.append('максимум: наибольший замер в сезоне')
            if (end - max_date).days <= END_WINDOW_DAYS:
                basis.append('максимум у конца сезона: проверьте, не обрезана ли закачка')
    else:
        max_date = None
    end_sample, end_basis = _pressure_at_end(pressure, end)
    basis.append(end_basis)
    pmax = max_sample[1] if max_sample is not None else None
    p_end = end_sample[1] if end_sample is not None else None
    overlay = shown
    sample_dates = [point[0] for point in (max_sample, end_sample) if point is not None]
    if sample_dates:
        last_shown = end + pd.Timedelta(days=AFTER_END_DAYS)
        lower, upper = min(start, *sample_dates), max(last_shown, *sample_dates)
        if lower < start or upper > last_shown:
            overlay = pressure[pressure.date.between(lower, upper)].dropna(subset=['pressure'])
    w_start = withdrawal_start
    basis.append('отбор: проект' if w_start is not None else 'следующий отбор не найден')
    p_w, p_w_date, w_note = _before_withdrawal(pressure, end, w_start)
    near_w = _nearest_pressure(pressure, w_start)
    if w_note:
        basis.append(w_note)
    chain_end = max(w_start, near_w[0]) if w_start is not None and near_w else w_start
    chain = pressure[(pressure.date >= start) & (pressure.date <= chain_end)].dropna(subset=['pressure']) \
        if pressure is not None and w_start is not None else None
    last_from = _date(entry, 'last_from', row.period, end - pd.Timedelta(days=last_days - 1))
    if entry.get('last_from'):
        basis.append('окно последнего месяца: вручную')
    last = flow[(flow.index >= last_from) & (flow.index <= end)]
    mean_season = float(flow.mean()) / 1e3 if len(flow) else np.nan
    mean_last = float(last.mean()) / 1e3 if len(last) else np.nan
    return {
        'period': row.period, 'start': start, 'end': end, 'tech_end': tech_end, 'max_date': max_date, 'pmax': pmax, 'p_end': p_end,
        'fall': (pmax - p_end) if pmax is not None and p_end is not None else np.nan,
        'since_max': (end - max_date).days if max_date is not None else np.nan,
        'volume': float(flow.sum()) / 1e6, 'last_volume': float(last.sum()) / 1e6, 'last_mean': mean_last,
        'last_share': mean_last / mean_season * 100.0 if mean_season else np.nan, 'mean_season': mean_season,
        'basis': '; '.join(basis), 'daily': daily, 'press': press, 'shown': shown, 'overlay': overlay, 'max_sample': max_sample, 'end_sample': end_sample,
        'last_from': last_from,
        'in_fit': entry.get('fit', True) is not False,
        'w_start': w_start, 'near_w': near_w, 'neutral_days': (w_start - end).days if w_start is not None else np.nan,
        'p_w': p_w, 'p_w_date': p_w_date,
        'fall_neutral': (p_end - p_w) if p_end is not None and p_w is not None else np.nan,
        'fall_w_max': (pmax - p_w) if pmax is not None and p_w is not None else np.nan, 'chain': chain,
    }


def _before_withdrawal(pressure: pd.DataFrame | None, end: pd.Timestamp, w_start: pd.Timestamp | None) -> tuple[float | None, pd.Timestamp | None, str]:
    """Последний замер до первого дня отбора — давление, взятое в нейтральном периоде; основание — дата и предупреждение, если замера в нём нет."""
    if pressure is None or pressure.empty or w_start is None:
        return None, None, ''
    before = pressure.dropna(subset=['pressure'])
    before = before[before.date < w_start].sort_values('date')
    if before.empty:
        return None, None, 'замеров до отбора нет'
    top = before.iloc[-1]
    note = f'давление до отбора: замер {top.date:%d.%m.%Y}'
    if top.date < end:
        note += ' (до конца закачки: в нейтральном периоде замеров нет)'
    return float(top.pressure), top.date, note


def _pressure_at_end(pressure: pd.DataFrame | None, end: pd.Timestamp) -> tuple[tuple[pd.Timestamp, float] | None, str]:
    """Давление на конец закачки: замер на ближайшую дату после её окончания (до AFTER_END_DAYS суток), иначе ближайший в пределах 30 сут."""
    if pressure is None or pressure.empty:
        return None, 'давления нет'
    valid = pressure.dropna(subset=['pressure'])
    after = valid[valid.date.between(end, end + pd.Timedelta(days=AFTER_END_DAYS))].sort_values('date')
    if not after.empty:
        top = after.iloc[0]
        return (top.date, float(top.pressure)), f'давление на конец: замер {top.date:%d.%m.%Y}, через {(top.date - end).days} сут после конца'
    sample = pressure_sample_near(pressure, end)
    if sample is None:
        return None, f'давления на конец нет: замеров в {AFTER_END_DAYS} сут после конца нет, в пределах 30 сут тоже'
    return sample, (f'давление на конец: замеров в {AFTER_END_DAYS} сут после конца нет, '
                    f'взят ближайший {sample[0]:%d.%m.%Y} в пределах 30 сут')


def _hold_fit(rows: list[dict[str, Any]]) -> dict[str, float] | None:
    """Линейная связь максимума давления с средним темпом сезона: pmax = intercept + slope × темп. None — данных мало или темп не менялся."""
    pts = [r for r in rows if r['in_fit'] and not pd.isna(r['pmax']) and not pd.isna(r['mean_season'])]
    if len(pts) < 2:
        return None
    x = np.array([r['mean_season'] for r in pts], float)
    y = np.array([r['pmax'] for r in pts], float)
    if np.ptp(x) == 0:
        return None
    slope, intercept = np.polyfit(x, y, 1)
    ss_tot = float(((y - y.mean()) ** 2).sum())
    r2 = 1.0 - float(((y - (intercept + slope * x)) ** 2).sum()) / ss_tot if ss_tot else np.nan
    return {'slope': float(slope), 'intercept': float(intercept), 'r2': r2, 'n': len(pts), 'x_min': float(x.min()), 'x_max': float(x.max())}


class InjectionDeclineModule(Module):
    spec = ModuleSpec(
        id='injection-decline',
        title='Спад давления в конце закачки',
        group='Эксплуатация',
        description='Конец сезонов закачки: давление достигает максимума и падает из-за снижения темпов в последний месяц. '
                    'Наложение сезонов, хвост закачки, таблица и связь темпа со спадом.',
        needs=(PRODUCTION,),
        optional=(DatasetKind.PRESSURE_SURVEY, DatasetKind.GAS_DB),
        order=13,
        params=(
            Param('seasons', 'Последних сезонов закачки', 'integer', default=5, minimum=1, maximum=20, section=SECTION_DATA,
                  help='Берутся последние по времени сезоны закачки; если выбраны сезоны ниже — этот параметр не действует'),
            Param('periods', 'Сезоны', 'multi', default=[], dynamic=True, empty='последние по числу выше', section=SECTION_DATA),
            Param('last_days', 'Окно последнего месяца, сут', 'integer', default=30, minimum=7, maximum=92, section=SECTION_CALC,
                  help='Последние дни сезона: за них считаются закачка и темп. Сдвинуть для отдельного сезона — «Вручную» (last_from)'),
            Param('tail_days', 'Хвост сезона на графике, сут', 'integer', default=45, minimum=14, maximum=120, section=SECTION_CALC),
            Param('x_mode', 'Ось X графиков', 'choice', default='start', section=SECTION_VIEW, options=(
                Option('start', 'От начала закачки'), Option('end', 'До конца закачки (0 = конец)'), Option('date', 'День и месяц')),
                help='День и месяц совпадают для разных лет. Сезонные показатели относятся к дате конца закачки.'),
            Param('manual', 'Поправки по сезонам', 'json', default=None, section=SECTION_MANUAL, help=MANUAL_HELP),
            Param('balance', 'Результаты балансовой модели', 'json', default=None, section=SECTION_DATA),
            Param('balance_dates', 'Границы сезонов балансовой модели', 'json', default=None, section=SECTION_DATA),
        ),
    )

    def options(self, name: str, data: Data, params: dict[str, Any]) -> list[str]:
        if name == 'periods':
            return S.season_table(data[PRODUCTION], data[DatasetKind.GAS_DB] if DatasetKind.GAS_DB in data else None) \
                .query('kind == "injection"').period.tolist()
        return super().options(name, data, params)

    def run(self, data: Data, params: dict[str, Any]) -> Result:
        result = Result()
        df = data[PRODUCTION]
        ref = data[DatasetKind.GAS_DB] if DatasetKind.GAS_DB in data else None
        seasons = S.season_table(df, ref, S.SOURCE_AUTO)
        seasons = seasons[seasons.kind.eq('injection')].sort_values('start')
        if params.get('periods'):
            seasons = seasons[seasons.period.isin(params['periods'])]
        else:
            seasons = seasons.tail(int(params.get('seasons') or 5))
        if seasons.empty:
            result.notes.append(Note('Нет сезонов закачки с расходом по выбранным условиям.', 'warning'))
            return result
        pressure, _, label = object_pressure_of(data)
        if pressure is None or pressure.empty:
            result.notes.append(Note('Нет давления объекта: загрузите «БД давлений по замерам» '
                                     '(Рпл эксплуатационных скважин с ГСП). Графики и таблица по давлению пусты.', 'warning'))
        else:
            result.notes.append(Note(f'Давление: {label}.'))
        result.notes.append(Note(NOTE))
        withdrawals = S.season_table(df, ref, S.SOURCE_AUTO)
        withdrawals = withdrawals[withdrawals.kind.eq('withdrawal')].sort_values('start')
        schedule = sorted((pd.Timestamp(date).normalize(), kind) for date, kind in (data.settings.get('season_schedule') or []))
        rows = []
        for r in seasons.itertuples():
            following = withdrawals[withdrawals.start > r.end]
            scheduled = next(((date, kind) for date, kind in schedule if date > r.end and kind in ('withdrawal', 'injection')), None)
            if scheduled and scheduled[1] == 'withdrawal':
                nxt = scheduled[0]
            else:
                nxt = following.start.iloc[0] if len(following) else None
            rows.append(_season(df, r, pressure, int(params.get('last_days') or 30), params.get('manual'), nxt))
        fit = _hold_fit(rows)
        for r in rows:
            usable = fit is not None and fit['slope'] > 0 and not pd.isna(r['pmax'])
            r['rate_req'] = (r['pmax'] - fit['intercept']) / fit['slope'] if usable else np.nan
            r['gap_last'] = r['rate_req'] - r['last_mean']
        if fit is None:
            result.notes.append(Note('Темп, нужный для удержания максимума, не рассчитан: нужно не меньше двух сезонов с давлением '
                                     'и разным средним темпом закачки.', 'warning'))
        elif fit['slope'] <= 0:
            result.notes.append(Note('Темп, нужный для удержания максимума, не рассчитан: по сезонам связь давления с темпом '
                                     'не положительная — выше темп не дал более высокого максимума.', 'warning'))
        result.summary = self.summary(rows) + self.fit_summary(fit)
        x_mode = params.get('x_mode') or 'start'
        balance = params.get('balance') or {}
        balance_rows = balance_bridge.get(balance['token']) if balance.get('token') else None
        balance_dates = dict(params.get('balance_dates') or {})
        # Даты, сохранённые предыдущей версией, теперь относятся только к балансу.
        for r in rows:
            if r['period'] not in balance_dates:
                old = _manual_for(params.get('manual'), r['period'])
                saved = {k: old[k] for k in ('start', 'end', 'w_start') if old.get(k)}
                if saved:
                    balance_dates[r['period']] = saved
        result.charts += self.charts(rows, int(params.get('tail_days') or 45), pressure is not None or bool(balance_rows), x_mode)
        if pressure is not None or balance_rows:
            result.charts.insert(0, self.combined_chart(rows, x_mode))
        result.tables.append(self.table(rows))
        if any(r['w_start'] is not None for r in rows):
            result.tables.append(self.neutral_table(rows))
        if pressure is not None and any(r['chain'] is not None and not r['chain'].empty for r in rows):
            result.charts.insert(0, self.neutral_chart(rows, x_mode))
        elif balance_rows and any(_date(_manual_for(balance_dates, r['period']), 'w_start', r['period'], r['w_start']) is not None for r in rows):
            result.charts.insert(0, Chart('decline-neutral', 'Нейтральный период: давление от начала закачки до начала отбора',
                                          Axis('Дата', scale='time') if x_mode == 'date' else Axis('Сутки с начала закачки', 'сут', from_zero=True),
                                          Axis('Давление', P_UNIT)))
        if fit is not None and fit['slope'] > 0:
            result.charts.append(self.hold_chart(rows, fit, x_mode))
            result.tables.append(self.hold_table(rows))
        if balance.get('token'):
            if balance_rows is None:
                result.notes.append(Note('Результаты балансовой модели недоступны: загрузите их заново.', 'warning'))
            else:
                self.add_balance_series(result.charts, rows, balance_rows, x_mode, int(params.get('tail_days') or 45), balance_dates)
                result.notes.append(Note('Балансовая модель: DOS — суточный расход, Р1 — давление эксплуатационной зоны.'))
        self.add_tech_markers(result.charts, rows, x_mode)
        if x_mode == 'date':
            self.calendar_days(result.charts)
        for r in rows:
            if 'проверьте' in r['basis']:
                result.notes.append(Note(f'Сезон {r["period"]}: {r["basis"]}.', 'warning'))
        return result

    @staticmethod
    def add_balance_series(charts: list[Chart], seasons: list[dict[str, Any]], values: list[dict], x_mode: str, tail_days: int, dates: dict) -> None:
        frame = pd.DataFrame(values)
        if frame.empty:
            return
        frame['date'] = pd.to_datetime(frame['date'], errors='coerce')
        frame = frame.dropna(subset=['date']).sort_values('date')
        for chart in charts:
            if chart.id not in ('decline-overlay', 'decline-rate', 'decline-tail', 'decline-neutral', 'decline-combined'):
                continue
            for r in seasons:
                entry = _manual_for(dates, r['period'])
                start = _date(entry, 'start', r['period'], r['start'])
                season_end = _date(entry, 'end', r['period'], r['end'])
                w_start = _date(entry, 'w_start', r['period'], r['w_start'])
                if season_end < start or (w_start is not None and w_start < season_end):
                    raise ParamError(f'Балансовая модель, сезон {r["period"]}: проверьте порядок дат начала и окончания закачки и начала отбора.')
                nearest = _nearest_pressure(frame[['date', 'pressure']], w_start)
                until_withdrawal = chart.id in ('decline-neutral', 'decline-combined')
                end = max(w_start, nearest[0]) if until_withdrawal and w_start is not None and nearest else (w_start if until_withdrawal and w_start is not None else season_end)
                subset = frame[frame['date'].between(start, end)]
                if chart.id == 'decline-tail':
                    # Отбор той же длины, что и у исходной кривой хвоста.
                    subset = subset[subset['date'] >= season_end - pd.Timedelta(days=tail_days - 1)]
                fields = [('pressure', 'Р1, баланс', 'y')]
                if chart.id == 'decline-rate':
                    fields = [('gas_rate', 'DOS, баланс', 'y')]
                elif chart.id in ('decline-tail', 'decline-combined'):
                    fields.append(('gas_rate', 'DOS, баланс', 'y2'))
                for field, title, axis in fields:
                    s = subset.dropna(subset=[field])
                    if field == 'gas_rate' and chart.id == 'decline-combined':
                        s = s[s['date'] <= season_end]
                    if s.empty:
                        continue
                    origin = season_end if chart.id == 'decline-tail' or (chart.id == 'decline-overlay' and x_mode == 'end') else start
                    x = s['date'].to_numpy() if x_mode == 'date' else (s['date'] - origin).dt.days.to_numpy(float)
                    # Баланс хранит млн м³/сут, график Атласа — тыс. м³/сут.
                    y = s[field].to_numpy(float) * (1000.0 if field == 'gas_rate' else 1.0)
                    chart.series.append(Series(f'{title} · {r["period"]}', x, y, 'line', group=f'{title} · {r["period"]}',
                                               dashed=True, axis=axis, markers=chart.id == 'decline-combined' and field == 'pressure',
                                               labels=[f'{d:%d.%m.%Y} · {title}' for d in s['date']]))
                if chart.id in ('decline-neutral', 'decline-combined') and w_start is not None and nearest is not None:
                    d, p = nearest
                    pos = d if x_mode == 'date' else float((d - start).days)
                    chart.series.append(Series(f'Р1 у начала отбора · {r["period"]}', [pos], [p], 'points',
                                               group=f'Р1, баланс · {r["period"]}', symbol='diamond',
                                               labels=[f'Начало отбора {w_start:%d.%m.%Y}; ближайшее Р1 {p:.1f} на {d:%d.%m.%Y}']))
                    wx = w_start if x_mode == 'date' else float((w_start - start).days)
                    pvals = subset['pressure'].dropna()
                    if len(pvals):
                        lo, hi = float(pvals.min()), float(pvals.max())
                        if lo == hi: lo, hi = lo - 1, hi + 1
                        chart.series.append(Series(f'начало отбора баланс · {r["period"]}', [wx, wx], [lo, hi], 'line',
                                                   group=f'Р1, баланс · {r["period"]}', dashed=True, legend=False,
                                                   labels=[f'Начало отбора по балансу {w_start:%d.%m.%Y}'] * 2))
                if chart.id == 'decline-combined':
                    model_pressure = subset.dropna(subset=['pressure'])
                    for title, event_date, symbol in (('Начало закачки по балансу', start, 'circle'),
                                                       ('Конец закачки по балансу', season_end, 'square')):
                        point = _nearest_pressure(model_pressure[['date', 'pressure']], event_date)
                        if point is None:
                            continue
                        date, value = point
                        pos = date if x_mode == 'date' else float((date - start).days)
                        chart.series.append(Series(f'{title} · {r["period"]}', [pos], [value], 'points',
                                                   group=f'Р1, баланс · {r["period"]}', symbol=symbol, legend=False,
                                                   labels=[f'{title}: {event_date:%d.%m.%Y}; Р1 {value:.1f} на {date:%d.%m.%Y}']))

    @staticmethod
    def add_tech_markers(charts: list[Chart], rows: list[dict[str, Any]], x_mode: str) -> None:
        """Технологические даты — отдельные вертикали, не меняющие границы расчёта."""
        for chart in charts:
            if chart.id not in ('decline-overlay', 'decline-rate', 'decline-tail', 'decline-neutral', 'decline-combined'):
                continue
            vals = [float(v) for s in chart.series if s.axis == 'y' for v in s.y if v is not None and np.isfinite(v)]
            if not vals:
                continue
            lo, hi = min(vals), max(vals)
            if lo == hi:
                lo, hi = lo - 1, hi + 1
            for r in rows:
                d = r['tech_end']
                if d is None:
                    continue
                origin = r['end'] if chart.id == 'decline-tail' or (chart.id == 'decline-overlay' and x_mode == 'end') else r['start']
                x = d if x_mode == 'date' else float((d - origin).days)
                chart.series.append(Series(f'технологический конец {r["period"]}', [x, x], [lo, hi], 'line',
                                           group=r['period'], dash='dot', legend=False, format_label='Конец по технологическому режиму',
                                           labels=[f'Конец по технологическому режиму: {d:%d.%m.%Y}'] * 2))

    @staticmethod
    def calendar_days(charts: list[Chart]) -> None:
        """Общая високосная шкала дня и месяца; разрыв кривой при переходе через Новый год."""
        for chart in charts:
            if chart.x.scale != 'time':
                continue
            chart.x.label = 'День и месяц'
            chart.x.style = {**chart.x.style, 'date_format': 'dd.MM'}
            for series in chart.series:
                xs, ys, labels = [], [], []
                previous = None
                for i, (x, y) in enumerate(zip(series.x, series.y)):
                    d = pd.Timestamp(x)
                    aligned = d.replace(year=2000)
                    if previous is not None and aligned < previous and series.kind == 'line':
                        xs.append(None); ys.append(None)
                        if series.labels is not None:
                            labels.append('')
                    xs.append(aligned); ys.append(y)
                    if series.labels is not None:
                        labels.append(series.labels[i])
                    previous = aligned
                series.x, series.y = xs, ys
                if series.labels is not None:
                    series.labels = labels

    @staticmethod
    def summary(rows: list[dict[str, Any]]) -> list[Stat]:
        drops = [r['fall'] for r in rows if not pd.isna(r['fall'])]
        shares = [r['last_share'] for r in rows if not pd.isna(r['last_share'])]
        out = [Stat('Сезонов закачки', str(len(rows)))]
        if drops:
            out.append(Stat('Средний спад от максимума', f'{np.mean(drops):.1f} {P_UNIT}', f'по {len(drops)} сезонам с давлением'))
        if shares:
            out.append(Stat('Темп последнего месяца', f'{np.mean(shares):.0f} % от среднего', 'среднее по сезонам'))
        return out

    @staticmethod
    def fit_summary(fit: dict[str, float] | None) -> list[Stat]:
        if fit is None or fit['slope'] <= 0:
            return []
        return [Stat('Связь давления и темпа', f'+{fit["slope"]:.2f} {P_UNIT} на 1 {Q_UNIT}',
                     f'по {fit["n"]} сезонам, R² = {fit["r2"]:.2f}; оценка по малой выборке')]

    @staticmethod
    def hold_chart(rows: list[dict[str, Any]], fit: dict[str, float], x_mode: str = 'start') -> Chart:
        """Максимум давления против среднего темпа сезона и прямая связи: по ней читается темп, нужный для удержания максимума."""
        pts = [r for r in rows if r['in_fit'] and not pd.isna(r['pmax']) and not pd.isna(r['mean_season'])]
        if x_mode == 'date':
            pts = sorted(pts, key=lambda r: r['end'])
            chart = Chart('decline-hold', 'Максимум давления и средний темп по сезонам',
                          Axis('Дата конца закачки', scale='time'), Axis('Максимум давления', P_UNIT),
                          y2=Axis('Средний темп закачки сезона', Q_UNIT, from_zero=True))
            dates = [r['end'] for r in pts]
            labels = [f'сезон {r["period"]}, конец закачки {r["end"]:%d.%m.%Y}' for r in pts]
            chart.series.append(Series('Максимум давления', dates, [r['pmax'] for r in pts], 'line', markers=True, labels=labels))
            chart.series.append(Series('Средний темп', dates, [r['mean_season'] for r in pts], 'line', axis='y2', markers=True, labels=labels))
            return chart
        chart = Chart('decline-hold', 'Максимум давления и темп закачки, нужный для его удержания',
                      Axis('Средний темп закачки сезона', Q_UNIT, from_zero=True), Axis('Максимум давления', P_UNIT))
        xs = [fit['x_min'], fit['x_max']]
        chart.series.append(Series('Связь давления и темпа', xs, [fit['intercept'] + fit['slope'] * x for x in xs], 'line',
                                   group='fit', dashed=True, labels=['прямая связи', 'прямая связи']))
        chart.series.append(Series('Сезоны', [r['mean_season'] for r in pts], [r['pmax'] for r in pts], 'points', group='seasons',
                                   labels=[f'сезон {r["period"]}: темп {r["mean_season"]:.0f}, максимум {r["pmax"]:.1f}' for r in pts]))
        return chart

    @staticmethod
    def hold_table(rows: list[dict[str, Any]]) -> Table:
        frame = pd.DataFrame(rows)[[c.key for c in HOLD_COLUMNS]].assign(
            in_fit=lambda f: f.in_fit.map({True: 'да', False: 'нет'}))
        return Table('decline-hold-rate', 'Темп закачки, нужный для удержания максимума давления', frame, HOLD_COLUMNS,
                     note='Прямая: максимум давления = a + b × средний темп сезона (по сезонам с отметкой «да»). Нужный темп = '
                          '(максимум − a) / b: сколько нужно закачивать, чтобы давление держалось на уровне своего максимума. '
                          'Отрицательная разница — темп последнего месяца уже выше нужного. Выборка мала: оценка ориентировочная; '
                          'исключить сезон можно параметром «Вручную» (fit: false).')

    @staticmethod
    def charts(rows: list[dict[str, Any]], tail_days: int, has_pressure: bool, x_mode: str = 'start') -> list[Chart]:
        out: list[Chart] = []
        if has_pressure:
            by_end, by_date = x_mode == 'end', x_mode == 'date'
            overlay = Chart('decline-overlay', 'Давление в сезонах закачки: ' + ('по дате' if by_date else 'наложение ' + ('по дням до конца закачки' if by_end else 'по дням с начала')),
                            Axis('Дата', scale='time') if by_date else Axis('Дней до конца закачки (0 = конец)' if by_end else 'Сутки с начала закачки', 'сут', from_zero=not by_end),
                            Axis('Давление', P_UNIT))
            shown = [r for r in rows if r['overlay'] is not None and not r['overlay'].empty]
            lo = min((float(r['overlay'].pressure.min()) for r in shown), default=0.0)
            hi = max((float(r['overlay'].pressure.max()) for r in shown), default=0.0)
            for r in shown:
                origin = r['end'] if by_end else r['start']
                samples = r['overlay']
                x = samples.date.to_numpy() if by_date else (samples.date - origin).dt.days.to_numpy(float)
                overlay.series.append(Series(f'сезон {r["period"]}', x, samples.pressure.to_numpy(float), 'line', group=r['period'],
                                             markers=True, labels=[d.strftime('%d.%m.%Y') for d in samples.date]))
                if not by_end:   # конец закачки каждого сезона — пунктирная вертикаль в цвете кривой
                    end_x = r['end'] if by_date else float((r['end'] - r['start']).days)
                    overlay.series.append(Series(f'конец {r["period"]}', [end_x, end_x], [lo, hi], 'line', group=r['period'], dashed=True,
                                                 legend=False, labels=[f'Конец закачки {r["end"]:%d.%m.%Y}'] * 2))
                if r['end_sample'] is not None:
                    date, value = r['end_sample']
                    overlay.series.append(Series(f'на конец {r["period"]}', [date if by_date else float((date - origin).days)], [value], 'points',
                                                 group=r['period'], symbol='square', legend=False,
                                                 labels=[f'Давление на конец закачки {r["end"]:%d.%m.%Y}: {value:.1f} '
                                                         f'(замер {date:%d.%m.%Y})']))
                if r['max_sample'] is not None:
                    date, value = r['max_sample']
                    overlay.series.append(Series(f'максимум {r["period"]}', [date if by_date else float((date - origin).days)], [value], 'points',
                                                 group=r['period'], symbol='diamond', legend=False,
                                                 labels=[f'Максимум давления: {value:.1f} (замер {date:%d.%m.%Y})']))
            out.append(overlay)
        by_date = x_mode == 'date'
        rate = Chart('decline-rate', 'Суточная закачка по сезонам', Axis('Дата', scale='time') if by_date else Axis('Сутки с начала закачки', 'сут', from_zero=True),
                     Axis('Закачка', Q_UNIT, from_zero=True))
        for r in rows:
            d = r['daily']
            if d.empty:
                continue
            rate.series.append(Series(f'сезон {r["period"]}', d.index.to_numpy() if by_date else (d.index - r['start']).days.to_numpy(float), d.to_numpy(float) / 1e3,
                                      'line', group=r['period'], labels=[t.strftime('%d.%m.%Y') for t in d.index]))
        out.append(rate)
        tail = Chart('decline-tail', f'Последние {tail_days} сут закачки: давление и темп', Axis('Дата', scale='time') if by_date else Axis('Дней до конца закачки', 'сут'),
                     Axis('Давление', P_UNIT), y2=Axis('Закачка', Q_UNIT, from_zero=True))
        for r in rows:
            if has_pressure and r['shown'] is not None and not r['shown'].empty:
                p = r['shown'][r['shown'].date >= r['end'] - pd.Timedelta(days=tail_days - 1)]
                if len(p):
                    tail.series.append(Series(f'сезон {r["period"]}', p.date.to_numpy() if by_date else (p.date - r['end']).dt.days.to_numpy(float),
                                              p.pressure.to_numpy(float), 'line', group=r['period'], markers=True,
                                              labels=[d.strftime('%d.%m.%Y') for d in p.date]))
            d = r['daily'][r['daily'].index >= r['end'] - pd.Timedelta(days=tail_days - 1)]
            if len(d):
                tail.series.append(Series(f'закачка {r["period"]}', d.index.to_numpy() if by_date else (d.index - r['end']).days.to_numpy(float), d.to_numpy(float) / 1e3,
                                          'line', group=f'Закачка · {r["period"]}', dashed=True, axis='y2',
                                          labels=[t.strftime('%d.%m.%Y') for t in d.index]))
        out.append(tail)
        pts = [r for r in rows if not pd.isna(r['fall']) and not pd.isna(r['last_mean'])]
        if pts:
            if by_date:
                pts.sort(key=lambda r: r['end'])
                scatter = Chart('decline-scatter', 'Темп последнего месяца и спад давления по сезонам',
                                Axis('Дата конца закачки', scale='time'), Axis('Спад давления от максимума', P_UNIT, from_zero=True),
                                y2=Axis('Средний темп последнего месяца', Q_UNIT, from_zero=True))
                dates = [r['end'] for r in pts]
                labels = [f'сезон {r["period"]}, конец закачки {r["end"]:%d.%m.%Y}' for r in pts]
                scatter.series.append(Series('Спад давления', dates, [r['fall'] for r in pts], 'line', markers=True, labels=labels))
                scatter.series.append(Series('Темп последнего месяца', dates, [r['last_mean'] for r in pts], 'line', axis='y2', markers=True, labels=labels))
                out.append(scatter)
                return out
            scatter = Chart('decline-scatter', 'Темп закачки в последний месяц и спад давления',
                            Axis('Средний темп последнего месяца', Q_UNIT, from_zero=True),
                            Axis('Спад давления от максимума', P_UNIT, from_zero=True))
            scatter.series.append(Series('Сезоны', [r['last_mean'] for r in pts], [r['fall'] for r in pts], 'points', group='Сезоны',
                                         labels=[f'сезон {r["period"]}: темп {r["last_mean"]:.0f}, спад {r["fall"]:.1f}' for r in pts]))
            out.append(scatter)
        return out

    @staticmethod
    def combined_chart(rows: list[dict[str, Any]], x_mode: str = 'start') -> Chart:
        """Закачка и давление до начала отбора: отдельный ряд каждого показателя и сезона."""
        by_date = x_mode == 'date'
        chart = Chart('decline-combined', 'Закачка и давление до начала отбора',
                      Axis('Дата', scale='time') if by_date else Axis('Сутки с начала закачки', 'сут', from_zero=True),
                      Axis('Давление', P_UNIT), y2=Axis('Закачка', Q_UNIT, from_zero=True))
        for r in rows:
            start, period = r['start'], r['period']
            p = r['chain'] if r['chain'] is not None else r['overlay']
            group = f'Давление, факт · {period}'
            if p is not None and not p.empty:
                x = p.date.to_numpy() if by_date else (p.date - start).dt.days.to_numpy(float)
                chart.series.append(Series(group, x, p.pressure.to_numpy(float), 'line', group=group, markers=True,
                                           labels=[f'Замер {d:%d.%m.%Y}' for d in p.date]))
                lo, hi = float(p.pressure.min()), float(p.pressure.max())
                if lo == hi: lo, hi = lo - 1, hi + 1
                for title, date in (('Начало закачки', start), ('Конец закачки', r['end']), ('Начало отбора', r['w_start'])):
                    if date is None: continue
                    at = date if by_date else float((date - start).days)
                    chart.series.append(Series(f'{title} · {period}', [at, at], [lo, hi], 'line',
                                               group=f'{title} · {period}', dashed=True, legend=False,
                                               labels=[f'{title}: {date:%d.%m.%Y}'] * 2))
                for title, point, symbol in (('Максимум давления', r['max_sample'], 'diamond'),
                                             ('Давление на конец закачки', r['end_sample'], 'square'),
                                             ('Ближайшее давление к началу отбора', r['near_w'], 'triangle')):
                    if point is None: continue
                    date, value = point
                    at = date if by_date else float((date - start).days)
                    chart.series.append(Series(f'{title} · {period}', [at], [value], 'points', group=group,
                                               symbol=symbol, legend=False,
                                               labels=[f'{title}: {value:.1f}, замер {date:%d.%m.%Y}']))
            daily = r['daily']
            if not daily.empty:
                x = daily.index.to_numpy() if by_date else (daily.index - start).days.to_numpy(float)
                name = f'Закачка, факт · {period}'
                chart.series.append(Series(name, x, daily.to_numpy(float) / 1e3, 'line', group=name, axis='y2',
                                           labels=[f'Закачка {d:%d.%m.%Y}' for d in daily.index]))
        return chart

    @staticmethod
    def neutral_chart(rows: list[dict[str, Any]], x_mode: str = 'start') -> Chart:
        """Давление от начала закачки до первого дня следующего отбора: маркер начала закачки, пунктирная вертикаль начала отбора."""
        chart = Chart('decline-neutral', 'Нейтральный период: давление от начала закачки до первого дня отбора',
                      Axis('Дата', scale='time') if x_mode == 'date' else Axis('Сутки с начала закачки', 'сут', from_zero=True), Axis('Давление', P_UNIT))
        rows = [r for r in rows if r['chain'] is not None and not r['chain'].empty]
        lo = min(float(r['chain'].pressure.min()) for r in rows)
        hi = max(float(r['chain'].pressure.max()) for r in rows)
        for r in rows:
            c, start = r['chain'], r['start']
            x = c.date.to_numpy() if x_mode == 'date' else (c.date - start).dt.days.to_numpy(float)
            chart.series.append(Series(f'сезон {r["period"]}', x, c.pressure.to_numpy(float), 'line', group=r['period'], markers=True,
                                       labels=[d.strftime('%d.%m.%Y') for d in c.date]))
            chart.series.append(Series(f'начало закачки {r["period"]}', [start if x_mode == 'date' else 0.0], [float(c.pressure.iloc[0])], 'points', group=r['period'],
                                       symbol='square', legend=False, labels=[f'Начало закачки {start:%d.%m.%Y}']))
            wx = r['w_start'] if x_mode == 'date' else float((r['w_start'] - start).days)
            chart.series.append(Series(f'начало отбора {r["period"]}', [wx, wx], [lo, hi], 'line', group=r['period'], dashed=True,
                                       legend=False, labels=[f'Начало отбора {r["w_start"]:%d.%m.%Y}, нейтральный период {r["neutral_days"]} сут'] * 2))
            if r['p_w'] is not None:
                chart.series.append(Series(f'до отбора {r["period"]}', [r['p_w_date'] if x_mode == 'date' else float((r['p_w_date'] - start).days)], [r['p_w']], 'points',
                                           group=r['period'], symbol='diamond', legend=False,
                                           labels=[f'Давление до отбора {r["p_w_date"]:%d.%m.%Y}: {r["p_w"]:.1f}']))
            if r['near_w'] is not None:
                d, p = r['near_w']
                chart.series.append(Series(f'ближайшее давление к началу отбора {r["period"]}',
                                           [d if x_mode == 'date' else float((d - start).days)], [p], 'points',
                                           group=r['period'], symbol='triangle', legend=False,
                                           labels=[f'Начало отбора {r["w_start"]:%d.%m.%Y}; ближайший замер {d:%d.%m.%Y}: {p:.1f}']))
        return chart

    @staticmethod
    def neutral_table(rows: list[dict[str, Any]]) -> Table:
        frame = pd.DataFrame([r for r in rows if r['w_start'] is not None])[[c.key for c in NEUTRAL_COLUMNS]]
        return Table('decline-neutral-table', 'Нейтральный период и падение давления до отбора', frame, NEUTRAL_COLUMNS,
                     note='Нейтральный период — календарные сутки от конца закачки до первого дня следующего отбора. Давление до отбора — '
                          'последний замер до первого дня отбора; если он раньше конца закачки, в основании это указано. Падение — '
                          'разность с давлением на конец закачки и с максимумом.')

    @staticmethod
    def table(rows: list[dict[str, Any]]) -> Table:
        frame = pd.DataFrame(rows)[[c.key for c in COLUMNS]]
        return Table('decline-seasons', 'Спад давления по сезонам закачки', frame, COLUMNS,
                     note='Спад — максимум минус давление на конец закачки. Темп последнего месяца — средний расход по суткам с расходом '
                          'в окне; «к среднему за сезон» — тот же показатель по всему сезону. Основание в последнем столбце показывает, '
                          'что взято автоматически, а что задано в «Вручную».')
