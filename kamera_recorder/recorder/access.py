"""Wer darf was? Administratoren alles, freigegebene Benutzer nur zusehen."""
from __future__ import annotations

import asyncio
import logging
import os
import time

from aiohttp import web

from .ha import HAError, HomeAssistant

_LOG = logging.getLogger("access")
HEADER = "X-Remote-User-Id"  # setzt der Supervisor anhand der Anmeldung
MAX_AGE = 60  # so lange gelten geänderte Rechte höchstens weiter
MAX_STALE = 600  # Reserve, falls Home Assistant gerade nicht antwortet

# Alles, was hier nicht steht, ist nur für Administratoren
EVERYONE = {"/", "/static"}
VIEWER = {"/api/card", "/api/cameras/{id}/snapshot", "/api/cameras/{id}/live"}
CONTROL = "/api/cameras/{id}/control"  # nur mit der Einstellung „viewer_control“


class Access:
    def __init__(self, ha: HomeAssistant, settings) -> None:
        self.ha, self._settings = ha, settings
        self.users: dict[str, dict] = {}
        self._loaded = self._tried = float("-inf")
        self._lock = asyncio.Lock()

    async def _refresh(self, user_id: str) -> None:
        async with self._lock:
            now = time.monotonic()
            fresh = now - self._loaded < MAX_AGE
            if (fresh and user_id in self.users) or now - self._tried < 3:
                return
            self._tried = now
            try:
                self.users = {u["id"]: u for u in await self.ha.command("config/auth/list", wait=10)}
                self._loaded = time.monotonic()
            except HAError as err:
                _LOG.warning("Benutzer konnten nicht abgefragt werden: %s", err)

    @staticmethod
    def _is_admin(user: dict) -> bool:
        return bool(user.get("is_owner")) or "system-admin" in user.get("group_ids", [])

    async def role(self, request: web.Request) -> str:
        """admin, viewer oder none. Im Zweifel none."""
        ids = request.headers.getall(HEADER, [])
        if not ids and os.environ.get("DEV"):
            return "admin"
        if len(ids) != 1:  # doppelt = Versuch, eine fremde Kennung einzuschleusen
            return "none"
        await self._refresh(ids[0])
        user = self.users.get(ids[0])
        if (user is None or time.monotonic() - self._loaded > MAX_STALE
                or not user.get("is_active") or user.get("system_generated")):
            return "none"
        if self._is_admin(user):
            return "admin"
        return "viewer" if ids[0] in self._settings()["viewers"] else "none"

    async def check(self, request: web.Request) -> None:
        role = request["role"] = await self.role(request)
        if role == "admin":
            return
        resource = request.match_info.route.resource
        path = resource.canonical if resource else ""
        if role == "viewer" and path == CONTROL and request.method in ("GET", "POST"):
            settings = self._settings()
            if settings["viewer_control"] and request.match_info["id"] in settings["viewer_cameras"]:
                return
        if request.method in ("GET", "HEAD"):
            if path in EVERYONE:
                return
            if role == "viewer" and path in VIEWER:
                cam = request.match_info.get("id")
                if cam is None or cam in self._settings()["viewer_cameras"]:
                    return
        raise PermissionError("Für dich sind hier keine Kameras freigegeben" if role == "none"
                              else "Das dürfen nur Administratoren")

    async def candidates(self) -> list[dict]:
        """Benutzer ohne Adminrechte, die sich freigeben lassen."""
        self._loaded = self._tried = float("-inf")
        await self._refresh("")
        return sorted(({"id": u["id"], "name": u.get("name") or u.get("username") or "Ohne Namen"}
                       for u in self.users.values()
                       if u.get("is_active") and not u.get("system_generated") and not self._is_admin(u)),
                      key=lambda u: u["name"].lower())
