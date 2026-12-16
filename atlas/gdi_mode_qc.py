"""Первичный контроль ступеней ГДИ. Q в м³/сут, давления абсолютные в бар."""
from dataclasses import dataclass, field
from math import isfinite
import re

RATE_TOLERANCE = .07
PRESSURE_SPREAD_BAR = .5
DEFAULT_THRESHOLD = 25.0
SPECIAL_METHOD = re.compile(r'изохрон|isochron|не\W*установив|не\W*стационар|transient|unsteady|импульс|\b(?:КВД|КПД)\b', re.I)


@dataclass
class Mode:
    number: int
    q: float | None
    reservoir: float | None
    bottom: float | None
    dp2: float | None = None
    branch: str = 'Порядок не подтверждён'
    decision: str = 'Оставить'
    notes: list[str] = field(default_factory=list)
    residual_pct: float | None = None
    review_required: bool = False


def finite(value):
    return value is not None and isfinite(value)


def close_rate(a, b):
    return abs(a - b) <= RATE_TOLERANCE * max(a, b)


def levels(modes):
    groups = []
    for mode in sorted(modes, key=lambda mode: mode.q):
        if groups and close_rate(groups[-1][0].q, mode.q):
            groups[-1].append(mode)
        else:
            groups.append([mode])
    return groups


def _fit(modes):
    """Двухпараметрический МНК A·Q+B·Q² с A,B ≥ 0."""
    scale = max(mode.q for mode in modes)
    q = [mode.q / scale for mode in modes]
    y = [mode.dp2 for mode in modes]
    xx = sum(x*x for x in q)
    xxx = sum(x**3 for x in q)
    xxxx = sum(x**4 for x in q)
    xy = sum(x*v for x, v in zip(q, y))
    xxy = sum(x*x*v for x, v in zip(q, y))
    choices = [(xy/xx, 0), (0, xxy/xxxx)]
    det = xx * xxxx - xxx**2
    if det > 1e-12:
        a, b = (xy*xxxx - xxy*xxx)/det, (xxy*xx - xy*xxx)/det
        if min(a, b) >= 0:
            choices.append((a, b))
    a, b = min(choices, key=lambda pair: sum((v - pair[0]*x - pair[1]*x*x)**2 for x, v in zip(q, y)))
    return lambda rate: a*rate/scale + b*(rate/scale)**2


def _residual(mode, predict):
    expected = predict(mode.q)
    return 100 * abs(mode.dp2 - expected) / max(mode.dp2, expected)


def assess(records, *, order=None, threshold=DEFAULT_THRESHOLD, method=''):
    """Возвращает копии ступеней с выводом. Историю и исходные замеры не меняет."""
    if not 1 <= threshold <= 100:
        raise ValueError('Порог отклонения режима должен быть от 1 до 100 %.')
    modes = [Mode(*record) for record in records]
    valid = []
    for mode in modes:
        q, a, b = mode.q, mode.reservoir, mode.bottom
        if not all(map(finite, (q, a, b))) or not (q > 0 and a > b > 0):
            mode.decision = 'Некондиционный'
            mode.notes.append('Требуются Q > 0 и абсолютные Рпл > Рзаб > 0.')
            continue
        physical = (a - b) * (a + b)
        if finite(mode.dp2) and abs(mode.dp2 - physical) > max(1, .02 * physical):
            mode.decision = 'Некондиционный'
            mode.notes.append('ΔP² расходится с квадратами исходных давлений.')
            continue
        mode.dp2 = physical
        valid.append(mode)
    if order:
        rank = {number: i for i, number in enumerate(order)}
        previous = None
        descending = False
        for mode in sorted((m for m in valid if m.number in rank), key=lambda m: rank[m.number]):
            if previous is not None and not close_rate(mode.q, previous):
                descending = mode.q < previous
            mode.branch = 'Обратный ход' if descending else 'Прямой ход'
            previous = mode.q
    groups = levels(valid)
    conflict = False
    for group in groups:
        if len(group) < 2:
            continue
        low, high = min(m.dp2 for m in group), max(m.dp2 for m in group)
        if high-low > max(1, threshold/100 * high):
            conflict = True
            for mode in group:
                mode.review_required = True
                mode.notes.append('Близкий расход, разная ΔP². Сверьте прямой и обратный ход и стабилизацию.')
    comparable = bool(valid) and max(m.reservoir for m in valid) - min(m.reservoir for m in valid) <= PRESSURE_SPREAD_BAR
    special = bool(SPECIAL_METHOD.search(str(method)))
    if not comparable or special:
        for mode in valid:
            mode.review_required |= special
            mode.notes.append('Метод требует отдельной интерпретации.' if special else 'Рпл меняется на режимах более чем на 0,5 бар.')
    # Не смешиваем ветви для назначения кандидата. Согласованные повторы
    # остаются в выборке, а спорные ветви требуют решения по журналу.
    reference = [group[0] for group in levels([m for m in valid if m.branch != 'Обратный ход'])]
    candidates = []
    if not conflict and comparable and not special and len(reference) >= 4:
        for i, mode in enumerate(reference[1:-1], 1):
            if any(len(group) > 1 and mode in group for group in groups):
                continue
            remaining = reference[:i] + reference[i+1:]
            predict = _fit(remaining)
            mode.residual_pct = _residual(mode, predict)
            if mode.residual_pct >= threshold and all(_residual(m, predict) <= min(10, threshold/2) for m in remaining):
                # Согласованный обратный ход может подтвердить кривую, расхождение требует проверки.
                if all(_residual(m, predict) < threshold for m in valid if m.branch == 'Обратный ход'):
                    candidates.append(mode)
    if len(candidates) == 1:
        mode = candidates[0]
        mode.decision = 'Кандидат на снятие'
        mode.notes.append('Одиночное внутреннее отклонение от A·Q+B·Q² при согласованных остальных ступенях.')
    elif candidates:
        for mode in candidates:
            mode.notes.append('Несколько возможных выбросов. Проверьте выбор по журналу.')
    for mode in valid:
        if mode.notes and mode.decision == 'Оставить':
            mode.decision = 'Проверить'
    return modes


def selected_numbers(modes, variant='recommended', manual=''):
    valid = {mode.number for mode in modes if mode.decision != 'Некондиционный'}
    if variant == 'manual':
        fields = re.split(r'[\s,;]+', manual.strip()) if manual.strip() else []
        if not fields or any(not re.fullmatch(r'[1-9][0-9]{0,5}', token) for token in fields):
            raise ValueError('Введите номера рабочих режимов через пробел или запятую.')
        selected = set(map(int, fields))
        if not selected <= valid:
            raise ValueError('В списке есть отсутствующие или физически некондиционные режимы.')
        return selected
    if variant == 'recommended':
        if any(mode.review_required for mode in modes):
            raise ValueError('Есть противоречивые повторы или метод требует отдельной интерпретации. Выберите сопоставимые режимы вручную.')
        return valid - {mode.number for mode in modes if mode.decision == 'Кандидат на снятие'}
    return valid
