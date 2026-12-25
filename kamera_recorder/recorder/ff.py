"""Hilfsfunktionen rund um ffmpeg."""
from __future__ import annotations

import asyncio
import re
from pathlib import Path


class FFError(Exception):
    pass


def redact(text: str) -> str:
    """Zugangsdaten aus Meldungen entfernen."""
    return re.sub(r"://[^/\s]*@", "://***@", text)


async def terminate(proc: asyncio.subprocess.Process) -> None:
    """Prozess beenden: erst höflich, nach 1,5 Sekunden hart."""
    if proc.returncode is not None:
        return
    try:
        proc.terminate()
        async with asyncio.timeout(1.5):
            await proc.wait()
    except ProcessLookupError:
        pass
    except TimeoutError:
        proc.kill()
        await proc.wait()


async def run(*args: str, timeout: float = 60) -> bytes:
    proc = await asyncio.create_subprocess_exec(
        *args, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        async with asyncio.timeout(timeout):
            out, err = await proc.communicate()
    except TimeoutError:
        raise FFError("Zeitüberschreitung") from None
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode:
        lines = err.decode(errors="replace").strip().splitlines()
        raise FFError(redact(lines[-1]) if lines else f"ffmpeg-Fehler {proc.returncode}")
    return out


def input_args(url: str, headers: str = "") -> list[str]:
    if url.lower().startswith("rtsp"):
        return ["-rtsp_transport", "tcp", "-timeout", "15000000", "-i", url]
    extra = ["-headers", headers] if headers else []
    return ["-rw_timeout", "15000000", *extra, "-i", url]


async def video_codec(source: list[str] | Path) -> str:
    args = ["-i", str(source)] if isinstance(source, Path) else source
    out = await run("ffprobe", "-v", "error", *args, "-select_streams", "v:0",
                    "-show_entries", "stream=codec_name", "-of", "csv=p=0", timeout=30)
    return out.decode().strip().splitlines()[0].strip(",") if out.strip() else ""


async def video_size(path: Path) -> tuple[int, int]:
    out = await run("ffprobe", "-v", "error", "-i", str(path), "-select_streams", "v:0",
                    "-show_entries", "stream=width,height", "-of", "csv=p=0", timeout=30)
    try:
        width, height = out.decode().split()[0].strip(",").split(",")[:2]
        return int(width), int(height)
    except (IndexError, ValueError):
        raise FFError("Bildgröße nicht lesbar") from None


async def grab_jpeg(source: list[str] | Path, width: int = 960, timeout: float = 25) -> bytes:
    args = ["-i", str(source)] if isinstance(source, Path) else source
    out = await run("ffmpeg", "-v", "error", "-nostdin", *args, "-map", "0:v:0", "-frames:v", "1",
                    "-vf", f"scale='min({width},iw)':-2", "-q:v", "4",
                    "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1", timeout=timeout)
    if not out:
        raise FFError("Kein Bild erhalten")
    return out


async def to_mp4(src: Path, dst: Path) -> None:
    """MPEG-TS ohne Neukodierung in MP4 umpacken."""
    codec = await video_codec(src)
    if not codec:
        raise FFError("Aufnahme enthält kein Bild")
    tag = ["-tag:v", "hvc1"] if codec == "hevc" else []  # sonst spielt Apple H.265 nicht ab
    await run("ffmpeg", "-v", "error", "-nostdin", "-y", "-fflags", "+genpts", "-i", str(src),
              "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy", *tag,
              "-avoid_negative_ts", "make_zero", "-f", "mp4", str(dst), timeout=900)
