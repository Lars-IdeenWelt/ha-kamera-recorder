"""Kleiner ONVIF-Client: Stream-Adressen ermitteln und Kamera steuern."""
from __future__ import annotations

import base64
import hashlib
import os
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

import aiohttp

WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-"
MEDIA = "http://www.onvif.org/ver10/media/wsdl"
DEVICE = "http://www.onvif.org/ver10/device/wsdl"
PTZ = "http://www.onvif.org/ver20/ptz/wsdl"
SCHEMA = "http://www.onvif.org/ver10/schema"


class OnvifError(Exception):
    pass


def _tag(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _find(root: ET.Element, *path: str) -> ET.Element | None:
    """Ersten Nachfahren entlang der Namen suchen, ohne Namensräume."""
    for name in path:
        root = next((e for e in root.iter() if e is not root and _tag(e) == name), None)
        if root is None:
            return None
    return root


def _text(root: ET.Element, *path: str) -> str:
    el = _find(root, *path)
    return (el.text or "").strip() if el is not None else ""


class Onvif:
    def __init__(self, host: str, port: int, user: str, password: str) -> None:
        self.host, self.port, self.user, self.password = host, port, user, password
        self._offset = timedelta()
        self._session: aiohttp.ClientSession | None = None
        self._urls: dict[str, str] | None = None
        self._ptz: dict | None = None

    async def __aenter__(self) -> Onvif:
        return self

    async def __aexit__(self, *_) -> None:
        await self.close()

    async def close(self) -> None:
        if self._session:
            await self._session.close()
            self._session = None

    def _security(self) -> str:
        if not self.user:
            return ""
        nonce = os.urandom(16)
        created = (datetime.now(timezone.utc) + self._offset).strftime("%Y-%m-%dT%H:%M:%SZ")
        digest = base64.b64encode(
            hashlib.sha1(nonce + created.encode() + self.password.encode()).digest()).decode()
        return (
            f'<s:Header><Security s:mustUnderstand="1" xmlns="{WSSE}wssecurity-secext-1.0.xsd">'
            f"<UsernameToken><Username>{escape(self.user)}</Username>"
            f'<Password Type="{WSSE}username-token-profile-1.0#PasswordDigest">{digest}</Password>'
            f'<Nonce EncodingType="{WSSE}soap-message-security-1.0#Base64Binary">'
            f"{base64.b64encode(nonce).decode()}</Nonce>"
            f'<Created xmlns="{WSSE}wssecurity-utility-1.0.xsd">{created}</Created>'
            "</UsernameToken></Security></s:Header>")

    async def _call(self, url: str, body: str, auth: bool = True) -> ET.Element:
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
        xml = ('<?xml version="1.0" encoding="utf-8"?>'
               '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
               f'{self._security() if auth else ""}<s:Body>{body}</s:Body></s:Envelope>')
        try:
            async with self._session.post(url, data=xml.encode(), headers={
                    "Content-Type": "application/soap+xml; charset=utf-8"}) as resp:
                raw = await resp.read()
                status = resp.status
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise OnvifError(f"Kamera unter {self.host}:{self.port} nicht erreichbar") from err
        try:
            root = ET.fromstring(raw)
        except ET.ParseError as err:
            raise OnvifError("Benutzername oder Passwort falsch" if status == 401 else
                             f"Kein ONVIF-Dienst auf Port {self.port} (HTTP {status})") from err
        if _find(root, "Fault") is not None:
            self._urls = None  # beim nächsten Mal Uhrzeit und Adressen neu abfragen
            text = _text(root, "Fault", "Text") or _text(root, "Fault", "faultstring")
            if status == 401 or "auth" in ET.tostring(root, encoding="unicode").lower():
                text = "Benutzername oder Passwort falsch"
            raise OnvifError(text or "Die Kamera meldet einen ONVIF-Fehler")
        return root

    async def _service(self, name: str) -> str:
        """Adresse eines Dienstes, leer wenn die Kamera ihn nicht anbietet."""
        if self._urls is None:
            device = f"http://{self.host}:{self.port}/onvif/device_service"
            # Die Kamerauhr geht oft falsch; die Anmeldung braucht aber deren Zeit
            try:
                now = await self._call(device, f'<GetSystemDateAndTime xmlns="{DEVICE}"/>', auth=False)
                utc = _find(now, "UTCDateTime")
                if utc is not None:
                    parts = [int(_text(utc, k)) for k in ("Year", "Month", "Day", "Hour", "Minute", "Second")]
                    self._offset = datetime(*parts, tzinfo=timezone.utc) - datetime.now(timezone.utc)
            except ValueError:
                pass
            except OnvifError as err:
                if "nicht erreichbar" in str(err) or "Kein ONVIF" in str(err):
                    raise
            caps = await self._call(
                device, f'<GetCapabilities xmlns="{DEVICE}"><Category>All</Category></GetCapabilities>')
            urls = {}
            for kind in ("Media", "PTZ"):
                # Nur den Pfad übernehmen: manche Kameras melden eine falsche IP
                path = urlsplit(_text(caps, kind, "XAddr")).path
                if path or kind == "Media":
                    urls[kind] = f"http://{self.host}:{self.port}{path or '/onvif/media_service'}"
            self._urls = urls
        return self._urls.get(name, "")

    async def _profiles(self) -> list[ET.Element]:
        root = await self._call(await self._service("Media"), f'<GetProfiles xmlns="{MEDIA}"/>')
        return [e for e in root.iter() if _tag(e) == "Profiles"]

    async def streams(self) -> list[dict]:
        streams: dict[str, dict] = {}
        for prof in await self._profiles():
            encoder = _find(prof, "VideoEncoderConfiguration")
            if encoder is None:
                continue
            uri = _text(await self._call(
                await self._service("Media"),
                f'<GetStreamUri xmlns="{MEDIA}"><StreamSetup>'
                f'<Stream xmlns="{SCHEMA}">RTP-Unicast</Stream>'
                f'<Transport xmlns="{SCHEMA}"><Protocol>RTSP</Protocol></Transport>'
                f'</StreamSetup><ProfileToken>{escape(prof.get("token", ""))}</ProfileToken></GetStreamUri>',
            ), "Uri")
            if not uri.startswith("rtsp"):
                continue
            parts = urlsplit(uri)
            login = f"{quote(self.user, safe='')}:{quote(self.password, safe='')}@" if self.user else ""
            tail = parts.path + (f"?{parts.query}" if parts.query else "")
            url = f"{parts.scheme}://{login}{self.host}:{parts.port or 554}{tail}"
            streams[url] = {
                "url": url, "name": _text(prof, "Name") or prof.get("token", ""),
                "width": int(_text(encoder, "Width") or 0),
                "height": int(_text(encoder, "Height") or 0),
                "codec": _text(encoder, "Encoding"),
            }
        if not streams:
            raise OnvifError("Die Kamera hat keine Streams gemeldet")
        return sorted(streams.values(), key=lambda s: -s["width"] * s["height"])

    # --- Steuerung --------------------------------------------------------------------------
    async def ptz(self) -> dict | None:
        """Was lässt sich bewegen? None, wenn die Kamera keine Steuerung anbietet."""
        if self._ptz is None and await self._service("PTZ"):
            for prof in await self._profiles():
                conf = _find(prof, "PTZConfiguration")
                if conf is None:
                    continue
                move = _find(conf, "DefaultContinuousPanTiltVelocitySpace") is not None
                zoom = _find(conf, "DefaultContinuousZoomVelocitySpace") is not None
                if not move and not zoom:  # keine Angabe: beides anbieten
                    move = zoom = True
                self._ptz = {"token": prof.get("token", ""), "move": move, "zoom": zoom}
                break
        return self._ptz

    async def _ptz_call(self, action: str, body: str = "") -> ET.Element:
        ptz = await self.ptz()
        if not ptz:
            raise OnvifError("Die Kamera bietet über ONVIF keine Steuerung an")
        return await self._call(await self._service("PTZ"),
                                f'<{action} xmlns="{PTZ}"><ProfileToken>{escape(ptz["token"])}</ProfileToken>'
                                f"{body}</{action}>")

    async def move(self, pan: float, tilt: float, zoom: float) -> None:
        part = f'<Zoom xmlns="{SCHEMA}" x="{zoom}"/>' if zoom else f'<PanTilt xmlns="{SCHEMA}" x="{pan}" y="{tilt}"/>'
        await self._ptz_call("ContinuousMove", f"<Velocity>{part}</Velocity>")

    async def stop(self) -> None:
        await self._ptz_call("Stop", "<PanTilt>true</PanTilt><Zoom>true</Zoom>")

    async def presets(self) -> list[dict]:
        root = await self._ptz_call("GetPresets")
        return [{"id": e.get("token", ""), "name": _text(e, "Name") or f"Position {e.get('token', '')}"}
                for e in root.iter() if _tag(e) == "Preset" and e.get("token")]

    async def goto(self, token: str) -> None:
        await self._ptz_call("GotoPreset", f"<PresetToken>{escape(token)}</PresetToken>")


async def find_streams(host: str, port: int, user: str, password: str) -> list[dict]:
    async with Onvif(host, port, user, password) as cam:
        return await cam.streams()
