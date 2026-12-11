"""Предложения разметки по исходной записи. Привязка подтверждается инженером."""
from __future__ import annotations

import re

import pandas as pd

from ..contract import Column, ParamError, Table
from ..domain import DatasetKind as D
from . import _research_signals as signals
from ._research_regimes import manual_windows, propose_boundaries

REGIME_NUMBER = re.compile(r'(?:режим\s*№?\s*)?([1-9][0-9]*)', re.I)


def journal_entries(text, mapping):
    lines = text.lstrip('\ufeff').splitlines()
    if lines and lines[0].split(';')[0].strip().lower() in {'режим', 'номер', 'строка режима', 'mode'}:
        lines = lines[1:]
    try:
        intervals = manual_windows('\n'.join(lines))
    except ValueError as exc:
        raise ParamError(f'Журнал ГДИ. {exc}') from exc
    result = {}
    for label, start, end in intervals:
        tag = REGIME_NUMBER.fullmatch(label)
        mode = mapping.get(int(tag[1])) if tag else None
        if mode is None or mode in result:
            raise ParamError('Журнал ГДИ. Номер режима отсутствует в исследовании или указан дважды.')
        result[mode] = dict(mode=mode, start=start, end=end, source='Журнал ГДИ', basis='Явные границы UTC', label=label, q=None)
    return result


def split_record(frame, gaps, params):
    for _, block in frame.groupby(gaps.cumsum(), sort=False):
        if 'regime' in block:
            labels = block.regime.fillna('').astype(str).str.strip()
            if labels.ne('').any():
                for _, part in block.groupby(labels.ne(labels.shift()).cumsum(), sort=False):
                    label = labels.loc[part.index[0]]
                    if label:
                        yield label, part
                continue
        cuts = [0, *propose_boundaries(block, params['regime_pressure_delta'], params['regime_min_minutes'] * 60), len(block)]
        for begin, end in zip(cuts, cuts[1:]):
            yield '', block.iloc[begin:end]


def proposals(data, rows, params, close_rate, accepted):
    """Match explicit log numbers or measured rates that identify a unique row."""
    well, day = str(rows.well.iloc[0]), rows.date.iloc[0].normalize()
    searches = []
    for label, raw in signals.records(data, D.GDI_TRACE, well):
        raw = raw[raw.date.between(day - pd.Timedelta(days=1), day + pd.Timedelta(days=2), inclusive='left')]
        if raw.empty:
            continue
        _, _, _, clean, gaps = signals.trace_data(raw)
        if clean.empty:
            continue
        location = signals.TRACE_LOCATIONS.get(str(raw.location.iloc[0]), str(raw.location.iloc[0]))
        reference = 'абс.' if raw.reference.iloc[0] == 'absolute' else 'изб.'
        searches.append((label, location, reference, clean, gaps))

    found, unassigned = {}, []
    row_numbers = pd.Series(rows.index, index=rows.index)
    numbers = pd.to_numeric(rows.get('report_mode', row_numbers), errors='coerce')
    if not numbers.notna().any():
        numbers = row_numbers
    unique_numbers = numbers.dropna().loc[~numbers.duplicated(keep=False)]
    mapping = {n: mode for mode, n in unique_numbers.items()}
    journal = journal_entries(params['diagnosis_journal'], mapping)
    confirmed = [*accepted.values(), *((p['start'], p['end']) for n, p in journal.items() if n not in accepted)]
    rates = rows.q.dropna()
    rates = rates[rates.gt(0)]
    for name, location, _, clean, gaps in searches:
        for label, part in split_record(clean, gaps, params):
            start, end = part.date.iloc[0], part.date.iloc[-1]
            if start == end or (end - start).total_seconds() < params['regime_min_minutes'] * 60:
                continue
            if any(start < hi and lo < end for lo, hi in confirmed):
                continue
            q = part.get('q_thousand_m3_day')
            measured = q.dropna() if q is not None else pd.Series(dtype=float)
            q_median = float(measured.median()) if len(measured) else None
            if q_median is not None and q_median <= 0:
                continue
            matches = [int(n) for n, value in rates.items() if q_median is not None and close_rate(q_median, value)]
            tag = REGIME_NUMBER.fullmatch(label)
            mode = mapping.get(int(tag[1])) if tag else None
            item = dict(start=start, end=end, source=f'{location} · {name}', record=name, q=q_median, label=label)
            if mode and mode in rows.index and (q_median is None or mode in matches):
                basis = 'Номер режима из журнала'
            elif tag is None and len(matches) == 1 and len(measured) >= 3:
                mode, basis = matches[0], 'Единственное совпадение по измеренному Q'
            else:
                unassigned.append(item)
                continue
            if mode in accepted or mode in journal:
                continue
            item.update(mode=mode, basis=basis)
            found.setdefault(mode, {})[(start, end)] = item

    # Several different intervals for one row or overlapping proposals remain for manual review.
    unique = [next(iter(items.values())) for items in found.values() if len(items) == 1]
    result = [p for p in unique if not any(other is not p and p['start'] < other['end'] and other['start'] < p['end']
                                           for other in unique)]
    for items in found.values():
        unassigned.extend(item for item in items.values() if item not in result)
    result.extend(item for mode, item in journal.items() if mode not in accepted and
                  not any(item['start'] < hi and lo < item['end'] for lo, hi in accepted.values()))
    return sorted(result, key=lambda p: p['start']), sorted(unassigned, key=lambda p: p['start']), searches


def add_proposals(result, proposals, unassigned):
    if proposals:
        result.tables.append(Table('research-stage-proposals', 'Предложенные границы режимов', pd.DataFrame(proposals), [
            Column('mode', 'Строка режима', kind='number'), Column('start', 'Начало UTC', kind='date'),
            Column('end', 'Конец UTC', kind='date'), Column('basis', 'Как сопоставлено'), Column('source', 'Запись'),
            Column('q', 'Q по записи', 'тыс. м³/сут', 3, 'number')],
            note='Сверьте предложения с журналом. Для диагностики используются только подтверждённые или вручную размеченные интервалы.'))
    if unassigned:
        result.tables.append(Table('research-stage-unassigned', 'Интервалы без однозначной привязки', pd.DataFrame(unassigned), [
            Column('start', 'Начало UTC', kind='date'), Column('end', 'Конец UTC', kind='date'),
            Column('source', 'Запись'), Column('label', 'Метка журнала'),
            Column('q', 'Q по записи', 'тыс. м³/сут', 3, 'number')],
            note='По этим интервалам нельзя однозначно определить строку режима. Проверьте журнал или укажите границы на графике.',
            collapsed=True))
