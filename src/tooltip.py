"""Lee el tooltip de un arma: prefijo / sufijo del nombre y los bonos verdes (puntería, repetición, ataque)."""
import re

import cv2
import numpy as np

from .ocr import read_lines

_NAME = re.compile(r"^\+?\s*(\d+)\s+(.+)$")


# fila del tooltip -> estadística (solo se leen los corchetes verdes: el bonus que dan prefijo y sufijo)
ROWS = [("ataque", r"poder de ataque\s*:"), ("punteria", r"punteria"), ("penetracion", r"penetracion"),
        ("rango", r"rango\s*:"), ("repeticion", r"tiempo de rep"), ("angulo", r"angulo"), ("peso", r"peso\s*:")]


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("|", "l")).strip()


def _green_numbers(frame: np.ndarray, line: dict, x0: int, width: int = 520) -> list[int]:
    """Parte entera de los corchetes verdes [+14.00%] de una fila (el decimal no se lee bien y no hace falta)."""
    y0 = max(int(line["y"]) - 4, 0)
    crop = frame[y0:y0 + int(line["h"]) + 8, max(x0, 0):x0 + width]
    b, g, r = (crop[..., i].astype(int) for i in range(3))
    mask = ((g > 150) & (g > r + 60) & (g > b + 60)).astype(np.uint8) * 255   # verde puro de la fuente del juego
    big = cv2.GaussianBlur(cv2.resize(mask, None, fx=5, fy=5, interpolation=cv2.INTER_CUBIC), (0, 0), 2.2)
    img = cv2.copyMakeBorder(cv2.cvtColor(255 - big, cv2.COLOR_GRAY2BGR), 30, 30, 30, 30,
                             cv2.BORDER_CONSTANT, value=(255, 255, 255))
    txt = " ".join(l["text"] for l in read_lines(img, scale=1)).replace(" ", "")
    return parse_numbers(txt)


def parse_numbers(txt: str) -> list[int]:
    """Enteros con signo de '[+14.00%]'. El OCR lee el '%' como '0/0' y a veces pierde el punto decimal."""
    out = []
    for sign, digits, dec, slash in re.findall(r"([+-])(\d+)(?:[.,](\d+))?(/)?", txt):
        if not dec:
            if slash:
                digits = digits[:-1]              # el 0 de "0/0" (el %)
            if len(digits) >= 4:
                digits = digits[:-2]              # ".00" pegado
        if digits:
            out.append(int(sign + digits))
    return out


def parse_name(text: str, base: str) -> tuple[str, str]:
    """'+10 Hound Pumpkin Bomb Final of Silence' -> ('Hound', 'Silence'); sin efectos -> ('', '')."""
    m = _NAME.match(_norm(text))
    rest = m.group(2) if m else _norm(text)
    before, _, after = rest.partition(base)
    suf = re.sub(r"^\s*of\s+", "", after, flags=re.I).strip()
    return before.strip(), suf


def read_weapon(frame: np.ndarray, base: str = "Pumpkin Bomb Final") -> dict | None:
    """{prefix, suffix, name, punteria, repeticion, ataque} (listas de enteros verdes) o None si no hay tooltip."""
    lines = read_lines(frame)
    name_ln = next((l for l in lines if base.lower() in _norm(l["text"]).lower()
                    and _NAME.match(_norm(l["text"]))), None)
    if not name_ln:
        return None
    pre, suf = parse_name(name_ln["text"], base) if base in name_ln["text"] else \
        parse_name(re.sub(re.escape(base), base, _norm(name_ln["text"]), flags=re.I), base)
    left = int(name_ln["x"] + name_ln["w"] / 2 - 260)        # el nombre va centrado en el tooltip (~520 px)
    out = {"name": _norm(name_ln["text"]), "prefix": pre, "suffix": suf, "stats": {}}
    for l in lines:
        t = _norm(l["text"]).lower()
        if not 40 < l["y"] - name_ln["y"] < 260:
            continue
        for key, pat in ROWS:
            if key not in out["stats"] and re.search(pat, t):
                out["stats"][key] = _green_numbers(frame, l, left)
                break
    return out


def prefix_ok(w: dict) -> bool:
    return w["prefix"].lower().startswith("legend")


def suffix_ok(w: dict) -> bool:
    return w["suffix"].lower().startswith("legend")


def is_legend(w: dict) -> bool:
    """Legend + of Legend (el nombre del juego, 'Legend Sentipen V5 of Legend')."""
    return prefix_ok(w) and suffix_ok(w)
