import pytest
from atlas.balance_model import access
from atlas.contract import ParamError


def test_first_enrollment_and_existing_password(tmp_path, monkeypatch):
    monkeypatch.setattr(access, 'credential_path', lambda: tmp_path / 'credentials.sqlite3')
    with pytest.raises(ParamError, match='повторите'):
        access.unlock('long-password-123')
    token = access.unlock('long-password-123', 'long-password-123')
    assert access.allowed(token)
    with pytest.raises(ParamError, match='Неверный пароль'):
        access.unlock('different-password')
    assert access.allowed(access.unlock('long-password-123'))
    assert not access.allowed('unknown')
