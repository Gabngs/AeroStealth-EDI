"""Lectura del HUD del juego a partir de un cuadro: vida del objetivo y si hay un enemigo fijado.
Las posiciones son relativas al cuadro, así que sirven en ventana y a pantalla completa."""
import cv2
import numpy as np

# la barra de vida del objetivo está arriba y centrada; su altura cambia entre ventana (con barra de título)
# y pantalla completa, así que se busca en toda la franja superior
HP_AREA = (0.38, 0.0, 0.62, 0.11)   # x1, y1, x2, y2 relativos
FILL_V = (110, 175)                  # brillo del rojo de la vida que queda
EMPTY_V = (30, 90)                   # brillo del rojo oscuro de la vida perdida (los topes brillantes se ignoran)


def target_hp(frame) -> float | None:
    """Fracción de vida del objetivo (0-1), o None si no hay barra (nada fijado)."""
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = HP_AREA
    roi = frame[int(h * y1):int(h * y2), int(w * x1):int(w * x2)]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    red = ((hsv[..., 0] < 8) | (hsv[..., 0] > 172)) & (hsv[..., 1] > 150) & (hsv[..., 2] > 30)
    rows = red.sum(1) > roi.shape[1] * 0.5
    if not rows.any():
        return None
    # tramo de filas más largo = la barra (así no cuentan el texto ni los bordes)
    best, start, cur = (0, 0), None, 0
    for i, r in enumerate(list(rows) + [False]):
        if r and start is None:
            start = i
        if not r and start is not None:
            if i - start > best[1] - best[0]:
                best = (start, i)
            start = None
    a, b = best
    mid = slice(a + (b - a) // 4, b - (b - a) // 4 or b)
    v = np.median(hsv[mid, :, 2], axis=0)                  # brillo por columna
    ok = red[mid].mean(0) > 0.5
    fill = ok & (v >= FILL_V[0]) & (v <= FILL_V[1])
    empty = ok & (v >= EMPTY_V[0]) & (v <= EMPTY_V[1])
    n = fill.sum() + empty.sum()
    if n < roi.shape[1] * 0.4:
        return None
    return float(fill.sum() / n)


def locked(frame) -> bool:
    """Hay enemigo fijado si hay barra de vida arriba."""
    return target_hp(frame) is not None


def green_arrows(frame, hsv=None):
    """Centro (x, y) del enemigo fijado: el punto medio entre las dos flechas verdes ▶ ◀ de sus costados, o None."""
    h, w = frame.shape[:2]
    if hsv is None:
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    m = cv2.inRange(hsv, (30, 150, 150), (50, 255, 255))
    m[: int(0.05 * h)] = 0
    m[int(0.88 * h):] = 0
    m[int(0.28 * h):int(0.40 * h), int(0.90 * w):] = 0           # el "3600" del HUD es del mismo verde
    n, _, st, c = cv2.connectedComponentsWithStats(m)
    k = w / 1917.0
    pts = [(c[i][0], c[i][1]) for i in range(1, n)
           if 100 * k * k <= st[i, 4] <= 600 * k * k and 10 * k <= st[i, 2] <= 30 * k and 10 * k <= st[i, 3] <= 30 * k]
    pairs = [(a, b) for a in pts for b in pts if a[0] < b[0] and abs(a[1] - b[1]) <= 4 * k and 90 * k <= b[0] - a[0] <= 280 * k]
    if len(pairs) != 1:
        return None
    (ax, ay), (bx, by) = pairs[0]
    return (ax + bx) / 2, (ay + by) / 2


AGGRO_DY = 100        # el enemigo que te marca está ~100 px (a 1917 de ancho) debajo de su cartel "▶▶ nombre ◀◀"


def _double(pts, a, k: float) -> bool:
    """Cada lado del cartel tiene DOS triángulos rojos juntos (▶▶ / ◀◀): hay otro al lado, a la misma altura."""
    return any(p is not a and abs(p[1] - a[1]) <= 4 * k and 6 * k <= abs(p[0] - a[0]) <= 30 * k for p in pts)


def red_arrows(frame, hsv=None) -> list[tuple[float, float]]:
    """Posiciones (x, y) de los enemigos que te están marcando: cartel con flechas rojas ▶▶ nombre ◀◀,
    y el enemigo ~100 px debajo del texto. Lista vacía si nadie te marca."""
    h, w = frame.shape[:2]
    k = w / 1917.0
    if hsv is None:
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    m = cv2.inRange(hsv, (0, 201, 201), (5, 255, 255)) | cv2.inRange(hsv, (175, 201, 201), (179, 255, 255))   # rojo (más rápido que numpy)
    m[: int(0.10 * h)] = 0                                         # barra de vida del objetivo y título
    m[:int(0.28 * h), : int(0.22 * w)] = 0                         # círculo de vida/energía
    m[:int(0.28 * h), int(0.88 * w):] = 0                          # radar
    m[int(0.86 * h):] = 0
    n, _, st, c = cv2.connectedComponentsWithStats(m)
    pts = [(c[i][0], c[i][1]) for i in range(1, n)
           if 40 * k * k <= st[i, 4] <= 400 * k * k and 6 * k <= st[i, 2] <= 26 * k and 8 * k <= st[i, 3] <= 26 * k]
    found: list[tuple[float, float]] = []
    for a in pts:
        for b in pts:
            if a[0] < b[0] and abs(a[1] - b[1]) <= 4 * k and 120 * k <= b[0] - a[0] <= 360 * k and _double(pts, a, k) and _double(pts, b, k):
                x, y = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2 + AGGRO_DY * k
                if all(abs(x - fx) > 40 * k or abs(y - fy) > 40 * k for fx, fy in found):
                    found.append((x, y))
    return found


def siege_active(frame) -> bool | None:
    """True/False según el icono de Siege Mode en la fila de buffs activos (arriba a la izquierda); None sin HUD."""
    sc = buff_scores(frame, ["siege_mode"])
    return None if sc is None else sc["siege_mode"] >= BUFF_THR


# ---------- munición (arriba a la izquierda): 5 dígitos azul claro bajo cada barra naranja ----------
_DIGITS = None
CELL = (10, 14)                 # tamaño normalizado de cada dígito (ancho, alto)


def _orange(bgr):
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    return ((hsv[..., 0] < 18) | (hsv[..., 0] > 170)) & (hsv[..., 1] > 150) & (hsv[..., 2] > 150)


BARS_END = 252            # las dos barras terminan antes de esta columna; los iconos de buffs empiezan después
BAR_GAP = 124             # la barra de munición avanzada empieza estos píxeles (a 1920) a la derecha de la estándar


def _ammo_anchor(frame):
    """(primera fila, última fila, columna donde empieza la barra estándar) de las barras naranjas sobre la munición,
    o None si no se ve el HUD. Todo lo de arriba a la izquierda se mide desde aquí: la altura cambia ~30 px entre
    ventana (con barra de título) y pantalla completa. Las barras se vacían con el calor, así que basta con un trozo de
    cualquiera de las dos (siempre se llenan desde la izquierda)."""
    h, w = frame.shape[:2]
    k = w / 1920.0
    m = _orange(frame[: int(0.062 * h), : int(BARS_END * k)])      # sin llegar a los iconos de buffs (algunos son naranjas)
    m[:, : int(28 * k)] = False            # icono de balas: con poca munición se pone rojo y descolocaba el comienzo de la barra
    rows = np.where(m.sum(1) >= 12 * k)[0]
    for group in np.split(rows, np.where(np.diff(rows) > 2)[0] + 1):
        if not 2 <= len(group) <= 7 * k:                   # la barra es fina; el círculo de vida (mismo color) no
            continue
        cols = np.where(m[group[0]:group[-1] + 1].sum(0) >= 2)[0]
        cols = cols[cols > 20 * k]
        if not len(cols):
            continue
        left = cols[0] if cols[0] < 100 * k else cols[0] - BAR_GAP * k   # estándar vacía: se deduce de la avanzada
        if not 25 * k <= left <= 44 * k:                  # naranja del escenario detrás del HUD (franjas del hangar)
            continue
        return int(group[0]), int(group[-1]), int(left)
    return None


# (brillo mínimo, saturación máxima) que se prueban en orden: con fondos claros detrás del HUD hay que exigir más
DIGIT_THR = ((170, 170), (200, 130), (225, 110), (240, 90))


def _digit_cells(hsv, k: float):
    """Los 5 dígitos de un contador (recortes binarios normalizados) o None. Cada dígito es una mancha clara separada del
    fondo por su contorno oscuro: se eligen por tamaño y por estar en la misma fila, así el fondo claro no estorba."""
    for v_min, s_max in DIGIT_THR:
        mk = ((hsv[..., 2] > v_min) & (hsv[..., 1] < s_max)).astype(np.uint8)
        n, lab, st, _ = cv2.connectedComponentsWithStats(mk)
        blobs = [i for i in range(1, n) if 8 * k <= st[i, 3] <= 15 * k and st[i, 2] <= 14 * k and st[i, 4] >= 6 * k * k]
        if len(blobs) < 5:
            continue
        top = float(np.median([st[i, 1] for i in blobs]))
        blobs = sorted((i for i in blobs if abs(st[i, 1] - top) <= 2 * k), key=lambda i: st[i, 0])
        if len(blobs) != 5:
            continue
        r0 = min(st[i, 1] for i in blobs)
        r1 = max(st[i, 1] + st[i, 3] for i in blobs)
        cells = []
        for i in blobs:
            x, bw = st[i, 0], st[i, 2]
            crop = (lab[r0:r1, x:x + bw] == i).astype(np.float32)      # alto común de la fila: la forma no cambia
            cells.append(cv2.resize(crop, CELL, interpolation=cv2.INTER_AREA))
        return cells
    return None


def _ammo_cells(frame):
    """[celdas_std, celdas_avanzada]: cada una son 5 recortes de dígitos o None si no se pudo separar; None sin HUD."""
    k = frame.shape[1] / 1920.0
    anchor = _ammo_anchor(frame)
    if anchor is None:
        return None
    _, bottom, left = anchor
    y0, y1 = int(bottom + 4 * k), int(bottom + 24 * k)
    out = []
    for bar in (0, BAR_GAP):
        x0, x1 = int(left + (bar + 20) * k), int(left + (bar + 98) * k)
        out.append(_digit_cells(cv2.cvtColor(frame[y0:y1, max(0, x0):x1], cv2.COLOR_BGR2HSV), k))
    return out


def _load_digits():
    """(muestras, dígito de cada una): las reales de assets/digit_samples.npz más las plantillas de assets/digits.npz."""
    global _DIGITS
    if _DIGITS is None:
        from .config import ROOT
        cells, names = [], []
        p = ROOT / "assets" / "digits.npz"
        if p.exists():
            for name, t in np.load(p).items():
                cells.append(t)
                names.append(name)
        p = ROOT / "assets" / "digit_samples.npz"
        if p.exists():
            data = np.load(p)
            cells += list(data["x"].astype(np.float32) / 255)
            names += [str(d) for d in data["y"]]
        _DIGITS = (np.stack([c.ravel() for c in cells]), names) if cells else (None, [])
    return _DIGITS


def ammo_counts(frame):
    """(munición estándar, munición avanzada) leídas de la pantalla; cada una es un int o None si no se pudo leer."""
    cells, (lib, names) = _ammo_cells(frame), _load_digits()
    if cells is None or lib is None:
        return None, None
    vals = []
    for five in cells:
        digits = []
        for c in five or []:
            err = np.abs(lib - c.ravel()).mean(1)                      # la muestra más parecida decide el dígito
            i = int(err.argmin())
            digits.append(names[i] if err[i] < 0.25 else None)
        vals.append(int("".join(digits)) if digits and None not in digits else None)
    return vals[0], vals[1]


# ---------- barra de habilidades (abajo al centro) y buffs activos (arriba a la izquierda) ----------
_ICONS: dict = {}


def _icon(name: str):
    if name not in _ICONS:
        from .config import ROOT
        _ICONS[name] = cv2.imread(str(ROOT / "assets" / "skills" / f"{name}.png"))
    return _ICONS[name]


# Ítems con contador: el número (arriba a la derecha) y "FULL" (abajo) cambian con la cantidad, así que no se comparan.
# (y0, y1, x0, x1) en píxeles de la plantilla de 30x30 que se ignoran.
_IGNORE = {"ammo_recharge_box": [(0, 11, 8, 30), (20, 30, 0, 30)]}


def _bar_match(strip, name: str, k: float):
    t = _icon(name)
    if t is None:
        return 0.0, 0
    mask = None
    if name in _IGNORE:
        mask = np.full(t.shape, 255, np.uint8)
        for y0, y1, x0, x1 in _IGNORE[name]:
            mask[y0:y1, x0:x1] = 0
    if abs(k - 1) > 0.03:
        t = cv2.resize(t, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        if mask is not None:
            mask = cv2.resize(mask, (t.shape[1], t.shape[0]), interpolation=cv2.INTER_NEAREST)
    if t.shape[0] >= strip.shape[0] or t.shape[1] >= strip.shape[1]:
        return 0.0, 0
    res = cv2.matchTemplate(strip, t, cv2.TM_CCOEFF_NORMED, mask=mask) if mask is not None \
        else cv2.matchTemplate(strip, t, cv2.TM_CCOEFF_NORMED)
    res = np.nan_to_num(res, nan=0.0, posinf=0.0, neginf=0.0)
    _, mx, _, loc = cv2.minMaxLoc(res)
    return float(mx), loc[0]


def skill_key(frame, name: str, thr: float = 0.8):
    """Tecla (1-9, 0 = décimo) del icono `name` en la barra de habilidades visible, o None si esta barra no lo tiene.
    Siege va siempre en el slot 1 de todas las barras: sirve de ancla para calcular el slot."""
    h, w = frame.shape[:2]
    k = w / 1920.0
    strip = frame[int(0.86 * h):h, int(0.38 * w):int(0.64 * w)]
    ms, xs = _bar_match(strip, "siege_mode", k)
    if ms < 0.85:
        return None
    m, x = _bar_match(strip, name, k)
    if m < thr:
        return None
    slot = round((x - xs) / (31.0 * k)) + 1
    return None if not 1 <= slot <= 10 else str(slot % 10)


BUFF_PX = 19              # lado de los iconos de buffs activos (arriba a la izquierda) a 1920 de ancho
BUFF_TOP = 0.62           # parte superior del icono que se compara: abajo va el texto del tiempo restante
BUFF_THR = 0.75


def buff_scores(frame, names) -> dict[str, float] | None:
    """Parecido (0-1) de cada icono de skill con lo que hay en la fila de buffs activos, o None si no se ve el HUD."""
    h, w = frame.shape[:2]
    k = w / 1920.0
    anchor = _ammo_anchor(frame)
    if anchor is None:
        return None
    top = anchor[0]
    strip = frame[max(0, int(top - 8 * k)):int(top + 24 * k), int(0.12 * w):int(0.32 * w)]
    out = {}
    for name in names:
        t = _icon(name)
        best = 0.0
        for side in (BUFF_PX - 1, BUFF_PX, BUFF_PX + 1):
            if t is None:
                break
            n = max(8, int(round(side * k)))
            part = cv2.resize(t, (n, n), interpolation=cv2.INTER_AREA)[1:int(n * BUFF_TOP), 1:n - 1]
            if part.shape[0] < strip.shape[0] and part.shape[1] < strip.shape[1]:
                best = max(best, float(cv2.matchTemplate(strip, part, cv2.TM_CCOEFF_NORMED).max()))
        out[name] = best
    return out


def missing_buffs(frame, names) -> list[str] | None:
    """Los buffs de `names` que NO están activos ahora, o None si no se ve el HUD."""
    sc = buff_scores(frame, names)
    return None if sc is None else [n for n in names if sc[n] < BUFF_THR]


# ---------- números de daño: dígitos naranjas que suben sobre el objetivo cada vez que un disparo le hace daño ----------
def damage_numbers(frame, anchor) -> bool:
    """True si encima del objetivo en `anchor` (centro de las flechas verdes o la mira) hay números de daño: al menos 3
    dígitos naranjas de unos 18x21 px (a 1920) en fila. Es la señal más directa de que se le está pegando."""
    if anchor is None:
        return False
    h, w = frame.shape[:2]
    k = w / 1920.0
    x, y = anchor
    x0, x1 = max(0, int(x - 90 * k)), min(w, int(x + 130 * k))
    y0, y1 = max(int(0.085 * h), int(y - 270 * k)), max(0, int(y - 102 * k))     # sin la barra de vida ni "HEAVY"
    if y1 - y0 < 20 * k or x1 - x0 < 60 * k:
        return False
    m = cv2.inRange(cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGR2HSV), (15, 100, 170), (27, 215, 255))
    n, _, st, _ = cv2.connectedComponentsWithStats(m)
    digits = [(st[i, 0], st[i, 1] + st[i, 3]) for i in range(1, n)
              if 17 * k <= st[i, 3] <= 30 * k and 6 * k <= st[i, 2] <= 24 * k and st[i, 4] >= 60 * k * k]
    for _, base in digits:
        row = sorted(px for px, pb in digits if abs(pb - base) <= 4 * k)
        run = 1
        for a, b in zip(row, row[1:]):
            run = run + 1 if 22 * k <= b - a <= 46 * k else 1
            if run >= 3:
                return True
    return False


# ---------- calor del arma estándar: barra naranja ----------
def heat_bar(frame):
    """Fracción (0-1) que queda de la barra naranja sobre la munición estándar (se vacía al recalentarse el arma),
    o None si no se ve el HUD. La barra mide ~88 px a 1920 de ancho."""
    k = frame.shape[1] / 1920.0
    anchor = _ammo_anchor(frame)
    if anchor is None:
        return None
    top, bottom, left = anchor
    cols = np.where(_orange(frame[top:bottom + 1, max(0, left):int(left + 95 * k)]).any(0))[0]
    return 0.0 if not len(cols) else float(min(1.0, (cols[-1] + 1) / (88 * k)))


# ---------- distancia al objetivo fijado: número blanco con borde negro bajo el anillo ----------
_DIST = None


def _dist_cells(frame, anchor):
    """Recortes normalizados (10x14) de los dígitos del número que sale bajo el objetivo fijado; `anchor` = centro de las
    flechas verdes. Lista vacía si no se ve ningún número."""
    h, w = frame.shape[:2]
    k = w / 1920.0
    ax, ay = int(anchor[0]), int(anchor[1])
    y0, y1 = max(0, int(ay + 55 * k)), min(h, int(ay + 100 * k))
    x0, x1 = max(0, int(ax - 70 * k)), min(w, int(ax + 70 * k))
    if y1 <= y0 or x1 <= x0:
        return []
    hsv = cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    mk = ((hsv[..., 2] > 140) & (hsv[..., 1] < 60)).astype(np.uint8)
    dark = hsv[..., 2] < 80
    n, lab, st, _ = cv2.connectedComponentsWithStats(mk)
    ker = np.ones((5, 5), np.uint8)
    blobs = []
    for i in range(1, n):
        if not (9 * k <= st[i, 3] <= 17 * k and st[i, 2] <= 12 * k and st[i, 4] >= 8 * k * k):
            continue
        one = (lab == i).astype(np.uint8)
        ring = (cv2.dilate(one, ker) > 0) & (one == 0)
        if dark[ring].mean() >= 0.35:                      # el contorno negro separa el texto de un fondo claro
            blobs.append(i)
    if not blobs:
        return []
    top = int(np.median([st[i, 1] for i in blobs]))
    blobs = sorted((i for i in blobs if abs(st[i, 1] - top) <= 3 * k), key=lambda i: st[i, 0])   # una sola fila de texto
    if not 3 <= len(blobs) <= 4:
        return []
    r0 = min(st[i, 1] for i in blobs)
    r1 = max(st[i, 1] + st[i, 3] for i in blobs)
    cells = []
    for i in blobs:
        x, bw = st[i, 0], st[i, 2]
        crop = (lab[r0:r1, x:x + bw] == i).astype(np.float32)
        cells.append(cv2.resize(crop, CELL, interpolation=cv2.INTER_AREA))
    return cells


def _load_dist():
    global _DIST
    if _DIST is None:
        from .config import ROOT
        p = ROOT / "assets" / "dist_digits.npz"
        _DIST = dict(np.load(p)) if p.exists() else {}
    return _DIST


def target_distance(frame, anchor):
    """Distancia (int) al objetivo fijado leída del número bajo el anillo, o None si no se ve o algún dígito no se conoce."""
    if anchor is None:
        return None
    cells, lib = _dist_cells(frame, anchor), _load_dist()
    if not cells or not lib:
        return None
    out = ""
    for c in cells:
        d, best = None, 1e9
        for name, t in lib.items():
            e = float(np.abs(c - t).mean())
            if e < best:
                d, best = name, e
        if d is None or best >= 0.25:
            return None
        out += d
    return int(out)
