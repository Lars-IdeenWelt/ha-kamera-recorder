"""Schnelle Tests ohne Kamera: python -m unittest discover tests"""
import asyncio
import base64
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree as ET

TMP = Path(tempfile.mkdtemp())
for name in ("DATA", "BUFFER", "MEDIA", "SHARE"):
    os.environ[f"{name}_DIR"] = str(TMP / name.lower())
    (TMP / name.lower()).mkdir()
sys.path.insert(0, str(Path(__file__).parent.parent / "kamera_recorder"))

import numpy as np  # noqa: E402
from aiohttp import web  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from recorder import card, config, control, ff, motion, objects, storage  # noqa: E402
from recorder import web as web_module  # noqa: E402
from recorder.web import Server  # noqa: E402
from recorder.camera import CameraWorker, in_schedule  # noqa: E402
from recorder.ha import HAError  # noqa: E402
from recorder.onvif import OnvifError, find_streams  # noqa: E402

rng = np.random.default_rng(1)


def frame(level=100, box=None, noise=4):
    img = np.full((motion.HEIGHT, motion.WIDTH), level, float) + rng.normal(0, noise, (motion.HEIGHT, motion.WIDTH))
    if box:
        x, y, w, h = box
        img[y:y + h, x:x + w] += 70
    return img.clip(0, 255).astype(np.uint8).tobytes()


class Motion(unittest.TestCase):
    def detector(self, sens=5, mask=()):
        d = motion.MotionDetector(sens, list(mask))
        for _ in range(20):
            self.assertFalse(d.feed(frame()))
        return d

    def test_noise_is_ignored(self):
        d = self.detector(10)
        self.assertFalse(any(d.feed(frame()) for _ in range(100)))

    def test_moving_object(self):
        d = self.detector()
        self.assertTrue(any(d.feed(frame(box=(40 + 8 * i, 60, 30, 60))) for i in range(5)))

    def test_masked_area(self):
        mask = [r * 32 + c for r in range(18) for c in range(16)]
        d = self.detector(mask=mask)
        self.assertFalse(any(d.feed(frame(box=(10 + 8 * i, 60, 30, 60))) for i in range(8)))
        self.assertTrue(any(d.feed(frame(box=(200 + 8 * i, 60, 30, 60))) for i in range(5)))

    def test_light_switch(self):
        d = self.detector()
        self.assertFalse(any(d.feed(frame(180)) for _ in range(30)))


class Config(unittest.TestCase):
    def setUp(self):
        (config.DATA / "config.json").unlink(missing_ok=True)
        self.store = config.Store()

    def test_password_stays_hidden_and_kept(self):
        url = "rtsp://admin:p@ss:w@10.0.0.5:554/s?x=1"
        cam = self.store.put_camera(None, {"name": "Tür", "url": url})
        public = self.store.public(cam)
        self.assertEqual(public["url"], "rtsp://admin:***@10.0.0.5:554/s?x=1")
        self.assertEqual(self.store.put_camera(cam["id"], public)["url"], url)
        self.assertNotIn("p@ss", ff.redact(f"Fehler {url}"))

    def test_rejects(self):
        for bad in ({"url": "file:///etc/passwd"}, {"url": "-f x"}, {"type": "ha", "entity_id": "light.x"},
                    {"url": "rtsp://x/", "mask": [9999]}, {"url": "rtsp://x/", "post": 0},
                    {"url": "rtsp://x/", "arm": "alarm"}):
            with self.assertRaises(config.Invalid, msg=bad):
                self.store.put_camera(None, {"name": "x", **bad})
        for path in ("/etc", str(config.MEDIA) + "/../data"):
            with self.assertRaises(config.Invalid):
                self.store.update_settings({"storage_path": path})

    def test_unique_ids_and_reload(self):
        a = self.store.put_camera(None, {"name": "Garage", "url": "rtsp://x/"})
        b = self.store.put_camera(None, {"name": "Garage", "url": "rtsp://x/"})
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual(config.Store().cameras, self.store.cameras)


class Schedule(unittest.TestCase):
    def test_over_midnight(self):
        cfg = {"from": "22:00", "to": "06:00", "days": [4]}  # Freitag
        self.assertTrue(in_schedule(cfg, datetime(2026, 12, 25, 23)))
        self.assertTrue(in_schedule(cfg, datetime(2026, 12, 26, 5)))
        self.assertFalse(in_schedule(cfg, datetime(2026, 12, 25, 5)))
        self.assertFalse(in_schedule(cfg, datetime(2026, 12, 26, 23)))


class Arming(unittest.TestCase):
    def worker(self, states, **cfg):
        ha = mock.Mock(connected=True)
        ha.state = states.get
        return CameraWorker({**config.CAMERA, "id": "x", **cfg}, ha, None, lambda: {"enabled": True})

    def test_modes(self):
        for states, cfg, want in (
            ({"zone.home": "0"}, {"arm": "away"}, True), ({"zone.home": "2"}, {"arm": "away"}, False),
            ({"a.b": "armed_away"}, {"arm": "alarm", "arm_entity": "a.b"}, True),
            ({"a.b": "disarmed"}, {"arm": "alarm", "arm_entity": "a.b"}, False),
            ({"a.b": "off"}, {"arm": "entity", "arm_entity": "a.b"}, False),
            ({}, {"arm": "entity", "arm_entity": "a.b"}, True),
        ):
            self.assertEqual(self.worker(states, **cfg).armed(), want, (states, cfg))

    def test_sensor_respects_arming_but_manual_does_not(self):
        w = self.worker({"zone.home": "1", "binary_sensor.m": "on"}, arm="away", sensors=["binary_sensor.m"])
        self.assertEqual(w._trigger(time.time()), "")
        w.record(True)
        self.assertEqual(w._trigger(time.time()), "manual")


    def test_linked_cameras_do_not_chain(self):
        peers = {}
        for name, linked in (("a", ["b"]), ("b", ["c"]), ("c", ["a"])):
            peers[name] = self.worker({}, linked=linked)
            peers[name].cfg["id"], peers[name].peers = name, peers
        now = time.time()
        peers["a"].last_pulse = peers["a"].own_trigger = now
        self.assertEqual([peers[n]._trigger(now) for n in "abc"], ["sensor", "linked", ""])

    def test_object_filter(self):
        w = self.worker({}, objects=["person"])
        now = w.last_motion = time.time()
        self.assertEqual(w._trigger(now), "")
        w.seen_objects["person"] = now
        self.assertEqual(w._trigger(now), "motion")
        with mock.patch.object(objects, "error", "Modell fehlt"):
            w.seen_objects.clear()
            self.assertEqual(w._trigger(now), "motion")  # Rückfall auf reine Bewegung


class Objects(unittest.TestCase):
    def test_parked_car_beside_motion_is_ignored(self):
        car = (0.6, 0.5, 0.9, 0.8)
        self.assertFalse(objects.overlaps(car, (0.1, 0.1, 0.3, 0.6)))
        self.assertTrue(objects.overlaps(car, (0.7, 0.6, 0.8, 0.7)))

    def test_crop_stays_inside(self):
        for box in ((0, 0, .02, .02), (.98, .98, 1, 1), (0, 0, 1, 1), (.4, .4, .6, .6)):
            x, y, side = objects.crop_for(box, 1920, 1080)
            self.assertTrue(x >= 0 and y >= 0 and x + side <= 1920 and y + side <= 1080, box)


class AccessRights(unittest.IsolatedAsyncioTestCase):
    USERS = [{"id": "chef", "is_owner": True, "is_active": True, "group_ids": []},
             {"id": "admin", "is_active": True, "group_ids": ["system-admin"]},
             {"id": "tablet", "name": "Tablet", "is_active": True, "group_ids": ["system-users"]},
             {"id": "gast", "name": "Gast", "is_active": True, "group_ids": ["system-users"]},
             {"id": "alt", "is_active": False, "group_ids": ["system-admin"]},
             {"id": "sys", "is_active": True, "system_generated": True, "group_ids": ["system-admin"]}]

    async def asyncSetUp(self):
        (config.DATA / "config.json").unlink(missing_ok=True)
        self.server = Server()
        for name in ("Garten", "Bad"):
            self.server.store.put_camera(None, {"name": name, "url": "rtsp://127.0.0.1:1/x", "enabled": False})
        self.server.store.update_settings({"viewers": ["tablet"], "viewer_cameras": ["garten"]})
        self.server.workers.update({c: mock.Mock(card=lambda c=c: {"id": c}) for c in ("garten", "bad")})
        self.server.ha.command = mock.AsyncMock(return_value=self.USERS)
        self.app = self.server.app()
        self.app.cleanup_ctx.clear()
        patch = mock.patch.object(web_module, "INGRESS", "127.0.0.1")
        patch.start()
        self.addCleanup(patch.stop)
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self.server.storage.db.close()

    async def get(self, path, *ids, method="GET"):
        resp = await self.client.request(method, path, headers=[("X-Remote-User-Id", i) for i in ids], json={} if method != "GET" else None)
        return resp.status, await resp.text()

    async def test_every_route_is_closed_by_default(self):
        open_for_viewer = {("GET", p) for p in ("/", "/static", "/api/card", "/api/cameras/{id}/snapshot", "/api/cameras/{id}/live")}
        checked = 0
        for route in self.app.router.routes():
            path = route.resource.canonical
            if route.method == "HEAD":
                continue
            url = path.replace("{id}", "garten").replace("{rec}", "1")
            for user in ("gast", "alt", "sys", "fremd", "tablet"):
                if (route.method, path) in open_for_viewer and (user == "tablet" or path in ("/", "/static")):
                    continue
                status, _ = await self.get(url, user, method=route.method)
                self.assertEqual(status, 403, (route.method, path, user))
                checked += 1
        self.assertGreater(checked, 80)

    async def test_viewer_sees_only_shared_cameras(self):
        self.assertEqual(json.loads((await self.get("/api/card", "tablet"))[1]), [{"id": "garten", "steerable": False}])
        self.assertEqual(len(json.loads((await self.get("/api/card", "admin"))[1])), 2)
        for path in ("snapshot", "live"):
            self.assertEqual((await self.get(f"/api/cameras/bad/{path}", "tablet"))[0], 403)
        self.assertIn("viewer.js", (await self.get("/", "tablet"))[1])
        self.assertIn("app.js", (await self.get("/", "chef"))[1])

    async def test_steering_needs_extra_permission(self):
        self.server.store.put_camera("garten", {"control": "onvif"})
        fake = mock.AsyncMock()
        fake.info.return_value = {"switches": [{"id": "siren"}, {"id": "floodlight"}]}
        self.server.controllers.update({"garten": fake, "bad": fake})

        async def post(cam, user, **body):
            r = await self.client.post(f"/api/cameras/{cam}/control", headers={"X-Remote-User-Id": user}, json=body)
            return r.status
        self.assertEqual(await post("garten", "tablet", action="stop"), 403)
        self.assertFalse(json.loads((await self.get("/api/card", "tablet"))[1])[0]["steerable"])
        self.server.store.update_settings({"viewer_control": True})
        self.assertTrue(json.loads((await self.get("/api/card", "tablet"))[1])[0]["steerable"])
        self.assertEqual(await post("garten", "tablet", action="move", value="left"), 200)
        self.assertEqual(await post("garten", "tablet", action="switch", value="siren", on=True), 403)
        self.assertEqual(await post("garten", "admin", action="switch", value="siren", on=True), 200)
        self.assertEqual(await post("bad", "tablet", action="stop"), 403)
        self.assertEqual(await post("garten", "gast", action="stop"), 403)
        self.assertEqual(await post("garten", "admin", action="quatsch"), 400)
        info = json.loads((await self.get("/api/cameras/garten/control", "tablet"))[1])
        self.assertEqual([x["id"] for x in info["switches"]], ["floodlight"])

    async def test_missing_or_duplicate_identity_is_refused(self):
        for ids in ((), ("tablet", "admin"), ("admin", "admin")):
            self.assertEqual((await self.get("/api/state", *ids))[0], 403)

    async def test_fails_closed_without_home_assistant(self):
        self.server.ha.command.side_effect = HAError("weg")
        self.assertEqual((await self.get("/api/state", "admin"))[0], 403)

    async def test_revoked_admin_loses_access(self):
        self.server.workers.clear()
        self.assertEqual((await self.get("/api/state", "admin"))[0], 200)
        self.server.ha.command.return_value = [{**u, "group_ids": ["system-users"]} for u in self.USERS]
        self.server.access._loaded -= 61
        self.server.access._tried -= 61
        self.assertEqual((await self.get("/api/state", "admin"))[0], 403)

    async def test_candidates_and_removed_camera(self):
        self.assertEqual([u["id"] for u in await self.server.access.candidates()], ["gast", "tablet"])
        self.server.store.delete_camera("garten")
        self.assertEqual(self.server.store.settings["viewer_cameras"], [])


class Steering(unittest.IsolatedAsyncioTestCase):
    CAM = {**config.CAMERA, "id": "c", "name": "C"}

    def home(self, entries, states, version="2026.12.1"):
        ha = mock.Mock(states={k: {"state": v[0], "attributes": v[1]} for k, v in states.items()})
        ha.state = lambda e: (ha.states.get(e) or {}).get("state")
        self.calls = []

        async def command(kind, wait=30, **data):
            if kind == "config/entity_registry/list":
                return entries
            if kind == "get_config":
                return {"version": version}
            if kind == "system_log/list":
                return []
            entity = data["service_data"].pop("entity_id")
            self.calls.append((data["service"], entity, data["service_data"]))
        ha.command = command
        return ha

    @staticmethod
    def entry(entity, uid, platform="reolink", off=None):
        return {"entity_id": entity, "unique_id": uid, "platform": platform, "disabled_by": off}

    def reolink(self, zoom_off=False):
        e, keys = self.entry, ("left", "right", "up", "down", "stop")
        entries = [e("camera.hof", "MAC_0_sub"), e("camera.tor", "MAC_1_main"),
                   *(e(f"button.hof_{k}", f"MAC_0_ptz_{k}") for k in keys),
                   e("button.hof_zoom_in", "MAC_0_ptz_zoom_in", off="integration"),
                   e("button.tor_left", "MAC_1_ptz_left"), e("light.tor", "MAC_1_floodlight"),
                   e("select.hof", "MAC_0_ptz_preset"), e("light.hof", "MAC_0_floodlight"), e("siren.hof", "MAC_0_siren")]
        if not zoom_off:
            entries.append(e("number.hof_zoom", "MAC_0_zoom"))
        states = {e["entity_id"]: ("unknown", {}) for e in entries}
        states.update({"select.hof": ("Tor", {"options": ["Tor", "Weg"]}), "light.hof": ("on", {}),
                       "number.hof_zoom": ("30", {"min": 0, "max": 32}), "siren.hof": ("unavailable", {})})
        return self.home(entries, states)

    async def test_reolink_uses_only_own_channel(self):
        c = control.Controller({**self.CAM, "type": "ha", "entity_id": "camera.hof"}, self.reolink())
        info = await c.info()
        self.assertTrue(info["move"] and info["zoom"])
        self.assertEqual([p["name"] for p in info["presets"]], ["Tor", "Weg"])
        self.assertEqual(info["switches"], [{"id": "floodlight", "name": "Licht", "on": True}])
        await c.move("left")
        await c.move("left")  # Lebenszeichen, kein zweiter Befehl
        await c.stop()
        await c.move("zoom_in")
        await c.preset("Weg")
        await c.switch("floodlight", False)
        self.assertEqual([x[:2] for x in self.calls], [
            ("press", "button.hof_left"), ("press", "button.hof_stop"), ("set_value", "number.hof_zoom"),
            ("press", "button.hof_stop"), ("select_option", "select.hof"), ("turn_off", "light.hof")])
        self.assertEqual(self.calls[2][2], {"value": 32})
        await c.close()

    async def test_reolink_lens_on_subchannel(self):
        e = self.entry
        ha = self.home([e("camera.d", "MAC_0_main"), e("button.d_left", "MAC_0_sub01_ptz_left"),
                        e("button.d_aus", "MAC_0_ptz_right", off="user"), e("button.d_right", "MAC_0_sub01_ptz_right"),
                        e("button.weg", "MAC_0_sub01_ptz_up")],
                       {"button.d_left": ("unknown", {}), "button.d_right": ("unknown", {}), "button.weg": ("unavailable", {})})
        c = control.Controller({**self.CAM, "type": "ha", "entity_id": "camera.d"}, ha)
        info = await c.info()
        self.assertTrue(info["move"])
        self.assertIn("nicht verfügbar: ptz_up", info["about"])
        await c.move("right")
        self.assertEqual(self.calls[0][1], "button.d_right")
        await c.close()

    async def test_reolink_hints(self):
        c = control.Controller({**self.CAM, "type": "ha", "entity_id": "camera.hof"}, self.reolink(zoom_off=True))
        self.assertIn("zoom in", (await c.info())["hint"])
        c = control.Controller({**self.CAM, "type": "ha", "entity_id": "camera.x"},
                               self.home([self.entry("camera.x", "1", "ring")], {}))
        info = await c.info()
        self.assertFalse(info["move"])
        self.assertIn("Reolink", info["hint"])

    async def test_onvif_integration_old_and_new(self):
        for version, sent, duration in (("2026.12.0", 1, 0), ("2025.12.0", 2, 1)):
            ha = self.home([self.entry("camera.o", "x#1", "onvif")], {}, version)
            c = control.Controller({**self.CAM, "control": "ha", "control_entity": "camera.o"}, ha)
            await c.info()
            await c.move("up")
            await c.move("up")
            await c.stop()
            self.assertEqual(len(self.calls), sent + 1)
            self.assertEqual(self.calls[0][2]["tilt"], "UP")
            self.assertEqual(self.calls[0][2]["continuous_duration"], duration)
            self.assertEqual(self.calls[-1][2], {"move_mode": "Stop"})
            await c.close()

    async def test_onvif_integration_tries_other_ways(self):
        cam = lambda n: {**self.entry(f"camera.{n}", f"x#{n}", "onvif"), "device_id": "d"}  # noqa: E731
        ha, log = self.home([cam("a"), cam("b")], {}), []
        plain = ha.command

        async def command(kind, **data):
            if kind == "system_log/list":
                return log
            return await plain(kind, **data)
        ha.command = command
        c = control.Controller({**self.CAM, "type": "ha", "entity_id": "camera.a"}, ha)
        await c.info()
        bad = {"name": "homeassistant.components.onvif", "timestamp": 1.0, "message": ["ContinuousMove not supported on device 'x'"]}
        log.append(bad)
        await c.move("left")
        await c.stop()  # alte Meldung zählt nicht
        for entity, mode in (("camera.a", "ContinuousMove"), ("camera.b", "ContinuousMove"), ("camera.a", "RelativeMove")):
            self.calls.clear()
            await c.move("left")
            bad["timestamp"] = control.time.time() + 1
            with self.assertRaises(HAError):
                await c.stop()
            bad["timestamp"] = 1.0
            self.assertEqual((self.calls[0][1], self.calls[0][2]["move_mode"]), (entity, mode))
        self.assertEqual(len(self.calls), 1)  # feste Schritte werden nicht abgebrochen
        await c.info()
        self.assertEqual(c.backend.ways[c.backend.way], ("camera.b", "RelativeMove"))
        await c.close()

    async def test_refused_move_is_retried_while_held(self):
        c = control.Controller(self.CAM, None)
        c.backend = mock.AsyncMock(repeat=False)
        c.backend.start.side_effect = [OnvifError("nein"), None]
        with self.assertRaises(OnvifError):
            await c.move("left")
        await c.move("left")
        await c.move("left")
        self.assertEqual(c.backend.start.await_count, 2)
        await c.close()
        c.backend.stop.assert_awaited_once()

    async def test_watchdog_stops_and_retries(self):
        c, quiet = control.Controller(self.CAM, None, lambda s: quiet.append(s)), []
        c.backend = mock.AsyncMock(repeat=False)
        c.backend.stop.side_effect = [OnvifError("weg"), None]
        with mock.patch.object(control, "HOLD", 0.2):
            await c.move("left")
            await asyncio.sleep(0.1)
            c.backend.stop.assert_not_awaited()
            await asyncio.sleep(0.4)
        self.assertEqual(c.backend.stop.await_count, 2)
        self.assertTrue(quiet)

    async def test_lost_answer_still_stops(self):
        c = control.Controller(self.CAM, None)
        c.backend = mock.AsyncMock(repeat=False)
        c.backend.start.side_effect = OnvifError("keine Antwort")
        with self.assertRaises(OnvifError):
            await c.move("left")
        await c.close()
        c.backend.stop.assert_awaited_once()

    async def test_direct_onvif(self):
        seen, ns = [], 'xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:t="http://www.onvif.org/ver10/schema"'

        async def handle(request):
            root = ET.fromstring(await request.text())
            cmd = list(root)[-1][0]
            name = cmd.tag.split("}")[1]
            port = request.url.port
            inner = {
                "GetCapabilities": f"<t:Media><t:XAddr>http://1.1.1.1:{port}/onvif/media</t:XAddr></t:Media>"
                                   "<t:PTZ><t:XAddr>http://1.1.1.1/onvif/ptz</t:XAddr></t:PTZ>",
                "GetProfiles": '<t:Profiles token="fest"/><t:Profiles token="p&amp;1"><t:PTZConfiguration>'
                               "<t:DefaultContinuousPanTiltVelocitySpace>x</t:DefaultContinuousPanTiltVelocitySpace>"
                               "</t:PTZConfiguration></t:Profiles>",
                "GetPresets": '<t:Preset token="1"><t:Name>Tor</t:Name></t:Preset><t:Preset token="2"/>',
            }.get(name, "")
            if request.path == "/onvif/ptz":
                vec = [e.attrib for e in cmd.iter() if e.attrib]
                seen.append((name, cmd[0].text, vec or [e.text for e in cmd[1:]]))
            return web.Response(text=f"<s:Envelope {ns}><s:Body>{inner}</s:Body></s:Envelope>")

        app = web.Application()
        app.router.add_post("/onvif/{x}", handle)
        async with TestServer(app) as srv:
            c = control.Controller({**self.CAM, "control": "onvif", "onvif_port": srv.port,
                                    "url": "rtsp://a:b%40c@127.0.0.1:554/x"}, None)
            self.assertEqual(c.backend.client.password, "b@c")
            info = await c.info()
            self.assertEqual((info["move"], info["zoom"]), (True, False))
            self.assertEqual(info["presets"], [{"id": "1", "name": "Tor"}, {"id": "2", "name": "Position 2"}])
            await c.move("left")
            await c.move("zoom_in")
            await c.stop()
            await c.preset("2")
            await c.close()
        self.assertEqual(seen[1:], [
            ("ContinuousMove", "p&1", [{"x": "-0.5", "y": "0.0"}]), ("Stop", "p&1", ["true", "true"]),
            ("ContinuousMove", "p&1", [{"x": "0.5"}]), ("Stop", "p&1", ["true", "true"]),
            ("GotoPreset", "p&1", ["2"])])

    def test_config(self):
        store = config.Store(Path(tempfile.mkdtemp()) / "c.json")
        base = {"name": "x", "url": "rtsp://1.1.1.1/x"}
        for bad in ({"control": "ha"}, {"control": "ha", "control_entity": "light.x"}, {"control": "x"}, {"onvif_port": 0}):
            with self.assertRaises(config.Invalid):
                store.put_camera(None, {**base, **bad})
        self.assertFalse(control.available(store.put_camera(None, base)))
        self.assertTrue(control.available(store.put_camera(None, {**base, "control": "onvif", "onvif_port": 8000})))

    def test_detector_relearns_after_steering(self):
        d = motion.MotionDetector(5, [])
        frame = lambda v: bytes([v]) * motion.FRAME_BYTES  # noqa: E731
        for _ in range(15):
            d.feed(frame(50))
        d.reset()
        half = bytes([200]) * (motion.FRAME_BYTES // 2) + bytes([20]) * (motion.FRAME_BYTES // 2)
        self.assertFalse(any(d.feed(half) for _ in range(30)))


class DashboardCard(unittest.IsolatedAsyncioTestCase):
    async def test_install_and_update(self):
        resources = []

        async def command(kind, **data):
            if kind == "lovelace/resources":
                return resources
            if kind.endswith("create"):
                resources.append({"id": "1", "type": data["res_type"], "url": data["url"]})
            else:
                resources[0]["url"] = data["url"]

        ha = mock.Mock(connected=True, command=command)
        with mock.patch.object(card, "CONFIG", Path(tempfile.mkdtemp())):
            self.assertEqual(await card.install(ha), {"restart": True, "manual": ""})
            self.assertEqual((await card.install(ha))["restart"], False)
            self.assertEqual(len(resources), 1)
            url = resources[0]["url"]
            self.assertNotIn("__SLUG__", card._target().read_text())
            card._target().write_text("alt")
            resources[0]["url"] = card.URL + "?v=alt"
            await card.refresh(ha)
            self.assertEqual([r["url"] for r in resources], [url])

            async def fail(*_, **__):
                raise HAError("unknown command")

            ha.command = fail
            self.assertEqual((await card.install(ha))["manual"], card.URL)


class Onvif(unittest.IsolatedAsyncioTestCase):
    async def test_find_streams(self):
        ns = 'xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:t="urn:t"'

        def profile(token, w, h):
            return (f'<t:Profiles token="{token}"><t:Name>{token}</t:Name><t:VideoEncoderConfiguration><t:Encoding>H264'
                    f'</t:Encoding><t:Resolution><t:Width>{w}</t:Width><t:Height>{h}</t:Height></t:Resolution>'
                    '</t:VideoEncoderConfiguration></t:Profiles>')

        async def handle(request):
            body = await request.text()
            if "GetSystemDateAndTime" in body:  # Kamerauhr steht auf 2020
                inner = ("<t:UTCDateTime><t:Time><t:Hour>1</t:Hour><t:Minute>2</t:Minute><t:Second>3</t:Second></t:Time>"
                         "<t:Date><t:Year>2020</t:Year><t:Month>1</t:Month><t:Day>1</t:Day></t:Date></t:UTCDateTime>")
            else:
                nonce, created, digest = (re.search(f"<{k}[^>]*>([^<]*)<", body)[1] for k in ("Nonce", "Created", "Password"))
                good = base64.b64encode(hashlib.sha1(base64.b64decode(nonce) + created.encode() + b"p@ss").digest()).decode()
                if digest != good or not created.startswith("2020-01-01T01:02"):
                    return web.Response(status=400, text=f"<s:Envelope {ns}><s:Fault><t:Value>NotAuthorized</t:Value></s:Fault></s:Envelope>")
                if "GetCapabilities" in body:
                    inner = "<t:Media><t:XAddr>http://192.168.99.99/onvif/media</t:XAddr></t:Media>"
                elif "GetProfiles" in body:
                    inner = profile("sub", 640, 360) + profile("main", 2560, 1440)
                else:
                    token = re.search("ProfileToken>(.*?)<", body)[1]
                    inner = f"<t:Uri>rtsp://192.168.99.99:554/{token}?a=1&amp;b=2</t:Uri>"
            return web.Response(text=f"<s:Envelope {ns}><s:Body>{inner}</s:Body></s:Envelope>")

        app = web.Application()
        app.router.add_post("/onvif/{x}", handle)
        async with TestServer(app) as srv:
            found = await find_streams("127.0.0.1", srv.port, "admin", "p@ss")
            self.assertEqual([s["url"] for s in found], ["rtsp://admin:p%40ss@127.0.0.1:554/main?a=1&b=2",
                                                         "rtsp://admin:p%40ss@127.0.0.1:554/sub?a=1&b=2"])
            with self.assertRaisesRegex(OnvifError, "Passwort falsch"):
                await find_streams("127.0.0.1", srv.port, "admin", "falsch")


class Storage(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        for f in config.DATA.glob("recordings.db*"):
            f.unlink()
        self.base = Path(tempfile.mkdtemp(dir=config.MEDIA))
        self.store = config.Store()
        self.store.update_settings({"storage_path": str(self.base), "allow_local": True, "min_free_gb": 0,
                                    "retention_days": 7, "max_gb": 0})
        self.st = storage.Storage(self.store)
        await self.st.check()

    async def asyncTearDown(self):
        self.st.db.close()

    async def add(self, age_days, locked=0, cam="c"):
        rec = await self.st.begin(cam, time.time() - age_days * 86400, "motion")
        self.st.active.discard(rec)
        file = self.st.file(self.st.row(rec))
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"x" * 1000)
        self.st.update(rec, status="done", size=1000, locked=locked)
        return rec, file

    async def test_retention_respects_lock(self):
        old, f_old = await self.add(10)
        kept, f_kept = await self.add(11, locked=1)
        new, f_new = await self.add(1)
        await self.st.cleanup()
        self.assertEqual([f.exists() for f in (f_old, f_kept, f_new)], [False, True, True])
        self.assertIsNone(self.st.row(old))

    async def test_full_nas_keeps_last_day(self):
        self.store.settings["min_free_gb"] = 10 ** 5
        _, day2 = await self.add(2)
        _, today = await self.add(0.1)
        await self.st.cleanup()
        self.assertEqual([day2.exists(), today.exists()], [False, True])

    async def test_local_folder_needs_permission(self):
        self.store.settings["allow_local"] = False
        await self.st.check()
        self.assertFalse(self.st.ok)

    async def test_index_is_rebuilt(self):
        await self.add(1)
        self.st.db.execute("DELETE FROM recordings")
        await self.st._sync()
        self.assertEqual(len(self.st.list("", None, None, 10, 0)), 1)

    async def test_daily_videos(self):
        def source():
            f = config.DATA / "x.mp4"
            f.write_bytes(b"v")
            return f

        start = datetime(2026, 12, 1).timestamp()
        await self.st.add_daily(config.SUMMARY_ID, "2026-12-01", "summary", start, start + 100, source())
        await self.st.add_daily(config.SUMMARY_ID, "2026-12-01", "summary", start, start + 86400, source())
        rows = self.st.list("", None, None, 10, 0, "summary")
        self.assertEqual([r["end"] for r in rows], [start + 86400])
        self.assertEqual(self.st.timeline(start, start + 86400), [])
        self.st.db.execute("DELETE FROM recordings")
        await self.st._sync()
        self.assertEqual(self.st.list("", None, None, 10, 0)[0]["trigger"], "summary")

    async def test_upgrade_from_1_0(self):
        await self.add(1)
        self.st.db.execute("ALTER TABLE recordings DROP COLUMN objects")
        self.st.db.close()
        self.st = storage.Storage(self.store)
        await self.st.check()
        self.assertEqual(self.st.list("", None, None, 10, 0)[0]["objects"], "")

    async def test_vanished_nas_keeps_index(self):
        """Verschwindet das NAS während des Abgleichs, darf nichts vergessen werden."""
        rec, _ = await self.add(1, locked=1)
        self.base.rename(str(self.base) + "_weg")
        self.assertTrue(self.st.ok)  # Störung noch nicht bemerkt
        await self.st._sync()
        await self.st._recover()
        self.assertIsNotNone(self.st.row(rec))

    async def test_pending_is_uploaded(self):
        away = Path(str(self.base) + "_weg")
        self.base.rename(away)
        await self.st.check()
        rec, file = await self.add(0)
        self.assertTrue(file.is_relative_to(storage.PENDING))
        away.rename(self.base)
        await self.st.check()
        await self.st._upload()
        row = self.st.row(rec)
        self.assertEqual(row["pending"], 0)
        self.assertTrue(self.st.file(row).is_relative_to(self.base))
        self.assertTrue(self.st.file(row).exists())
        self.assertFalse(file.exists())

    async def test_hanging_nas_does_not_block(self):
        began = time.time()
        with mock.patch.object(self.st, "_probe", lambda *_: time.sleep(1)):
            with self.assertRaises(OSError):
                await self.st.io(time.sleep, 1, timeout=0.1)
        self.assertLess(time.time() - began, 0.5)


if __name__ == "__main__":
    unittest.main()
