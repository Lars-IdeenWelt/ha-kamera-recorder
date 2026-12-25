"""Kamerasteuerung: schwenken, zoomen, Positionen, Licht und Sirene.

Drei Wege: direkt per ONVIF, über die Reolink- oder über die ONVIF-Integration
von Home Assistant.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from urllib.parse import unquote, urlsplit

from .config import Invalid
from .ha import HAError, HomeAssistant
from .onvif import Onvif, OnvifError

_LOG = logging.getLogger("control")
MOVES = {"left": (-1, 0, 0), "right": (1, 0, 0), "up": (0, 1, 0), "down": (0, -1, 0),
         "zoom_in": (0, 0, 1), "zoom_out": (0, 0, -1)}  # schwenken, neigen, zoomen
SPEED = 0.5
HOLD = 2.5  # ohne neues Lebenszeichen des Bedienenden wird angehalten
GUARD = "\nguard"  # Kennung der Wächterposition, kann kein Positionsname sein


class DirectOnvif:
    """IP-Kamera ohne Umweg über Home Assistant."""

    repeat = False

    def __init__(self, url: str, port: int) -> None:
        parts = urlsplit(url)
        self.client = Onvif(parts.hostname or "", port, unquote(parts.username or ""), unquote(parts.password or ""))

    async def info(self) -> dict:
        ptz = await self.client.ptz()
        if not ptz:
            return {"hint": "Die Kamera bietet über ONVIF keine Steuerung an.", "about": "Die ONVIF-Verbindung klappt."}
        try:
            presets = await self.client.presets()
        except OnvifError:  # manche Kameras kennen keine Positionen
            presets = []
        return {"move": ptz["move"], "zoom": ptz["zoom"], "presets": presets, "about": "Direkt über ONVIF."}

    async def start(self, move: str) -> None:
        pan, tilt, zoom = (v * SPEED for v in MOVES[move])
        await self.client.move(pan, tilt, zoom)

    async def stop(self) -> None:
        await self.client.stop()

    async def check(self) -> None:
        pass  # Fehler meldet die Kamera hier direkt

    async def preset(self, key: str) -> None:
        await self.client.goto(key)

    async def switch(self, key: str, on: bool) -> None:
        raise Invalid("Das kann diese Kamera nicht")

    async def close(self) -> None:
        await self.client.close()


CAMERA_KEYS = re.compile(r"^(.*?)(_sub\d\d)?_(?:autotrack_snapshots_main|autotrack_snapshots_sub|autotrack_main|"
                         r"autotrack_sub|snapshots_sub|snapshots|main|sub|ext)$")


class ViaHome:
    """Kamera, die in Home Assistant über Reolink oder ONVIF eingebunden ist."""

    SWITCHES = (("light", "floodlight", "Licht"), ("switch", "auto_tracking", "Verfolgen"), ("siren", "siren", "Sirene"))

    def __init__(self, ha: HomeAssistant, entity: str) -> None:
        self.ha, self.entity = ha, entity
        self.platform = ""
        self.found: dict[str, str] = {}  # Funktion -> Entität
        self.off: set[str] = set()  # in Home Assistant deaktivierte Funktionen
        self.repeat = False
        self.old = False  # ONVIF-Integration, die nach jedem Befehl selbst anhält
        self.ways: list[tuple[str, str]] = [(entity, "ContinuousMove")]  # ONVIF: Wege, die Kamera zu bewegen
        self.way = 0
        self.sent = 0.0  # seit wann ungeprüfte ONVIF-Befehle laufen

    async def _call(self, domain: str, service: str, entity: str, **data) -> None:
        await self.ha.command("call_service", domain=domain, service=service,
                              service_data={"entity_id": entity, **data}, wait=10)

    async def _load(self) -> None:
        entries = await self.ha.command("config/entity_registry/list")
        cam = next((e for e in entries if e["entity_id"] == self.entity), None)
        self.platform = (cam or {}).get("platform", "")
        self.found, self.off = {}, set()
        if self.platform == "onvif":
            # Ältere Versionen halten nach jedem Befehl von selbst an, dort wird er wiederholt
            version = (await self.ha.command("get_config")).get("version", "")
            nums = [int(n) for n in re.findall(r"\d+", version)[:2]]
            self.old = nums < [2026, 6]
            # Nicht jedes Profil einer Kamera kann steuern, darum auch die anderen kennen
            same = [e["entity_id"] for e in entries if e.get("platform") == "onvif" and not e.get("disabled_by")
                    and cam.get("device_id") and e.get("device_id") == cam["device_id"]
                    and e["entity_id"].startswith("camera.") and e["entity_id"] != self.entity]
            self.ways = [(e, mode) for mode in ("ContinuousMove", "RelativeMove") for e in (self.entity, *same)]
            self.way %= len(self.ways)
            self.repeat = self.old or self.ways[self.way][1] == "RelativeMove"
        if self.platform != "reolink" or not (m := CAMERA_KEYS.match(str(cam["unique_id"]))):
            return
        own = {(e["entity_id"].split(".")[0], e["unique_id"]): e for e in entries if e.get("platform") == "reolink"}
        # Nur Entitäten dieses Kanals: am Rekorder hängen auch andere Kameras
        names = [("button", k) for k in (*(f"ptz_{move}" for move in MOVES), "ptz_stop", "guard_go_to")]
        names += [("select", "ptz_preset"), ("number", "zoom"), *((d, k) for d, k, _ in self.SWITCHES)]
        # Bei mehreren Objektiven hängen die Tasten an einem Unterkanal: MAC_0_sub01_ptz_left
        prefixes = list(dict.fromkeys((m[1] + (m[2] or ""), m[1], *(f"{m[1]}_sub{n:02d}" for n in range(10)))))
        for domain, key in names:
            entries = [e for p in prefixes if (e := own.get((domain, f"{p}_{key}")))]
            if active := next((e for e in entries if not e.get("disabled_by")), None):
                self.found[key] = active["entity_id"]
            elif entries:
                self.off.add(key)

    async def info(self) -> dict:
        await self._load()
        if self.platform == "onvif":
            return {"move": True, "zoom": True, "presets": [],
                    "about": "Über die ONVIF-Integration von Home Assistant. Ob die Kamera sich bewegen kann, ist dort nicht "
                             "erkennbar. Reagiert sie nicht, steht der Grund in Home Assistant unter Einstellungen → System → Protokolle."}
        if self.platform != "reolink":
            return {"hint": "Steuern geht über Home Assistant nur bei Kameras der Integrationen Reolink und ONVIF.",
                    "about": f"{self.entity} gehört zur Integration „{self.platform}“." if self.platform
                    else f"{self.entity} wurde in Home Assistant nicht gefunden."}
        f = self.found
        usable = {k for k, e in f.items() if self.ha.state(e) not in (None, "unavailable")}
        attrs = (self.ha.states.get(f.get("ptz_preset", "")) or {}).get("attributes") or {}
        presets = [{"id": o, "name": o} for o in attrs.get("options", [])]
        if "guard_go_to" in usable:
            presets.append({"id": GUARD, "name": "Wächterposition"})
        out = {
            "move": bool({"ptz_left", "ptz_up"} & usable),
            "zoom": "ptz_zoom_in" in usable or "zoom" in usable,
            "presets": presets,
            "switches": [{"id": k, "name": name, "on": self.ha.state(f[k]) == "on"}
                         for _, k, name in self.SWITCHES if k in usable],
        }
        gone = sorted(set(f) - usable)
        if not out["zoom"] and "ptz_zoom_in" in self.off:
            out["hint"] = "Zum Zoomen in Home Assistant beim Gerät die Tasten „PTZ zoom in“ und „PTZ zoom out“ aktivieren."
        elif not any(out.values()):
            out["hint"] = "Für diese Kamera gibt es in Home Assistant keine Steuerung."
        out["about"] = " ".join(filter(None, (
            f"Über die Reolink-Integration. Nutzbar: {', '.join(sorted(usable)) or 'nichts'}.",
            f"In Home Assistant deaktiviert: {', '.join(sorted(self.off))}." if self.off else "",
            f"Gerade nicht verfügbar: {', '.join(gone)}." if gone else "")))
        return out

    async def start(self, move: str) -> None:
        if not self.platform:
            await self._load()
        if self.platform == "onvif":
            pan, tilt, zoom = MOVES[move]
            data = {"pan": "RIGHT" if pan > 0 else "LEFT"} if pan else {"tilt": "UP" if tilt > 0 else "DOWN"} if tilt \
                else {"zoom": "ZOOM_IN" if zoom > 0 else "ZOOM_OUT"}
            entity, mode = self.ways[self.way]
            self.sent = self.sent or time.time()
            if mode == "RelativeMove":
                await self._call("onvif", "ptz", entity, move_mode=mode, distance=0.1, speed=SPEED, **data)
            else:
                await self._call("onvif", "ptz", entity, move_mode=mode, distance=SPEED,
                                 continuous_duration=1 if self.old else 0, **data)
        elif entity := self.found.get(f"ptz_{move}"):
            await self._call("button", "press", entity)
        elif move.startswith("zoom") and (entity := self.found.get("zoom")):
            state = self.ha.states.get(entity) or {}
            attrs = state.get("attributes") or {}
            try:
                low, high, now = float(attrs["min"]), float(attrs["max"]), float(state["state"])
            except (KeyError, ValueError):
                raise Invalid("Der Zoom ist gerade nicht verfügbar") from None
            step = max(1, round((high - low) / 10)) * MOVES[move][2]
            await self._call("number", "set_value", entity, value=min(high, max(low, now + step)))
        else:
            raise Invalid("Das kann diese Kamera nicht")

    async def stop(self) -> None:
        if self.platform == "onvif":
            entity, mode = self.ways[self.way]
            if mode != "RelativeMove":  # feste Schritte enden von selbst
                await self._call("onvif", "ptz", entity, move_mode="Stop")
        elif entity := self.found.get("ptz_stop"):
            await self._call("button", "press", entity)

    async def check(self) -> None:
        """Die ONVIF-Integration meldet immer Erfolg; ob etwas schiefging, steht nur im Protokoll."""
        since, self.sent = self.sent, 0.0
        if not since:
            return
        try:
            log = await self.ha.command("system_log/list", wait=5)
        except HAError:
            return
        texts = [e["message"][-1] for e in log or [] if "onvif" in e["name"] and e["timestamp"] >= since and e["message"]
                 and re.search(r"PTZ|Move", e["message"][-1])]
        if not texts:
            return
        _LOG.warning("Home Assistant meldet: %s", " / ".join(texts))
        if not any("Move not supported" in t for t in texts):
            raise HAError(f"Home Assistant meldet: {texts[0]}")
        self.way = (self.way + 1) % len(self.ways)
        self.repeat = self.old or self.ways[self.way][1] == "RelativeMove"
        if self.way:
            raise HAError("So ließ sich die Kamera nicht bewegen. Bitte noch einmal drücken, die App versucht einen anderen Weg.")
        raise HAError("Die Kamera lässt sich über die ONVIF-Integration von Home Assistant nicht bewegen")

    async def preset(self, key: str) -> None:
        if not self.platform:
            await self._load()
        if key == GUARD and "guard_go_to" in self.found:
            await self._call("button", "press", self.found["guard_go_to"])
        elif "ptz_preset" in self.found:
            await self._call("select", "select_option", self.found["ptz_preset"], option=key)
        else:
            raise Invalid("Das kann diese Kamera nicht")

    async def switch(self, key: str, on: bool) -> None:
        if not self.platform:
            await self._load()
        domain = next((d for d, k, _ in self.SWITCHES if k == key), "")
        if not domain or key not in self.found:
            raise Invalid("Das kann diese Kamera nicht")
        await self._call(domain, "turn_on" if on else "turn_off", self.found[key])

    async def close(self) -> None:
        pass


def available(cam: dict) -> bool:
    return cam["ha_control"] if cam["type"] == "ha" else cam["control"] != "none"


class Controller:
    """Führt Befehle nacheinander aus und hält die Kamera sicher wieder an."""

    def __init__(self, cam: dict, ha: HomeAssistant, quiet=lambda seconds: None) -> None:
        if cam["type"] == "ha":
            self.backend = ViaHome(ha, cam["entity_id"])
        elif cam["control"] == "ha":
            self.backend = ViaHome(ha, cam["control_entity"])
        else:
            self.backend = DirectOnvif(cam["url"], cam["onvif_port"])
        self._name = cam["name"]
        self._quiet = quiet
        self._lock = asyncio.Lock()
        self._active = ""
        self._running = False  # hat die Kamera den Befehl angenommen?
        self._deadline = 0.0
        self._watch: asyncio.Task | None = None

    async def info(self) -> dict:
        return {"move": False, "zoom": False, "presets": [], "switches": [], "hint": "", "about": "", **await self.backend.info()}

    async def move(self, move: str) -> None:
        if move not in MOVES:
            raise Invalid("Unbekannte Richtung")
        async with self._lock:
            self._quiet(HOLD + 6)
            if self._active == move and self._running and not self.backend.repeat:
                self._deadline = time.monotonic() + HOLD
                return
            if self._active and self._active != move:
                await self._halt()
            if self._active != move:
                _LOG.info("%s: %s", self._name, move)
            # Vor dem Befehl merken: auch wenn die Antwort ausbleibt, kann die Kamera schon laufen
            self._active, self._running = move, False
            self._deadline = time.monotonic() + HOLD
            if self._watch is None or self._watch.done():
                self._watch = asyncio.create_task(self._guard())
            await self.backend.start(move)
            self._running = True
            self._deadline = time.monotonic() + HOLD

    async def _guard(self) -> None:
        while self._active:
            await asyncio.sleep(max(0.05, self._deadline - time.monotonic()))
            async with self._lock:
                if self._active and time.monotonic() >= self._deadline:
                    try:
                        await self._halt()
                    except (HAError, OnvifError) as err:
                        _LOG.warning("Kamera ließ sich nicht anhalten: %s", err)

    async def _halt(self) -> None:
        self._quiet(6)
        try:
            await self.backend.stop()
        except (HAError, OnvifError):
            await self.backend.stop()  # Anhalten ist wichtig: ein zweiter Versuch
        finally:
            self._active = ""

    async def stop(self) -> None:
        async with self._lock:
            if self._active:
                await self._halt()
        await self.backend.check()

    async def preset(self, key: str) -> None:
        async with self._lock:
            if self._active:
                await self._halt()
            self._quiet(15)
            _LOG.info("%s: Position %s", self._name, key.strip())
            await self.backend.preset(key)

    async def switch(self, key: str, on: bool) -> None:
        async with self._lock:
            self._quiet(5)
            _LOG.info("%s: %s %s", self._name, key, "an" if on else "aus")
            await self.backend.switch(key, on)

    async def close(self) -> None:
        try:
            async with self._lock:
                if self._active:
                    await self._halt()
        except (HAError, OnvifError) as err:
            _LOG.warning("Kamera ließ sich nicht anhalten: %s", err)
        if self._watch:
            self._watch.cancel()
        await self.backend.close()
