import json

import pytest
from starlette.websockets import WebSocketDisconnect


def _close_code(client, headers):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws/dashboard", headers=headers) as ws:
            ws.receive_text()
    return exc.value.code


def test_dashboard_ws_rejects_missing_key(client):
    assert _close_code(client, {"X-API-Key": ""}) == 1008


def test_dashboard_ws_rejects_wrong_key(client):
    assert _close_code(client, {"X-API-Key": "wrong-key"}) == 1008


def test_dashboard_ws_accepts_valid_key(client):
    with client.websocket_connect(
        "/ws/dashboard", headers={"X-API-Key": "test-secret-key"}
    ) as ws:
        assert json.loads(ws.receive_text()) == {"type": "connected"}
