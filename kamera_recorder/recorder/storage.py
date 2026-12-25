"""Ablage auf dem NAS, Verzeichnis der Aufnahmen und automatisches Aufräumen."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from . import ff
from .config import DATA, MEDIA, OBJECTS, SHARE, Store

_LOG = logging.getLogger("storage")
GB = 1000 ** 3
PENDING = DATA / "pending"
THUMBS = DATA / "thumbs"
FILE_NAME = re.compile(r"^(\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d)(-\d+|_zeitraffer|_rueckblick)?\.mp4$")
DAILY = {"timelapse": "_zeitraffer", "summary": "_rueckblick"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS recordings (
  id INTEGER PRIMARY KEY, camera TEXT NOT NULL, start REAL NOT NULL, end REAL,
  trigger TEXT NOT NULL, root TEXT NOT NULL, path TEXT NOT NULL,
  pending INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'recording',
  size INTEGER NOT NULL DEFAULT 0, locked INTEGER NOT NULL DEFAULT 0,
  objects TEXT NOT NULL DEFAULT '');
CREATE UNIQUE INDEX IF NOT EXISTS by_path ON recordings(root, path);
CREATE INDEX IF NOT EXISTS by_start ON recordings(start);
"""


class StorageError(Exception):
    pass


def on_mount(path: Path) -> bool:
    """Liegt der Pfad auf einem eingehängten Netzlaufwerk (unter /media oder /share)?"""
    while path not in (MEDIA, SHARE) and path != path.parent:
        if os.path.ismount(path):
            return True
        path = path.parent
    return False


class Storage:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.ok = False
        self.error = "Speicherort wird geprüft …"
        self.free = self.total = 0
        self.active: set[int] = set()  # IDs laufender oder gerade umgepackter Aufnahmen
        self._pool = ThreadPoolExecutor(8, "nas")
        self._check: asyncio.Future | None = None
        self._synced = ""
        self._maintenance = asyncio.Lock()
        for folder in (DATA, PENDING, THUMBS):
            folder.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(DATA / "recordings.db", isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        if "objects" not in {r["name"] for r in self.db.execute("PRAGMA table_info(recordings)")}:
            self.db.execute("ALTER TABLE recordings ADD COLUMN objects TEXT NOT NULL DEFAULT ''")  # aus 1.0

    # --- Zustand -----------------------------------------------------------
    @property
    def root(self) -> Path | None:
        path = self.store.settings["storage_path"]
        return Path(path) / self.store.settings["folder"] if path else None

    async def io(self, fn, *args, timeout: float = 20):
        """Dateizugriff in eigenem Thread: ein hängendes NAS darf nichts blockieren."""
        fut = asyncio.get_running_loop().run_in_executor(self._pool, fn, *args)
        try:
            async with asyncio.timeout(timeout):
                return await asyncio.shield(fut)
        except TimeoutError:
            fut.add_done_callback(lambda f: f.cancelled() or f.exception())
            raise OSError("Speicher antwortet nicht") from None

    def _probe(self, base: Path, root: Path, allow_local: bool) -> tuple[int, int]:
        if not base.is_dir():
            raise StorageError("Der Speicherort ist nicht vorhanden. Ist das NAS eingebunden?")
        if not allow_local and not on_mount(base):
            raise StorageError("Der Speicherort ist kein verbundenes Netzlaufwerk")
        root.mkdir(exist_ok=True)
        test = root / ".schreibtest"
        test.write_bytes(b"ok")
        test.unlink()
        usage = shutil.disk_usage(root)
        return usage.free, usage.total

    async def check(self) -> None:
        root = self.root
        if root is None:
            self.ok, self.error = False, "Es ist noch kein Speicherort ausgewählt"
            return
        if self._check and not self._check.done():
            self.fail("Speicher antwortet nicht")
            return
        self._check = asyncio.get_running_loop().run_in_executor(
            self._pool, self._probe, root.parent, root, self.store.settings["allow_local"])
        try:
            async with asyncio.timeout(10):
                self.free, self.total = await asyncio.shield(self._check)
        except TimeoutError:
            self._check.add_done_callback(lambda f: f.cancelled() or f.exception())
            self.fail("Speicher antwortet nicht")
        except (OSError, StorageError) as err:
            self.fail(getattr(err, "strerror", None) or str(err))
        else:
            if not self.ok:
                _LOG.info("Speicher bereit: %s", root)
            self.ok, self.error = True, ""

    def fail(self, reason: str) -> None:
        if self.ok or self.error != reason:
            _LOG.warning("Speicher nicht verfügbar: %s", reason)
        self.ok, self.error = False, reason
        self._synced = ""

    # --- Datenbank -----------------------------------------------------------
    def row(self, rec_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM recordings WHERE id=?", (rec_id,)).fetchone()

    def update(self, rec_id: int, **fields) -> None:
        cols = ",".join(f"{k}=?" for k in fields)
        self.db.execute(f"UPDATE recordings SET {cols} WHERE id=?", (*fields.values(), rec_id))

    def file(self, row: sqlite3.Row) -> Path:
        return (PENDING if row["pending"] else Path(row["root"])) / row["path"]

    def part(self, row: sqlite3.Row) -> Path:
        return self.file(row).with_suffix(".part.ts")

    def list(self, camera: str, start: float | None, end: float | None, limit: int, offset: int,
             kind: str = "") -> list[dict]:
        sql, args = "SELECT * FROM recordings WHERE (root=? OR pending=1)", [str(self.root)]
        if camera:
            sql, args = sql + " AND camera=?", [*args, camera]
        if start is not None and end is not None:
            sql, args = sql + " AND start>=? AND start<?", [*args, start, end]
        if kind in OBJECTS:
            sql, args = sql + " AND instr(objects, ?)", [*args, kind]
        elif kind:
            sql, args = sql + " AND trigger=?", [*args, kind]
        rows = self.db.execute(sql + " ORDER BY start DESC LIMIT ? OFFSET ?", (*args, limit, offset))
        return [{k: r[k] for k in ("id", "camera", "start", "end", "trigger", "pending", "status", "size",
                                   "locked", "objects")} for r in rows]

    def timeline(self, start: float, end: float) -> list[dict]:
        rows = self.db.execute(
            "SELECT id,camera,start,end,trigger,objects FROM recordings WHERE (root=? OR pending=1) AND status='done' "
            "AND trigger NOT IN ('timelapse','summary') AND start<? AND start>? AND COALESCE(end,start)>=? ORDER BY start",
            (str(self.root), end, start - 86400, start))
        return [dict(r) for r in rows]

    # --- Tagesvideos -----------------------------------------------------------
    @staticmethod
    def _daily_path(camera: str, day: str, kind: str) -> str:
        return f"{camera}/{day}/{day}_00-00-00{DAILY[kind]}.mp4"

    def daily_row(self, camera: str, day: str, kind: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM recordings WHERE root=? AND path=?",
                               (str(self.root), self._daily_path(camera, day, kind))).fetchone()

    async def add_daily(self, camera: str, day: str, kind: str, start: float, end: float, src: Path) -> None:
        """Fertiges Tagesvideo ablegen; ein vorhandenes desselben Tages wird ersetzt."""
        path = self._daily_path(camera, day, kind)
        dst = self.root / path

        def move() -> int:
            if not self.root.is_dir():
                raise OSError("NAS nicht verfügbar")
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_suffix(".tmp")
            if src != tmp:
                shutil.copyfile(src, tmp)
                src.unlink()
            os.replace(tmp, dst)
            return dst.stat().st_size

        size = await self.io(move, timeout=900)
        if row := self.daily_row(camera, day, kind):
            self.update(row["id"], size=size, end=end)
            (THUMBS / f"{row['id']}.jpg").unlink(missing_ok=True)
        else:
            self.db.execute("INSERT INTO recordings(camera,start,end,trigger,root,path,status,size) "
                            "VALUES(?,?,?,?,?,?,'done',?)", (camera, start, end, kind, str(self.root), path, size))

    # --- Aufnehmen -------------------------------------------------------------
    async def begin(self, camera: str, start: float, trigger: str) -> int:
        """Neue Aufnahme anlegen, bei Störung des NAS im Zwischenspeicher."""
        root = self.root
        pending = not self.ok
        if pending:
            used = self.db.execute("SELECT COALESCE(SUM(size),0) FROM recordings WHERE pending=1").fetchone()[0]
            if used >= self.store.settings["pending_gb"] * GB:
                raise StorageError(f"{self.error}; der Zwischenspeicher ist voll")
            if shutil.disk_usage(PENDING).free < GB:
                raise StorageError(f"{self.error}; auf dem Home-Assistant-Laufwerk ist kein Platz mehr")
        when = datetime.fromtimestamp(start)
        stem = f"{camera}/{when:%Y-%m-%d}/{when:%Y-%m-%d_%H-%M-%S}"
        path, n = stem + ".mp4", 2
        while self.db.execute("SELECT 1 FROM recordings WHERE path=?", (path,)).fetchone():
            path, n = f"{stem}-{n}.mp4", n + 1
        rec_id = self.db.execute(
            "INSERT INTO recordings(camera,start,trigger,root,path,pending) VALUES(?,?,?,?,?,?)",
            (camera, start, trigger, str(root or ""), path, int(pending))).lastrowid
        self.active.add(rec_id)
        return rec_id

    async def append(self, rec_id: int, segment: Path) -> int:
        row = self.row(rec_id)

        def copy(dst: Path) -> int:
            if row["pending"] or Path(row["root"]).is_dir():
                dst.parent.mkdir(parents=True, exist_ok=True)
            with open(segment, "rb") as src, open(dst, "ab") as out:
                shutil.copyfileobj(src, out, 1 << 20)
                return out.tell()

        size = await self.io(copy, self.part(row))
        self.update(rec_id, size=size)
        return size

    async def finish(self, rec_id: int, end: float | None = None) -> None:
        """Rohdaten in MP4 umpacken. Bei NAS-Störung bleibt alles für später liegen."""
        self.active.add(rec_id)
        try:
            row = self.row(rec_id)
            if row is None or row["status"] != "recording":
                return
            if end:
                self.update(rec_id, end=end)
            part, final = self.part(row), self.file(row)
            if not await self.io(part.exists):
                if await self.io(final.exists):  # Neustart genau nach dem Umbenennen
                    self.update(rec_id, status="done", end=row["end"] or end or row["start"],
                                size=(await self.io(final.stat)).st_size)
                else:
                    if not row["pending"]:
                        await self.check()  # fehlt die Datei oder nur das NAS?
                    if row["pending"] or (self.ok and row["root"] == str(self.root)):
                        self._forget(rec_id)
                return
            tmp = final.with_suffix(".tmp")
            info = await self.io(part.stat)
            try:
                await ff.to_mp4(part, tmp)
            except ff.FFError as err:
                if not row["pending"]:
                    await self.check()
                    if not self.ok:
                        return
                _LOG.error("Aufnahme %s ist nicht lesbar: %s", final.name, err)
                self.update(rec_id, status="error", end=end or row["end"] or info.st_mtime)
                return
            await self.io(os.replace, tmp, final)
            size = (await self.io(final.stat)).st_size
            self.update(rec_id, status="done", size=size, end=end or row["end"] or info.st_mtime)
            await self.io(part.unlink)
            _LOG.info("Aufnahme gespeichert: %s (%.1f MB)", final, size / 1e6)
        except OSError as err:
            _LOG.warning("Aufnahme %s wird später fertiggestellt: %s", rec_id, err)
        finally:
            self.active.discard(rec_id)

    # --- Löschen und Aufräumen ---------------------------------------------------
    def _forget(self, rec_id: int) -> None:
        self.db.execute("DELETE FROM recordings WHERE id=?", (rec_id,))
        (THUMBS / f"{rec_id}.jpg").unlink(missing_ok=True)

    async def delete(self, row: sqlite3.Row) -> None:
        if row["id"] in self.active:
            raise StorageError("Die Aufnahme läuft noch")
        file = self.file(row)
        if not row["pending"] and not self.ok:
            raise StorageError(self.error)

        def remove() -> None:
            for path in (file, self.part(row), file.with_suffix(".tmp")):
                path.unlink(missing_ok=True)
            for folder in (file.parent, file.parent.parent):
                try:
                    folder.rmdir()  # klappt nur, wenn leer
                except OSError:
                    break

        await self.io(remove)
        self._forget(row["id"])

    async def cleanup(self) -> None:
        cfg = self.store.settings
        if not self.ok:
            return
        rows = self.db.execute(
            "SELECT * FROM recordings WHERE root=? AND pending=0 AND locked=0 AND status!='recording' ORDER BY start",
            (str(self.root),)).fetchall()
        used = self.db.execute("SELECT COALESCE(SUM(size),0) FROM recordings WHERE root=? AND pending=0",
                               (str(self.root),)).fetchone()[0]
        free, now, count = self.free, time.time(), 0
        for row in rows:
            old = cfg["retention_days"] and row["start"] < now - cfg["retention_days"] * 86400
            over = cfg["max_gb"] and used > cfg["max_gb"] * GB
            # Belegen andere Daten das NAS, bleibt wenigstens der letzte Tag erhalten
            tight = cfg["min_free_gb"] and free < cfg["min_free_gb"] * GB and row["start"] < now - 86400
            if not (old or over or tight):
                break
            await self.delete(row)
            used, free, count = used - row["size"], free + row["size"], count + 1
        if count:
            _LOG.info("Aufgeräumt: %d alte Aufnahmen gelöscht", count)

    async def _recover(self) -> None:
        """Nach Absturz, Neustart oder NAS-Ausfall liegengebliebene Aufnahmen abschließen."""
        for row in self.db.execute("SELECT * FROM recordings WHERE status='recording'").fetchall():
            if row["id"] not in self.active and (row["pending"] or (self.ok and row["root"] == str(self.root))):
                await self.finish(row["id"])

    async def _upload(self) -> None:
        """Zwischengespeicherte Aufnahmen auf das NAS verschieben."""
        for row in self.db.execute("SELECT * FROM recordings WHERE pending=1 AND status='done'").fetchall():
            if not self.ok:
                return
            src, dst = PENDING / row["path"], self.root / row["path"]
            if not src.exists():
                self._forget(row["id"])
                continue

            def move() -> None:
                dst.parent.mkdir(parents=True, exist_ok=True)
                tmp = dst.with_suffix(".tmp")
                shutil.copyfile(src, tmp)
                os.replace(tmp, dst)

            await self.io(move, timeout=900)
            self.update(row["id"], pending=0, root=str(self.root))
            src.unlink()
            _LOG.info("Auf das NAS übertragen: %s", row["path"])

    async def _sync(self) -> None:
        """Verzeichnis mit den Dateien auf dem NAS abgleichen (z. B. nach Neuinstallation)."""
        root = self.root
        if self._synced == str(root):
            return

        def scan() -> dict[str, int]:
            return {str(f.relative_to(root)): f.stat().st_size
                    for f in root.glob("*/*/*.mp4") if FILE_NAME.match(f.name)}

        rows = self.db.execute("SELECT id,path,status FROM recordings WHERE root=? AND pending=0", (str(root),)).fetchall()
        files = await self.io(scan, timeout=600)
        parts = await self.io(lambda: [str(f.relative_to(root)) for f in root.glob("*/*/*.part.ts")], timeout=600)
        await self.check()  # ein gerade getrenntes NAS sieht aus wie ein leeres
        if not self.ok or self.root != root:
            return
        known = {r["path"] for r in self.db.execute("SELECT path FROM recordings WHERE root=?", (str(root),))}
        for row in rows:
            if row["status"] == "done" and row["path"] not in files:
                self._forget(row["id"])
        new = 0
        for path, size in files.items():
            if path in known:
                continue
            name = FILE_NAME.match(Path(path).name)
            start = datetime.strptime(name[1], "%Y-%m-%d_%H-%M-%S").timestamp()
            kind = next((k for k, suffix in DAILY.items() if suffix == name[2]), "")
            self.db.execute(
                "INSERT INTO recordings(camera,start,end,trigger,root,path,status,size) VALUES(?,?,?,?,?,?,'done',?)",
                (path.split("/")[0], start, start + 86400 if kind else None, kind, str(root), path, size))
            new += 1
        for part in parts:
            path = part.removesuffix(".part.ts") + ".mp4"
            if path not in known and path not in files and (name := FILE_NAME.match(Path(path).name)):
                start = datetime.strptime(name[1], "%Y-%m-%d_%H-%M-%S").timestamp()
                self.db.execute("INSERT INTO recordings(camera,start,trigger,root,path) VALUES(?,?,'',?,?)",
                                (path.split("/")[0], start, str(root), path))
        if new:
            _LOG.info("%d vorhandene Aufnahmen auf dem NAS gefunden", new)
        self._synced = str(root)

    async def maintain(self) -> None:
        async with self._maintenance:
            try:
                await self._recover()
                if self.ok:
                    await self._upload()
                    await self._sync()
                    await self.cleanup()
            except (OSError, StorageError) as err:
                _LOG.warning("Wartung unterbrochen: %s", err)

    async def run(self) -> None:
        maintenance: asyncio.Task | None = None
        while True:
            await self.check()
            if maintenance is None or maintenance.done():
                if maintenance and maintenance.exception():
                    _LOG.error("Fehler bei der Wartung", exc_info=maintenance.exception())
                maintenance = asyncio.create_task(self.maintain())
            await asyncio.sleep(15)

    # --- Vorschaubilder ------------------------------------------------------------
    async def thumb(self, row: sqlite3.Row) -> Path | None:
        path = THUMBS / f"{row['id']}.jpg"
        if not path.exists():
            if row["status"] != "done" or not (row["pending"] or self.ok):
                return None
            try:
                path.write_bytes(await ff.grab_jpeg(self.file(row), 480))
            except ff.FFError:
                return None
        return path
