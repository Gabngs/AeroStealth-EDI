"""Graba cuadros del juego y tus controles mientras juegas TÚ. No mueve el mouse ni pulsa teclas.
Uso: python scripts/capturar.py [segundos=180] [fps=5] [espera=10] [--parar-si ARCHIVO]
Con --parar-si termina antes, en cuanto exista ese archivo (lo usa el botón Grabar de la interfaz).
Un pitido agudo marca el inicio (tras la espera) y dos graves el final.

Salida en data/raw/<fecha_hora>/:
  <ms>.jpg       un cuadro (el nombre son los ms desde el inicio)
  estado.jsonl   por cuadro: cursor, fijado, vida, Siege
  inputs.jsonl   teclas del juego, clics, rueda y movimiento relativo del mouse (mismo reloj)
Con el juego elevado, las teclas y el mouse solo se registran como administrador: `.\\bot grabar` lo hace.
Solo se guardan las teclas listadas en `controls` del config (se registran aunque cambies de ventana)."""
import ctypes
import json
import sys
import threading
import time
import winsound
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:  # noqa: BLE001
    pass

import cv2  # noqa: E402
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from src.capture import ScreenCapture  # noqa: E402
from src.config import ROOT, load_config  # noqa: E402
from src.hud import green_arrows, siege_active, target_hp  # noqa: E402
from src.input_recorder import HOTKEY_ID, InputRecorder  # noqa: E402

user32 = ctypes.windll.user32


def record(cfg: dict, out: Path, secs: float, fps: float, elapsed_ms, stop: Path | None = None) -> None:
    """Hilo de captura: guarda cuadros y su estado durante `secs` segundos."""
    cap = ScreenCapture(cfg["capture"])
    pt = wintypes.POINT()
    n, locked_n, nxt = 0, 0, time.time()
    winsound.Beep(1400, 300)
    with (out / "estado.jsonl").open("w", encoding="utf-8") as fh:
        while elapsed_ms() < secs * 1000 and not (stop and stop.exists()):
            time.sleep(max(0.0, nxt - time.time()))
            nxt = max(nxt + 1.0 / fps, time.time())
            try:
                frame = cap.grab()
            except RuntimeError:
                continue
            ms = elapsed_ms()
            user32.GetCursorPos(ctypes.byref(pt))
            lock = green_arrows(frame)
            cv2.imwrite(str(out / f"{ms:09d}.jpg"), frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
            fh.write(json.dumps({"t": ms, "cursor": [pt.x, pt.y],
                                 "lock": None if lock is None else [round(float(v)) for v in lock],
                                 "hp": target_hp(frame), "siege": siege_active(frame)}) + "\n")
            n += 1
            locked_n += lock is not None
    cap.close()
    print(f"Listo: {n} cuadros ({locked_n} con un enemigo fijado) en {out}", flush=True)
    for _ in range(2):
        winsound.Beep(700, 300)


def main() -> None:
    args = [float(a) for a in sys.argv[1:4]]
    secs, fps, wait = args + [180.0, 5.0, 10.0][len(args):]
    stop = Path(sys.argv[sys.argv.index("--parar-si") + 1]) if "--parar-si" in sys.argv else None
    cfg = load_config()
    out = ROOT / "data" / "raw" / time.strftime("%Y%m%d_%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    admin = bool(ctypes.windll.shell32.IsUserAnAdmin())

    app = QApplication(sys.argv)
    holder = QWidget()                                       # ventana oculta que recibe la entrada (Raw Input)
    hwnd = int(holder.winId())
    t0 = [0.0]

    def elapsed_ms() -> int:
        return int((time.perf_counter() - t0[0]) * 1000)

    rec = InputRecorder(hwnd, cfg["controls"], elapsed_ms, on_hotkey=lambda: None)
    user32.UnregisterHotKey(wintypes.HWND(hwnd), HOTKEY_ID)  # aquí no se usa F9: que siga siendo del juego
    app.installNativeEventFilter(rec)

    print(f"Grabo {secs:.0f} s a {fps:.0f} fps en {out}.\nEmpieza en {wait:.0f} s con un pitido: ve al juego.", flush=True)
    if not admin:
        print("Aviso: sin administrador no se registran teclas ni mouse sobre el juego (las imágenes sí).", flush=True)

    th = threading.Thread(target=record, args=(cfg, out, secs, fps, elapsed_ms, stop), daemon=True)
    watch = QTimer(interval=200)

    def finish() -> None:
        if not th.is_alive():
            rec.stop()
            print(f"Eventos de teclado y mouse registrados: {rec.count}", flush=True)
            app.quit()

    def begin() -> None:
        t0[0] = time.perf_counter()
        rec.start(out / "inputs.jsonl")
        th.start()
        watch.timeout.connect(finish)
        watch.start()

    QTimer.singleShot(int(wait * 1000), begin)
    app.exec()


if __name__ == "__main__":
    main()
