"""Weboberfläche und API, erreichbar nur über den Home-Assistant-Ingress."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path

from aiohttp import web

from . import card, ff
from .access import Access
from .camera import CameraWorker
from .daily import Daily, day_range
from .control import Controller, available
from .config import MEDIA, SHARE, Invalid, Store
from .ha import HAError, HomeAssistant
from .onvif import Onvif, OnvifError
from .sensors import Publisher, is_own
from .storage import Storage, StorageError

_LOG = logging.getLogger("web")
INGRESS = "172.30.32.2"
STATIC = Path(__file__).parent / "static"
ACCESS = web.AppKey("access", Access)


@web.middleware
async def guard(request: web.Request, handler):
    """Erst Herkunft und Rechte prüfen, dann die Anfrage bearbeiten."""
    if request.remote != INGRESS and not os.environ.get("DEV"):
        raise web.HTTPForbidden(text="Nur über Home Assistant erreichbar")
    try:
        await request.app[ACCESS].check(request)
    except PermissionError as err:
        return web.json_response({"error": str(err)}, status=403)
    try:
        resp = await handler(request)
        if request.path.startswith("/static/"):  # nach einem Update nie alte Skripte verwenden
            resp.headers["Cache-Control"] = "no-cache"
        return resp
    except (Invalid, OnvifError, StorageError, HAError, ff.FFError) as err:
        return web.json_response({"error": str(err)}, status=400)
    except json.JSONDecodeError:
        return web.json_response({"error": "Ungültige Anfrage"}, status=400)


class Server:
    def __init__(self) -> None:
        self.store = Store()
        self.ha = HomeAssistant()
        self.storage = Storage(self.store)
        self.workers: dict[str, CameraWorker] = {}
        self.publisher = Publisher(self.ha, self.workers, lambda: self.store.settings)
        self.daily = Daily(self.storage, self.workers, lambda: self.store.settings, self.store.cameras)
        self.access = Access(self.ha, lambda: self.store.settings)
        self.snapshots: dict[str, tuple[float, bytes]] = {}
        self.controllers: dict[str, Controller] = {}
        self.locks: dict[str, asyncio.Lock] = {}
        self.config_lock = asyncio.Lock()
        self.ha.on_change = self._state_changed

    def _state_changed(self, entity, old, new) -> None:
        for worker in self.workers.values():
            worker.on_state(entity, old, new)

    def _start(self, cam: dict) -> None:
        if cam["enabled"]:
            worker = CameraWorker(cam, self.ha, self.storage, lambda: self.store.settings, self.workers)
            self.workers[cam["id"]] = worker
            worker.start()

    async def _stop(self, cam_id: str) -> None:
        worker, control = self.workers.pop(cam_id, None), self.controllers.pop(cam_id, None)
        if control:
            await control.close()
        if worker:
            await worker.stop()

    async def lifespan(self, app: web.Application):
        await self.storage.check()
        tasks = [asyncio.create_task(self.ha.run()), asyncio.create_task(self.storage.run())]
        for _ in range(50):  # kurz auf Home Assistant warten, damit Zustände bekannt sind
            if self.ha.connected:
                break
            await asyncio.sleep(0.1)
        for cam in self.store.cameras.values():
            self._start(cam)
        tasks += [asyncio.create_task(self.publisher.run()), asyncio.create_task(self.daily.run())]
        tasks.append(asyncio.create_task(card.refresh(self.ha)))
        yield
        await asyncio.gather(*(c.close() for c in self.controllers.values()), return_exceptions=True)
        # Laufende Aufnahmen werden beim nächsten Start fertiggestellt
        await asyncio.gather(*(w.stop(finish=False) for w in self.workers.values()), self.publisher.close())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def app(self) -> web.Application:
        app = web.Application(middlewares=[guard], client_max_size=1 << 20)
        app[ACCESS] = self.access
        app.cleanup_ctx.append(self.lifespan)
        app.add_routes([
            web.get("/", self.index),
            web.get("/api/state", self.state),
            web.get("/api/card", self.card),
            web.post("/api/card/install", self.install_card),
            web.get("/api/options", self.options),
            web.put("/api/settings", self.put_settings),
            web.post("/api/test-notify", self.test_notify),
            web.get("/api/timeline", self.timeline),
            web.post("/api/summary", self.summary),
            web.post("/api/onvif", self.onvif),
            web.post("/api/cameras", self.put_camera),
            web.put("/api/cameras/{id}", self.put_camera),
            web.delete("/api/cameras/{id}", self.delete_camera),
            web.post("/api/cameras/{id}/record", self.record),
            web.get("/api/cameras/{id}/snapshot", self.snapshot),
            web.get("/api/cameras/{id}/live", self.live),
            web.get("/api/cameras/{id}/control", self.control_info),
            web.post("/api/cameras/{id}/control", self.control),
            web.get("/api/recordings", self.recordings),
            web.get("/api/recordings/{rec}/video", self.video),
            web.get("/api/recordings/{rec}/thumb", self.thumb),
            web.post("/api/recordings/{rec}/lock", self.lock),
            web.delete("/api/recordings/{rec}", self.delete_recording),
            web.static("/static", STATIC),
        ])
        return app

    async def index(self, request):
        page = "index.html" if request["role"] == "admin" else "viewer.html"
        return web.FileResponse(STATIC / page, headers={"Cache-Control": "no-cache"})

    # --- Zustand und Einstellungen -------------------------------------------------------
    async def state(self, _):
        pending = self.storage.db.execute("SELECT COUNT(*) FROM recordings WHERE pending=1").fetchone()[0]
        return web.json_response({
            "ha": self.ha.connected,
            "settings": self.store.settings,
            "storage": {"ok": self.storage.ok, "error": self.storage.error, "free": self.storage.free,
                        "total": self.storage.total, "pending": pending},
            "summary": {"busy": self.daily.busy, "error": self.daily.error},
            "cameras": [{**Store.public(c), "steerable": available(c), "status": self.workers[c["id"]].status()
                         if c["id"] in self.workers else None} for c in self.store.cameras.values()],
        })

    async def card(self, request):
        admin = request["role"] == "admin"
        allowed = self.store.cameras if admin else self.store.settings["viewer_cameras"]
        steer = admin or self.store.settings["viewer_control"]
        return web.json_response([{**self.workers[c].card(), "steerable": steer and available(self.store.cameras[c])}
                                  for c in self.store.cameras
                                  if c in self.workers and c in allowed],
                                 headers={"Cache-Control": "no-store"})

    async def install_card(self, _):
        return web.json_response(await card.install(self.ha))

    async def options(self, _):
        def entities(*domains):
            return sorted(({"id": e, "name": (s.get("attributes") or {}).get("friendly_name") or e,
                            "cls": (s.get("attributes") or {}).get("device_class") or ""}
                           for e, s in self.ha.states.items() if e.split(".")[0] in domains and not is_own(s)),
                          key=lambda x: x["name"].lower())

        def folders():
            found = []
            for base in (MEDIA, SHARE):
                if base.is_dir():
                    for p in sorted(base.iterdir()):
                        if p.name.startswith(".") or p.name == "kamera_recorder":
                            continue
                        mounted = os.path.ismount(p)
                        if mounted or p.is_dir():
                            found.append({"path": str(p), "mount": mounted})
            return sorted(found, key=lambda f: not f["mount"])

        try:
            storages = await self.storage.io(folders, timeout=10)
        except OSError:
            storages = []
        return web.json_response({
            "cameras": entities("camera"),
            "sensors": entities("binary_sensor", "event", "input_boolean"),
            "switches": entities("input_boolean", "switch", "binary_sensor", "schedule"),
            "alarms": entities("alarm_control_panel"),
            "users": await self.access.candidates(),
            "card": card.installed(),
            "notify": await self.ha.notify_services(),
            "storages": storages,
        })

    async def put_settings(self, request):
        new = await request.json()
        async with self.config_lock:
            before = self.storage.root
            old = dict(self.store.settings)
            self.store.update_settings(new)
            if self.storage.root != before:
                # Laufende Aufnahmen noch am alten Ort abschließen
                target, self.store.settings = self.store.settings, old
                try:
                    await asyncio.gather(*(self._stop(c) for c in list(self.workers)))
                finally:
                    self.store.settings = target
                self.storage.ok = False
                await self.storage.check()
                for cam in self.store.cameras.values():
                    self._start(cam)
            else:
                await self.storage.check()
        return web.json_response({"ok": True})

    async def test_notify(self, _):
        services = self.store.settings["notify_services"]
        if not services:
            raise Invalid("Es ist kein Handy ausgewählt")
        for service in services:
            await self.ha.notify(service, "Kamera-Recorder", "Die Benachrichtigung funktioniert.", {})
        return web.json_response({"ok": True})

    async def onvif(self, request):
        data = await request.json()
        host = str(data.get("host", "")).strip()
        try:
            port = int(data.get("port") or 80)
        except ValueError:
            raise Invalid("Der Port muss eine Zahl sein") from None
        if not host or not all(c.isalnum() or c in ".-_" for c in host):
            raise Invalid("Bitte die IP-Adresse der Kamera eingeben")
        async with Onvif(host, port, str(data.get("user", "")), str(data.get("password", ""))) as cam:
            streams = await cam.streams()
            try:
                ptz = bool(await cam.ptz())
            except OnvifError:
                ptz = False
        return web.json_response({"streams": streams, "ptz": ptz})

    # --- Kameras ---------------------------------------------------------------------------
    def _camera(self, request) -> dict:
        cam = self.store.cameras.get(request.match_info["id"])
        if cam is None:
            raise web.HTTPNotFound
        return cam

    async def put_camera(self, request):
        data = await request.json()
        async with self.config_lock:
            cam_id = self._camera(request)["id"] if "id" in request.match_info else None
            cam = self.store.put_camera(cam_id, data)
            await self._stop(cam["id"])
            self.snapshots.pop(cam["id"], None)
            self._start(cam)
        return web.json_response({"id": cam["id"]})

    async def delete_camera(self, request):
        async with self.config_lock:
            cam = self._camera(request)
            await self._stop(cam["id"])
            self.store.delete_camera(cam["id"])
        return web.json_response({"ok": True})

    async def record(self, request):
        worker = self.workers.get(self._camera(request)["id"])
        if worker is None:
            raise Invalid("Die Kamera ist ausgeschaltet")
        worker.record(bool((await request.json()).get("on")))
        return web.json_response({"ok": True})

    # --- Steuerung -------------------------------------------------------------------------
    def _controller(self, request) -> Controller:
        cam = self._camera(request)
        worker = self.workers.get(cam["id"])
        if worker is None:
            raise Invalid("Die Kamera ist ausgeschaltet")
        if not available(cam):
            raise Invalid("Für diese Kamera ist keine Steuerung eingerichtet")
        if cam["id"] not in self.controllers:
            self.controllers[cam["id"]] = Controller(cam, self.ha, worker.quiet)
        return self.controllers[cam["id"]]

    async def control_info(self, request):
        """Fehler landen auch im Protokoll, damit sich Probleme nachvollziehen lassen."""
        try:
            return await self._control_info(request)
        except (Invalid, OnvifError, HAError) as err:
            _LOG.warning("Steuerung von %s: %s", request.match_info["id"], err)
            raise

    async def control(self, request):
        try:
            return await self._control(request)
        except (Invalid, OnvifError, HAError) as err:
            _LOG.warning("Steuerung von %s: %s", request.match_info["id"], err)
            raise

    async def _control_info(self, request):
        info = await self._controller(request).info()
        if request["role"] != "admin":
            info["switches"] = [s for s in info["switches"] if s["id"] != "siren"]
        return web.json_response(info, headers={"Cache-Control": "no-store"})

    async def _control(self, request):
        data = await request.json()
        if not isinstance(data, dict):
            raise Invalid("Ungültige Anfrage")
        control = self._controller(request)
        action, value = data.get("action"), str(data.get("value", ""))
        if action == "move":
            await control.move(value)
        elif action == "stop":
            await control.stop()
        elif action == "preset":
            await control.preset(value)
        elif action == "switch":
            if value == "siren" and request["role"] != "admin":
                return web.json_response({"error": "Die Sirene dürfen nur Administratoren schalten"}, status=403)
            await control.switch(value, bool(data.get("on")))
        else:
            raise Invalid("Unbekannter Befehl")
        return web.json_response({"ok": True})

    async def snapshot(self, request):
        cam = self._camera(request)
        cam_id = cam["id"]
        worker = self.workers.get(cam_id)
        if worker is None:
            raise web.HTTPNotFound
        max_age = 60 if cam["on_demand"] and not worker.online else 2
        async with self.locks.setdefault(cam_id, asyncio.Lock()):
            when, image = self.snapshots.get(cam_id, (0, b""))
            if time.time() - when > max_age:
                image = await worker.snapshot()
                self.snapshots[cam_id] = (time.time(), image)
        return web.Response(body=image, content_type="image/jpeg", headers={"Cache-Control": "no-store"})

    async def live(self, request):
        """Livebild als MJPEG: läuft in jedem Browser, unabhängig vom Kamera-Codec."""
        cam = self._camera(request)
        worker = self.workers.get(cam["id"])
        if worker is None:
            raise web.HTTPNotFound
        source = ff.input_args(cam["sub_url"]) if cam["sub_url"] else await worker.source()
        headers = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
        if source:  # schneller Start: kurze Analyse genügt für ein Vorschaubild
            source = ["-analyzeduration", "1000000", *source]
        resp = web.StreamResponse(headers=headers)
        resp.content_type = "multipart/x-mixed-replace"
        resp.charset = None
        resp.headers["Content-Type"] = "multipart/x-mixed-replace; boundary=ffmpeg"
        if source is None:
            await resp.prepare(request)
            try:
                while True:
                    image = await self.ha.snapshot(cam["entity_id"])
                    # Browser zeigen ein Bild erst, wenn der nächste Trenner eintrifft
                    await resp.write(b"--ffmpeg\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n%s\r\n"
                                     % (len(image), image))
                    await asyncio.sleep(1)
            except (HAError, ConnectionError):
                return resp
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-loglevel", "quiet", "-nostdin", *source, "-map", "0:v:0", "-an",
            "-vf", "fps=8,scale='min(1280,iw)':-2", "-q:v", "6", "-f", "mpjpeg", "pipe:1",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE)
        try:
            await resp.prepare(request)
            while chunk := await proc.stdout.read(1 << 16):
                await resp.write(chunk)
        except ConnectionError:
            pass
        finally:
            await ff.terminate(proc)
        return resp

    @staticmethod
    def _day(value) -> str:
        try:
            return datetime.strptime(str(value), "%Y-%m-%d").strftime("%Y-%m-%d")
        except ValueError:
            raise Invalid("Ungültiges Datum") from None

    async def timeline(self, request):
        start, end = day_range(self._day(request.query.get("day")))
        return web.json_response({"start": start, "end": end, "items": self.storage.timeline(start, end)})

    async def summary(self, request):
        self.daily.request(self._day((await request.json()).get("day")))
        return web.json_response({"ok": True})

    # --- Aufnahmen ------------------------------------------------------------------------------
    async def recordings(self, request):
        q = request.query
        start = end = None
        try:
            if q.get("day"):
                start, end = day_range(self._day(q["day"]))
            offset = max(0, int(q.get("offset", 0)))
        except ValueError:
            raise Invalid("Ungültiger Filter") from None
        return web.json_response(self.storage.list(q.get("camera", ""), start, end, 48, offset, q.get("kind", "")))

    def _recording(self, request):
        try:
            row = self.storage.row(int(request.match_info["rec"]))
        except ValueError:
            row = None
        if row is None:
            raise web.HTTPNotFound
        return row

    async def video(self, request):
        row = self._recording(request)
        if row["status"] != "done":
            raise Invalid("Die Aufnahme ist noch nicht fertig")
        if not row["pending"] and not self.storage.ok:
            raise StorageError(self.storage.error)
        file = self.storage.file(row)
        if not await self.storage.io(file.is_file):
            raise web.HTTPNotFound
        headers = {}
        if "download" in request.query:
            headers["Content-Disposition"] = f'attachment; filename="{row["camera"]}_{file.name}"'
        return web.FileResponse(file, headers=headers)

    async def thumb(self, request):
        path = await self.storage.thumb(self._recording(request))
        if path is None:
            raise web.HTTPNotFound
        return web.FileResponse(path, headers={"Cache-Control": "max-age=60"})

    async def lock(self, request):
        row = self._recording(request)
        self.storage.update(row["id"], locked=int(bool((await request.json()).get("on"))))
        return web.json_response({"ok": True})

    async def delete_recording(self, request):
        row = self._recording(request)
        if row["locked"]:
            raise Invalid("Die Aufnahme ist geschützt")
        await self.storage.delete(row)
        return web.json_response({"ok": True})
