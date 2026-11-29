"""Detector de enemigos del mapa Isla Sandías (una clase) a partir de recortes etiquetados de 640x384.
Uso: python scripts/train_sandias.py [épocas=150] [--revisar]
  data/sandias/tiles/*.jpg            recortes a resolución nativa
  data/sandias/etiquetas_mano.txt     cajas puestas a mano (coordenadas sobre la vista al doble de tamaño)
  data/sandias/extra/*.txt            etiquetas YOLO adicionales (opcional, mismo nombre que el recorte)
--revisar solo dibuja las cajas en data/sandias/revision.jpg. El modelo queda en models/sandias.pt."""
import shutil
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
BASE = ROOT / "data" / "sandias"
VAL = {"t013", "t015", "t025"}              # recortes que no se usan para entrenar: miden el resultado
W, H = 640, 384


def labels() -> dict[str, list]:
    """{recorte: [(x1, y1, x2, y2) en píxeles del recorte]}"""
    out = {}
    for line in (BASE / "etiquetas_mano.txt").read_text(encoding="utf-8").splitlines():
        if ":" in line and not line.startswith("#"):
            name, rest = line.split(":", 1)
            out[name.strip()] = [tuple(float(v) / 2 for v in b.split(",")) for b in rest.split()]
    for f in sorted((BASE / "extra").glob("*.txt")):
        boxes = []
        for ln in f.read_text().split("\n"):
            if ln.strip():
                _, cx, cy, bw, bh = map(float, ln.split())
                boxes.append(((cx - bw / 2) * W, (cy - bh / 2) * H, (cx + bw / 2) * W, (cy + bh / 2) * H))
        out[f.stem] = boxes
    return out


def review(lab: dict) -> None:
    tiles = []
    for name, boxes in sorted(lab.items()):
        im = cv2.imread(str(BASE / "tiles" / f"{name}.jpg"))
        for x1, y1, x2, y2 in boxes:
            cv2.rectangle(im, (int(x1), int(y1)), (int(x2), int(y2)), (0, 255, 255), 1)
        cv2.putText(im, name, (6, 20), 0, 0.6, (0, 255, 255), 2)
        tiles.append(im)
    while len(tiles) % 3:
        tiles.append(np.zeros_like(tiles[0]))
    cv2.imwrite(str(BASE / "revision.jpg"), np.vstack([np.hstack(tiles[i:i + 3]) for i in range(0, len(tiles), 3)]))


def main() -> None:
    epochs = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 150
    lab = labels()
    review(lab)
    print(f"{len(lab)} recortes, {sum(map(len, lab.values()))} cajas")
    if "--revisar" in sys.argv:
        return
    dst = BASE / "set"
    if dst.exists():
        shutil.rmtree(dst)
    for split in ("train", "val"):
        (dst / "images" / split).mkdir(parents=True)
        (dst / "labels" / split).mkdir(parents=True)
    for name, boxes in lab.items():
        split = "val" if name in VAL else "train"
        shutil.copy2(BASE / "tiles" / f"{name}.jpg", dst / "images" / split / f"{name}.jpg")
        (dst / "labels" / split / f"{name}.txt").write_text("".join(
            f"0 {(x1 + x2) / 2 / W:.6f} {(y1 + y2) / 2 / H:.6f} {(x2 - x1) / W:.6f} {(y2 - y1) / H:.6f}\n"
            for x1, y1, x2, y2 in boxes))
    (dst / "data.yaml").write_text(f"path: {dst.as_posix()}\ntrain: images/train\nval: images/val\nnames:\n  0: enemigo\n",
                                   encoding="utf-8")
    from ultralytics import YOLO
    res = YOLO(str(ROOT / "yolov8n.pt")).train(
        data=str(dst / "data.yaml"), epochs=epochs, imgsz=640, batch=8, project=str(ROOT / "runs"), name="sandias",
        exist_ok=True, plots=False, workers=2, patience=60, scale=0.5, fliplr=0.5, mosaic=1.0, close_mosaic=20,
        degrees=5, translate=0.2, hsv_v=0.4, seed=1, verbose=False)
    shutil.copy2(Path(res.save_dir) / "weights" / "best.pt", ROOT / "models" / "sandias.pt")
    print("Modelo guardado en models/sandias.pt")


if __name__ == "__main__":
    main()
