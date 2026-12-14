"""Подготовка суточного режима балансовой модели из баз Атласа.

Пропуск расхода не превращается в простой. Закачка положительная, отбор отрицательный;
БД учёта содержит тыс. м³/сут, модель использует млн м³/сут.
"""
from math import isfinite
import pandas as pd

from . import DailyInput


def signed_gas(frame: pd.DataFrame) -> pd.Series:
    if frame is None or frame.empty:
        return pd.Series(dtype=float, name='gas_rate')
    f = frame.copy()
    f['date'] = pd.to_datetime(f['date'], errors='coerce').dt.normalize()
    f['gas'] = pd.to_numeric(f['gas'], errors='coerce')
    f = f[f['kind'].isin(['injection', 'withdrawal']) & f['date'].notna() & f['gas'].notna()]
    if (f['gas'] < 0).any():
        raise ValueError('БД учёта газа: расход должен быть неотрицательным; знак определяется режимом.')
    f['rate'] = f['gas'] * f['kind'].map({'injection': 1, 'withdrawal': -1}) / 1000.0
    return f.groupby('date').rate.sum(min_count=1).sort_index().rename('gas_rate')


def _pressure_map(frame):
    if frame is None or frame.empty:
        return {}
    f = frame.copy()
    f['date'] = pd.to_datetime(f['date'], errors='coerce').dt.normalize()
    f['pressure'] = pd.to_numeric(f['pressure'], errors='coerce')
    f = f.dropna(subset=['date', 'pressure'])
    f = f[(f.pressure > 0) & f.pressure.map(isfinite)]
    return f.groupby('date').pressure.mean().to_dict()


def build_daily(initial, original, gas, inner_pressure=None, object_pressure=None):
    """Расход БД имеет приоритет; данные исходной книги заполняют только её собственные даты."""
    rates = signed_gas(gas)
    defaults = {pd.Timestamp(x.date): x for x in original}
    dates = sorted(set(defaults) | set(rates.index))
    if not dates:
        raise ValueError('Нет суточных расходов в книге и БД учёта газа.')
    start = pd.Timestamp(initial.date) + pd.Timedelta(days=1)
    end = max(dates)
    inner = _pressure_map(inner_pressure)
    obj = _pressure_map(object_pressure)
    out = []
    for day in pd.date_range(start, end):
        prior = defaults.get(day)
        if day in rates.index:
            rate = float(rates.loc[day])
        elif prior is not None:
            rate = prior.gas_rate
        else:
            raise ValueError(f'{day:%d.%m.%Y}: отсутствует расход. Загрузите данные за сутки; пропуск нельзя считать нулём.')
        # Фактические давления — только из загруженной БД, без старых значений книги.
        f1 = inner.get(day)
        f2 = obj.get(day)
        out.append(DailyInput(day.date(), rate, f1, f2))
    return out


def apply_monthly_plan(gas, production, plan, settings, selected):
    """Заменяет выбранные сезоны месячным планом, равномерным по дням режима.

    Дни режима берутся из расписания проекта.
    Месячный объём распределяется по всем дням режима в месяце, а не только по
    дням расчёта. Нераспознанный план или пустой сезон — ошибка, не нулевой расход.
    """
    from atlas.modules.plan_fact import plan_periods
    if not selected:
        return gas.copy()
    if plan is None or plan.empty:
        raise ValueError('Для режима по техкарте импортируйте «План по группам».')
    p = plan.copy()
    p['date'] = pd.to_datetime(p.date).dt.normalize()
    p['period'] = plan_periods(production, p, settings)
    p['month'] = p.date.dt.to_period('M').dt.to_timestamp()
    p['selection'] = p.kind.map({'injection': 'Закачка', 'withdrawal': 'Отбор'}).fillna(p.kind) + ' · ' + p.period.astype(str)
    missing = set(selected) - set(p.selection)
    if missing:
        raise ValueError('В плане нет выбранных сезонов: ' + ', '.join(sorted(missing)))
    p = p[p.selection.isin(selected)]
    volume = p.groupby(['selection', 'kind', 'period', 'month'], as_index=False).plan_volume.sum(min_count=1)
    schedule = sorted((pd.Timestamp(d).normalize(), k) for d, k in (settings.get('season_schedule') or []))
    if not schedule:
        raise ValueError('Для расчёта по месячной техкарте задайте в настройках проекта расписание периодов.')
    from atlas.engine.modules.seasons import schedule_labeler
    labeler = schedule_labeler(schedule)
    observed = (production[['date', 'kind', 'period']].drop_duplicates().copy()
                if production is not None and not production.empty
                else pd.DataFrame(columns=['date', 'kind', 'period']))
    observed['date'] = pd.to_datetime(observed.date).dt.normalize()
    observed['selection'] = observed.kind.map({'injection': 'Закачка', 'withdrawal': 'Отбор'}).fillna(observed.kind) + ' · ' + observed.period.astype(str)
    observed['month'] = observed.date.dt.to_period('M').dt.to_timestamp()
    existing = set(zip(volume.selection, volume.month))
    for row in observed[observed.selection.isin(selected)].itertuples():
        if (row.selection, row.month) not in existing:
            raise ValueError(f'В техкарте нет месяца {row.month:%m.%Y} для сезона {row.selection}.')
    records = []
    for row in volume.itertuples():
        days = pd.date_range(row.month, row.month + pd.offsets.MonthEnd())
        # Расписание — последовательность начал периодов, включая нейтральные.
        prod_days = set(observed.loc[(observed.kind == row.kind) & (observed.period == row.period), 'date'])
        kinds = pd.Series([row.kind] * len(days))
        labels = labeler(pd.Series(days), kinds)
        selected_days = []
        for day, label in zip(days, labels):
            before = [x for x in schedule if x[0] <= day]
            if before and before[-1][1] == row.kind and (str(label) == str(row.period) or day in prod_days):
                selected_days.append(day)
        if not selected_days or pd.isna(row.plan_volume):
            raise ValueError(f'Нет дней режима для {row.period}, {row.month:%m.%Y}: проверьте расписание и техкарту.')
        # План хранится в млн м³ за месяц, БД учёта — тыс. м³/сут.
        q = float(row.plan_volume) * 1000 / len(selected_days)
        records.extend({'date': day, 'kind': row.kind, 'gas': q, 'balance_plan_season': row.selection} for day in selected_days)
    replacements = pd.DataFrame(records)
    if replacements.duplicated(['date', 'kind']).any():
        raise ValueError('Техкарта содержит пересекающиеся месяцы или сезоны.')
    out = gas.copy()
    out['date'] = pd.to_datetime(out.date).dt.normalize()
    # В выбранный день заменяется режим объекта целиком, включая возможную запись
    # противоположного режима; иначе факт тихо складывается с техкартой.
    out = out[~out.date.isin(replacements.date)]
    return pd.concat([out, replacements], ignore_index=True, sort=False)
