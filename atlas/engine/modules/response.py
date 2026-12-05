import numpy as np
import pandas as pd
from atlas.engine.core.config import COLORS, ordered

def horizon_colors(horizons,working):
    controls=[h for h in ordered(horizons) if h not in working]
    colors={h:COLORS[0] for h in horizons if h in working}
    colors.update({h:COLORS[1+i%(len(COLORS)-1)] for i,h in enumerate(controls)})
    return colors

def statistics(df):
    if df.empty: return pd.DataFrame()
    return df.groupby('horizon',sort=True).agg(Скважин=('well','nunique'),Замеров=('level','count'),
        Начало=('date','min'),Окончание=('date','max'),Минимум_м=('level','min'),Максимум_м=('level','max')).reset_index().rename(columns={'horizon':'Горизонт'})


EXCESS_LABEL = 'Ризб'
EXCESS_COLOR = '#828600'
EXCESS_AXIS_LABEL = 'Уровень жидкости (< 0), м\nРизб и Руст (≥ 0), кгс/см²'
WELLHEAD_LABEL = 'Руст'
WELLHEAD_COLOR = '#E85D04'
RESPONSE_FIELDS = ('level', 'pressure', 'p_excess', 'p_wellhead')
SURFACE_FIELDS = ('level', 'p_excess', 'p_wellhead')


def surface_transitions(group, fields, manometer, gap_days):
    """Разрывы рядов и переходы между однозначными соседними замерами одной скважины.

    Одновременные разные показатели не упорядочиваем: без времени замера нельзя знать, какой был первым.
    Исключённые и отсутствующие значения не создают ни разрыва, ни перехода.
    """
    fields = [f for f in SURFACE_FIELDS if f in fields and f in group]
    if len(fields) < 2 or group.empty:
        return {}, {}
    dates = pd.to_datetime(group.date, errors='coerce')
    events = {}
    for field in fields:
        values = pd.to_numeric(display_values(group, field, manometer), errors='coerce')
        for date, value in zip(dates, values):
            if pd.notna(date) and pd.notna(value) and np.isfinite(value):
                events.setdefault(pd.Timestamp(date), {}).setdefault(field, []).append(float(value))
    ordered_dates = sorted(events)
    breaks = {field: [date for date in ordered_dates if field not in events[date]] for field in fields}
    links = {}
    for first, last in zip(ordered_dates, ordered_dates[1:]):
        a, b = events[first], events[last]
        if len(a) != 1 or len(b) != 1:
            continue
        source, target = next(iter(a)), next(iter(b))
        if source == target or len(a[source]) != 1 or len(b[target]) != 1:
            continue
        if gap_days and (last - first) / pd.Timedelta(days=1) > gap_days:
            continue
        links.setdefault((source, target), []).append((first, a[source][0], last, b[target][0]))
    return breaks, links


def has_values(frame, field):
    return field in frame and frame[field].notna().any()


def chart_fields(frame, metric):
    """Ризб показывается вместе с уровнем во всех режимах, где есть такие замеры."""
    if has_values(frame, 'p_excess') or has_values(frame, 'p_wellhead'):
        return ('level', 'p_excess', 'p_wellhead') if metric == 'level' else RESPONSE_FIELDS
    return ('level', 'pressure') if metric == 'combined' else (metric,)


def has_chart(frame, metric, view):
    # В раздельном виде пара «уровень + Ризб» уже есть на графике уровня.
    if view == 'separate' and metric == 'pressure':
        return has_values(frame, 'pressure')
    return any(has_values(frame, field) for field in chart_fields(frame, metric))


def with_survey(frame, survey):
    """Дополнить ряд реагирования полевыми замерами, сохраняя исходные уровни и Рпл."""
    if survey is None or survey.empty or not any(field in survey for field in ('level', 'p_excess', 'p_wellhead')):
        return frame

    from atlas.engine.core import exclusions
    from atlas.engine.core.loader import numeric

    keys = ['well', 'date', 'horizon']
    source = survey.reindex(columns=[*keys, 'level', 'p_excess', 'p_wellhead']).copy()
    source['well'] = source.well.astype(str)
    source['horizon'] = source.horizon.fillna('').astype(str).str.strip()
    source['level'] = numeric(source.level, level=True)
    source['p_excess'] = numeric(source.p_excess).where(lambda p: p.ge(0))
    source['p_wellhead'] = numeric(source.p_wellhead).where(lambda p: p.ge(0))
    source = source.loc[source[['level', 'p_excess', 'p_wellhead']].notna().any(axis=1)]
    if source.empty:
        return frame

    current = frame if frame is not None and not frame.empty else None
    if current is not None and source.horizon.eq('').any():
        known = current[['well', 'horizon']].drop_duplicates()
        unique = known.loc[~known.well.duplicated(keep=False)].set_index('well').horizon
        source['horizon'] = source.horizon.mask(source.horizon.eq(''), source.well.map(unique))
    source = source.dropna(subset=['horizon'])
    source = source.loc[source.horizon.ne('')].drop_duplicates(keys, keep='last')
    if source.empty:
        return frame
    if current is None:
        return exclusions.identify(source.assign(pressure=np.nan), 'response')

    values = source.set_index(keys)
    index = pd.MultiIndex.from_frame(current[keys])
    aligned = values.reindex(index)
    merged = current.copy()
    for field in ('level', 'p_excess', 'p_wellhead'):
        prior = merged[field] if field in merged else pd.Series(np.nan, index=merged.index)
        if field in ('p_excess', 'p_wellhead'):
            prior = numeric(prior).where(lambda p: p.ge(0))
        merged[field] = prior.fillna(pd.Series(aligned[field].to_numpy(), index=merged.index))
    new = values.loc[~values.index.isin(index)].reset_index()
    if not new.empty:
        merged = pd.concat([merged, exclusions.identify(new, 'response')], ignore_index=True)
    return merged


def display_values(group, field, manometer):
    """Совпадающий Ризб манометрной скважины считается дублем устьевого давления."""
    values = group[field]
    if field == 'p_excess' and str(group.well.iloc[0]) in manometer and 'p_wellhead' in group:
        head = pd.to_numeric(group.p_wellhead, errors='coerce')
        excess = pd.to_numeric(values, errors='coerce')
        duplicate = head.notna() & excess.notna() & np.isclose(head, excess, rtol=1e-8, atol=1e-8)
        return values.mask(duplicate)
    return values
