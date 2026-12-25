"""Bewegungserkennung auf kleinen Graustufenbildern.

Das Bild wird in 80x45 Blöcke gemittelt (unterdrückt Rauschen) und mit einem
langsam mitlaufenden Hintergrund verglichen.
"""
from __future__ import annotations

import time
from collections import deque

import numpy as np

from .config import GRID_H, GRID_W

WIDTH, HEIGHT, FPS = 320, 180, 5
FRAME_BYTES = WIDTH * HEIGHT
BW, BH = 80, 45


class MotionDetector:
    WARMUP = 10
    HITS = 2

    def __init__(self, sensitivity: int, mask: list[int]) -> None:
        s = (min(10, max(1, sensitivity)) - 1) / 9
        self.threshold = 28 - 22 * s  # Helligkeitsänderung je Block
        self.min_ratio = 0.03 * (0.0015 / 0.03) ** s  # Anteil veränderter Blöcke
        blocked = set(mask)
        self.active = np.array(
            [[(r * GRID_H // BH) * GRID_W + c * GRID_W // BW not in blocked
              for c in range(BW)] for r in range(BH)])
        self.cells = max(1, int(self.active.sum()))
        self.bg: np.ndarray | None = None
        self.seen = self.hits = 0
        self.regions: deque = deque(maxlen=60 * FPS)  # (Zeit, bewegter Bereich)
        self.level = 0.0  # 1.0 = Auslöseschwelle

    def reset(self) -> None:
        """Hintergrund neu lernen, etwa nachdem die Kamera geschwenkt wurde."""
        self.bg = None
        self.seen = self.hits = 0
        self.level = 0.0

    def feed(self, raw: bytes) -> bool:
        frame = (np.frombuffer(raw, np.uint8).reshape(BH, HEIGHT // BH, BW, WIDTH // BW)
                 .mean(axis=(1, 3), dtype=np.float32))
        if self.bg is None:
            self.bg = frame.copy()
        self.seen += 1
        delta = frame - self.bg
        # Gleichmäßige Belichtungsänderung herausrechnen
        delta_adj = np.abs(delta - np.median(delta))
        changed = (delta_adj > self.threshold) & self.active
        ratio = float(changed.sum()) / self.cells
        if self.seen <= self.WARMUP:
            self.bg += 0.3 * delta
            return False
        if ratio > 0.6:  # Licht an/aus oder Umschalten auf Nachtsicht
            self.bg = frame.copy()
            self.hits, self.level = 0, 0.0
            return False
        self.bg += np.where(changed, 0.02, 0.05) * delta
        self.level = ratio / self.min_ratio
        self.hits = self.hits + 1 if self.level >= 1 else 0
        if self.level >= 1:
            ys, xs = np.where(changed)
            self.regions.append((time.time(), (xs.min() / BW, ys.min() / BH, (xs.max() + 1) / BW, (ys.max() + 1) / BH)))
        return self.hits >= self.HITS

    def region(self, start: float, end: float) -> tuple[float, float, float, float] | None:
        """Bereich, in dem sich zwischen zwei Zeitpunkten etwas bewegt hat."""
        boxes = [b for t, b in self.regions if start <= t <= end]
        if not boxes:
            return None
        x1, y1, x2, y2 = zip(*boxes)
        return float(min(x1)), float(min(y1)), float(max(x2)), float(max(y2))
