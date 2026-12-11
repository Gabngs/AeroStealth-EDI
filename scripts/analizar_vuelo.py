"""Saca de una grabación (`.\\bot grabar`) cómo vuelas: teclas, clic derecho, giros y tramos rectos.
Uso: python scripts/analizar_vuelo.py [carpeta de data/raw]      (sin nada: la grabación más reciente)

Escribe dentro de la carpeta:
  resumen.txt      cuánto y cada cuánto se usa cada tecla y botón, duración de giros y rectas
  tramos.csv       cada giro: cuándo empieza, cuánto dura, hacia dónde y con qué (mouse o teclas a/d)
  hoja_NN.jpg      un cuadro cada 2 s, con las teclas apretadas en ese momento"""
import csv
import json
import sys
from pathlib import Path
from statistics import median

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
BIN_MS = 100              # el mouse se agrupa en ventanas de este tamaño
TURN_DX = 15              # movimiento horizontal por ventana a partir del cual cuenta como giro
JOIN_MS = 300             # dos giros separados por menos de esto son el mismo
MIN_TURN_MS = 200         # lo más corto es un toque o temblor del mouse
SHEET_EVERY_MS = 2000
SHEET_COLS, SHEET_ROWS, THUMB_W = 4, 5, 480


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:          # última línea cortada si la grabación se interrumpió
            pass
    return out


def holds(events: list[dict], end_ms: int) -> dict[str, list[tuple[int, int]]]:
    """Por tecla o botón, los intervalos (inicio, fin) en que estuvo apretado."""
    down, out = {}, {}
    for e in events:
        if e["type"] == "key":
            name = e["key"]
        elif e["type"] == "mouse_btn":
            name = f"clic_{e['btn']}"
        else:
            continue
        if e["state"] == "down":
            down.setdefault(name, e["t"])
        elif name in down:
            out.setdefault(name, []).append((down.pop(name), e["t"]))
    for name, t in down.items():                # seguía apretado al terminar
        out.setdefault(name, []).append((t, max(end_ms, t)))
    return out


def merge(spans: list[tuple[int, int]], gap: int) -> list[list[int]]:
    out = []
    for a, b in sorted(spans):
        if out and a - out[-1][1] <= gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def turns(events: list[dict], keys: dict) -> list[dict]:
    """Giros hechos con el mouse (movimiento horizontal sostenido) o con a/d."""
    bins: dict[int, int] = {}
    for e in events:
        if e["type"] == "mouse_move":
            bins[e["t"] // BIN_MS] = bins.get(e["t"] // BIN_MS, 0) + e["dx"]
    out = []
    for sign, side in ((-1, "izquierda"), (1, "derecha")):
        spans = [(i * BIN_MS, (i + 1) * BIN_MS) for i, dx in bins.items() if dx * sign >= TURN_DX]
        for a, b in merge(spans, JOIN_MS):
            dx = sum(v for i, v in bins.items() if a <= i * BIN_MS < b)
            out.append({"inicio": a, "fin": b, "lado": side, "con": "mouse", "dx": dx})
    for key, side in (("a", "izquierda"), ("d", "derecha")):
        for a, b in merge(keys.get(key, []), JOIN_MS):
            out.append({"inicio": a, "fin": b, "lado": side, "con": key, "dx": ""})
    return sorted((t for t in out if t["fin"] - t["inicio"] >= MIN_TURN_MS), key=lambda t: t["inicio"])


def secs(values: list[int]) -> str:
    if not values:
        return "—"
    return f"mediana {median(values) / 1000:.1f} s (de {min(values) / 1000:.1f} a {max(values) / 1000:.1f})"


def summary(keys: dict, found: list[dict], end_ms: int) -> str:
    total = max(end_ms, 1)
    lines = [f"Duración: {end_ms / 1000:.0f} s", "", "TECLAS Y BOTONES"]
    for name, spans in sorted(keys.items(), key=lambda kv: -len(kv[1])):
        starts = [a for a, _ in spans]
        held = sum(b - a for a, b in spans)
        lines += [f"  {name}: {len(spans)} veces, apretado el {100 * held / total:.0f} % del tiempo",
                  f"      cada pulsación: {secs([b - a for a, b in spans])}",
                  f"      entre pulsaciones: {secs([b - a for a, b in zip(starts, starts[1:])])}"]
    lines += ["", "GIROS"]
    for con in ("mouse", "a", "d"):
        for side in ("izquierda", "derecha"):
            d = [t["fin"] - t["inicio"] for t in found if t["con"] == con and t["lado"] == side]
            if d:
                lines.append(f"  {con} a la {side}: {len(d)} giros, {secs(d)}")
    busy = merge([(t["inicio"], t["fin"]) for t in found], 0)
    straight = [b[0] - a[1] for a, b in zip(busy, busy[1:])]
    lines += [f"  Tiempo girando: {100 * sum(b - a for a, b in busy) / total:.0f} %",
              f"  Tramos rectos entre giros: {secs(straight)}"]
    return "\n".join(lines) + "\n"


def sheets(folder: Path, keys: dict) -> int:
    """Mosaicos para repasar la grabación de un vistazo."""
    picked, nxt = [], 0
    for f in sorted(folder.glob("[0-9]*.jpg")):
        t = int(f.stem)
        if t >= nxt:
            picked.append((t, f))
            nxt = t + SHEET_EVERY_MS
    per = SHEET_COLS * SHEET_ROWS
    pages = 0
    for p in range(0, len(picked), per):
        thumbs = []
        for t, f in picked[p:p + per]:
            img = cv2.imread(str(f))
            if img is None:
                continue
            img = cv2.resize(img, (THUMB_W, round(img.shape[0] * THUMB_W / img.shape[1])))
            pressed = " ".join(n for n, s in keys.items() if any(a <= t <= b for a, b in s))
            cv2.rectangle(img, (0, 0), (THUMB_W, 22), (0, 0, 0), -1)
            cv2.putText(img, f"{t / 1000:.0f}s  {pressed}", (5, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
            thumbs.append(img)
        if not thumbs:
            continue
        h = thumbs[0].shape[0]
        page = np.zeros((h * ((len(thumbs) + SHEET_COLS - 1) // SHEET_COLS), THUMB_W * SHEET_COLS, 3), np.uint8)
        for i, img in enumerate(thumbs):
            y, x = (i // SHEET_COLS) * h, (i % SHEET_COLS) * THUMB_W
            page[y:y + min(h, img.shape[0]), x:x + THUMB_W] = img[:h]
        pages += 1
        cv2.imwrite(str(folder / f"hoja_{pages:02d}.jpg"), page, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return pages


def main() -> None:
    if len(sys.argv) > 1:
        folder = Path(sys.argv[1])
    else:
        sessions = sorted(p for p in (ROOT / "data" / "raw").glob("*") if (p / "estado.jsonl").exists())
        if not sessions:
            sys.exit("No hay grabaciones en data/raw. Graba con: .\\bot grabar 300")
        folder = sessions[-1]
    events = sorted(read_jsonl(folder / "inputs.jsonl"), key=lambda e: e["t"])
    frames = read_jsonl(folder / "estado.jsonl")
    end_ms = max([e["t"] for e in events] + [f["t"] for f in frames] + [0])
    keys = holds(events, end_ms)
    print(f"Grabación: {folder}")
    if not events:
        print("AVISO: no hay teclas ni mouse registrados (hace falta grabar como administrador: .\\bot grabar).")
    else:
        found = turns(events, keys)
        text = summary(keys, found, end_ms)
        (folder / "resumen.txt").write_text(text, encoding="utf-8")
        with (folder / "tramos.csv").open("w", newline="", encoding="utf-8") as fh:
            wr = csv.DictWriter(fh, ["inicio", "fin", "lado", "con", "dx"])
            wr.writeheader()
            wr.writerows(found)
        print(text)
    print(f"Hojas de cuadros: {sheets(folder, keys)}")


if __name__ == "__main__":
    main()
