"""Encantador automático del Laboratorio: quita prefijo/sufijo y los vuelve a tirar hasta sacar Legend of Legend.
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

from src.capture import ScreenCapture, find_hwnd  # noqa: E402
from src.config import ROOT, load_config  # noqa: E402
from src.killswitch import start_killswitch  # noqa: E402
from src.mouse import click, double_click, glide_to  # noqa: E402
from src.ocr import read_lines
from src.metas import done, parts_to_reroll
from src.tooltip import read_weapon  # noqa: E402

u = ctypes.windll.user32
REF_W, REF_H = 1920, 1080
TITLES = {"rem_prefix": "Prefix Removal Card", "rem_suffix": "Suffix Removal Card",
          "gamble_prefix": "Prefix Advanced Aero Gamble", "gamble_suffix": "Suffix Advanced Aero Gamble"}


def _sim(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.lower().replace(" ", ""), b.lower().replace(" ", "")).ratio()


class Lab:
    def __init__(self, cfg: dict):
        self.c = cfg["encantar"]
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
        glide_to(*self.to_screen(self.c["parked"]), 0.4)
        time.sleep(0.5)

    # --- inventario: casillas ---
    def cell_center(self, col: int, row: int) -> tuple[int, int]:
        g = self.c["grid"]
        return g["x"] + col * g["pitch"], g["y"] + row * g["pitch"]

    def cell_empty(self, frame, col: int, row: int) -> bool:
        cx, cy = self.cell_center(col, row)
        return float(frame[cy - 12:cy + 12, cx - 12:cx + 12, :3].std()) < 12     # casilla vacía = fondo liso

    def title_at(self, col: int, row: int, want: str):
        """Pasa el mouse por la casilla y devuelve el texto del tooltip si su título es `want` (leído con OCR)."""
        cx, cy = self.cell_center(col, row)
        sx, sy = self.to_screen((cx, cy))
        glide_to(sx, sy, 0.25)
        time.sleep(0.45)                                   # el tooltip tarda un instante en salir
        fr = self.frame()
        if want == "weapon":
            return read_weapon(fr, self.c["base_name"]) is not None
        roi = fr[480:1040, max(cx - 10, 0):cx + 640]
        # Prefix/Suffix se parecen mucho (0.82-0.88): gana el título más parecido de los cuatro y debe ser el buscado
        best = max(((_sim(l["text"], t), k) for l in read_lines(roi) for k, t in TITLES.items()), default=(0, None))
        return best[1] == want and best[0] >= 0.9

    def cell_icon(self, frame, col: int, row: int) -> np.ndarray:
        cx, cy = self.cell_center(col, row)
        return frame[cy - 13:cy + 3, cx - 13:cx + 9, :3]     # parte alta-izquierda: la cifra de cantidad va abajo a la derecha

    def _tpl_path(self, name: str) -> Path:
        return ROOT / self.c["templates"] / f"{name}.png"

    def find(self, name: str):
        """Casilla del ítem. Si ya conozco su icono, solo confirmo con el tooltip las casillas más parecidas;
        si no lo encuentro así (o no hay icono aún), recorro el inventario leyendo tooltips y aprendo el icono."""
        g = self.c["grid"]
        self.park()
        fr = self.frame()
        cells = [(c, r) for r in range(g["rows"]) for c in range(g["cols"]) if not self.cell_empty(fr, c, r)]
        tpl = cv2.imread(str(self._tpl_path(name)))
        tried = set()
        if tpl is not None:
            scored = sorted(((float(np.abs(self.cell_icon(fr, c, r).astype(np.int16) - tpl.astype(np.int16)).mean() / 255), (c, r))
                             for c, r in cells if self.cell_icon(fr, c, r).shape == tpl.shape))
            for d, cr in scored[:self.c["candidates"]]:
                if d > self.c["match_threshold"]:
                    break
                tried.add(cr)
                if self.title_at(*cr, name):
                    return self._found(name, cr, fr)
        for cr in cells:                      # respaldo: todas las demás, por orden de lectura
            if cr not in tried and self.title_at(*cr, name):
                return self._found(name, cr, fr)
        return None

    def _found(self, name: str, cr: tuple[int, int], fr) -> tuple[int, int]:
        path = self._tpl_path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(path), self.cell_icon(fr, *cr))      # aprende/refresca el icono con la casilla confirmada
        return cr

    def dbl(self, name: str) -> None:
        pos = self.find(name)
        if pos is None:
            raise RuntimeError(f"No veo {name} en el inventario (¿se acabó, o está en otra página del inventario?).")
        double_click(*self.to_screen(self.cell_center(*pos)))
        time.sleep(0.6)

    def check(self) -> None:
        click(*self.to_screen(self.c["lab"]["check"]))
        time.sleep(self.c["wait_apply"])

    def step(self, *cards: str) -> None:
        self.dbl("weapon")
        for c in cards:
            self.dbl(c)
        self.check()      # encanta
        self.check()      # devuelve el arma al inventario

    def read(self) -> dict | None:
        pos = self.find("weapon")
        if pos is None:
            return None
        glide_to(*self.to_screen(self.cell_center(*pos)), 0.3)
        time.sleep(0.8)   # el tooltip tarda un instante
        return read_weapon(self.frame(), self.c["base_name"])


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
    goal = _goal(cfg)
    if not (goal.get("prefix") or goal.get("suffix") or goal.get("stats")):
        raise SystemExit("Meta vacía: usa --meta o --prefijo/--sufijo/--stat.")
    print("Meta:", goal)
    lab = Lab(cfg)
    max_n = int(_arg("--max", 1))
    start_killswitch("xbutton2")
    seen: set = set()
    for i in range(1, max_n + 1):
        w = lab.read()
        if w is None:
            print("No pude leer el tooltip del arma; me detengo.")
            return
        _log_catalog(w, seen)
        print(f"[{i}] {w['prefix'] or '-'} / {w['suffix'] or '-'}  {w['stats']}")
        ok, why = done(goal, w)
        if ok:
            print("¡META CUMPLIDA! Detenido.")
            return
        parts = parts_to_reroll(goal, w)
        if not parts:
            print("Los nombres son los pedidos pero los números no cumplen:", "; ".join(why))
            print("Detenido (esa combinación siempre da los mismos números; cambia la meta).")
            return
        remove = [f"rem_{k}" for k in parts if w[k]]
        if remove:
            lab.step(*remove)
        lab.step(*[f"gamble_{k}" for k in parts])
    w = lab.read()
    if w:
        print(f"Fin: {w['prefix'] or '-'} / {w['suffix'] or '-'}  {w['stats']}  cumple={done(goal, w)[0]}")


if __name__ == "__main__":
    main()
