"""Kleiner ONVIF-Client: ermittelt die Stream-Adressen einer IP-Kamera."""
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


async def find_streams(host: str, port: int, user: str, password: str) -> list[dict]:
    offset = timedelta()

    def security() -> str:
        if not user:
            return ""
        nonce = os.urandom(16)
        created = (datetime.now(timezone.utc) + offset).strftime("%Y-%m-%dT%H:%M:%SZ")
        digest = base64.b64encode(
            hashlib.sha1(nonce + created.encode() + password.encode()).digest()).decode()
        return (
            f'<s:Header><Security s:mustUnderstand="1" xmlns="{WSSE}wssecurity-secext-1.0.xsd">'
            f"<UsernameToken><Username>{escape(user)}</Username>"
            f'<Password Type="{WSSE}username-token-profile-1.0#PasswordDigest">{digest}</Password>'
            f'<Nonce EncodingType="{WSSE}soap-message-security-1.0#Base64Binary">'
            f"{base64.b64encode(nonce).decode()}</Nonce>"
            f'<Created xmlns="{WSSE}wssecurity-utility-1.0.xsd">{created}</Created>'
            "</UsernameToken></Security></s:Header>")

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:

        async def call(url: str, body: str, auth: bool = True) -> ET.Element:
            xml = ('<?xml version="1.0" encoding="utf-8"?>'
                   '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
                   f'{security() if auth else ""}<s:Body>{body}</s:Body></s:Envelope>')
            try:
                async with session.post(url, data=xml.encode(), headers={
                        "Content-Type": "application/soap+xml; charset=utf-8"}) as resp:
                    raw = await resp.read()
                    status = resp.status
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                raise OnvifError(f"Kamera unter {host}:{port} nicht erreichbar") from err
            try:
                root = ET.fromstring(raw)
            except ET.ParseError as err:
                raise OnvifError("Benutzername oder Passwort falsch" if status == 401 else
                                 f"Kein ONVIF-Dienst auf Port {port} (HTTP {status})") from err
            if _find(root, "Fault") is not None:
                text = _text(root, "Fault", "Text") or _text(root, "Fault", "faultstring")
                if status == 401 or "auth" in ET.tostring(root, encoding="unicode").lower():
                    text = "Benutzername oder Passwort falsch"
                raise OnvifError(text or "Die Kamera meldet einen ONVIF-Fehler")
            return root

        device = f"http://{host}:{port}/onvif/device_service"
        # Die Kamerauhr geht oft falsch; die Anmeldung braucht aber deren Zeit
        try:
            now = await call(device, f'<GetSystemDateAndTime xmlns="{DEVICE}"/>', auth=False)
            utc = _find(now, "UTCDateTime")
            if utc is not None:
                parts = [int(_text(utc, k)) for k in ("Year", "Month", "Day", "Hour", "Minute", "Second")]
                offset = datetime(*parts, tzinfo=timezone.utc) - datetime.now(timezone.utc)
        except ValueError:
            pass
        except OnvifError as err:
            if "nicht erreichbar" in str(err) or "Kein ONVIF" in str(err):
                raise

        caps = await call(device, f'<GetCapabilities xmlns="{DEVICE}"><Category>Media</Category></GetCapabilities>')
        # Nur den Pfad übernehmen: manche Kameras melden eine falsche IP
        path = urlsplit(_text(caps, "Media", "XAddr")).path or "/onvif/media_service"
        media = f"http://{host}:{port}{path}"

        streams: dict[str, dict] = {}
        profiles = await call(media, f'<GetProfiles xmlns="{MEDIA}"/>')
        for prof in (e for e in profiles.iter() if _tag(e) == "Profiles"):
            encoder = _find(prof, "VideoEncoderConfiguration")
            if encoder is None:
                continue
            uri = _text(await call(
                media,
                f'<GetStreamUri xmlns="{MEDIA}"><StreamSetup>'
                '<Stream xmlns="http://www.onvif.org/ver10/schema">RTP-Unicast</Stream>'
                '<Transport xmlns="http://www.onvif.org/ver10/schema"><Protocol>RTSP</Protocol></Transport>'
                f'</StreamSetup><ProfileToken>{escape(prof.get("token", ""))}</ProfileToken></GetStreamUri>',
            ), "Uri")
            if not uri.startswith("rtsp"):
                continue
            parts = urlsplit(uri)
            login = f"{quote(user, safe='')}:{quote(password, safe='')}@" if user else ""
            tail = parts.path + (f"?{parts.query}" if parts.query else "")
            url = f"{parts.scheme}://{login}{host}:{parts.port or 554}{tail}"
            streams[url] = {
                "url": url, "name": _text(prof, "Name") or prof.get("token", ""),
                "width": int(_text(encoder, "Width") or 0),
                "height": int(_text(encoder, "Height") or 0),
                "codec": _text(encoder, "Encoding"),
            }
    if not streams:
        raise OnvifError("Die Kamera hat keine Streams gemeldet")
    return sorted(streams.values(), key=lambda s: -s["width"] * s["height"])
