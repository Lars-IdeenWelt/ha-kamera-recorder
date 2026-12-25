"""Meldet Bewegung, Objekte und Aufnahmen als Sensoren an Home Assistant."""
from __future__ import annotations

import asyncio
import logging
import time

from .ha import HAError, HomeAssistant

_LOG = logging.getLogger("sensors")
HOLD = 10  # Sekunden, die ein Sensor nach der letzten Erkennung an bleibt
SOURCE = "Kamera-Recorder"
OBJECTS = {"person": ("person", "Person", "mdi:walk"), "vehicle": ("fahrzeug", "Fahrzeug", "mdi:car"),
           "animal": ("tier", "Tier", "mdi:paw")}


def is_own(state: dict) -> bool:
    return (state.get("attributes") or {}).get("source") == SOURCE


def wanted(worker, now: float) -> dict[str, tuple[str, dict]]:
    """Alle Sensoren einer Kamera: Entität -> (Zustand, Attribute)."""
    cfg, base = worker.cfg, f"binary_sensor.kamera_{worker.cfg['id']}"
    out = {}

    def add(key: str, label: str, on: bool, **attrs) -> None:
        out[f"{base}_{key}"] = ("on" if on else "off", {
            "friendly_name": f"{cfg['name']} {label}", "source": SOURCE, **attrs})

    if worker.detector:
        add("bewegung", "Bewegung", now - worker.last_motion < HOLD, device_class="motion")
        for name in cfg["objects"]:
            key, label, icon = OBJECTS[name]
            add(key, label, now - worker.seen_objects.get(name, 0) < HOLD, icon=icon)
    add("aufnahme", "Aufnahme", worker.recording, icon="mdi:record-rec")
    return out


class Publisher:
    def __init__(self, ha: HomeAssistant, workers: dict, settings) -> None:
        self.ha, self.workers, self._settings = ha, workers, settings
        self.sent: dict[str, tuple[str, dict]] = {}
        self._session = -1

    async def run(self) -> None:
        while True:
            await asyncio.sleep(0.5)
            if not self.ha.connected:
                continue
            if self._session != self.ha.sessions:  # HA vergisst die Sensoren beim Neustart
                self._session = self.ha.sessions
                self.sent.clear()
            try:
                await self._update()
            except HAError as err:
                _LOG.warning("Sensoren konnten nicht gemeldet werden: %s", err)
                await asyncio.sleep(10)

    async def _update(self) -> None:
        now, want = time.time(), {}
        if self._settings()["publish_sensors"]:
            for worker in list(self.workers.values()):
                want.update(wanted(worker, now))
        # Auch Reste früherer Läufe entfernen, z. B. von gelöschten Kameras
        stale = {e for e, s in self.ha.states.items() if is_own(s)} | set(self.sent)
        for entity in stale - set(want):
            await self.ha.remove_state(entity)
            self.sent.pop(entity, None)
            self.ha.states.pop(entity, None)
        for entity, value in want.items():
            if self.sent.get(entity) != value:
                await self.ha.set_state(entity, *value)
                self.sent[entity] = value

    async def close(self) -> None:
        """Beim Beenden als nicht verfügbar melden, statt einen alten Stand stehen zu lassen."""
        try:
            async with asyncio.timeout(1):
                await asyncio.gather(*(self.ha.set_state(e, "unavailable", a) for e, (_, a) in self.sent.items()),
                                     return_exceptions=True)
        except TimeoutError:
            pass
