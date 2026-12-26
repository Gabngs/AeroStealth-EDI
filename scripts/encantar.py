"""Encantador automático del Laboratorio: quita prefijo/sufijo y los vuelve a tirar hasta cumplir la meta.
El arma (por UID) y las cartas se fijan antes con la interfaz (scripts/encantar_ui.py) o con --capturar.
Uso (como administrador, con el Laboratorio abierto):
  python scripts/encantar.py --max 1           # prueba con un solo intento
  python scripts/encantar.py --max 200         # bucle; parada: botón lateral del mouse (XBUTTON2) o Legend of Legend
Ciclo: arma + Prefix/Suffix Removal -> ✓ -> ✓(vuelve al inventario) -> arma + Prefix/Suffix Gamble -> ✓ -> ✓ -> leer tooltip."""
import ctypes
import difflib
import json
import re
import sys
import time
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
ctypes.windll.shcore.SetProcessDpiAwareness(2)

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from src import catalogo  # noqa: E402
from src.capture import ScreenCapture, find_hwnd  # noqa: E402
from src.config import ROOT, load_config  # noqa: E402
from src.killswitch import start_killswitch  # noqa: E402
from src.mouse import click, double_click, glide_to  # noqa: E402
from src.ocr import read_lines
from src.metas import _OPS, done, name_matches, parse_cond, parts_to_reroll, stats_fail
from src.tooltip import read_weapon, weapon_under  # noqa: E402

u = ctypes.windll.user32
REF_W, REF_H = 1920, 1080
LABEL = cv2.imread(str(ROOT / "assets" / "capacidad.png"), cv2.IMREAD_GRAYSCALE)
SELECTION = ROOT / "assets" / "encantar" / "seleccion.json"
POSITIONS = ROOT / "assets" / "encantar" / "casillas.json"          # dónde está cada objeto (lo escribe solo este script)


def load_positions(path: Path = POSITIONS) -> dict:
    try:
        return {k: tuple(v) for k, v in json.loads(path.read_text(encoding="utf-8")).items()}
    except (OSError, ValueError):
        return {}


def load_selection(path: Path = SELECTION) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_selection(sel: dict, path: Path = SELECTION) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sel, ensure_ascii=False, indent=2), encoding="utf-8")


def same_card(want: str, got: str) -> bool:
    """¿El título leído es el de la carta esperada? Prefijo/sufijo y quitar/gamble deben coincidir sí o sí."""
    a, b = (re.sub(r"[^a-z]", "", t.lower()) for t in (want, got))
    if any((word in a) != (word in b) for word in ("prefix", "suffix", "gamble", "armor")):
        return False
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.85


def card_fits(key: str, title: str) -> bool:
    """¿Este título sirve para esa casilla? ('gamble_prefix' pide un Gamble de prefijo, no otra carta)."""
    a = re.sub(r"[^a-z]", "", title.lower())
    kind, part = key.split("_")
    return part in a and ("removal" if kind == "rem" else "gamble") in a


# Biblioteca de cartas: un icono por título, para alternar entre tipos (Aero, Hyper…) sin volver a fijarlas.
# La que está en uso se copia a <casilla>.png, que es la que busca Lab.
def card_file(title: str, folder: Path) -> Path:
    return folder / "cartas" / (re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_") + ".png")


def keep_card(sel: dict, key: str, title: str, folder: Path) -> None:
    """Apunta la carta que está puesta en la casilla `key` junto con su icono."""
    icon = folder / f"{key}.png"
    if not title or not icon.exists():
        return
    path = card_file(title, folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(icon.read_bytes())
    known = sel.setdefault("library", {}).setdefault(key, [])
    if title not in known:
        known.append(title)


def use_card(key: str, title: str, folder: Path) -> bool:
    """Deja activo el icono de una carta ya conocida. False si no la tengo guardada."""
    path = card_file(title, folder)
    if not path.exists():
        return False
    (folder / f"{key}.png").write_bytes(path.read_bytes())
    return True


def level_of(w: dict | None) -> int | None:
    """Nivel de mejora del nombre del tooltip: '+14 …' -> 14."""
    m = re.match(r"\+?\s*(\d+)", (w or {}).get("name", ""))
    return int(m.group(1)) if m else None


class Lab:
    verify = False                     # --verificar: comprobar el Laboratorio antes de cada ✓ (lento); por defecto va directo
    expect: tuple | None = None
    snap = None                        # captura con el mouse quieto, para validar el ciclo siguiente
    only: str | None = None            # --solo: "prefix"/"suffix" = lo ÚNICO que se puede tocar (candado en step)
    probe = False                      # --probar: carga el Laboratorio y NO pulsa ✓

    def __init__(self, cfg: dict, sel_path: Path = SELECTION, pos_path: Path = POSITIONS, tpl_dir: Path | None = None):
        self.c = cfg["encantar"]
        self.pos_path = pos_path
        self.tpl_dir = tpl_dir or ROOT / self.c["templates"]
        sel = load_selection(sel_path)
        self.weapon = sel.get("weapon") or {}
        self.titles = {k: v for k, v in (sel.get("cards") or {}).items() if v}
        self.cells = load_positions(pos_path)
        self.trusted: set = set()          # casillas del arma ya confirmadas por UID en esta ejecución
        self.origin = self.c["grid"]["x"], self.c["grid"]["y"]
        self.cap = ScreenCapture(cfg["capture"])
        self.hwnd = find_hwnd(cfg["capture"])
        if not self.hwnd:
            raise SystemExit("No encuentro la ventana del juego.")
        u.SetForegroundWindow(self.hwnd)
        time.sleep(0.4)

    # --- coordenadas: frame de referencia 1920x1080 <-> pantalla ---
    def to_screen(self, p) -> tuple[int, int]:
        r = wintypes.RECT()
        u.GetWindowRect(self.hwnd, ctypes.byref(r))
        return int(r.left + (r.right - r.left) * p[0] / REF_W), int(r.top + (r.bottom - r.top) * p[1] / REF_H)

    def to_ref(self, x: int, y: int) -> tuple[float, float]:
        r = wintypes.RECT()
        u.GetWindowRect(self.hwnd, ctypes.byref(r))
        return (x - r.left) * REF_W / (r.right - r.left), (y - r.top) * REF_H / (r.bottom - r.top)

    def frame(self) -> np.ndarray:
        for _ in range(60):
            try:
                f = self.cap.grab()
                return cv2.resize(f, (REF_W, REF_H), interpolation=cv2.INTER_AREA) if f.shape[1] != REF_W else f
            except RuntimeError:
                time.sleep(0.3)
        raise RuntimeError("sin captura")

    neutral = False                    # ¿el mouse está en un sitio sin tooltip? (tras pulsar ✓ sí)

    def park(self) -> None:
        glide_to(*self.to_screen(self.c["parked"]), 0.15)
        time.sleep(0.15)
        self.neutral = True

    # --- inventario: casillas ---
    def locate(self, fr) -> None:
        """Ubica el inventario por la palabra 'Capacidad' (cambia de sitio según haya Laboratorio o no).
        Comparación de píxeles: exacta al píxel y casi instantánea."""
        white = ((fr[..., :3].min(axis=2) > 150) * 255).astype(np.uint8)
        _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(white, LABEL, cv2.TM_CCOEFF_NORMED))
        if score < 0.8:
            raise RuntimeError("No veo el inventario (¿está abierto y sin nada encima?).")
        self.origin = x + 15, y + 28

    def require_lab(self) -> None:
        """El Laboratorio está abierto si el botón ✓/✗ (lab.check) se ve como en la plantilla guardada (el OCR no lee 'SPI')."""
        self.park()
        fr = self.frame()
        self.locate(fr)
        cx, cy = (int(v) for v in self.c["lab"]["check"])
        tpl = cv2.imread(str(ROOT / "assets" / "encantar" / "lab_check.png"))
        crop = fr[cy - 14:cy + 14, cx - 14:cx + 34, :3]
        diff = 1.0 if tpl is None or tpl.shape != crop.shape else float(np.abs(crop.astype(np.int16) - tpl.astype(np.int16)).mean() / 255)
        if diff > 0.08:
            raise RuntimeError("Abre el Laboratorio en su posición normal; sin él no hago nada.")

    def cell_center(self, col: int, row: int) -> tuple[int, int]:
        pitch = self.c["grid"]["pitch"]
        return self.origin[0] + col * pitch, self.origin[1] + row * pitch

    def cell_empty(self, frame, col: int, row: int) -> bool:
        cx, cy = self.cell_center(col, row)
        return float(frame[cy - 12:cy + 12, cx - 12:cx + 12, :3].std()) < 12     # casilla vacía = fondo liso

    def read_at(self, ref: tuple[int, int], timeout: float = 1.2) -> dict | None:
        """Pasa el mouse por ese punto y devuelve el arma fijada en cuanto su tooltip se pueda leer."""
        self.neutral = False
        glide_to(*self.to_screen(ref), 0.15)
        end = time.time() + timeout
        while True:
            time.sleep(0.12)
            w = read_weapon(self.frame(), self.weapon["base"], near=ref)
            if w and w["uid"] == self.weapon["uid"]:
                return w
            if time.time() > end:
                return None

    def is_my_weapon(self, col: int, row: int) -> bool:
        return self.read_at(self.cell_center(col, row)) is not None

    def cell_icon(self, frame, col: int, row: int) -> np.ndarray:
        cx, cy = self.cell_center(col, row)
        return frame[cy - 2:cy + 14, cx - 13:cx + 13, :3]    # mitad baja: la cantidad va ARRIBA y cambia

    def _tpl_path(self, name: str) -> Path:
        return self.tpl_dir / f"{name}.png"

    def _icon_diff(self, fr, cr: tuple[int, int], tpl) -> float:
        icon = self.cell_icon(fr, *cr)
        if tpl is None or icon.shape != tpl.shape:
            return 1.0
        # las 3 primeras filas se mezclan con los dígitos de la cantidad (999 -> 998...): no cuentan
        return float(np.abs(icon[3:].astype(np.int16) - tpl[3:].astype(np.int16)).mean() / 255)

    def look(self) -> np.ndarray:
        """Aparta el mouse (si hace falta), captura y ubica el inventario."""
        if not self.neutral:
            self.park()
        fr = self.frame()
        self.locate(fr)
        return fr

    def find(self, name: str, fr=None):
        """Casilla del ítem, reconocida por el icono guardado al fijarlo. Nunca recorre todo el inventario.
        ¿Para qué fijar si se compara una imagen? El icono solo dice «se parece»: hay armas distintas con el mismo
        icono. Fijar guarda además el UID (único por objeto, leído del tooltip) y el icono de SU casilla; así el icono
        sirve para localizar rápido (sin pasear el mouse) y el UID para confirmar que es MI objeto.
        Las cartas no necesitan tooltip; el arma se confirma por UID."""
        g = self.c["grid"]
        fr = self.look() if fr is None else fr
        path = self._tpl_path(name)
        tpl = cv2.imread(str(path)) if path.exists() else None
        if tpl is None:
            return None
        last = self.cells.get(name)
        cells = [(c, r) for r in range(g["rows"]) for c in range(g["cols"]) if not self.cell_empty(fr, c, r)]
        ranked = sorted(cells, key=lambda cr: (round(self._icon_diff(fr, cr, tpl), 3), cr != last))
        if name != "weapon":
            diffs = [self._icon_diff(fr, cr, tpl) for cr in ranked[:2]]
            ok = diffs and diffs[0] < self.c["card_threshold"] and (len(diffs) < 2 or diffs[1] - diffs[0] > 0.02)
            return ranked[0] if ok else None
        if self.expect is not None and self._icon_diff(fr, self.expect, tpl) <= 0.08:
            cr, self.expect = self.expect, None
            self.trusted.add(cr)
            self.cells[name] = cr
            return cr       # el arma vuelve siempre a la primera casilla libre: no hay que buscarla
        self.expect = None
        if last in self.trusted and last in cells and self._icon_diff(fr, last, tpl) <= self.c.get("trust_threshold", 0.03):
            return last     # el arma sigue en su casilla con su mismo icono: sin pasear el mouse; el UID se confirma en Equipment
        self.trusted.discard(last)
        first = [last] if last in cells else []
        first += [cr for cr in ranked if cr != last and self._icon_diff(fr, cr, tpl) <= self.c["match_threshold"]]
        for cr in first[:self.c["candidates"]]:
            if self.is_my_weapon(*cr):
                return self._found(name, cr, fr)
        return None

    def _found(self, name: str, cr: tuple[int, int], fr) -> tuple[int, int]:
        path = self._tpl_path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(path), self.cell_icon(fr, *cr))      # aprende/refresca el icono con la casilla confirmada
        self.cells[name] = cr
        if name == "weapon":
            self.trusted.add(cr)
        self.pos_path.write_text(json.dumps(self.cells), encoding="utf-8")
        return cr

    def remember_under_mouse(self, name: str, x: float, y: float) -> bool:
        """Al fijar: guarda la casilla señalada y su icono (con el mouse ya apartado)."""
        g = self.c["grid"]
        self.park()
        fr = self.frame()
        self.locate(fr)
        cr = round((x - self.origin[0]) / g["pitch"]), round((y - self.origin[1]) / g["pitch"])
        if not (0 <= cr[0] < g["cols"] and 0 <= cr[1] < g["rows"]):
            return False
        self._found(name, cr, fr)
        return True

    def check(self, wait: float | None = None) -> None:
        click(*self.to_screen(self.c["lab"]["check"]), duration=0.15)
        self.neutral = True                # el botón ✓ no abre tooltip
        time.sleep(self.c["wait_apply"] if wait is None else wait)

    def _load(self, cards) -> None:
        """Pone en el Laboratorio el arma y las cartas pedidas (todo localizado antes de tocar nada)."""
        fr = self.look()
        self.neutral = False               # a partir de aquí el mouse recorre el inventario
        found = {name: self.find(name, fr) for name in (*cards, "weapon")}
        missing = [self.titles.get(n, "el arma") for n, pos in found.items() if pos is None]
        if missing:
            raise RuntimeError(f"No veo {', '.join(missing)} (¿se acabó? si no, fíjalo otra vez).")
        g = self.c["grid"]
        # el inventario se compacta al sacar un objeto: se empieza por la casilla más atrás para no mover las demás
        for name in sorted(("weapon", *cards), key=lambda n: -(found[n][1] * g["cols"] + found[n][0])):
            double_click(*self.to_screen(self.cell_center(*found[name])), duration=0.15)
            time.sleep(0.18)

    def step(self, *cards: str) -> dict | None:
        """Arma + una o dos cartas (prefijo y sufijo caben juntas) -> ✓ aplica -> leer en Final -> ✓ devuelve.
        Devuelve lo leído en Final, o None si no se pudo (entonces se lee en el inventario)."""
        if self.only:
            bad = [c for c in cards if not c.endswith(self.only)]
            if bad:
                raise RuntimeError(f"CANDADO: solo puedo tocar {'el prefijo' if self.only == 'prefix' else 'el sufijo'} "
                                   f"y me pedían {', '.join(bad)}. No cargué nada.")
        self._load(cards)
        self.verify_loaded(cards)         # si algo no cuadra se detiene SIN pulsar ✓
        if self.probe:
            raise RuntimeError("PRUEBA CORRECTA: está lo esperado y no pulsé ✓. Pulsa ✗ en el Laboratorio.")
        self.check()      # encanta
        w = self.read_final()
        self.snapshot("despues")
        self.check()      # devuelve el arma al inventario
        return w

    def first_empty(self, fr) -> tuple[int, int] | None:
        g = self.c["grid"]
        return next(((c, r) for r in range(g["rows"]) for c in range(g["cols"]) if self.cell_empty(fr, c, r)), None)

    def _quick(self, ref, n: int = 1) -> None:
        """Clic(s) rápidos como los de una persona con prisa: sin curvas largas ni pausas aleatorias."""
        glide_to(*self.to_screen(ref), 0.06)
        time.sleep(0.03)
        for i in range(n):
            u.mouse_event(0x0002, 0, 0, 0, 0)
            time.sleep(0.035)
            u.mouse_event(0x0004, 0, 0, 0, 0)
            time.sleep(0.07 if i < n - 1 else 0.04)

    def _icon_ok(self, fr, name: str, cr) -> bool:
        path = self._tpl_path(name)
        tpl = cv2.imread(str(path)) if path.exists() else None
        return self._icon_diff(fr, cr, tpl) <= (0.08 if name == "weapon" else self.c["card_threshold"])

    def step_fast(self, *cards: str, read: bool = True) -> dict | None:
        """Ciclo como el de una persona (grabado): doble clic al arma, doble clic a la carta, ✓ ✓ (aplica y devuelve).
        El arma vuelve SIEMPRE a su casilla y lo que iba detrás se corre una casilla al salir (la carta de después
        ocupa su hueco); las pilas de cartas no se mueven. Sin buscar nada: una captura con el mouse quieto valida
        que los iconos están donde se espera (si no, cae a la búsqueda lenta). El UID se confirma al leer el resultado."""
        if self.only:
            bad = [c for c in cards if not c.endswith(self.only)]
            if bad:
                raise RuntimeError(f"CANDADO: solo puedo tocar {'el prefijo' if self.only == 'prefix' else 'el sufijo'} "
                                   f"y me pedían {', '.join(bad)}. No cargué nada.")
        names = ("weapon", *cards)
        fr = self.snap if self.snap is not None else self.look()
        self.snap = None
        cache = self.__dict__.setdefault("layout", {})
        if not all(n in cache and self._icon_ok(fr, n, cache[n]) for n in names):
            fr = self.look()
            found = {n: self.find(n, fr) for n in names}
            missing = [self.titles.get(n, "el arma") for n, pos in found.items() if pos is None]
            if missing:
                raise RuntimeError(f"No veo {', '.join(missing)} (¿se acabó? si no, fíjalo otra vez).")
            cache.update(found)
        cols = self.c["grid"]["cols"]
        w = cache["weapon"]
        order = [("weapon", w)]
        for n in cards:
            ci = cache[n][1] * cols + cache[n][0]
            if ci > w[1] * cols + w[0]:
                ci -= 1                                      # al salir el arma, lo de detrás se corre una casilla
            order.append((n, (ci % cols, ci // cols)))
        self.neutral = False
        base = self.final_crop(fr)                           # Final vacío: referencia para saber cuándo aplicó
        for _, cr in order:
            self._quick(self.cell_center(*cr), 2)
        check = self.c["lab"]["check"]
        self._quick(check)                                   # aplica
        self.wait_final(base, filled=True)                   # el 2.º ✓ solo vale cuando el resultado ya está en Final
        for _ in range(4):
            self._quick(check)                               # devuelve el arma
            self.neutral = True                              # el mouse queda sobre ✓: sin tooltip
            if self.wait_landed(w):
                break
            if not self.wait_final(base, filled=True, timeout=0.3):
                break                                        # Final ya está vacío: no repito ✓ (gastaría cartas)
        self.snap = self.frame()                             # con el mouse quieto: sirve de validación del siguiente ciclo
        return self.read_at(self.cell_center(*w), timeout=2.0) if read else None

    def final_crop(self, fr=None) -> np.ndarray:
        fr = self.frame() if fr is None else fr
        x, y = (int(v) for v in self.c["lab"]["final"])
        return fr[y - 14:y + 14, x - 14:x + 14, :3].astype(np.int16)

    def wait_final(self, base, filled: bool, timeout: float = 3.0) -> bool:
        """Espera a que la casilla Final tenga (filled) o no tenga algo distinto de la referencia vacía `base`."""
        end = time.time() + timeout
        while True:
            has = float(np.abs(self.final_crop() - base).mean() / 255) > 0.04
            if has == filled:
                return True
            if time.time() > end:
                return False
            time.sleep(0.05)

    def wait_landed(self, cr) -> bool:
        """Espera (lo justo) a que el arma esté de vuelta en su casilla. False si no volvió."""
        path = self._tpl_path("weapon")
        tpl = cv2.imread(str(path)) if path.exists() else None
        for _ in range(40):
            if self._icon_diff(self.frame(), cr, tpl) <= 0.08:
                return True
            time.sleep(0.05)
        return False

    def go(self, *cards: str, read: bool = True) -> dict | None:
        return self.step(*cards) if self.verify else self.step_fast(*cards, read=read)

    def snapshot(self, label: str) -> str:
        """Guarda la pantalla en logs/encantar_pasos (las 40 últimas) para poder revisar qué pasó."""
        folder = ROOT / "logs" / "encantar_pasos"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{time.strftime('%Y%m%d_%H%M%S')}_{label}.png"
        cv2.imwrite(str(path), self.frame()[..., :3])
        for old in sorted(folder.glob("*.png"))[:-40]:
            old.unlink()
        return path.name

    def slot_title(self, pos) -> str | None:
        """Tooltip de una casilla del Laboratorio: None = vacía; '' = hay algo que no es una carta reconocible."""
        self.neutral = False
        glide_to(*self.to_screen(pos), 0.15)
        end = time.time() + 0.5
        while True:
            time.sleep(0.15)
            x0 = max(int(pos[0]) - 320, 0)
            lines = read_lines(self.frame()[150:1080, x0:int(pos[0]) + 440])
            cards = [l for l in lines if re.search(r"card|gamble|removal", l["text"], re.I)
                     and "sacaste" not in l["text"].lower()]
            if cards:
                return min(cards, key=lambda l: l["y"])["text"]
            if time.time() > end:
                return "" if any(re.search(r"precio|transacc|armor type|^tipo", l["text"], re.I) for l in lines) else None

    def lab_crops(self) -> list:
        """Iconos de las casillas del Laboratorio (Equipment, Upgrade, Addition x2) con el mouse apartado."""
        self.park()
        fr, lab = self.frame(), self.c["lab"]
        return [fr[int(y) - 12:int(y) + 12, int(x) - 12:int(x) + 12, :3].copy()
                for x, y in (lab["equipment"], lab["upgrade"], *lab["addition"])]

    def same_as_verified(self, cards) -> bool:
        """Vía rápida: si las 4 casillas se ven idénticas a cuando ya comprobé esta misma carga con tooltips, basta."""
        ref = self.verified.get(tuple(cards))
        if ref is None:
            return False
        now = self.lab_crops()
        return all(float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean() / 255) < 0.03 for a, b in zip(now, ref))

    VERIFIED = ROOT / "assets" / "encantar" / "lab_verificado.npz"

    @property
    def verified(self) -> dict:
        """Iconos del Laboratorio ya comprobados con tooltips (en disco: la comprobación lenta ocurre una sola vez)."""
        if not hasattr(self, "_verified"):
            try:
                with np.load(self.VERIFIED) as z:
                    self._verified = {tuple(k.split("|")[1:]): list(z[k]) for k in z.files
                                      if k.split("|")[0] == str(self.weapon.get("uid"))}
            except (OSError, ValueError):
                self._verified = {}
        return self._verified

    def save_verified(self) -> None:
        try:
            with np.load(self.VERIFIED) as z:
                data = {k: z[k] for k in z.files}
        except (OSError, ValueError):
            data = {}
        for cards, crops in self.verified.items():
            data["|".join((str(self.weapon.get("uid")), *cards))] = np.stack(crops)
        np.savez_compressed(self.VERIFIED, **data)

    def verify_loaded(self, cards) -> None:
        """Antes de ✓: en Equipment está MI objeto, en Addition exactamente las cartas pedidas y Upgrade vacío."""
        if self.read_at(tuple(self.c["lab"]["equipment"])) is None:        # el UID se mira siempre, en un solo sitio
            raise RuntimeError("NO pulso ✓: no confirmo tu objeto en Equipment. Revisa el Laboratorio y pulsa ✗.")
        if self.same_as_verified(cards):
            return
        self._verify_slow(cards)
        self.verified[tuple(cards)] = self.lab_crops()      # solo llega aquí si todo cuadró
        self.save_verified()

    def _verify_slow(self, cards) -> None:
        lab = self.c["lab"]
        wrong = []
        if self.read_at(tuple(lab["equipment"])) is None:
            wrong.append("no confirmo tu objeto en Equipment")
        upgrade = self.slot_title(lab["upgrade"])
        if upgrade is not None:
            wrong.append(f"hay algo en Upgrade ({upgrade or 'sin identificar'})")
        found = [t for t in (self.slot_title(p) for p in lab["addition"]) if t is not None]
        print(f"  en el Laboratorio: {found or 'ninguna carta'}")
        pending = [self.titles[c] for c in cards]
        for title in found:
            match = next((w for w in pending if same_card(w, title)), None)
            if match is None:
                wrong.append(f"hay una carta que no pedí: {title or 'sin identificar'}")
            else:
                pending.remove(match)
        wrong += [f"falta {w}" for w in pending]
        shot = self.snapshot("antes")
        if wrong:
            raise RuntimeError(f"NO pulso ✓: {'; '.join(wrong)}. Revisa el Laboratorio y pulsa ✗. (captura {shot})")

    def read_final(self) -> dict | None:
        return self.read_at(tuple(self.c["lab"]["final"]), timeout=3.0)      # en cuanto aparece, sin esperas fijas

    def read(self) -> dict | None:
        pos = self.find("weapon")
        if pos is None:
            print(f"No encuentro {self.weapon.get('base', 'el arma')} (UID {self.weapon.get('uid')}) en el inventario: "
                  "¿está en esta nave y sin equipar? Si cambiaste de arma, pulsa «Fijar arma».")
        return None if pos is None else self.read_at(self.cell_center(*pos))

    def review(self) -> None:
        """Deja el mouse sobre el objeto, guarda la captura del tooltip y pide al usuario que mire."""
        w = self.read()
        shot = ROOT / "logs" / f"revisar_{time.strftime('%Y%m%d_%H%M%S')}.png"
        shot.parent.mkdir(exist_ok=True)
        cv2.imwrite(str(shot), self.frame()[..., :3])
        print("¡Salieron los nombres! Mira el tooltip: ¿trae el bono que marcaste?")
        print("Si NO lo trae, pulsa «No trae el bono: seguir». Si lo trae, ya está.")
        print(f"Captura guardada en logs/{shot.name}" + ("" if w else " (no pude abrir el tooltip: míralo tú)"))
        print("REVISAR")

    def capture_under_mouse(self, kind: str) -> dict | None:
        """Lee el tooltip del objeto que está bajo el mouse (para fijar el arma o una carta)."""
        p = wintypes.POINT()
        u.GetCursorPos(ctypes.byref(p))
        x, y = self.to_ref(p.x, p.y)
        fr = self.frame()
        if kind == "weapon":
            w = weapon_under(fr, x, y)
            data = w if w and w["uid"] and w["base"] else None
        else:
            data = self._card_title(fr, x)
            if data and not card_fits(kind, data["title"]):
                print(f"«{data['title']}» no sirve para esa casilla: no la guardo.")
                data = None
        if data and not self.remember_under_mouse(kind, x, y):
            return None
        return data

    def _card_title(self, fr, x: float) -> dict | None:
        roi = fr[480:1040, max(int(x) - 10, 0):int(x) + 640]
        found = [l for l in read_lines(roi) if re.search(r"card|gamble|removal", l["text"], re.I)
                 and "sacaste" not in l["text"].lower()]
        return {"title": min(found, key=lambda l: l["y"])["text"]} if found else None


def _arg(flag: str, default=None):
    return sys.argv[sys.argv.index(flag) + 1] if flag in sys.argv else default


def _goal(cfg: dict, argv: list | None = None) -> dict:
    """Meta: --meta nombre (de config.yaml), o ad hoc: --prefijo X --sufijo Y --stat "punteria>=40" (repetible)."""
    argv = sys.argv if argv is None else argv
    g = dict(cfg["encantar"]["metas"][argv[argv.index("--meta") + 1] if "--meta" in argv else "legend"]) \
        if "--meta" in argv or "--prefijo" not in argv and "--sufijo" not in argv and "--stat" not in argv else {}
    for flag, key in (("--prefijo", "prefix"), ("--sufijo", "suffix")):
        if flag in argv:
            g[key] = argv[argv.index(flag) + 1]
    stats = dict(g.get("stats") or {})
    for i, a in enumerate(argv):
        if a == "--stat":
            k, op, v = re.fullmatch(r"(\w+)\s*(>=|<=|==|>|<)\s*(-?\d+)", argv[i + 1]).groups()
            stats[k] = f"{op}{v}"
    if stats:
        g["stats"] = stats
    return g


def variant(cfg: dict, argv: list, solo: str | None) -> dict:
    """Todo lo que se exige a UNA combinación de prefijo y sufijo."""
    goal = _goal(cfg, argv)
    if solo:
        goal.pop("suffix" if solo == "prefix" else "prefix", None)
    share = {part: {"stats": dict(re.fullmatch(r"(\w+)((?:>=|<=)-?\d+)", argv[i + 1]).groups()
                                  for i, a in enumerate(argv) if a == f"--parte-{es}")}
             for part, es in (("prefix", "prefijo"), ("suffix", "sufijo"))}      # lo que debe dar cada parte sola
    manual = [{"prefijo": "prefix", "sufijo": "suffix"}[argv[i + 1]]     # bonos que solo puede ver el usuario
              for i, a in enumerate(argv) if a == "--revisar"]
    return {"goal": goal, "share": share, "manual": manual, "delta": _delta_args(argv)}


def pick_variant(variants: list[dict], w: dict, known=()) -> dict:
    """La combinación que más se parece a lo que hay puesto (si ninguna, la primera opción)."""
    return max(variants, key=lambda v: sum(bool(v["goal"].get(k)) and name_matches(v["goal"][k], w[k], known)
                                           for k in ("prefix", "suffix")))


def readable(goal: dict, w: dict | None) -> bool:
    """Sin una lectura segura no se gasta nada: se detiene."""
    if w is None:
        print("No pude leer el tooltip del arma; me detengo.")
        return False
    bad = [k for k in (goal.get("stats") or {}) if w["stats"].get(k) is None]
    if bad:
        print(f"No pude leer {', '.join(bad)} en el tooltip; me detengo para no quitar un fix bueno.")
        return False
    return True


def _delta_args(argv: list | None = None) -> dict:
    """--delta-prefijo/--delta-sufijo "ataque>=5": lo que debe AÑADIR esa parte (frente al arma sin ella).
    Se usa cuando la otra parte es libre: el total del tooltip incluye lo que aporte la otra."""
    argv = sys.argv if argv is None else argv
    out = {}
    for part, es in (("prefix", "prefijo"), ("suffix", "sufijo")):
        specs = {}
        for i, a in enumerate(argv):
            if a == f"--delta-{es}":
                k, c = re.fullmatch(r"(\w+)((?:>=|<=)-?\d+)", argv[i + 1]).groups()
                specs[k] = c
        if specs:
            out[part] = specs
    return out


def delta_fail(specs: dict, w: dict, base: dict | None) -> list[str]:
    """Condiciones de delta que no se cumplen (o que no se pueden comprobar sin la lectura base)."""
    if base is None:
        return [f"{k} (sin lectura base)" for k in specs]
    bad = []
    for key, spec in specs.items():
        op, ref = parse_cond(spec)
        a, b = (w["stats"].get(key) or [None])[0], (base.get(key) or [0])[0] if base.get(key) is not None else None
        if a is None or b is None or not _OPS[op](a - b, ref):
            bad.append(f"{key} {spec} (leído {a}, base {b})")
    return bad


def estimate_base(items, arma, other: str, w: dict, specs: dict) -> dict | None:
    """Lectura base sin leer: lo que aporta la otra parte según el catálogo; None si sus bonos lo hacen ambiguo."""
    part = {"prefix": "prefijo", "suffix": "sufijo"}[other]
    if not w[other]:
        return {k: [0] for k in specs}
    item = catalogo.find(items, part, arma, w[other])
    if item is None:
        return None
    out = {}
    for key in specs:
        cat = next((c for c, v in catalogo.VERIFIABLE.items() if v == key), None)
        if cat is None or any(cat in b["stats"] for b in item["bonos"]):
            return None
        out[key] = [item["stats"].get(cat, 0)]
    return out


BASES = ROOT / "assets" / "encantar" / "bases.json"     # lo que da la OTRA parte sola (p. ej. el prefijo sin sufijo)


def load_base(uid: str, part: str, other_name: str) -> dict | None:
    """Base ya medida para este arma, esta parte y ese nombre de la otra parte (el nombre se compara con tolerancia al OCR)."""
    try:
        entries = json.loads(BASES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return next((e["stats"] for e in entries if e["uid"] == str(uid) and e["part"] == part
                 and name_matches(e["other"], other_name)), None)


def save_base(uid: str, part: str, other_name: str, stats: dict) -> None:
    try:
        entries = json.loads(BASES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        entries = []
    entries = [e for e in entries if not (e["uid"] == str(uid) and e["part"] == part and name_matches(e["other"], other_name))]
    entries.append({"uid": str(uid), "part": part, "other": other_name, "stats": stats})
    BASES.write_text(json.dumps(entries, ensure_ascii=False, indent=1), encoding="utf-8")


def _log_catalog(w: dict, seen: set) -> None:
    """Apunta qué números da cada combinación prefijo/sufijo (assets/encantar/catalogo.jsonl)."""
    key = (w["prefix"], w["suffix"], json.dumps(w["stats"], sort_keys=True))
    if key in seen:
        return
    seen.add(key)
    path = ROOT / "assets" / "encantar" / "catalogo.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"prefix": w["prefix"], "suffix": w["suffix"], "stats": w["stats"]}, ensure_ascii=False) + "\n")


def main() -> None:
    cfg = load_config()
    if "--capturar" in sys.argv:
        kind, lab = _arg("--capturar"), Lab(cfg)
        for s in range(5, 0, -1):
            print(f"Pon el mouse sobre el objeto y no lo muevas… {s}")
            time.sleep(1)
        print("CAPTURA " + json.dumps({"kind": kind, "data": lab.capture_under_mouse(kind)}, ensure_ascii=False))
        return
    goal = _goal(cfg)
    solo = {"prefijo": "prefix", "sufijo": "suffix"}.get(_arg("--solo"))      # solo toco esa parte; la otra ni se quita ni se tira
    if solo:
        goal.pop("suffix" if solo == "prefix" else "prefix", None)
        if not goal.get(solo):
            raise SystemExit(f"Con --solo hay que pedir un {_arg('--solo')}.")
    if not (goal.get("prefix") or goal.get("suffix") or goal.get("stats")):
        raise SystemExit("Meta vacía: usa --meta o --prefijo/--sufijo/--stat.")
    print("Meta:", goal, f"(solo {_arg('--solo')})" if solo else "")
    variants = [variant(cfg, a, solo) for a in json.loads(_arg("--variantes"))] if "--variantes" in sys.argv \
        else [variant(cfg, sys.argv, solo)]
    for v in variants[1:]:
        print("  o también:", v["goal"])
    lab = Lab(cfg)
    lab.only = solo
    lab.verify = "--verificar" in sys.argv
    if not lab.weapon.get("uid"):
        raise SystemExit("Primero fija el arma (interfaz: botón «Fijar arma»).")
    print(f"Arma fijada: {lab.weapon['base']}  UID {lab.weapon['uid']}")
    max_n = int(_arg("--max", 1)) or 10 ** 6            # 0 = hasta encontrarlo (o quedarse sin cartas)
    names = catalogo.all_names()
    start_killswitch(["xbutton2", "rbutton"])       # botón lateral o clic derecho (el bot solo hace clics izquierdos)
    seen: set = set()
    lab.require_lab()
    if "--probar" in sys.argv:
        lab.probe = True
        part = "prefix" if goal.get("prefix") else "suffix"
        print("Prueba: cargo tu objeto y la carta de quitar, sin pulsar ✓.")
        lab.step(f"rem_{part}")
        return
    discard = "--descartar" in sys.argv     # el usuario ya miró lo que hay ahora y no traía el bono
    checked, previous, same, w = False, None, 0, None
    known = None                            # parte que ya comprobé que trae su bono
    dpart = next((p for v in variants for p in v["delta"]), None)   # parte cuyo bono se mide como diferencia (la otra es libre)
    dkeys = {k for v in variants for k in v["delta"].get(dpart, {})}
    tipo, arma = catalogo.TIPOS.get(_arg("--tipo", "Arma primaria"), ("arma", "primaria"))
    items = catalogo.load(tipo) if dpart else []
    base: dict = {}                         # lectura del arma SIN la parte dpart (la otra parte no se toca)
    for i in range(1, max_n + 1):
        w = w or lab.read()                 # normalmente ya viene leída de la casilla Final
        if not readable(goal, w):
            return
        _log_catalog(w, seen)
        chosen = pick_variant(variants, w, names)       # se juzga contra la opción que haya salido
        goal, share, manual = chosen["goal"], chosen["share"], chosen["manual"]
        specs = chosen["delta"].get(dpart, {})
        print(f"[{i}] {w['prefix'] or '-'} / {w['suffix'] or '-'}  {w['stats']}")
        met, force = done(goal, w, names)[0], []
        if any(w["stats"].get(k) is None for k in specs):
            print("No pude leer el bono en el tooltip; me detengo para no quitar un fix bueno.")
            return
        if met and specs:
            other = "suffix" if dpart == "prefix" else "prefix"
            if base.get(dpart) is None:
                saved = load_base(lab.weapon["uid"], dpart, w[other])
                base[dpart] = saved if saved and set(specs) <= set(saved) else estimate_base(items, arma, other, w, specs)
            if base.get(dpart) is None:      # no sé qué da la otra parte sola: NO se puede juzgar, y no voy a quitar un fix que quizá sea bueno
                print(f"  {w[dpart]} ya está puesto, pero no tengo medido lo que da {w[other] or 'el resto'} sin él, así que no puedo "
                      "comprobar el bono. NO toco nada. Si quieres que lo mida, hay que quitar el sufijo una vez (Iniciar con otro "
                      "sufijo objetivo).")
                return
            bad = delta_fail(specs, w, base[dpart])
            if bad:
                print(f"  {w[dpart]} sin el bono pedido: {'; '.join(bad)}")
                met, force = False, [dpart]
        rejected, discard = met and discard and bool(manual), False
        if met and not rejected:
            if manual:
                lab.review()
            else:
                print("¡META CUMPLIDA! Detenido.")
            return
        state = (w["prefix"], w["suffix"], str(w["stats"]))
        same, previous = (same + 1 if state == previous else 0), state
        if same >= 5:
            print("El arma no cambia tras 6 intentos: el Laboratorio no está aplicando. Detenido.")
            return
        parts = parts_to_reroll(goal, w, names)
        if known in parts:
            known = None
        if rejected:
            parts, known = list(manual), None
        elif force:
            parts = force
        elif not parts:                     # los dos nombres están, pero no el total
            split = [k for k in share if share[k]["stats"]]
            if known:
                parts = ["suffix" if known == "prefix" else "prefix"]
            elif split:
                parts = split[:1]           # quito uno; abajo se comprueba si el que queda trae su bono
            else:
                print("Salieron los dos nombres pero no el bono completo y no sé cuál lo tiene. Detenido: decide tú.")
                return
        if solo:
            parts = [k for k in parts if k == solo]
            if not parts:
                print("Solo puedo tocar un lado y no hay nada que cambiar ahí; me detengo.")
                return
        if not checked:                     # antes de gastar nada: están las cartas
            wanted = [k for k in ("prefix", "suffix") if goal.get(k)] or ["prefix", "suffix"]
            needed = [f"rem_{k}" for k in wanted] + [f"gamble_{k}" for k in wanted]
            for card in needed:
                if card not in lab.titles or lab.find(card) is None:
                    print(f"No veo la carta {lab.titles.get(card, card)}: fíjala otra vez. No gasto nada.")
                    return
            checked = True
        removals = [f"rem_{k}" for k in parts if w[k]]
        kept = [k for k in ("prefix", "suffix") if k not in parts]
        other = ("suffix" if dpart == "prefix" else "prefix") if dpart else None
        if dpart and other in parts:
            base[dpart] = None              # la otra parte cambia: la base medida ya no vale
        check_kept = len(kept) == 1 and kept[0] != known and bool(share[kept[0]]["stats"])
        measure = dpart in parts and base.get(dpart) is None      # la base solo se mide una vez (el prefijo no cambia)
        after = lab.go(*removals, read=measure or check_kept) if removals else w      # prefijo y sufijo a la vez si hacen falta
        if measure:                         # arma sin esa parte = lo que aporta la otra, para medir el bono
            after = after or lab.read()
            base[dpart] = after["stats"] if after and other not in parts and not after[dpart] else None
            if base[dpart] is not None:
                save_base(lab.weapon["uid"], dpart, w[other], {k: v for k, v in base[dpart].items() if k in dkeys})
        if check_kept:                      # lo que se queda, ¿trae su bono?
            w = after or lab.read()
            if not readable(share[kept[0]], w):
                return
            if stats_fail(share[kept[0]], w):
                print(f"{w[kept[0]]} salió sin el bono: también lo quito y tiro los dos.")
                lab.go(f"rem_{kept[0]}", read=False)
                parts = ["prefix", "suffix"]
            else:
                known = kept[0]
                print(f"{w[known]} trae el bono: lo dejo y sigo solo con el otro lado.")
        w = lab.go(*[f"gamble_{k}" for k in parts])
    w = w or lab.read()
    if w:
        print(f"Fin: {w['prefix'] or '-'} / {w['suffix'] or '-'}  {w['stats']}  cumple={done(goal, w, names)[0]}")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        print(e)
