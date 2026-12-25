"""Verbindung zu Home Assistant (WebSocket + REST über den Supervisor)."""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Callable

import aiohttp

_LOG = logging.getLogger("ha")


class HAError(Exception):
    pass


class HomeAssistant:
    def __init__(self) -> None:
        self.api = os.environ.get("HA_API", "http://supervisor/core/api")
        self.ws_url = os.environ.get("HA_WS", "ws://supervisor/core/websocket")
        self.token = os.environ.get("SUPERVISOR_TOKEN", "")
        self.states: dict[str, dict] = {}
        self.connected = False
        self.sessions = 0  # zählt Verbindungen, um HA-Neustarts zu bemerken
        self.on_change: Callable[[str, dict | None, dict | None], None] = lambda *_: None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._id = 0
        self._pending: dict[int, asyncio.Future] = {}
        self.session: aiohttp.ClientSession | None = None

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    async def run(self) -> None:
        self.session = aiohttp.ClientSession()
        try:
            while True:
                try:
                    await self._connection()
                except (aiohttp.ClientError, HAError, TimeoutError, OSError, ValueError) as err:
                    _LOG.warning("Keine Verbindung zu Home Assistant: %s", err)
                finally:
                    self.connected = False
                    self._ws = None
                    for fut in self._pending.values():
                        if not fut.done():
                            fut.set_exception(HAError("Verbindung getrennt"))
                    self._pending.clear()
                await asyncio.sleep(5)
        finally:
            await self.session.close()

    async def _connection(self) -> None:
        async with self.session.ws_connect(self.ws_url, heartbeat=30, max_msg_size=0) as ws:
            await ws.receive_json(timeout=30)
            await ws.send_json({"type": "auth", "access_token": self.token})
            if (await ws.receive_json(timeout=30)).get("type") != "auth_ok":
                raise HAError("Anmeldung abgelehnt")
            self._ws = ws
            setup = asyncio.create_task(self._setup())
            try:
                async for msg in ws:
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        break
                    data = msg.json()
                    for item in data if isinstance(data, list) else [data]:
                        self._handle(item)
                    if setup.done() and setup.exception():
                        raise HAError(str(setup.exception()))
            finally:
                setup.cancel()

    async def _setup(self) -> None:
        await self.command("subscribe_events", event_type="state_changed")
        self.states = {s["entity_id"]: s for s in await self.command("get_states")}
        self.connected = True
        self.sessions += 1
        _LOG.info("Mit Home Assistant verbunden (%d Entitäten)", len(self.states))

    def _handle(self, msg: dict) -> None:
        if msg.get("type") == "result":
            fut = self._pending.pop(msg["id"], None)
            if fut and not fut.done():
                if msg.get("success"):
                    fut.set_result(msg.get("result"))
                else:
                    fut.set_exception(HAError(msg.get("error", {}).get("message", "Fehler")))
        elif msg.get("type") == "event":
            data = msg["event"].get("data", {})
            entity, new = data.get("entity_id"), data.get("new_state")
            if not entity:
                return
            if new is None:
                self.states.pop(entity, None)
            else:
                self.states[entity] = new
            try:
                self.on_change(entity, data.get("old_state"), new)
            except Exception:  # noqa: BLE001 - ein Fehler darf die Verbindung nicht beenden
                _LOG.exception("Fehler bei Zustandsänderung von %s", entity)

    async def command(self, kind: str, *, wait: float = 30, **data):
        if self._ws is None:
            raise HAError("Home Assistant ist nicht verbunden")
        self._id += 1
        msg_id = self._id
        fut = asyncio.get_running_loop().create_future()
        self._pending[msg_id] = fut
        try:
            await self._ws.send_json({"id": msg_id, "type": kind, **data})
            async with asyncio.timeout(wait):
                return await fut
        except (ConnectionError, TimeoutError) as err:
            raise HAError(f"Keine Antwort auf {kind}") from err
        finally:
            self._pending.pop(msg_id, None)

    def state(self, entity: str) -> str | None:
        return (self.states.get(entity) or {}).get("state")

    async def _rest(self, method: str, path: str, **kwargs) -> None:
        try:
            async with self.session.request(method, f"{self.api}/{path}", headers=self.headers,
                                            timeout=aiohttp.ClientTimeout(total=10), **kwargs) as resp:
                if resp.status >= 400 and not (method == "DELETE" and resp.status == 404):
                    raise HAError(f"HTTP {resp.status}")
        except (aiohttp.ClientError, TimeoutError) as err:
            raise HAError(str(err) or "Zeitüberschreitung") from err

    async def set_state(self, entity: str, state: str, attributes: dict) -> None:
        await self._rest("POST", f"states/{entity}", json={"state": state, "attributes": attributes})

    async def remove_state(self, entity: str) -> None:
        await self._rest("DELETE", f"states/{entity}")

    async def stream_url(self, entity: str) -> str:
        """HLS-Adresse einer Kamera anfordern (gilt nur, solange sie genutzt wird)."""
        path = (await self.command("camera/stream", entity_id=entity, wait=70))["url"]
        return self.api + path.removeprefix("/api")

    async def snapshot(self, entity: str) -> bytes:
        if self.session is None:
            raise HAError("Home Assistant ist nicht verbunden")
        try:
            async with self.session.get(
                f"{self.api}/camera_proxy/{entity}", headers=self.headers,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                body = await resp.read()
                if resp.status != 200:
                    raise HAError(f"Kamerabild nicht verfügbar (HTTP {resp.status})")
        except (aiohttp.ClientError, TimeoutError) as err:
            raise HAError(f"Kamerabild nicht verfügbar: {err or 'Zeitüberschreitung'}") from err
        if body[:2] != b"\xff\xd8":
            raise HAError("Die Kamera liefert kein JPEG-Bild")
        return body

    async def notify_services(self) -> list[str]:
        try:
            services = await self.command("get_services")
        except HAError:
            return []
        skip = {"notify", "send_message", "persistent_notification"}
        return sorted(set(services.get("notify", {})) - skip,
                      key=lambda s: (not s.startswith("mobile_app_"), s))

    async def notify(self, service: str, title: str, message: str, data: dict) -> None:
        await self.command("call_service", domain="notify", service=service,
                           service_data={"title": title, "message": message, "data": data})
