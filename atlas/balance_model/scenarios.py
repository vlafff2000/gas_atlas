"""Независимые варианты суточного режима; расходы в млн м³/сут, объёмы в млн м³."""
from dataclasses import replace
from datetime import date
import math
import re
import pandas as pd
from atlas.balance_model import DailyInput


def _date(value, what):
    try:
        return pd.to_datetime(str(value).strip(), dayfirst='.' in str(value)).date()
    except (ValueError, TypeError, OverflowError):
        raise ValueError(f'{what}: укажите дату ГГГГ-ММ-ДД или ДД.ММ.ГГГГ') from None


def _month(value, what):
    try:
        text = str(value).strip()
        if not re.fullmatch(r'\d{4}-\d{2}', text): raise ValueError()
        return pd.Period(text, freq='M')
    except (ValueError, TypeError):
        raise ValueError(f'{what}: укажите месяц ГГГГ-ММ') from None


def _number(value, what):
    try:
        out = float(str(value).strip().replace(',', '.'))
        if not math.isfinite(out): raise ValueError()
        return out
    except (ValueError, TypeError):
        raise ValueError(f'{what}: нужно конечное число') from None


def parse_daily(text):
    """Строки: дата и подписанный расход через табуляцию, точку с запятой или пробел."""
    out = {}
    for i, line in enumerate(str(text or '').splitlines(), 1):
        if not line.strip(): continue
        cells = re.split(r'[;\t ]+', line.strip())
        if len(cells) != 2:
            raise ValueError(f'Строка {i}: нужны дата и расход через табуляцию или пробел')
        day = _date(cells[0], f'Строка {i}')
        if day in out: raise ValueError(f'Строка {i}: дата {day} повторяется')
        out[day] = _number(cells[1], f'Строка {i}')
    return out


def apply_scenario(base, config, settings):
    """Порядок: замены, коэффициент, затем переносы. Базовый режим не меняется."""
    if not isinstance(config, dict): raise ValueError('Некорректный вариант')
    days = {x.date: x for x in base}
    for day, rate in parse_daily(config.get('daily_text')).items():
        days[day] = replace(days[day], gas_rate=rate) if day in days else DailyInput(day, rate)
    if not days: raise ValueError('В варианте нет расходов')
    factor = _number(config.get('factor', 1), 'Коэффициент')
    if factor < 0: raise ValueError('Коэффициент не может быть отрицательным')
    start = _date(config['from'], 'Начало периода') if config.get('from') else min(days)
    end = _date(config['to'], 'Конец периода') if config.get('to') else max(days)
    if start > end: raise ValueError('Конец периода раньше начала')
    season = config.get('season') or ''
    season_days = set(days)
    if season:
        from atlas.engine.modules.production import periods_for
        modes = [('injection', 'Закачка'), ('withdrawal', 'Отбор')]
        entries = [(d, mode, abs(v.gas_rate) * 1e6) for d, v in days.items() for mode, _ in modes
                   if (v.gas_rate > 0 and mode == 'injection') or (v.gas_rate < 0 and mode == 'withdrawal')]
        season_days = set()
        if entries:
            frame = pd.DataFrame(entries, columns=['date', 'kind', 'q']); frame['date'] = pd.to_datetime(frame.date)
            frame = periods_for(frame, settings)
            labels = frame.kind.map(dict(modes)) + ' · ' + frame.period.astype(str)
            season_days = set(frame.loc[labels.eq(season), 'date'].dt.date)
        if not season_days: raise ValueError(f'Для сезона «{season}» нет суток с расходом')
    for day, item in list(days.items()):
        if start <= day <= end and day in season_days:
            days[day] = replace(item, gas_rate=item.gas_rate * factor)
    for transfer in config.get('transfers') or []:
        source, target = _month(transfer.get('from'), 'Из месяца'), _month(transfer.get('to'), 'В месяц')
        amount = _number(transfer.get('volume'), 'Переносимый объём')
        if amount <= 0 or source == target: raise ValueError('Укажите положительный объём и разные месяцы')
        src = [d for d in sorted(days) if pd.Period(d, freq='M') == source and days[d].gas_rate != 0]
        target_days = [d for d in sorted(days) if pd.Period(d, freq='M') == target]
        dst = [d for d in target_days if days[d].gas_rate != 0]
        if not src or not target_days: raise ValueError('Для переноса нужен расход в исходном месяце и дни в целевом')
        signs = {1 if days[d].gas_rate > 0 else -1 for d in src + dst}
        if len(signs) != 1: raise ValueError('Перенос возможен только между месяцами одного режима')
        volume = sum(abs(days[d].gas_rate) for d in src)
        target_volume = sum(abs(days[d].gas_rate) for d in dst)
        if amount > volume + 1e-10: raise ValueError('Перенос превышает объём исходного месяца')
        for d in src: days[d] = replace(days[d], gas_rate=days[d].gas_rate * max(0., 1 - amount / volume))
        if target_volume:
            for d in dst: days[d] = replace(days[d], gas_rate=days[d].gas_rate * (1 + amount / target_volume))
        else:
            sign = next(iter(signs))
            for d in target_days: days[d] = replace(days[d], gas_rate=sign * amount / len(target_days))
    return [days[d] for d in sorted(days)]
