"""Zeitraffer je Kamera und Tagesrückblick über alle Kameras."""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import ff
from .config import DATA, SUMMARY_ID
from .storage import Storage, StorageError

_LOG = logging.getLogger("daily")
INTERVAL = int(os.environ.get("TIMELAPSE_SECONDS", 60))  # ein Bild je Minute = 60 s Video pro Tag
FONT = Path(os.environ.get("FONT", "/usr/share/fonts/dejavu/DejaVuSans.ttf"))
WORK = DATA / "work"
MAX_CLIPS = 80
CLIP_SECONDS, SPEED = 20, 4  # je Aufnahme höchstens 20 s, vierfach beschleunigt
LOW = ["nice", "-n", "15"]  # Aufnahmen haben Vorrang


def day_range(day: str) -> tuple[float, float]:
    start = datetime.strptime(day, "%Y-%m-%d")
    return start.timestamp(), (start + timedelta(days=1)).timestamp()


class Daily:
    def __init__(self, storage: Storage, workers: dict, settings, cameras: dict) -> None:
        self.storage, self.workers, self._settings, self.cameras = storage, workers, settings, cameras
        self.busy = ""  # Tag, dessen Rückblick gerade entsteht
        self.error = ""
        self._last: dict[str, float] = {}
        self._tried: set[str] = set()

    async def run(self) -> None:
        products: asyncio.Task | None = None
        due = 0.0
        while True:
            await asyncio.sleep(min(5, INTERVAL))
            if not self.storage.ok:
                continue
            try:
                await self._capture()
            except (OSError, ff.FFError) as err:
                _LOG.warning("Zeitrafferbild übersprungen: %s", err)
            if time.time() > due and (products is None or products.done()):
                if products and products.exception():
                    _LOG.error("Fehler bei Tagesvideos", exc_info=products.exception())
                due = time.time() + 600
                products = asyncio.create_task(self._products())

    # --- Zeitraffer ----------------------------------------------------------------
    def _frames_file(self, camera: str, day: str) -> Path:
        return self.storage.root / camera / day / f"{day}_zeitraffer.mjpeg"

    async def _capture(self) -> None:
        now = time.time()
        for cam_id, worker in list(self.workers.items()):
            if not worker.cfg["timelapse"] or not worker.online or now - self._last.get(cam_id, 0) < INTERVAL:
                continue
            self._last[cam_id] = now
            seg = next((s for s in reversed(worker.segments) if s.end), None)
            if seg is None:
                continue
            image = await ff.grab_jpeg(seg.path, 1280)
            file = self._frames_file(cam_id, f"{datetime.now():%Y-%m-%d}")

            def append() -> None:
                if not file.parent.parent.parent.is_dir():
                    raise OSError("NAS nicht verfügbar")
                file.parent.mkdir(parents=True, exist_ok=True)
                with open(file, "ab") as out:
                    out.write(image)

            await self.storage.io(append)

    async def build_timelapse(self, frames: Path) -> None:
        camera, day = frames.parent.parent.name, frames.parent.name
        tmp = frames.with_suffix(".tmp")
        await ff.run(*LOW, "ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "mjpeg", "-framerate", "24", "-i", str(frames),
                     "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "25",
                     "-pix_fmt", "yuv420p", "-threads", "2", "-f", "mp4", str(tmp), timeout=3600)
        start, end = day_range(day)
        await self.storage.add_daily(camera, day, "timelapse", start, end, tmp)
        await self.storage.io(frames.unlink)
        _LOG.info("Zeitraffer fertig: %s, %s", camera, day)

    async def _products(self) -> None:
        today = f"{datetime.now():%Y-%m-%d}"
        root = self.storage.root
        files = await self.storage.io(lambda: sorted(root.glob("*/*/*_zeitraffer.mjpeg")), timeout=120)
        for file in files:
            if file.parent.name < today and str(file) not in self._tried:
                self._tried.add(str(file))
                try:
                    await self.build_timelapse(file)
                except (OSError, ff.FFError, ValueError) as err:
                    _LOG.error("Zeitraffer %s fehlgeschlagen: %s", file.name, err)
        now = datetime.now()
        yesterday = f"{now - timedelta(days=1):%Y-%m-%d}"
        if self._settings()["summary"] and not self.busy and yesterday not in self._tried and now.hour * 60 + now.minute >= 10:
            self._tried.add(yesterday)
            row = self.storage.daily_row(SUMMARY_ID, yesterday, "summary")
            if row is None or row["end"] < day_range(yesterday)[1]:
                try:
                    await self.build_summary(yesterday)
                except StorageError as err:
                    _LOG.info("Tagesrückblick %s: %s", yesterday, err)

    # --- Tagesrückblick --------------------------------------------------------------
    def request(self, day: str) -> None:
        if self.busy:
            raise StorageError("Es wird gerade schon ein Rückblick erstellt")
        if not self.storage.ok:
            raise StorageError(self.storage.error)
        if not self._clips(day):
            raise StorageError("An diesem Tag gibt es keine Aufnahmen mit Bewegung")

        async def build() -> None:
            try:
                await self.build_summary(day)
            except StorageError:
                pass  # steht in self.error

        self.busy, self.error = day, ""
        self._task = asyncio.create_task(build())

    def _clips(self, day: str) -> list:
        start, end = day_range(day)
        rows = self.storage.db.execute(
            "SELECT * FROM recordings WHERE root=? AND pending=0 AND status='done' AND start>=? AND start<? "
            "AND trigger IN ('motion','sensor','linked','manual') ORDER BY start",
            (str(self.storage.root), start, end)).fetchall()
        if len(rows) > MAX_CLIPS:  # gleichmäßig über den Tag auswählen
            rows = [rows[i * len(rows) // MAX_CLIPS] for i in range(MAX_CLIPS)]
        return rows

    async def build_summary(self, day: str) -> None:
        self.busy, self.error = day, ""
        end = min(time.time(), day_range(day)[1])
        folder = WORK / "summary"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        try:
            parts = []
            for i, row in enumerate(self._clips(day)):
                name = self.cameras.get(row["camera"], {}).get("name", row["camera"])
                text = folder / "text.txt"
                text.write_text(f"{name}  {datetime.fromtimestamp(row['start']):%H:%M}")
                label = (f",drawtext=fontfile={FONT}:textfile={text}:expansion=none:x=24:y=24:fontsize=28:"
                         "fontcolor=white:box=1:boxcolor=black@0.55:boxborderw=10" if FONT.exists() else "")
                part = folder / f"{i:03d}.ts"
                try:
                    await ff.run(
                        *LOW, "ffmpeg", "-v", "error", "-nostdin", "-y", "-t", str(CLIP_SECONDS),
                        "-i", str(self.storage.file(row)), "-map", "0:v:0", "-an", "-vf",
                        f"setpts=(PTS-STARTPTS)/{SPEED},fps=25,scale=1280:720:force_original_aspect_ratio=decrease,"
                        f"pad=1280:720:-1:-1,setsar=1{label}",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p", "-threads", "2",
                        "-f", "mpegts", str(part), timeout=300)
                    parts.append(part)
                except ff.FFError as err:
                    _LOG.warning("Aufnahme %s im Rückblick übersprungen: %s", row["path"], err)
            if not parts:
                raise StorageError("An diesem Tag gibt es keine Aufnahmen mit Bewegung")
            listing = folder / "list.txt"
            listing.write_text("".join(f"file '{p.name}'\n" for p in parts))
            out = folder / "out.mp4"
            await ff.run("ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "concat", "-i", str(listing),
                         "-c", "copy", "-movflags", "+faststart", str(out), timeout=600)
            await self.storage.add_daily(SUMMARY_ID, day, "summary", day_range(day)[0], end, out)
            _LOG.info("Tagesrückblick fertig: %s (%d Aufnahmen)", day, len(parts))
        except (OSError, ff.FFError, StorageError) as err:
            self.error = str(err)
            raise StorageError(self.error) from err
        finally:
            self.busy = ""
            shutil.rmtree(folder, ignore_errors=True)
