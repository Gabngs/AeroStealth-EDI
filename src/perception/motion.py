"""Candidatos a enemigo por MOVIMIENTO: lo que cambia entre cuadros después de descontar el movimiento de la cámara.
No sabe qué es cada cosa; la confirmación la da el juego (flechas verdes al pasar la mira). Sirve para jugar sin
modelo entrenado en un mapa nuevo y para proponer cajas al etiquetar.

    det = MotionDetector()
    boxes = det.detect(frame, t)      # [(x1, y1, x2, y2, puntuación 0-1)] en píxeles del cuadro
"""
from collections import deque

import cv2
import numpy as np

SCALE = 0.5                          # se trabaja a mitad de resolución
GAPS_S = (0.2, 0.45)                 # se compara con un cuadro de hace ~0,2 s y otro de ~0,45 s
DIFF_THR = 20                        # cambio mínimo de gris (0-255)
SIDE = (14, 170)                     # lado mínimo y máximo de una caja, en píxeles a 1920 de ancho
MAX_SHIFT = 120                      # desplazamiento de cámara (px a 1920) que ya no se intenta compensar
BUSY = 0.12                          # si cambia más de esta fracción de la escena, la cámara está girando: sin candidatos
# zonas que nunca son enemigos (fracciones x1, y1, x2, y2): HUD y personaje propio
IGNORE = [
    (0.00, 0.00, 1.00, 0.095),       # barra de vida del objetivo y avisos
    (0.00, 0.00, 0.21, 0.18),        # vida / energía / buffs
    (0.89, 0.00, 1.00, 0.31),        # radar y minimapa
    (0.00, 0.855, 0.20, 1.00),       # chat
    (0.82, 0.855, 1.00, 1.00),       # registro de objetos
    (0.40, 0.94, 0.60, 1.00),        # barra de habilidades
    (0.39, 0.51, 0.61, 0.76),        # personaje propio y sus drones
]


class MotionDetector:
    def __init__(self, ignore=IGNORE, max_det: int = 30):
        self.ignore, self.max_det = ignore, max_det
        self.hist: deque = deque()   # (t, gris reducido)
        self.moving_camera = False

    def reset(self) -> None:
        self.hist.clear()

    def _past(self, t: float, gap: float):
        """El cuadro guardado más reciente con al menos `gap` segundos de antigüedad."""
        for old_t, g in reversed(self.hist):
            if t - old_t >= gap:
                return g
        return None

    @staticmethod
    def _align(prev, cur):
        """`prev` desplazado para que coincida con `cur` (traslación global), o None si la cámara saltó demasiado."""
        a, b = prev[::2, ::2].astype(np.float32), cur[::2, ::2].astype(np.float32)
        (dx, dy), _ = cv2.phaseCorrelate(a, b, cv2.createHanningWindow(a.shape[::-1], cv2.CV_32F))
        dx, dy = dx * 2, dy * 2
        if np.hypot(dx, dy) > MAX_SHIFT * SCALE:
            return None
        if np.hypot(dx, dy) < 0.7:
            return prev
        m = np.float32([[1, 0, dx], [0, 1, dy]])
        return cv2.warpAffine(prev, m, (cur.shape[1], cur.shape[0]), borderMode=cv2.BORDER_REPLICATE)

    def detect(self, frame, t: float, cursor=None) -> list:
        """`t` en segundos (reloj creciente). `cursor` (x, y) en el cuadro: se ignora la zona de la mira."""
        small = cv2.resize(frame, None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_AREA)
        gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (3, 3), 0)
        past = [self._past(t, g) for g in GAPS_S]
        self.hist.append((t, gray))
        while self.hist and t - self.hist[0][0] > GAPS_S[-1] * 3:
            self.hist.popleft()
        if any(p is None for p in past):
            return []
        diffs = []
        for p in past:
            aligned = self._align(p, gray)
            if aligned is None:
                self.moving_camera = True
                return []
            diffs.append(cv2.absdiff(gray, aligned))
        d = cv2.min(*diffs)                                  # cambió respecto a los dos: marca dónde está AHORA
        h, w = d.shape
        for x1, y1, x2, y2 in self.ignore:
            d[int(y1 * h):int(y2 * h), int(x1 * w):int(x2 * w)] = 0
        if cursor is not None:
            cv2.circle(d, (int(cursor[0] * SCALE), int(cursor[1] * SCALE)), int(55 * SCALE * w / 960), 0, -1)
        mask = (d > DIFF_THR).astype(np.uint8)
        self.moving_camera = mask.mean() > BUSY
        if self.moving_camera:
            return []
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
        mask = cv2.dilate(mask, np.ones((7, 9), np.uint8))   # une las partes de un mismo enemigo
        n, lab, st, _ = cv2.connectedComponentsWithStats(mask)
        k = frame.shape[1] / 1920.0
        out = []
        for i in range(1, n):
            x, y, bw, bh, area = st[i]
            fw, fh = bw / SCALE, bh / SCALE
            if not (SIDE[0] * k <= min(fw, fh) and max(fw, fh) <= SIDE[1] * k) or area < 0.3 * bw * bh:
                continue
            score = float(min(1.0, d[y:y + bh, x:x + bw][lab[y:y + bh, x:x + bw] == i].mean() / 60.0))
            out.append((x / SCALE, y / SCALE, (x + bw) / SCALE, (y + bh) / SCALE, score))
        return sorted(out, key=lambda b: -b[4] * (b[2] - b[0]) * (b[3] - b[1]))[: self.max_det]
