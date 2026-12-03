import base64
import io
import json
from urllib.error import HTTPError

import pytest
from atlas import balance_bridge
from atlas.contract import ParamError


def test_load_uses_password_and_keeps_only_required_values(monkeypatch):
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, _limit):
            return json.dumps({'schema_version': 1, 'rows': [{'date': '2025-01-02', 'gas_rate': 0.1, 'inner_pressure': 77, 'other': 'ignored'}]}).encode()
    def request(req, timeout):
        assert req.full_url == 'http://127.0.0.1:8771/api/v1/balance/current'
        assert base64.b64decode(req.get_header('Authorization').split()[1]).decode() == 'owner:пароль'
        assert timeout == 30
        return Response()
    monkeypatch.setattr(balance_bridge, 'urlopen', request)
    token, count = balance_bridge.load('пароль')
    assert count == 1
    assert balance_bridge.get(token) == [{'date': '2025-01-02', 'gas_rate': 0.1, 'pressure': 77}]


def test_wrong_password_is_explained(monkeypatch):
    def fail(*args, **kwargs):
        raise HTTPError('http://127.0.0.1:8771', 401, 'unauthorized', {}, io.BytesIO())
    monkeypatch.setattr(balance_bridge, 'urlopen', fail)
    with pytest.raises(ParamError, match='Неверный пароль'):
        balance_bridge.load('wrong')
