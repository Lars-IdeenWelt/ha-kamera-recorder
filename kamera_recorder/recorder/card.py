"""Installiert die Dashboard-Karte in Home Assistant und hält sie aktuell."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import socket
from pathlib import Path

from .ha import HAError, HomeAssistant

_LOG = logging.getLogger("card")
SOURCE = Path(__file__).parent / "static" / "card.js"
CONFIG = Path(os.environ.get("HA_CONFIG_DIR", "/homeassistant"))
NAME = "kamera-recorder-card.js"
URL = f"/local/{NAME}"


def _target() -> Path:
    return CONFIG / "www" / NAME


def installed() -> bool:
    return _target().is_file()


def _content() -> str:
    return SOURCE.read_text().replace("__SLUG__", socket.gethostname().replace("-", "_"))


async def install(ha: HomeAssistant) -> dict:
    """Datei ablegen und als Ressource eintragen. Rückgabe steuert die Hinweise in der Oberfläche."""
    if not CONFIG.is_dir():
        raise HAError("Der Konfigurationsordner von Home Assistant ist nicht erreichbar")
    content, target = _content(), _target()
    # HA liefert /local nur aus, wenn der Ordner schon beim Start vorhanden war
    restart = not target.parent.is_dir()
    try:
        target.parent.mkdir(exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(content)
        os.replace(tmp, target)
    except OSError as err:
        raise HAError(f"Die Karte konnte nicht gespeichert werden: {err.strerror}") from err
    url = f"{URL}?v={hashlib.sha256(content.encode()).hexdigest()[:8]}"
    try:
        current = next((r for r in await ha.command("lovelace/resources") if r["url"].split("?")[0] == URL), None)
        if current is None:
            await ha.command("lovelace/resources/create", res_type="module", url=url)
        elif current["url"] != url:
            await ha.command("lovelace/resources/update", resource_id=current["id"], url=url)
        manual = ""
    except (HAError, KeyError) as err:  # Ressourcen werden in YAML verwaltet
        _LOG.warning("Ressource nicht eingetragen: %s", err)
        manual = URL
    _LOG.info("Dashboard-Karte installiert")
    return {"restart": restart, "manual": manual}


async def refresh(ha: HomeAssistant) -> None:
    """Nach einem App-Update die bereits installierte Karte erneuern."""
    while not ha.connected:
        await asyncio.sleep(5)
    try:
        if installed() and _target().read_text() != _content():
            await install(ha)
    except (OSError, HAError) as err:
        _LOG.warning("Karte konnte nicht aktualisiert werden: %s", err)
