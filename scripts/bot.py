"""Abre la interfaz superpuesta sobre el juego; desde ella se elige tarea, movimiento y duración.
Uso: python scripts/bot.py [--aire] [--quieto] [--auto SEG] [--start] [--fijar] [--fuego SEG] [--pausa SEG]
  controls.toggle_key: inicia/detiene el bot      controls.exit_key: cierra el programa entero"""
import ctypes
import os
import signal
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.window=false")   # silencia el aviso de escala de Qt (inofensivo)

try:                                    # antes de crear la app: coordenadas físicas (la mira es el cursor)
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:  # noqa: BLE001
    pass

from PySide6.QtCore import QObject, QTimer, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from src.capture import find_hwnd  # noqa: E402
from src.config import ROOT, load_config  # noqa: E402
from src.control import is_foreground  # noqa: E402
from src.killswitch import start_exit_watch  # noqa: E402
from src.overlay_widget import BotOverlay  # noqa: E402
from src.panel import ControlPanel  # noqa: E402


class _Bridge(QObject):
    state = Signal(dict)


def main() -> None:
    cfg = load_config()
    app = QApplication(sys.argv)
    threads = []

    def make_farm():
        """Todo lo del farmeo (modelo, captura, capa sobre el juego): el panel lo pide al elegir «Farmear»."""
        overlay = BotOverlay(cfg)                                 # las ventanas y señales Qt, en el hilo de la interfaz
        bridge = _Bridge()
        bridge.state.connect(overlay.set_state)
        return overlay, lambda: create_bot(bridge)

    def create_bot(bridge):
        """La parte lenta (torch y el modelo): el panel la ejecuta en un hilo aparte."""
        from src.air_mode import AirBot
        import src.bot as bot_mod
        bot = AirBot(cfg, view_cb=bridge.state.emit)              # sirve para tierra y vuelo: la interfaz elige
        bot.bridge = bridge
        for flag, const in (("--fuego", "FIRE_MAX_S"), ("--pausa", "COOL_S")):   # segundos de fuego seguido y de enfriamiento
            if flag in sys.argv:
                setattr(bot_mod, const, float(sys.argv[sys.argv.index(flag) + 1]))
                bot.log(f"{flag} {getattr(bot_mod, const):.0f} s")
        if "--traza" in sys.argv:                                 # solo para depurar: cuadro + decisiones cada segundo (pesa GB)
            bot.trace_dir = ROOT / "logs" / "traza" / time.strftime("%Y%m%d_%H%M%S")
            bot.trace_dir.mkdir(parents=True, exist_ok=True)
            bot.log(f"Traza en {bot.trace_dir}")
        threads.append(threading.Thread(target=bot.run, daemon=True, name="bot"))
        threads[-1].start()
        return bot

    task = "aire" if "--aire" in sys.argv else "fijar" if "--fijar" in sys.argv else "tierra"
    move = "girar" if "--quieto" in sys.argv else None            # --quieto: nunca avanza ni retrocede, solo gira
    farm = any(f in sys.argv for f in ("--auto", "--start", "--aire", "--fijar"))      # sin eso se abre en «Fixear»
    panel = ControlPanel(cfg, make_farm, lambda: quit_app(), task=task, move=move,    # sin robar el foco
                         view="farm" if farm else "fixear")

    def on_exit() -> None:
        panel.close_pages()
        panel.stop_record()
        panel.bot.shutdown()

    start_exit_watch(cfg["controls"].get("exit_key", "plus"), on_exit=on_exit, log=panel.bot.log,
                     active_if=lambda: is_foreground(find_hwnd(cfg["capture"])))       # "+" solo con el juego al frente

    def quit_app(*_):
        panel.bot.shutdown()
        sys.stdout.flush()
        os._exit(0)                                             # salida limpia: sin esperar a los hilos de fondo

    if "--auto" in sys.argv:                                      # modo de prueba: se inicia solo y se cierra a los N segundos
        secs = int(sys.argv[sys.argv.index("--auto") + 1]) if len(sys.argv) > sys.argv.index("--auto") + 1 else 40

        def auto() -> None:
            while panel.bot.msg in ("Iniciando…", "Calentando captura y modelo…"):
                time.sleep(0.2)
            time.sleep(1.0)
            panel.bot.toggle.running = True
            panel.bot.log(f"[AUTO] Bot iniciado por la prueba automática ({secs} s).")
            time.sleep(secs)
            panel.bot.toggle.running = False
            time.sleep(1.0)
            panel.bot.log("[AUTO] Fin de la prueba automática.")
            quit_app()

        threading.Thread(target=auto, daemon=True, name="auto").start()

    if "--parar-si" in sys.argv:                                  # la consola de administrador crea ese archivo para pararlo
        flag = Path(sys.argv[sys.argv.index("--parar-si") + 1])

        def watch_stop() -> None:
            while not flag.exists():
                time.sleep(0.2)
            panel.bot.toggle.running = False
            panel.bot.log("[CONSOLA] Orden de parar.")
            time.sleep(1.0)
            quit_app()

        threading.Thread(target=watch_stop, daemon=True, name="parar").start()

    if "--start" in sys.argv:                                     # arranca ya activo, sin límite de tiempo (se para con Pausar/Cerrar)
        def start() -> None:
            while panel.bot.msg in ("Iniciando…", "Calentando captura y modelo…"):
                time.sleep(0.2)
            time.sleep(1.0)
            panel.bot.toggle.running = True
            panel.bot.log("[START] Bot iniciado automáticamente.")

        threading.Thread(target=start, daemon=True, name="start").start()

    panel.show()

    signal.signal(signal.SIGINT, quit_app)
    QTimer(app, interval=200, timeout=lambda: None).start()      # deja que Python atienda Ctrl+C
    app.aboutToQuit.connect(lambda: (panel.bot.shutdown(), [t.join(3) for t in threads]))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
