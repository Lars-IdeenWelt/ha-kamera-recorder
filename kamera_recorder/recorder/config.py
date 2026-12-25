"""Einstellungen laden, prüfen und speichern."""
from __future__ import annotations

import json
import os
import re
import unicodedata
from pathlib import Path

DATA = Path(os.environ.get("DATA_DIR", "/data"))
BUFFER = Path(os.environ.get("BUFFER_DIR", "/tmp/buffer"))
MEDIA = Path(os.environ.get("MEDIA_DIR", "/media"))
SHARE = Path(os.environ.get("SHARE_DIR", "/share"))

SUMMARY_ID = "tagesrueckblick"  # Ordner der Tagesrückblicke, als Kamera-Kürzel gesperrt
OBJECTS = ("person", "vehicle", "animal")
GRID_W, GRID_H = 32, 18  # Raster für ausgeblendete Bildbereiche

SETTINGS = {
    "enabled": True,
    "storage_path": "",
    "folder": "Kamera-Aufnahmen",
    "allow_local": False,
    "retention_days": 14,
    "max_gb": 0,
    "min_free_gb": 5,
    "pending_gb": 2,
    "notify_services": [],
    "notify_cooldown": 60,
    "publish_sensors": True,
    "summary": True,
    "viewers": [],  # Benutzer ohne Adminrechte, die zusehen dürfen
    "viewer_cameras": [],  # und zwar nur bei diesen Kameras
    "viewer_control": False,  # und dürfen sie auch bewegen
}

CAMERA = {
    "name": "",
    "type": "rtsp",  # rtsp | ha
    "entity_id": "",
    "ha_mode": "auto",  # auto | stream | snapshot
    "url": "",
    "sub_url": "",
    "control": "none",  # none | onvif | ha, nur für type=rtsp
    "control_entity": "",  # Kamera in Home Assistant, über die gesteuert wird
    "onvif_port": 80,
    "ha_control": True,  # für type=ha
    "enabled": True,
    "on_demand": False,
    "audio": True,
    "continuous": False,
    "motion": True,
    "sensitivity": 5,
    "mask": [],
    "objects": [],  # leer = jede Bewegung
    "sensors": [],
    "linked": [],  # diese Kameras mit aufnehmen
    "timelapse": False,
    "pre": 5,
    "post": 15,
    "max_clip": 300,
    "arm": "always",  # always | away | alarm | entity
    "arm_entity": "",
    "schedule": False,
    "days": [0, 1, 2, 3, 4, 5, 6],
    "from": "22:00",
    "to": "06:00",
    "notify": True,
}

LIMITS = {
    "retention_days": (0, 3650), "max_gb": (0, 100000), "min_free_gb": (0, 100000),
    "pending_gb": (0, 1000), "notify_cooldown": (0, 86400),
    "sensitivity": (1, 10), "pre": (0, 30), "post": (3, 300), "max_clip": (30, 1800), "onvif_port": (1, 65535),
}
CHOICES = {
    "type": ("rtsp", "ha"),
    "control": ("none", "onvif", "ha"),
    "ha_mode": ("auto", "stream", "snapshot"),
    "arm": ("always", "away", "alarm", "entity"),
}
ENTITY = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")
STREAM_URL = re.compile(r"^(rtsps?|https?)://[^\s]+$", re.I)
PASSWORD = re.compile(r"^(\w+://[^:/@]+):(.*)@([^@]*)$")


class Invalid(ValueError):
    """Eingabe des Benutzers ist ungültig; der Text wird angezeigt."""


def mask_url(url: str) -> str:
    return PASSWORD.sub(r"\1:***@\3", url)


def _unmask(url: str, old: str) -> str:
    new, prev = PASSWORD.match(url), PASSWORD.match(old or "")
    if new and new[2] == "***" and prev:
        return f"{new[1]}:{prev[2]}@{new[3]}"
    return url


def slugify(text: str) -> str:
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.lower().replace(a, b)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_") or "kamera"


def _merge(defaults: dict, current: dict, new: dict) -> dict:
    """Nur bekannte Felder mit passendem Typ übernehmen."""
    out = {**defaults, **{k: v for k, v in current.items() if k in defaults}}
    for key, value in new.items():
        if key not in defaults:
            continue
        want = type(defaults[key])
        if want is int:
            try:
                value = int(value)
            except (TypeError, ValueError):
                raise Invalid(f"„{key}“ muss eine Zahl sein") from None
        elif not isinstance(value, want):
            raise Invalid(f"„{key}“ hat ein ungültiges Format")
        if key in LIMITS:
            low, high = LIMITS[key]
            if not low <= value <= high:
                raise Invalid(f"„{key}“ muss zwischen {low} und {high} liegen")
        if key in CHOICES and value not in CHOICES[key]:
            raise Invalid(f"„{key}“ ist ungültig")
        out[key] = value.strip() if isinstance(value, str) else value
    return out


class Store:
    def __init__(self, path: Path = DATA / "config.json") -> None:
        self.path = path
        raw = json.loads(path.read_text()) if path.exists() else {}
        self.settings = _merge(SETTINGS, raw.get("settings", {}), {})
        self.cameras = {
            c["id"]: {**_merge(CAMERA, c, {}), "id": c["id"]}
            for c in raw.get("cameras", [])
        }

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w") as fh:
            os.chmod(tmp, 0o600)  # enthält Kamera-Passwörter
            json.dump({"settings": self.settings, "cameras": list(self.cameras.values())},
                      fh, indent=1, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path)

    def update_settings(self, new: dict) -> None:
        out = _merge(SETTINGS, self.settings, new)
        if out["storage_path"]:
            path = Path(os.path.normpath(out["storage_path"]))
            if not any(path == base or base in path.parents for base in (MEDIA, SHARE)):
                raise Invalid("Der Speicherort muss unter /media oder /share liegen")
            out["storage_path"] = str(path)
        if not out["folder"] or out["folder"].startswith(".") or re.search(r'[/\\:*?"<>|]', out["folder"]):
            raise Invalid("Der Ordnername ist ungültig")
        if not all(isinstance(s, str) and re.fullmatch(r"[a-z0-9_]+", s) for s in out["notify_services"]):
            raise Invalid("Ungültiger Benachrichtigungsdienst")
        if not all(isinstance(u, str) and re.fullmatch(r"[0-9a-zA-Z_-]{1,64}", u) for u in out["viewers"]):
            raise Invalid("Ungültiger Benutzer")
        out["viewer_cameras"] = [c for c in out["viewer_cameras"] if c in self.cameras]
        self.settings = out
        self.save()

    def put_camera(self, cam_id: str | None, new: dict) -> dict:
        old = self.cameras.get(cam_id, {}) if cam_id else {}
        new = dict(new)
        for key in ("url", "sub_url"):
            if isinstance(new.get(key), str):
                new[key] = _unmask(new[key].strip(), old.get(key, ""))
        cam = _merge(CAMERA, old, new)
        if not cam["name"]:
            raise Invalid("Bitte einen Namen eingeben")
        if cam["type"] == "ha":
            if not ENTITY.match(cam["entity_id"]) or not cam["entity_id"].startswith("camera."):
                raise Invalid("Bitte eine Kamera aus Home Assistant auswählen")
        elif not STREAM_URL.match(cam["url"]):
            raise Invalid("Die Stream-Adresse muss mit rtsp:// oder http:// beginnen")
        if cam["type"] == "rtsp" and cam["control"] == "ha" and not (
                ENTITY.match(cam["control_entity"]) and cam["control_entity"].startswith("camera.")):
            raise Invalid("Bitte die Kamera auswählen, über die gesteuert wird")
        if cam["sub_url"] and not STREAM_URL.match(cam["sub_url"]):
            raise Invalid("Die Adresse des Nebenstreams ist ungültig")
        if not all(isinstance(s, str) and ENTITY.match(s) for s in cam["sensors"]):
            raise Invalid("Ungültiger Bewegungsmelder")
        if not all(o in OBJECTS for o in cam["objects"]):
            raise Invalid("Ungültige Objektart")
        cam["linked"] = [c for c in cam["linked"] if c in self.cameras and c != cam_id]
        if cam["arm"] in ("alarm", "entity") and not ENTITY.match(cam["arm_entity"]):
            raise Invalid("Bitte die Entität zum Scharfschalten auswählen")
        if not all(re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", cam[k]) for k in ("from", "to")):
            raise Invalid("Bitte gültige Uhrzeiten eingeben")
        if not all(type(d) is int and 0 <= d <= 6 for d in cam["days"]):
            raise Invalid("Ungültige Wochentage")
        if not all(type(c) is int and 0 <= c < GRID_W * GRID_H for c in cam["mask"]):
            raise Invalid("Ungültige Bildbereiche")
        if len(set(cam["mask"])) == GRID_W * GRID_H and cam["motion"]:
            raise Invalid("Es ist das ganze Bild ausgeblendet")
        if cam["on_demand"]:  # ohne Dauerverbindung gibt es kein Bild zum Auswerten
            cam["motion"] = cam["continuous"] = cam["timelapse"] = False
        if not cam_id:
            base = cam_id = slugify(cam["name"])
            n = 2
            while cam_id in self.cameras or cam_id == SUMMARY_ID:
                cam_id, n = f"{base}_{n}", n + 1
        cam["id"] = cam_id
        self.cameras[cam_id] = cam
        self.save()
        return cam

    def delete_camera(self, cam_id: str) -> None:
        self.cameras.pop(cam_id, None)
        # Eine spätere Kamera mit gleichem Namen darf die Freigabe nicht erben
        self.settings["viewer_cameras"] = [c for c in self.settings["viewer_cameras"] if c != cam_id]
        for cam in self.cameras.values():
            if cam_id in cam["linked"]:
                cam["linked"].remove(cam_id)
        self.save()

    @staticmethod
    def public(cam: dict) -> dict:
        return {**cam, "url": mask_url(cam["url"]), "sub_url": mask_url(cam["sub_url"])}
