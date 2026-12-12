from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.security import token_matches

logger = logging.getLogger(__name__)

router = APIRouter()

# The browser WebSocket API cannot set headers; this socket is consumed by
# trusted LAN tools, so the existing X-API-Key mechanism is reused as-is and
# the token never appears in the URL (and therefore never in access logs).
WS_UNAUTHORIZED = 1008


class ConnectionManager:
    def __init__(self) -> None:
        self.active: list[WebSocket] = []
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self.active.append(ws)

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            if ws in self.active:
                self.active.remove(ws)

    async def broadcast(self, payload: dict) -> None:
        dead: list[WebSocket] = []
        for ws in list(self.active):
            try:
                await ws.send_text(json.dumps(payload, ensure_ascii=False, default=str))
            except Exception:
                dead.append(ws)
        for ws in dead:
            await self.disconnect(ws)


manager = ConnectionManager()


async def _reject(ws: WebSocket) -> None:
    # ASGI delivers a close code only after the handshake is accepted; accept
    # first, then close with 1008 so clients see an explicit policy violation.
    await ws.accept()
    await ws.close(code=WS_UNAUTHORIZED, reason="Unauthorized")


@router.websocket("/ws/dashboard")
async def dashboard_socket(ws: WebSocket) -> None:
    if not token_matches(ws.headers.get("x-api-key")):
        await _reject(ws)
        return
    await manager.connect(ws)
    try:
        await ws.send_text(json.dumps({"type": "connected"}))
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        await manager.disconnect(ws)
    except Exception:
        await manager.disconnect(ws)
