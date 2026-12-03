"""Доступ к встроенной модели тем же паролем, что и у отдельной программы."""
from collections import OrderedDict
import secrets
import threading
import time

from atlas.contract import ParamError
from .auth import credential_path, load_or_enroll

_LOCK = threading.Lock()
_TOKENS = OrderedDict()
_TTL = 8 * 60 * 60


def unlock(password: str, confirmation: str | None = None) -> str:
    if not isinstance(password, str) or not 12 <= len(password) <= 1024:
        raise ParamError('Введите пароль длиной от 12 до 1024 символов.')
    def enroll():
        if password != confirmation:
            raise ParamError('Для первого входа повторите новый пароль.')
        return password
    # load_or_enroll использует атомарную транзакцию и тот же файл, что отдельная программа.
    with _LOCK:
        credential = load_or_enroll(credential_path(), prompt=enroll)
        if not credential.verify(password):
            raise ParamError('Неверный пароль балансовой модели.')
        token = secrets.token_urlsafe(32)
        _TOKENS[token] = time.monotonic() + _TTL
        while len(_TOKENS) > 16:
            _TOKENS.popitem(last=False)
        return token


def allowed(token: str) -> bool:
    if not isinstance(token, str):
        return False
    with _LOCK:
        expiry = _TOKENS.get(token, 0)
        if expiry <= time.monotonic():
            _TOKENS.pop(token, None)
            return False
        return True


def lock(token: str) -> None:
    if isinstance(token, str):
        with _LOCK:
            _TOKENS.pop(token, None)
