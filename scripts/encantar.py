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
from src.metas import _OPS, done, parse_cond, parts_to_reroll, stats_fail
from src.tooltip import read_weapon, weapon_under  # noqa: E402

u = ctypes.windll.user32
REF_W, REF_H = 1920, 1080
LABEL = cv2.imread(str(ROOT / "assets" / "capacidad.png"), cv2.IMREAD_GRAYSCALE)
SELECTION = ROOT / "assets" / "encantar" / "seleccion.json"
POSITIONS = ROOT / "assets" / "encantar" / "casillas.json"          # dónde está cada objeto (lo escribe solo este script)


def load_positions() -> dict:
    try:
        return {k: tuple(v) for k, v in json.loads(POSITIONS.read_text(encoding="utf-8")).items()}
    except (OSError, ValueError):
        return {}


def load_selection() -> dict:
    try:
        return json.loads(SELECTION.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_selection(sel: dict) -> None:
    SELECTION.parent.mkdir(parents=True, exist_ok=True)
    SELECTION.write_text(json.dumps(sel, ensure_ascii=False, indent=2), encoding="utf-8")


def same_card(want: str, got: str) -> bool:
    """¿El título leído es el de la carta esperada? Prefijo/sufijo y quitar/gamble deben coincidir sí o sí."""
    a, b = (re.sub(r"[^a-z]", "", t.lower()) for t in (want, got))
    if any((word in a) != (word in b) for word in ("prefix", "suffix", "gamble", "armor")):
        return False
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.85


def level_of(w: dict | None) -> int | None:
    """Nivel de mejora del nombre del tooltip: '+14 …' -> 14."""
    m = re.match(r"\+?\s*(\d+)", (w or {}).get("name", ""))
    return int(m.group(1)) if m else None


class Lab:
    only: str | None = None            # --solo: "prefix"/"suffix" = lo ÚNICO que se puede tocar (candado en step)
    probe = False                      # --probar: carga el Laboratorio y NO pulsa ✓

    def __init__(self, cfg: dict):
        self.c = cfg["encantar"]
        sel = load_selection()
        self.weapon = sel.get("weapon") or {}
        self.titles = {k: v for k, v in (sel.get("cards") or {}).items() if v}
        self.cells = load_positions()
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

    def park(self) -> None:
        glide_to(*self.to_screen(self.c["parked"]), 0.15)
        time.sleep(0.15)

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
        return ROOT / self.c["templates"] / f"{name}.png"

    def _icon_diff(self, fr, cr: tuple[int, int], tpl) -> float:
        icon = self.cell_icon(fr, *cr)
        if tpl is None or icon.shape != tpl.shape:
            return 1.0
        return float(np.abs(icon.astype(np.int16) - tpl.astype(np.int16)).mean() / 255)

    def look(self) -> np.ndarray:
        """Aparta el mouse, captura y ubica el inventario."""
        self.park()
        fr = self.frame()
        self.locate(fr)
        return fr

    def find(self, name: str, fr=None):
        """Casilla del ítem, reconocida por el icono guardado al fijarlo. Nunca recorre todo el inventario.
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
        POSITIONS.write_text(json.dumps(self.cells), encoding="utf-8")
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

    def check(self) -> None:
        click(*self.to_screen(self.c["lab"]["check"]), duration=0.15)
        time.sleep(self.c["wait_apply"])

    def _load(self, cards) -> None:
        """Pone en el Laboratorio el arma y las cartas pedidas (todo localizado antes de tocar nada)."""
        fr = self.look()
        found = {name: self.find(name, fr) for name in (*cards, "weapon")}
        missing = [self.titles.get(n, "el arma") for n, pos in found.items() if pos is None]
        if missing:
            raise RuntimeError(f"No veo {', '.join(missing)} (¿se acabó? si no, fíjalo otra vez).")
        g = self.c["grid"]
        # el inventario se compacta al sacar un objeto: se empieza por la casilla más atrás para no mover las demás
        for name in sorted(("weapon", *cards), key=lambda n: -(found[n][1] * g["cols"] + found[n][0])):
            double_click(*self.to_screen(self.cell_center(*found[name])), duration=0.15)
            time.sleep(0.18)

    def step(self, *cards: str, level: int | None = None) -> dict | None:
        """Arma + una o dos cartas (prefijo y sufijo caben juntas) -> ✓ aplica -> leer en Final -> ✓ devuelve.
        level != None = mejora de nivel: comprobación estricta (protección obligatoria) y sin vía rápida.
        Devuelve lo leído en Final, o None si no se pudo (entonces se lee en el inventario)."""
        if level is None and self.only:
            bad = [c for c in cards if not c.endswith(self.only)]
            if bad:
                raise RuntimeError(f"CANDADO: solo puedo tocar {'el prefijo' if self.only == 'prefix' else 'el sufijo'} "
                                   f"y me pedían {', '.join(bad)}. No cargué nada.")
        self._load(cards)
        if level is None:
            self.verify_loaded(cards)         # si algo no cuadra se detiene SIN pulsar ✓
        else:
            self.verify_upgrade(cards, level)
        if self.probe:
            raise RuntimeError("PRUEBA CORRECTA: está lo esperado y no pulsé ✓. Pulsa ✗ en el Laboratorio.")
        self.check()      # encanta
        w = self.read_final()
        self.snapshot("despues")
        self.check()      # devuelve el arma al inventario
        return w

    def verify_upgrade(self, cards, level: int) -> None:
        """Antes de ✓ en una mejora: mi arma, al nivel esperado, y la carta de PROTECCIÓN cargada (sin ella un fallo la destruye).
        Siempre por tooltip: la protección no se da nunca por buena con una comparación de píxeles."""
        lab, wrong = self.c["lab"], []
        if "protect" not in cards:
            wrong.append("la protección no está entre las cartas pedidas")
        w = self.read_at(tuple(lab["equipment"]))
        if w is None:
            wrong.append("no confirmo tu arma en Equipment")
        elif level_of(w) != level:
            wrong.append(f"el arma está en +{level_of(w)} y esperaba +{level}")
        found = [t for t in (self.slot_title(p) for p in (lab["upgrade"], *lab["addition"])) if t is not None]
        print(f"  en el Laboratorio: {found or 'ninguna carta'}")
        pending = [self.titles[c] for c in cards]
        for title in found:
            match = next((x for x in pending if same_card(x, title)), None)
            if match is None:
                wrong.append(f"hay algo que no pedí: {title or 'sin identificar'}")
            else:
                pending.remove(match)
        wrong += [f"falta {x}" for x in pending]
        shot = self.snapshot("antes_mejora")
        if wrong:
            raise RuntimeError(f"NO pulso ✓ (podría destruirse): {'; '.join(wrong)}. Pulsa ✗ en el Laboratorio. (captura {shot})")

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


def _goal(cfg: dict) -> dict:
    """Meta: --meta nombre (de config.yaml), o ad hoc: --prefijo X --sufijo Y --stat "punteria>=40" (repetible)."""
    g = dict(cfg["encantar"]["metas"][_arg("--meta", "legend")]) if "--meta" in sys.argv or "--prefijo" not in sys.argv \
        and "--sufijo" not in sys.argv and "--stat" not in sys.argv else {}
    for flag, key in (("--prefijo", "prefix"), ("--sufijo", "suffix")):
        if flag in sys.argv:
            g[key] = _arg(flag)
    stats = dict(g.get("stats") or {})
    for i, a in enumerate(sys.argv):
        if a == "--stat":
            k, op, v = re.fullmatch(r"(\w+)\s*(>=|<=|==|>|<)\s*(-?\d+)", sys.argv[i + 1]).groups()
            stats[k] = f"{op}{v}"
    if stats:
        g["stats"] = stats
    return g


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


def _delta_args() -> dict:
    """--delta-prefijo/--delta-sufijo "ataque>=5": lo que debe AÑADIR esa parte (frente al arma sin ella).
    Se usa cuando la otra parte es libre: el total del tooltip incluye lo que aporte la otra."""
    out = {}
    for part, es in (("prefix", "prefijo"), ("suffix", "sufijo")):
        specs = {}
        for i, a in enumerate(sys.argv):
            if a == f"--delta-{es}":
                k, c = re.fullmatch(r"(\w+)((?:>=|<=)-?\d+)", sys.argv[i + 1]).groups()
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


def upgrade(lab: "Lab") -> None:
    """Sube el arma al nivel --mejorar (15). Si falla, la protección la deja en +10 y se vuelve a intentar hasta llegar.
    En cada intento la protección se comprueba por tooltip; si no está, no se pulsa ✓. Se detiene si algo no cuadra.
    La carta Enchant Chance (--suerte) se usa SOLO en el salto +14 -> +15."""
    target = int(_arg("--mejorar", 15))
    max_n = int(_arg("--max", 0)) or 10 ** 6
    lab.require_lab()
    lab.probe = "--probar" in sys.argv
    level = level_of(lab.read())
    stuck = 0
    for i in range(1, max_n + 1):
        if level is None:
            print("No pude leer el nivel del arma; me detengo.")
            return
        if level >= target:
            print(f"¡Listo! El arma está en +{level}.")
            return
        if level < 10:
            print(f"El arma está en +{level} (esperaba +10 o más): algo raro, me detengo.")
            return
        if "protect" not in lab.titles or lab.find("protect") is None:
            print("No veo la carta de protección (¿se acabó? ¿no la fijaste?). No gasto nada.")
            return
        cards = ["protect"]
        if "--suerte" in sys.argv and level == 14:
            if "chance" in lab.titles and lab.find("chance") is not None:
                cards.append("chance")
            else:
                print("  sin cartas de Enchant Chance: sigo solo con la protección.")
        print(f"[{i}] +{level} -> +{level + 1} con {', '.join(lab.titles[c] for c in cards)}")
        w = lab.step(*cards, level=level)
        w = w or lab.read()
        new = level_of(w)
        if new is None:
            print("No encuentro el arma tras el intento (¿se destruyó? ¿quedó en el Laboratorio?). Me detengo: míralo tú.")
            return
        print(f"  resultado: +{new} ({'subió' if new > level else 'falló, bajó' if new < level else 'sin cambio'})")
        stuck = stuck + 1 if new == level else 0
        if stuck >= 3:
            print("El nivel no cambia tras 3 intentos: el Laboratorio no está aplicando. Detenido.")
            return
        level = new
    print(f"Fin de intentos: el arma está en +{level}.")


def main() -> None:
    cfg = load_config()
    if "--capturar" in sys.argv:
        kind, lab = _arg("--capturar"), Lab(cfg)
        for s in range(5, 0, -1):
            print(f"Pon el mouse sobre el objeto y no lo muevas… {s}")
            time.sleep(1)
        print("CAPTURA " + json.dumps({"kind": kind, "data": lab.capture_under_mouse(kind)}, ensure_ascii=False))
        return
    if "--mejorar" in sys.argv:
        lab = Lab(cfg)
        if not lab.weapon.get("uid"):
            raise SystemExit("Primero fija el arma (interfaz: botón «Fijar arma»).")
        start_killswitch("xbutton2")
        upgrade(lab)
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
    lab = Lab(cfg)
    lab.only = solo
    if not lab.weapon.get("uid"):
        raise SystemExit("Primero fija el arma (interfaz: botón «Fijar arma»).")
    print(f"Arma fijada: {lab.weapon['base']}  UID {lab.weapon['uid']}")
    max_n = int(_arg("--max", 1)) or 10 ** 6            # 0 = hasta encontrarlo (o quedarse sin cartas)
    names = catalogo.all_names()
    start_killswitch("xbutton2")
    seen: set = set()
    share = {part: {"stats": dict(re.fullmatch(r"(\w+)((?:>=|<=)-?\d+)", sys.argv[i + 1]).groups()
                                  for i, a in enumerate(sys.argv) if a == f"--parte-{es}")}
             for part, es in (("prefix", "prefijo"), ("suffix", "sufijo"))}      # lo que debe dar cada parte sola
    lab.require_lab()
    if "--probar" in sys.argv:
        lab.probe = True
        part = "prefix" if goal.get("prefix") else "suffix"
        print("Prueba: cargo tu objeto y la carta de quitar, sin pulsar ✓.")
        lab.step(f"rem_{part}")
        return
    manual = [{"prefijo": "prefix", "sufijo": "suffix"}[sys.argv[i + 1]]     # bonos que solo puede ver el usuario
              for i, a in enumerate(sys.argv) if a == "--revisar"]
    discard = "--descartar" in sys.argv     # el usuario ya miró lo que hay ahora y no traía el bono
    checked, previous, same, w = False, None, 0, None
    known = None                            # parte que ya comprobé que trae su bono
    delta = _delta_args()
    dpart = next(iter(delta), None)         # parte cuyo bono se mide como diferencia (la otra es libre)
    tipo, arma = catalogo.TIPOS.get(_arg("--tipo", "Arma primaria"), ("arma", "primaria"))
    items = catalogo.load(tipo) if delta else []
    base: dict = {}                         # lectura del arma SIN la parte dpart (la otra parte no se toca)
    for i in range(1, max_n + 1):
        w = w or lab.read()                 # normalmente ya viene leída de la casilla Final
        if not readable(goal, w):
            return
        _log_catalog(w, seen)
        print(f"[{i}] {w['prefix'] or '-'} / {w['suffix'] or '-'}  {w['stats']}")
        met, force = done(goal, w, names)[0], []
        if dpart and any(w["stats"].get(k) is None for k in delta[dpart]):
            print("No pude leer el bono en el tooltip; me detengo para no quitar un fix bueno.")
            return
        if met and dpart:
            other = "suffix" if dpart == "prefix" else "prefix"
            if base.get(dpart) is None:
                base[dpart] = estimate_base(items, arma, other, w, delta[dpart])
            bad = delta_fail(delta[dpart], w, base[dpart])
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
        if same >= 9:
            print("El arma no cambia tras 10 intentos: el Laboratorio no está aplicando. Detenido.")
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
        after = lab.step(*removals) if removals else w        # prefijo y sufijo a la vez si hacen falta
        if dpart in parts:                  # arma sin esa parte = lo que aporta la otra, para medir el bono
            other = "suffix" if dpart == "prefix" else "prefix"
            after = after or lab.read()
            base[dpart] = after["stats"] if after and other not in parts and not after[dpart] else None
        kept = [k for k in ("prefix", "suffix") if k not in parts]
        if len(kept) == 1 and kept[0] != known and share[kept[0]]["stats"]:      # lo que se queda, ¿trae su bono?
            w = after or lab.read()
            if not readable(share[kept[0]], w):
                return
            if stats_fail(share[kept[0]], w):
                print(f"{w[kept[0]]} salió sin el bono: también lo quito y tiro los dos.")
                lab.step(f"rem_{kept[0]}")
                parts = ["prefix", "suffix"]
            else:
                known = kept[0]
                print(f"{w[known]} trae el bono: lo dejo y sigo solo con el otro lado.")
        w = lab.step(*[f"gamble_{k}" for k in parts])
    w = w or lab.read()
    if w:
        print(f"Fin: {w['prefix'] or '-'} / {w['suffix'] or '-'}  {w['stats']}  cumple={done(goal, w, names)[0]}")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        print(e)
