from __future__ import annotations

import asyncio
import os
import re

import uvicorn
from websockets import Subprotocol
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from csms.api import create_app
from csms.point import CentralSystemPoint
from csms.store import CsmsStore, utc_now


class CsmsService:
    def __init__(self, store: CsmsStore | None = None) -> None:
        self.store = store or CsmsStore()
        self.app = create_app(self.store)

    async def handle_connection(self, connection: ServerConnection) -> None:
        if connection.subprotocol != "ocpp1.6":
            await connection.close(code=1002, reason="OCPP 1.6 subprotocol required")
            return
        path = connection.request.path.split("?", 1)[0] if connection.request else ""
        charger_id = path.removeprefix("/")
        if re.fullmatch(r"CP-\d{2}", charger_id) is None:
            await connection.close(code=1008, reason="expected /CP-##")
            return
        point = CentralSystemPoint(charger_id, connection, self.store)
        try:
            await point.start()
        except asyncio.CancelledError:
            raise
        except (ConnectionClosed, ConnectionError):
            pass
        finally:
            if self.store.connections.get(charger_id) is point:
                self.store.connections.pop(charger_id, None)
                state = self.store.initial_state(charger_id)
                state["online"] = False
                state["last_seen"] = utc_now()

    async def run(self) -> None:
        ws_host = os.getenv("CSMS_WS_HOST", "0.0.0.0")
        ws_port = int(os.getenv("CSMS_WS_PORT", "9000"))
        http_host = os.getenv("CSMS_HTTP_HOST", "127.0.0.1")
        http_port = int(os.getenv("CSMS_HTTP_PORT", "8080"))
        config = uvicorn.Config(self.app, host=http_host, port=http_port, log_level="info")
        http_server = uvicorn.Server(config)
        async with serve(
            self.handle_connection,
            ws_host,
            ws_port,
            subprotocols=[Subprotocol("ocpp1.6")],
            max_size=1_000_000,
        ):
            await http_server.serve()


def main() -> None:
    asyncio.run(CsmsService().run())
