"""Per-user credentials, stored outside the installation."""
from contextlib import closing
from dataclasses import dataclass
from getpass import getpass
import hashlib
import hmac
import os
from pathlib import Path
import secrets
import sqlite3

# Increment only in an explicitly prepared password reset update.
# Regular releases leave this value unchanged.
PASSWORD_REVISION = 1
PBKDF2_ITERATIONS = 600_000


@dataclass(frozen=True)
class Credential:
    salt: bytes
    digest: bytes

    @classmethod
    def from_password(cls, password: str):
        salt = secrets.token_bytes(32)
        return cls(salt, cls._derive(password, salt))

    @staticmethod
    def _derive(password: str, salt: bytes):
        return hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, PBKDF2_ITERATIONS)

    def verify(self, password: str) -> bool:
        return len(password) <= 1024 and hmac.compare_digest(self.digest, self._derive(password, self.salt))


def credential_path() -> Path:
    if os.name == 'nt':
        root = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local')
    else:
        root = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share')
    return root / 'pxg-balance-model' / 'credentials.sqlite3'


def _prompt_password() -> str:
    while True:
        password = getpass('Новый пароль (от 12 символов): ')
        if not 12 <= len(password) <= 1024:
            print('Длина пароля должна быть от 12 до 1024 символов.')
        elif password != getpass('Повторите пароль: '):
            print('Пароли не совпали.')
        else:
            return password


def load_or_enroll(path: Path, prompt=_prompt_password) -> Credential:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        pass
    else:
        os.close(fd)
    with closing(sqlite3.connect(path, timeout=60)) as db:
        with db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS credential (id INTEGER PRIMARY KEY CHECK(id=1), '
                       'revision INTEGER NOT NULL, salt BLOB NOT NULL, digest BLOB NOT NULL)')
            row = db.execute('SELECT revision, salt, digest FROM credential WHERE id=1').fetchone()
            if row:
                revision, salt, digest = row
                if revision > PASSWORD_REVISION:
                    raise ValueError('Пароль настроен более новой версией программы. Обновите программу.')
                if revision == PASSWORD_REVISION:
                    return Credential(salt, digest)
                print('Это обновление сбрасывает пароль. Задайте новый.')
            else:
                print('Первый запуск. Задайте пароль для входа в балансовую модель.')
            credential = Credential.from_password(prompt())
            db.execute('INSERT OR REPLACE INTO credential VALUES (1, ?, ?, ?)',
                       (PASSWORD_REVISION, credential.salt, credential.digest))
            return credential
