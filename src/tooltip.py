"""Lee el tooltip de un arma: prefijo / sufijo del nombre y los bonos verdes (puntería, repetición, ataque)."""
import re

import cv2
import numpy as np

from .digitos import longest_number, read_signed
from .ocr import read_lines

_NAME = re.compile(r"^\+?\s*(\d+)\s+(.+)$")


# fila del tooltip -> estadística (solo se leen los corchetes verdes: el bonus que dan prefijo y sufijo)
ROWS = [("ataque", r"po\w{0,3}r de ataque\s*:"), ("punteria", r"punteria"), ("penetracion", r"penetracion"),
        ("rango", r"rango\s*:"), ("repeticion", r"tiempo de rep"), ("angulo", r"angulo"), ("peso", r"peso\s*:")]


# distancia (px, referencia 1920x1080) del centro del nombre al centro de cada fila de un arma
ROW_OFFSET = {"ataque": 64.7, "punteria": 91.2, "penetracion": 105.2, "rango": 119.2, "repeticion": 133.2, "peso": 161.2}


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("|", "l")).strip()


def _green_numbers(frame: np.ndarray, line: dict, x0: int, width: int = 520) -> list[int] | None:
    """Parte entera de los corchetes verdes [+14%] de una fila, comparando los dígitos píxel a píxel."""
    cy = int(round(line["y"] + line["h"] / 2))
    crop = frame[max(cy - 8, 0):cy + 8, max(x0, 0):x0 + width, :3]
    b, g, r = (crop[..., i].astype(int) for i in range(3))
    mask = (g > 150) & (g > r + 60) & (g > b + 60)                     # verde puro de la fuente del juego
    numbers = read_signed(mask)
    return None if not numbers and int(mask[3:-3].sum()) > 40 else numbers      # None = ilegible


_ALIKE = ("1il", "5s", "0o", "8b")          # el OCR los confunde: 'V15' sale como 'VIS'


def _base_pattern(base: str) -> str:
    """El OCR cambia puntos por comas y espacios: 'Eareu Ver, 5' debe casar con 'Eareu Ver. 5'."""
    chars = re.sub(r"[\W_]", "", base)
    return r"[\W_]*".join(next((f"[{g}]" for g in _ALIKE if c.lower() in g), re.escape(c)) for c in chars)


def parse_name(text: str, base: str) -> tuple[str, str]:
    """'+10 Hound Pumpkin Bomb Final of Silence' -> ('Hound', 'Silence'); sin efectos -> ('', '')."""
    m = _NAME.match(_norm(text))
    rest = m.group(2) if m else _norm(text)
    found = re.search(_base_pattern(base), rest, re.I)
    before, after = (rest[:found.start()], rest[found.end():]) if found else (rest, "")
    suf = re.sub(r"^\s*of\s+", "", after, flags=re.I).strip()
    return before.strip(), suf


_UID_BGR = np.array((255, 190, 178))        # color exacto de la fila UID


def uid_by_pixels(frame: np.ndarray, name_ln: dict) -> str:
    """El cursor del juego suele tapar la palabra 'UID' y el OCR pierde la fila: leo los dígitos por su color."""
    left = max(int(name_ln["x"] + name_ln["w"] / 2 - 262), 0)
    top = int(name_ln["y"]) + 40
    region = frame[top:top + 360, left:left + 240, :3].astype(int)
    mask = (np.abs(region - _UID_BGR).max(axis=2) <= 10) if region.size else np.zeros((0, 0), bool)
    rows = np.where(mask.any(axis=1))[0] if mask.size else []
    if len(rows) == 0:
        return ""
    number = longest_number(mask[max(rows[0] - 2, 0):rows[-1] + 3])
    return number if len(number) >= 7 else ""          # incompleto (tapado): mejor nada que un UID falso


def read_uid(lines: list[dict], name_ln: dict, frame: np.ndarray | None = None) -> str:
    """Número UID del tooltip (identifica ESE objeto). El OCR lee 'UID' como 'CJID' o solo 'D'."""
    for l in lines:
        m = re.search(r"D\s*[:;]\s*(\d{6,})", _norm(l["text"]))
        if m and 0 < l["y"] - name_ln["y"] < 450:
            return m.group(1)
    return "" if frame is None else uid_by_pixels(frame, name_ln)


def base_without_green(frame: np.ndarray, name_ln: dict) -> str:
    """Nombre base del arma: prefijo y sufijo van en verde, así que se borra el verde y se lee lo que queda."""
    y0, x0 = max(int(name_ln["y"]) - 5, 0), max(int(name_ln["x"]) - 8, 0)
    crop = frame[y0:y0 + int(name_ln["h"]) + 10, x0:x0 + int(name_ln["w"]) + 16, :3].copy()
    b, g, r = (crop[..., i].astype(int) for i in range(3))
    green = ((g > 120) & (g > r + 40) & (g > b + 40)).astype(np.uint8)
    crop[cv2.dilate(green, np.ones((3, 3), np.uint8)) > 0] = np.median(crop.reshape(-1, 3), axis=0)
    text = _norm(" ".join(l["text"] for l in read_lines(crop, scale=3)))
    return re.sub(r"^\+?\s*\d+\s+", "", text).strip()


# estadísticas de armadura cuyo rótulo sé reconocer (las demás filas se ignoran)
ARMOR_STATS = ("drop", "rep_sp", "min_adv", "max_adv", "min_std", "max_std")
_ROW_H = 14                                  # separación entre filas verdes del tooltip


def is_armor(lines: list[dict]) -> bool:
    return any("armor type" in _norm(l["text"]).lower() for l in lines)


def armor_row(text: str) -> tuple[str | None, tuple]:
    """(estadística reconocida o None, estadísticas que quedan en duda si no se entendió la fila)."""
    t = re.sub(r"^.{0,6}funcion\W+", "", _norm(text).lower())
    if re.search(r"defensa|capacidad|ributo", t):          # propias de la armadura
        return None, ()
    if "drop" in t:
        return "drop", ()
    if re.search(r"recuperac\w+\W+de\W+s[pf]", t):
        return "rep_sp", ()
    attack = ("min_adv", "max_adv", "min_std", "max_std")
    if re.search(r"^\W*(r\W+)?ata\w+ de arma", t):
        kind = "adv" if "avan" in t else "std" if "stan" in t or "stãn" in t else None
        end = "min" if re.search(r"\(\s*m[il1]n", t) else "max" if re.search(r"\(\s*m[aã]x", t) else None
        return (f"{end}_{kind}", ()) if kind and end else (None, attack)
    return None, (ARMOR_STATS if len(re.sub(r"[^a-z]", "", t)) < 8 else ())    # ilegible: todo en duda


def armor_stats(frame: np.ndarray, lines: list[dict], name_ln: dict, left: int) -> dict:
    """{estadística: [valor]}; [] = el arma no la trae; None = no estoy seguro (no se debe gastar nada).
    Las filas se separan por píxeles verdes porque el OCR de la pantalla completa se salta algunas."""
    top = int(name_ln["y"]) + 40
    ends = [l["y"] for l in lines if l["y"] > top and re.search(r"precio|ansac|prohibido", _norm(l["text"]), re.I)]
    bottom = int(min(ends)) - 1 if ends else top + 320
    x0 = max(left, 0)
    crop = frame[top:bottom, x0:x0 + 520, :3]
    b, g, r = (crop[..., i].astype(int) for i in range(3))
    mask = (g > 150) & (g > r + 60) & (g > b + 60)
    used = list(mask.any(axis=1)) + [False]
    bands, start = [], None
    for y, on in enumerate(used):
        if on and start is None:
            start = y
        if not on and start is not None:
            count = round((y - start) / _ROW_H)
            bands += [(start + i * _ROW_H, min(start + (i + 1) * _ROW_H, y)) for i in range(count)]
            start = None
    found, doubt = {}, set() if ends else set(ARMOR_STATS)    # sin ver el final del tooltip no hay certeza
    for a, z in bands:
        band = mask[a:z]
        pic = np.full((band.shape[0] + 16, band.shape[1] + 20), 255, np.uint8)
        pic[8:-8, 10:-10][band] = 0
        pic = cv2.cvtColor(pic, cv2.COLOR_GRAY2BGR)
        texts = [l["text"] for l in lines if a <= l["y"] + l["h"] / 2 - top < z and abs(l["x"] - x0) < 120]
        texts += [" ".join(l["text"] for l in read_lines(pic, scale=s)) for s in (1.5, 2, 3)]
        reads = [armor_row(t) for t in texts if t]
        key = next((k for k, _ in reads if k), None)
        if key is None:
            doubt.update(armor_row(max(texts, key=len))[1] if texts else ARMOR_STATS)   # la lectura más completa
            continue
        numbers = read_signed(np.pad(band, ((2, 2), (0, 0))))
        found[key] = numbers or None
    return {k: found[k] if k in found else None if k in doubt else [] for k in ARMOR_STATS}


def _plain_names(lines: list[dict], x: float, y: float) -> list[dict]:
    """Título del tooltip cuando no lleva «+N»: la línea inmediatamente encima de la fila «Tipo : …»."""
    tipo = [l for l in lines if re.match(r"^\W*(tipo|type)\s*[:;]", _norm(l["text"]), re.I)]
    if not tipo:
        return []
    row = min(tipo, key=lambda l: abs(l["x"] - x) + abs(l["y"] - y))
    above = [l for l in lines if 0 < row["y"] - l["y"] < 60 and len(_norm(l["text"])) >= 3]
    return [max(above, key=lambda l: l["y"])] if above else []


def weapon_under(frame: np.ndarray, x: float, y: float) -> dict | None:
    """Para fijar el arma: lee el tooltip abierto junto al mouse -> {name, base, uid}."""
    lines = read_lines(frame)
    names = [l for l in lines if re.match(r"^\+\s*\d+\s+\D", _norm(l["text"]))]
    if not names:
        names = _plain_names(lines, x, y)      # objeto sin «+N» (nunca encantado): el título va justo sobre «Tipo : …»
    if not names:
        return None
    ln = min(names, key=lambda l: abs(l["x"] - x) + abs(l["y"] - y))
    return {"name": _norm(ln["text"]), "base": base_without_green(frame, ln), "uid": read_uid(lines, ln, frame),
            "kind": "armadura" if is_armor(lines) else "arma"}


def read_weapon(frame: np.ndarray, base: str = "Pumpkin Bomb Final", near: tuple | None = None) -> dict | None:
    """{prefix, suffix, name, punteria, repeticion, ataque} (listas de enteros verdes) o None si no hay tooltip.
    near = (x, y) del mouse: el OCR mira solo la zona donde sale el tooltip (mucho más rápido)."""
    if near is not None:
        x = max(int(near[0]) - 60, 0)
        frame = frame[150:1080, x:x + 660]
    lines = read_lines(frame)
    name_ln = next((l for l in lines if re.search(_base_pattern(base), _norm(l["text"]), re.I)
                    and (_NAME.match(_norm(l["text"])) or not re.search(r"\d", _norm(l["text"])))), None)
    if not name_ln:
        return None
    pre, suf = parse_name(name_ln["text"], base)
    left = int(name_ln["x"] + name_ln["w"] / 2 - 260)        # el nombre va centrado en el tooltip (~520 px)
    out = {"name": _norm(name_ln["text"]), "prefix": pre, "suffix": suf, "uid": read_uid(lines, name_ln, frame), "stats": {}}
    if is_armor(lines):
        out["stats"] = armor_stats(frame, lines, name_ln, left)
        return out
    # Las filas del tooltip de un arma están siempre a la misma distancia del nombre: se leen por posición (el OCR
    # de la fila fallaba a ratos y dejaba 'ataque' sin leer). Solo se miran los dígitos verdes, píxel a píxel.
    cy = name_ln["y"] + name_ln["h"] / 2
    for key, off in ROW_OFFSET.items():
        out["stats"][key] = _green_numbers(frame, {"y": cy + off, "h": 0}, left)
    for l in lines:                                           # lo que no tiene posición fija (ángulo) sigue por OCR
        t = _norm(l["text"]).lower()
        if 40 < l["y"] - name_ln["y"] < 260 and abs(l["x"] - left) <= 120 and re.search(r"angulo", t):
            out["stats"].setdefault("angulo", _green_numbers(frame, l, left))
    return out


def prefix_ok(w: dict) -> bool:
    return w["prefix"].lower().startswith("legend")


def suffix_ok(w: dict) -> bool:
    return w["suffix"].lower().startswith("legend")


def is_legend(w: dict) -> bool:
    """Legend + of Legend (el nombre del juego, 'Legend Sentipen V5 of Legend')."""
    return prefix_ok(w) and suffix_ok(w)
