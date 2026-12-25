"""Erkennt Personen, Fahrzeuge und Tiere lokal mit YOLOX-nano (Apache 2.0).

Gezählt wird nur, was sich mit der Bewegung im Bild überschneidet. Ein
geparktes Auto löst deshalb nichts aus, wenn sich daneben ein Baum bewegt.
"""
from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import ff

_LOG = logging.getLogger("objects")
MODEL = Path(__file__).parent / "model" / "yolox_nano.onnx"
SIZE = 416
SCORE = 0.45
CLASSES = {"person": [0], "vehicle": [1, 2, 3, 5, 7], "animal": list(range(14, 24))}

Box = tuple[float, float, float, float]  # x1, y1, x2, y2 als Anteil des Bildes

_pool = ThreadPoolExecutor(1, "objects")  # eine Auswertung zur Zeit, schont kleine Rechner
_session = None
error = ""


def _grid() -> tuple[np.ndarray, np.ndarray]:
    cells, strides = [], []
    for stride in (8, 16, 32):
        n = SIZE // stride
        ys, xs = np.mgrid[:n, :n]
        cells.append(np.stack([xs, ys], -1).reshape(-1, 2))
        strides.append(np.full((n * n, 1), stride))
    return np.concatenate(cells), np.concatenate(strides)


CELLS, STRIDES = _grid()


def _load() -> None:
    global _session, error
    if _session or error:
        return
    try:
        import onnxruntime
        opts = onnxruntime.SessionOptions()
        opts.intra_op_num_threads = 2
        _session = onnxruntime.InferenceSession(str(MODEL), opts, providers=["CPUExecutionProvider"])
        _LOG.info("Objekterkennung bereit")
    except Exception as err:  # noqa: BLE001 - ohne Modell läuft die App mit reiner Bewegung weiter
        error = f"Objekterkennung nicht verfügbar: {err}"
        _LOG.error(error)


async def ready() -> bool:
    await asyncio.get_running_loop().run_in_executor(_pool, _load)
    return _session is not None


def _infer(image: np.ndarray) -> list[tuple[str, float, np.ndarray]]:
    """Bild 416x416 BGR auswerten; Rahmen in Pixeln."""
    data = image.transpose(2, 0, 1)[None].astype(np.float32)
    out = _session.run(None, {_session.get_inputs()[0].name: data})[0][0]
    found = []
    for name, ids in CLASSES.items():
        score = out[:, 4] * out[:, [5 + i for i in ids]].max(axis=1)
        for i in np.where(score >= SCORE)[0]:
            center = (out[i, :2] + CELLS[i]) * STRIDES[i]
            half = np.exp(out[i, 2:4]) * STRIDES[i] / 2
            found.append((name, float(score[i]), np.concatenate([center - half, center + half])))
    return found


def overlaps(a, b: Box) -> bool:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return False
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return w * h >= 0.2 * small


def crop_for(moving: Box, width: int, height: int) -> tuple[int, int, int]:
    """Quadratischer Ausschnitt um die Bewegung: so werden auch entfernte Objekte erkannt."""
    x1, y1, x2, y2 = moving[0] * width, moving[1] * height, moving[2] * width, moving[3] * height
    side = int(min(max(1.5 * (x2 - x1), 1.5 * (y2 - y1), 0.35 * height, 64), width, height))
    x = int(min(max((x1 + x2 - side) / 2, 0), width - side))
    y = int(min(max((y1 + y2 - side) / 2, 0), height - side))
    return x, y, side


async def detect(segment: Path, size: tuple[int, int], moving: Box) -> set[str]:
    """Objekte im bewegten Bereich eines Videosegments."""
    if not await ready():
        return set()
    width, height = size
    x, y, side = crop_for(moving, width, height)
    fit = f"scale={SIZE}:{SIZE}:force_original_aspect_ratio=decrease,pad={SIZE}:{SIZE}:0:0:color=0x727272,setsar=1"
    raw = await ff.run(
        "ffmpeg", "-v", "error", "-nostdin", "-i", str(segment), "-filter_complex",
        f"[0:v:0]fps=1,split[a][b];[a]{fit}[full];[b]crop={side}:{side}:{x}:{y},{fit}[part];[full][part]vstack",
        "-frames:v", "3", "-pix_fmt", "bgr24", "-f", "rawvideo", "pipe:1", timeout=30)
    frames = np.frombuffer(raw, np.uint8)
    count = len(frames) // (2 * SIZE * SIZE * 3)
    frames = frames[:count * 2 * SIZE * SIZE * 3].reshape(count * 2, SIZE, SIZE, 3)
    full = max(width, height) / SIZE
    names: set[str] = set()
    for i, image in enumerate(frames):
        scale, dx, dy = (side / SIZE, x, y) if i % 2 else (full, 0, 0)
        for name, _, box in await asyncio.get_running_loop().run_in_executor(_pool, _infer, image):
            box = box * scale + [dx, dy, dx, dy]
            if overlaps(box / [width, height, width, height], moving):
                names.add(name)
    return names
