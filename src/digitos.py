"""Dígitos de la fuente del juego (sin suavizado), sacados de capturas: los números verdes se comparan píxel a píxel
porque el OCR los lee mal ('+5%' salía como 596)."""
import numpy as np

_ROWS = {
    "0": ("..###..",
          ".#...#.",
          "#.....#",
          "#.....#",
          "#.....#",
          "#.....#",
          "#.....#",
          "#.....#",
          "#.....#",
          ".#...#.",
          "..###.."),
    "1": ("..#..",
          "..#..",
          "###..",
          "..#..",
          "..#..",
          "..#..",
          "..#..",
          "..#..",
          "..#..",
          "..#..",
          "#####"),
    "2": (".###..",
          "#...#.",
          ".....#",
          ".....#",
          ".....#",
          "....#.",
          "...#..",
          "..#...",
          ".#....",
          "#.....",
          "######"),
    "3": (".####..",
          "#....#.",
          "......#",
          "......#",
          ".....#.",
          "..###..",
          ".....#.",
          "......#",
          "......#",
          "#....#.",
          ".####.."),
    "4": (".....#.",
          "....##.",
          "...#.#.",
          "..#..#.",
          ".#...#.",
          "#....#.",
          "#######",
          ".....#.",
          ".....#.",
          ".....#.",
          ".....#."),
    "5": ("#######",
          "#......",
          "#......",
          "#......",
          "#####..",
          ".....#.",
          "......#",
          "......#",
          "......#",
          "#....#.",
          ".####.."),
    "6": ("...###.",
          ".##....",
          ".#.....",
          "#......",
          "#####..",
          "#....#.",
          "#.....#",
          "#.....#",
          "#.....#",
          ".#...#.",
          "..###.."),
    "7": ("#######",
          "......#",
          ".....#.",
          ".....#.",
          "....#..",
          "....#..",
          "...#...",
          "...#...",
          "..#....",
          "..#....",
          ".#....."),
    "8": ("..###..",
          ".#...#.",
          "#.....#",
          "#.....#",
          ".#...#.",
          "..###..",
          ".#...#.",
          "#.....#",
          "#.....#",
          ".#...#.",
          "..###.."),
    "9": ("..###..",
          ".#...#.",
          "#.....#",
          "#.....#",
          "#.....#",
          ".#....#",
          "..#####",
          "......#",
          ".....#.",
          "....##.",
          ".###..."),
}
GLYPHS = {d: np.array([[c == "#" for c in row] for row in rows]) for d, rows in _ROWS.items()}
H = 11


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    out, start = [], None
    for x, used in enumerate(list(mask.any(0)) + [False]):
        if used and start is None:
            start = x
        if not used and start is not None:
            out.append((start, x))
            start = None
    return out


def _symbol(glyph: np.ndarray) -> str:
    for digit, ref in GLYPHS.items():
        if glyph.shape == ref.shape and np.count_nonzero(glyph != ref) <= 2:
            return digit
    rows = np.where(glyph.any(1))[0]
    height, width = rows[-1] - rows[0] + 1, glyph.shape[1]
    if height <= 2 and width <= 2:
        return "."
    if width >= 10:
        return "%"
    if height == 1 and width >= 3:
        return "-"
    if width >= 7 and height >= 7 and glyph.any(0).all() and (glyph.sum(1) >= width - 1).sum() == 1             and (glyph.sum(0) >= height - 1).sum() == 1:
        return "+"
    return "?"


def _parse(strip: np.ndarray) -> tuple[list[int], int]:
    numbers, sign, digits, matched = [], 0, "", 0
    for a, b in _runs(strip) + [(0, 0)]:
        s = _symbol(strip[:, a:b]) if b > a else "?"
        if s.isdigit():
            matched += 1
            if sign:
                digits += s
            continue
        if sign and digits and s in ".%":        # solo vale entero si termina en punto o %: nunca a medias
            numbers.append(sign * int(digits))
        sign, digits = {"+": 1, "-": -1}.get(s, 0), ""
    return numbers, matched


def read_signed(mask: np.ndarray) -> list[int]:
    """Parte entera con signo de cada [+N%] de una franja (máscara booleana del texto de un color)."""
    best = max((_parse(mask[t:t + H]) for t in range(max(mask.shape[0] - H + 1, 0))),
               key=lambda r: (len(r[0]), r[1]), default=([], 0))
    return best[0]


def longest_number(mask: np.ndarray) -> str:
    """La tira más larga de dígitos seguidos (sin signo) en una máscara: el número del UID."""
    best = ""
    for top in range(max(mask.shape[0] - H + 1, 0)):
        strip, digits, end = mask[top:top + H], "", 0
        for a, b in _runs(strip) + [(0, 0)]:
            s = _symbol(strip[:, a:b]) if b > a else "?"
            if not s.isdigit() or a - end > 4:          # un hueco grande corta el número
                best, digits = max(best, digits, key=len), ""
            if s.isdigit():
                digits, end = digits + s, b
    return best
