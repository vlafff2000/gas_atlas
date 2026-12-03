"""Получение рассчитанных рядов балансовой модели по запросу инженера."""
from __future__ import annotations

import base64
import json
import math
import secrets
import threading
from collections import OrderedDict
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .contract import ParamError

_LOCK = threading.Lock()
_DATA: OrderedDict[str, list[dict]] = OrderedDict()


def load(password: str) -> tuple[str, int]:
    if not isinstance(password, str) or not password or len(password) > 1024:
        raise ParamError('Введите пароль балансовой модели.')
    auth = base64.b64encode(('owner:' + password).encode('utf-8')).decode('ascii')
    request = Request('http://127.0.0.1:8771/api/v1/balance/current', headers={'Authorization': 'Basic ' + auth})
    try:
        with urlopen(request, timeout=30) as response:
            data = response.read(16 * 1024 * 1024 + 1)
    except HTTPError as exc:
        if exc.code == 401:
            raise ParamError('Неверный пароль балансовой модели.') from None
        if exc.code == 409:
            raise ParamError('В балансовой модели сначала загрузите исходную книгу.') from None
        raise ParamError(f'Балансовая модель вернула ошибку {exc.code}.') from None
    except (OSError, URLError) as exc:
        raise ParamError('Балансовая модель недоступна. Откройте её в ПХГ-хабе.') from exc
    if len(data) > 16 * 1024 * 1024:
        raise ParamError('Результат балансовой модели слишком велик.')
    try:
        payload = json.loads(data)
        if payload.get('schema_version') != 1 or not isinstance(payload.get('rows'), list):
            raise ValueError('неизвестный формат')
        rows = []
        for r in payload['rows']:
            if not isinstance(r, dict) or not isinstance(r.get('date'), str):
                raise ValueError('нет даты')
            p, q = r.get('inner_pressure'), r.get('gas_rate')
            if p is not None and (isinstance(p, bool) or not isinstance(p, (float, int)) or not math.isfinite(p)):
                raise ValueError('некорректное давление')
            if q is not None and (isinstance(q, bool) or not isinstance(q, (float, int)) or not math.isfinite(q)):
                raise ValueError('некорректный расход')
            rows.append({'date': r['date'], 'pressure': p, 'gas_rate': q})
    except (ValueError, TypeError, AttributeError) as exc:
        raise ParamError('Некорректный ответ балансовой модели: ' + str(exc)) from None
    token = secrets.token_urlsafe(32)
    with _LOCK:
        _DATA[token] = rows
        while len(_DATA) > 8:
            _DATA.popitem(last=False)
    return token, len(rows)


def get(token: str) -> list[dict] | None:
    with _LOCK:
        return _DATA.get(token)
