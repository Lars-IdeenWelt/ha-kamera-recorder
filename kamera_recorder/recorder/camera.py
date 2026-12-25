"""Ein Worker je Kamera: Verbindung, Vorlaufpuffer, Auslöser und Aufnahme."""
from __future__ import annotations

import asyncio
import logging
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import ff, objects
from .config import BUFFER, MEDIA
from .ha import HAError, HomeAssistant
from .motion import FPS, FRAME_BYTES, HEIGHT, WIDTH, MotionDetector
from .storage import THUMBS, Storage, StorageError

SEGMENT_SECONDS = 2
KEEP_EXTRA = 20  # Sekunden, die Segmente über den Vorlauf hinaus im Puffer bleiben
MAX_BUFFER = 300_000_000  # Bytes je Kamera, falls das NAS hängt
STALL = 40
MANUAL_LIMIT = 1800
PREVIEW = MEDIA / "kamera_recorder"  # Bilder für Handy-Benachrichtigungen
OBJECT_LABELS = {"person": "Person", "vehicle": "Fahrzeug", "animal": "Tier"}
LABELS = {"motion": "Bewegung erkannt", "sensor": "Bewegungsmelder ausgelöst"}


@dataclass
class Segment:
    path: Path
    seq: int
    start: float
    end: float = 0.0  # 0 = wird noch geschrieben


@dataclass
class Event:
    rec_id: int
    begin: float
    opened: float
    began: float  # Zeitpunkt des Auslösers, ohne Vorlauf
    trigger: str
    end: float = 0.0  # 0 = läuft
    segments: int = 0
    seen: set[str] = field(default_factory=set)
    objects: set[str] = field(default_factory=set)


class CameraWorker:
    def __init__(self, cfg: dict, ha: HomeAssistant, storage: Storage, settings,
                 peers: dict[str, CameraWorker] | None = None) -> None:
        self.cfg, self.ha, self.storage = cfg, ha, storage
        self._settings = settings  # Funktion, liefert die aktuellen globalen Einstellungen
        self.peers = peers if peers is not None else {}  # alle laufenden Kameras
        self.log = logging.getLogger(cfg["id"])
        self.dir = BUFFER / cfg["id"]
        self.segments: list[Segment] = []
        self.event: Event | None = None
        self.online = False
        self.error = ""
        self.record_error = ""
        self.detector = MotionDetector(cfg["sensitivity"], cfg["mask"]) if cfg["motion"] else None
        self.last_motion = 0.0
        self.quiet_until = 0.0  # solange die Kamera gesteuert wird, zählt Bildbewegung nicht
        self.last_pulse = 0.0
        self.seen_objects: dict[str, float] = {}  # Objektart -> zuletzt erkannt
        self.object_since = 0.0  # Beginn der Bewegung, in der ein Objekt erkannt wurde
        self.object_segment: Path | None = None
        self.own_trigger = 0.0  # letzter eigener Auslöser, für gekoppelte Kameras
        self.manual_until = 0.0
        self.last_active = 0.0
        self.last_notify = 0.0
        self._last_seq = -1  # zuletzt gespeichertes Segment
        self._seq = 0
        self._run = 0
        self._codec = ""
        self._retry_at = 0.0
        self._tasks: list[asyncio.Task] = []
        self._jobs: set[asyncio.Task] = set()

    # --- Lebenszyklus --------------------------------------------------------------
    def start(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)
        self.dir.mkdir(parents=True)
        self._tasks = [asyncio.create_task(self._guard(self._stream_loop)),
                       asyncio.create_task(self._guard(self._record_loop))]
        if self.detector and self.cfg["sub_url"]:
            self._tasks.append(asyncio.create_task(self._guard(self._substream_loop)))
        if self.detector and self.cfg["objects"]:
            self._tasks.append(asyncio.create_task(self._guard(self._object_loop)))

    async def stop(self, finish: bool = True) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        for job in self._jobs:
            if job.get_name() == "notify":
                job.cancel()
        if self.event:
            event, self.event = self.event, None
            if finish:
                self._job(self.storage.finish(event.rec_id, time.time()))
        if finish:
            await asyncio.gather(*self._jobs, return_exceptions=True)
        shutil.rmtree(self.dir, ignore_errors=True)

    async def _guard(self, loop) -> None:
        while True:
            try:
                await loop()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - eine Kamera darf nie dauerhaft ausfallen
                self.log.exception("Unerwarteter Fehler, neuer Versuch in 10 s")
                await asyncio.sleep(10)

    def _job(self, coro, name: str = "finish") -> None:
        task = asyncio.create_task(coro, name=name)
        self._jobs.add(task)

        def done(t: asyncio.Task) -> None:
            self._jobs.discard(t)
            if not t.cancelled() and t.exception():
                self.log.error("Fehler im Hintergrund", exc_info=t.exception())

        task.add_done_callback(done)

    # --- Verbindung zur Kamera --------------------------------------------------------
    async def source(self) -> list[str] | None:
        """ffmpeg-Eingabe; None bedeutet Einzelbilder über Home Assistant."""
        cfg = self.cfg
        if cfg["type"] == "rtsp":
            return ff.input_args(cfg["url"])
        if cfg["ha_mode"] == "snapshot":
            return None
        try:
            url = await self.ha.stream_url(cfg["entity_id"])
        except HAError as err:
            if cfg["ha_mode"] == "stream" or not self.ha.connected:
                raise
            self.log.info("Kein Videostream (%s), nutze Einzelbilder", err)
            return None
        return ff.input_args(url, f"Authorization: Bearer {self.ha.token}\r\n")

    async def _stream_loop(self) -> None:
        delay = 5
        while True:
            if self.cfg["on_demand"] and self.event is None:
                self.online, self.error = False, ""
                await asyncio.sleep(0.2)
                continue
            began = time.monotonic()
            try:
                await self._stream_once()
                reason = "Verbindung beendet"
            except (HAError, ff.FFError) as err:
                reason = str(err)
            finally:
                self.online = False
            if self.cfg["on_demand"] and self.event is None:
                continue
            self.error = reason
            self.log.warning("Kamera getrennt: %s", reason)
            delay = 5 if time.monotonic() - began > 60 else min(delay * 2, 60)
            await asyncio.sleep(2 if self.cfg["on_demand"] else delay)

    async def _stream_once(self) -> None:
        source = await self.source()
        if source and self.cfg["type"] == "rtsp" and not self._codec:
            self._codec = await ff.video_codec(source)
        copy = source is not None and (self.cfg["type"] == "ha" or self._codec in ("h264", "hevc"))
        video = ["-c:v", "copy"] if copy else [
            "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-preset", "ultrafast",
            "-tune", "zerolatency", "-crf", "25", "-pix_fmt", "yuv420p", "-force_key_frames", f"expr:gte(t,n_forced*{SEGMENT_SECONDS})"]
        audio = ["-map", "0:a:0?", "-c:a", "aac", "-b:a", "64k"] if self.cfg["audio"] and source else ["-an"]
        detect = self.detector is not None and not self.cfg["sub_url"]
        self._run += 1
        prefix = f"{self._run:06d}_"
        args = ["ffmpeg", "-hide_banner", "-loglevel", "error"]
        # Einzelbilder kommen über stdin mit der Uhrzeit ihres Eintreffens
        args += source or ["-probesize", "32", "-analyzeduration", "0", "-use_wallclock_as_timestamps", "1", "-f", "mjpeg", "-i", "pipe:0"]
        args += ["-map", "0:v:0", *video, *audio, "-f", "segment", "-segment_time", str(SEGMENT_SECONDS),
                 "-segment_format", "mpegts", str(self.dir / f"{prefix}%06d.ts")]
        if detect:
            args += self._detect_output()
        proc = await asyncio.create_subprocess_exec(
            *args, stdin=asyncio.subprocess.DEVNULL if source else asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE if detect else asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE)
        errors: list[str] = []
        helpers = [asyncio.create_task(self._read_errors(proc, errors)),
                   asyncio.create_task(self._scan_loop(prefix))]
        if detect:
            helpers.append(asyncio.create_task(self._read_frames(proc)))
        if not source:
            helpers.append(asyncio.create_task(self._feed_snapshots(proc)))
        try:
            await self._watch(proc)
        finally:
            await ff.terminate(proc)
            for task in helpers[1:]:
                task.cancel()
            await asyncio.gather(*helpers, return_exceptions=True)
            self._scan(prefix, final=True)
        if errors and proc.returncode:
            raise ff.FFError(errors[-1])

    @staticmethod
    def _detect_output() -> list[str]:
        return ["-map", "0:v:0", "-an", "-vf", f"fps={FPS},scale={WIDTH}:{HEIGHT}:flags=area,format=gray",
                "-f", "rawvideo", "pipe:1"]

    async def _watch(self, proc: asyncio.subprocess.Process) -> None:
        """Wartet auf das Prozessende und beendet eingefrorene Verbindungen."""
        began = time.time()
        while proc.returncode is None:
            last = max(began, self.segments[-1].start if self.segments else 0)
            if time.time() - last > STALL:
                raise ff.FFError("Die Kamera liefert keine Bilder mehr")
            if self.cfg["on_demand"] and self.event is None:
                return
            try:
                async with asyncio.timeout(1):
                    await proc.wait()
            except TimeoutError:
                pass

    async def _read_errors(self, proc, errors: list[str]) -> None:
        while line := await proc.stderr.readline():
            text = ff.redact(line.decode(errors="replace").strip())
            if text:
                errors[:] = [*errors[-4:], text]
                self.log.debug("ffmpeg: %s", text)

    async def _read_frames(self, proc) -> None:
        try:
            while True:
                frame = await proc.stdout.readexactly(FRAME_BYTES)
                if time.time() < self.quiet_until:
                    self.detector.reset()
                elif self.detector.feed(frame):
                    self.last_motion = time.time()
        except asyncio.IncompleteReadError:
            self.detector.level = 0.0

    async def _feed_snapshots(self, proc) -> None:
        failures = 0
        while failures < 5:
            began = time.monotonic()
            try:
                proc.stdin.write(await self.ha.snapshot(self.cfg["entity_id"]))
                await proc.stdin.drain()
                failures = 0
            except HAError as err:
                failures += 1
                self.error = str(err)
            except (BrokenPipeError, ConnectionResetError):
                return
            await asyncio.sleep(max(0.05, 1 - (time.monotonic() - began)))
        proc.stdin.close()

    async def _substream_loop(self) -> None:
        """Bewegungserkennung auf dem kleinen Nebenstream."""
        while True:
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-hide_banner", "-loglevel", "error", *ff.input_args(self.cfg["sub_url"]),
                *self._detect_output(), stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            errors: list[str] = []
            reader = asyncio.create_task(self._read_errors(proc, errors))
            try:
                await self._read_frames(proc)
            finally:
                await ff.terminate(proc)
                await asyncio.gather(reader, return_exceptions=True)
            self.log.warning("Nebenstream getrennt: %s", errors[-1] if errors else "beendet")
            await asyncio.sleep(10)

    async def _object_loop(self) -> None:
        """Prüft Segmente mit Bewegung auf die gewünschten Objekte."""
        if not await objects.ready():
            return  # ohne Modell zählt jede Bewegung, siehe _trigger
        checked, run, size = -1, -1, (0, 0)
        since = last = 0.0  # Beginn und Ende der aktuellen Bewegung
        while True:
            await asyncio.sleep(0.25)
            todo = [s for s in self.segments if s.end and s.seq > checked]
            if not todo:
                continue
            seg = todo[-1] if len(todo) > 4 else todo[0]  # bei Überlastung zum aktuellen Bild springen
            checked = seg.seq
            moving = self.detector.region(seg.start - 1, seg.end + 1)
            if moving is None:
                continue
            if seg.start - last > 10:
                since = seg.start
            last = seg.end
            try:
                if run != self._run:
                    size, run = await ff.video_size(seg.path), self._run
                found = await objects.detect(seg.path, size, moving)
            except ff.FFError as err:
                self.log.debug("Objekterkennung: %s", err)
                continue
            found &= set(self.cfg["objects"])
            if not found:
                continue
            now = time.time()
            self.seen_objects.update(dict.fromkeys(found, now))
            # Dauerhaftes Wackeln im Hintergrund soll den Vorlauf nicht verlängern
            self.object_since, self.object_segment = max(since, seg.start - 6), seg.path
            if self.event and not found <= self.event.objects:
                self._note_objects(self.event, found)

    def _note_objects(self, event: Event, found: set[str]) -> None:
        event.objects |= found
        self.storage.update(event.rec_id, objects=",".join(sorted(event.objects)))

    def _recent_objects(self, now: float) -> set[str]:
        # Das nächste Segment wird erst nach rund 2 s geprüft
        return {o for o, t in self.seen_objects.items() if now - t < 3}

    # --- Vorlaufpuffer --------------------------------------------------------------------
    async def _scan_loop(self, prefix: str) -> None:
        while True:
            self._scan(prefix)
            await asyncio.sleep(0.25)

    def _scan(self, prefix: str, final: bool = False) -> None:
        now = time.time()
        known = {s.path.name for s in self.segments}
        newest = max((s.path.name for s in self.segments if s.path.name.startswith(prefix)), default="")
        for path in sorted(self.dir.glob(prefix + "*.ts")):
            if path.name in known or path.name < newest or not path.stat().st_size:
                continue
            self._close_last(now)
            self.segments.append(Segment(path, self._seq, now))
            self._seq += 1
            if not self.online:
                self.online, self.error = True, ""
                self.log.info("Kamera verbunden")
        if final:
            self._close_last(now)

    def _close_last(self, now: float) -> None:
        if self.segments and not self.segments[-1].end:
            self.segments[-1].end = now

    def _prune(self) -> None:
        now = time.time()
        limit = now - self.cfg["pre"] - KEEP_EXTRA
        size = 0
        keep = []
        for seg in reversed(self.segments):
            try:
                size += seg.path.stat().st_size
            except OSError:
                continue
            needed = self.event and seg.seq > self._last_seq and seg.end > self.event.begin
            if not seg.end or (size < MAX_BUFFER and (needed or seg.end > limit)):
                keep.append(seg)
            else:
                seg.path.unlink(missing_ok=True)
        self.segments = keep[::-1]

    # --- Auslöser ------------------------------------------------------------------------------
    def armed(self) -> bool:
        cfg = self.cfg
        if not self._settings()["enabled"]:
            return False
        if cfg["schedule"] and not in_schedule(cfg, datetime.now()):
            return False
        # Unbekannter Zustand zählt als scharf: lieber eine Aufnahme zu viel
        entity = "zone.home" if cfg["arm"] == "away" else cfg["arm_entity"]
        state = self.ha.state(entity) if cfg["arm"] != "always" else None
        if state in (None, "unavailable", "unknown"):
            return True
        if cfg["arm"] == "away":
            return state == "0"
        if cfg["arm"] == "alarm":
            return state.startswith("armed") or state in ("triggered", "pending")
        return state == "on"

    def on_state(self, entity: str, old: dict | None, new: dict | None) -> None:
        """Kurze Impulse und Ereignis-Entitäten (z. B. Ring) festhalten."""
        if entity not in self.cfg["sensors"] or not new:
            return
        if entity.startswith("event."):
            try:
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(new["state"])).total_seconds()
            except (ValueError, TypeError):
                return
            if (old or {}).get("state") != new["state"] and age < 30:
                self.last_pulse = time.time()
        elif new["state"] == "on" and (old or {}).get("state") != "on":
            self.last_pulse = time.time()

    def _trigger(self, now: float) -> str:
        if now < self.manual_until:
            return "manual"
        if not self.armed():
            return ""
        if now - self.last_pulse < 1 or any(
                self.ha.connected and self.ha.state(s) == "on" for s in self.cfg["sensors"]):
            return "sensor"
        if self.detector and (self._recent_objects(now) if self.cfg["objects"] and not objects.error
                              else now - self.last_motion < 1):
            return "motion"
        if any(self.cfg["id"] in p.cfg["linked"] and now - p.own_trigger < 1 for p in self.peers.values()):
            return "linked"
        return "continuous" if self.cfg["continuous"] else ""

    def record(self, on: bool) -> None:
        self.manual_until = time.time() + MANUAL_LIMIT if on else 0
        if not on and self.event and self.event.trigger == "manual":
            self.last_active = 0

    # --- Aufnahme --------------------------------------------------------------------------------
    async def _record_loop(self) -> None:
        while True:
            await self._tick()
            self._prune()
            await asyncio.sleep(0.25)

    async def _tick(self) -> None:
        now = time.time()
        trigger = self._trigger(now)
        event = self.event
        if trigger:
            self.last_active = now
            if trigger in LABELS:  # nur eigene Auslöser weitergeben, sonst schaukeln sich Kameras auf
                self.own_trigger = now
        elif (event and self.cfg["on_demand"] and not event.segments and not event.end
              and now - event.opened < 45):
            self.last_active = now  # langsamer Verbindungsaufbau zählt nicht als Nachlauf

        if event is None:
            if trigger and now >= self._retry_at:
                await self._open(now, self._began(now, trigger) - self.cfg["pre"], trigger)
            return

        if trigger and event.end and event.end > now - self.cfg["post"]:
            event.end = 0  # neue Bewegung, bevor die Aufnahme abgeschlossen war
        if trigger and trigger not in event.seen:
            event.seen.add(trigger)
            if event.trigger == "continuous":
                event.trigger = trigger
                self.storage.update(event.rec_id, trigger=trigger)
            self._maybe_notify(event, trigger)
        if not event.end:
            post = 0 if event.trigger == "continuous" else self.cfg["post"]
            if now - self.last_active > post:
                event.end = now
            elif now - event.opened > self.cfg["max_clip"]:
                event.end = now
                if not await self._drain(event):
                    return
                self._close(event)
                await self._open(now, event.end, trigger or event.trigger)
                return

        if not await self._drain(event):
            return
        if event.end:
            covered = any(s.end >= event.end for s in self.segments)
            if covered or not self.online or now - event.end > 15:
                self._close(event)

    def _began(self, now: float, trigger: str) -> float:
        """Tatsächlicher Beginn: Die Objekterkennung meldet sich erst einige Sekunden später."""
        if trigger == "motion" and self._recent_objects(now):
            return max(self.object_since, now - KEEP_EXTRA)
        if trigger == "linked":
            begins = [p.event.began for p in self.peers.values()
                      if p.event and self.cfg["id"] in p.cfg["linked"] and now - p.own_trigger < 1]
            return max(min(begins, default=now), now - KEEP_EXTRA)
        return now

    async def _open(self, now: float, begin: float, trigger: str) -> None:
        candidates = [s for s in self.segments if s.seq > self._last_seq and (not s.end or s.end > begin)]
        start = max(begin, candidates[0].start) if candidates else now
        try:
            rec_id = await self.storage.begin(self.cfg["id"], start, trigger)
        except (StorageError, OSError) as err:
            if self.record_error != str(err):
                self.log.error("Aufnahme nicht möglich: %s", err)
            self.record_error = str(err)
            self._retry_at = now + 10
            return
        self.record_error = ""
        self.event = Event(rec_id, begin, now, self._began(now, trigger), trigger, seen={trigger})
        if trigger == "motion" and (found := self._recent_objects(now)):
            self._note_objects(self.event, found)
        self.log.info("Aufnahme startet (%s)", trigger)
        self._maybe_notify(self.event, trigger)

    async def _drain(self, event: Event) -> bool:
        """Fertige Segmente an die Aufnahme anhängen. False = Speicher ausgefallen."""
        for seg in list(self.segments):
            if (seg.seq <= self._last_seq or not seg.end or seg.end <= event.begin
                    or (event.end and seg.start >= event.end)):
                continue
            try:
                await self.storage.append(event.rec_id, seg.path)
            except OSError as err:
                row = self.storage.row(event.rec_id)
                self.log.error("Schreiben fehlgeschlagen: %s", err)
                if not row["pending"]:
                    self.storage.fail(err.strerror or str(err))
                else:
                    self._retry_at = time.time() + 10
                # Rest landet in einer neuen Aufnahme im Zwischenspeicher
                self.event = None
                self.storage.active.discard(event.rec_id)
                if time.time() >= self._retry_at:
                    await self._open(time.time(), event.begin, event.trigger)
                    if self.event:
                        self.event.end = event.end
                return False
            self._last_seq = seg.seq
            event.segments += 1
        return True

    def _close(self, event: Event) -> None:
        self.event = None
        if not event.segments:
            self.record_error = "Letzte Auslösung ohne Bild: Kamera war nicht erreichbar"
            self.log.warning(self.record_error)
        self._job(self.storage.finish(event.rec_id, event.end))

    # --- Vorschaubild und Benachrichtigung ----------------------------------------------------------
    def _maybe_notify(self, event: Event, trigger: str) -> None:
        now = time.time()
        send = (trigger in LABELS and self.cfg["notify"]
                and now - self.last_notify >= self._settings()["notify_cooldown"])
        if send:
            self.last_notify = now
        if send or event.trigger == trigger:
            self._job(self._preview(event.rec_id, trigger, now, send), "notify")

    async def _preview(self, rec_id: int, trigger: str, when: float, send: bool) -> None:
        image = b""
        deadline = time.time() + (45 if self.cfg["on_demand"] else 15)
        found = self._recent_objects(when) if trigger == "motion" else set()
        if found and self.object_segment:
            try:  # Bild, auf dem das Objekt zu sehen ist
                image = await ff.grab_jpeg(self.object_segment)
            except ff.FFError:
                pass
        while not image and time.time() < deadline:
            seg = next((s for s in self.segments if s.end >= when), None)
            if seg:
                try:
                    image = await ff.grab_jpeg(seg.path)
                except ff.FFError:
                    pass
                break
            await asyncio.sleep(0.25)
        if image:
            (THUMBS / f"{rec_id}.jpg").write_bytes(image)
        services = self._settings()["notify_services"] if send else []
        if not services:
            return
        data = {"group": "kamera-recorder", "channel": "Kameras",
                "url": panel_path(), "clickAction": panel_path()}
        if image:
            name = f"{self.cfg['id']}_{int(when)}.jpg"
            PREVIEW.mkdir(parents=True, exist_ok=True)
            (PREVIEW / name).write_bytes(image)
            for old in sorted(PREVIEW.glob("*.jpg"), key=lambda p: p.stat().st_mtime)[:-50]:
                old.unlink(missing_ok=True)
            data["image"] = f"/media/local/{PREVIEW.name}/{name}"
        label = " und ".join(OBJECT_LABELS[o] for o in sorted(found, key=list(OBJECT_LABELS).index))
        text = f"{label + ' erkannt' if label else LABELS[trigger]} um {datetime.fromtimestamp(when):%H:%M:%S}"
        for service in services:
            try:
                await self.ha.notify(service, self.cfg["name"], text, data)
            except HAError as err:
                self.log.warning("Benachrichtigung über %s fehlgeschlagen: %s", service, err)

    def quiet(self, seconds: float) -> None:
        self.quiet_until = max(self.quiet_until, time.time() + seconds)

    # --- Anzeige ----------------------------------------------------------------------------------------
    async def snapshot(self) -> bytes:
        seg = next((s for s in reversed(self.segments) if s.end), None)
        if seg:
            return await ff.grab_jpeg(seg.path)
        if self.cfg["type"] == "ha":
            return await self.ha.snapshot(self.cfg["entity_id"])
        return await ff.grab_jpeg(ff.input_args(self.cfg["sub_url"] or self.cfg["url"]))

    @property
    def recording(self) -> bool:
        return self.event is not None and not self.event.end

    def card(self) -> dict:
        """Kurzfassung für die Dashboard-Karte."""
        now = time.time()
        moving = bool(self.detector) and (
            any(now - t < 10 for t in self.seen_objects.values()) if self.cfg["objects"] and not objects.error
            else now - self.last_motion < 10)
        event = self.event if self.recording else None
        return {"id": self.cfg["id"], "name": self.cfg["name"], "online": self.online,
                "recording": event is not None, "trigger": event.trigger if event else "",
                "objects": sorted(event.objects) if event else [],
                "active": moving or (event is not None and event.trigger != "continuous")}

    def status(self) -> dict:
        return {
            "online": self.online, "error": self.error, "record_error": self.record_error,
            "recording": self.recording,
            "objects": sorted(self.event.objects) if self.event else [],
            "object_error": objects.error if self.cfg["objects"] else "",
            "trigger": self.event.trigger if self.event else "",
            "manual": time.time() < self.manual_until, "armed": self.armed(),
            "level": round(min(self.detector.level, 3), 2) if self.detector else None,
        }


def panel_path() -> str:
    """Adresse der App-Oberfläche; der Hostname entspricht dem Kürzel der App."""
    import socket
    return "/" + socket.gethostname().replace("-", "_")


def in_schedule(cfg: dict, now: datetime) -> bool:
    """Zeitfenster über Mitternacht gehören zum Tag, an dem sie beginnen."""
    clock, day = f"{now:%H:%M}", now.weekday()
    start, end = cfg["from"], cfg["to"]
    if start == end:
        return day in cfg["days"]
    if start < end:
        return day in cfg["days"] and start <= clock < end
    return (day in cfg["days"] and clock >= start) or ((day - 1) % 7 in cfg["days"] and clock < end)
