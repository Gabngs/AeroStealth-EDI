"""Consola de administrador: se abre UNA vez (un solo aviso de Windows) y arranca/para el bot cuantas veces haga falta.

El juego va elevado, así que el bot también. En vez de pedir permiso en cada arranque, esta ventana queda abierta y
ejecuta las órdenes que se escriben en logs/control/orden.txt (una línea), desde un terminal normal:

    py scripts/orden.py panel          abre la interfaz sin arrancar el bot (lo inicias tú desde el panel)
    py scripts/orden.py bot 180        arranca el bot 180 s (con el código tal como esté en ese momento)
    py scripts/orden.py parar          lo detiene soltando teclas y clic
    py scripts/orden.py capturar 180   graba cuadros y controles
    py scripts/orden.py cerrar_juego   cierra el juego (si no hay nada en marcha)
    py scripts/orden.py salir          cierra la consola

Solo existen esas órdenes. Aviso: mientras la ventana está abierta, lo que se cambie en esta carpeta se ejecuta como
administrador en el siguiente arranque. Ciérrala al terminar; se cierra sola tras IDLE_H horas sin órdenes."""
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CTRL = ROOT / "logs" / "control"
ORDER, STATE, STOP = CTRL / "orden.txt", CTRL / "estado.json", CTRL / "parar.flag"
IDLE_H = 3.0
MAX_S = 1800                      # ninguna orden dura más de 30 minutos
GAME_EXE = "Engine.atm"           # el juego va elevado: solo esta consola puede cerrarlo
CLOSE_S = 15                      # margen para que cierre por las buenas antes de forzarlo


def state(**kw) -> None:
    STATE.write_text(json.dumps({"t": time.time(), **kw}), encoding="utf-8")


def nap(secs: float, **kw) -> None:
    """Espera refrescando el estado: si no, la sesión creería que la consola se cerró (se da por cerrada tras 3 s)."""
    end = time.time() + secs
    while time.time() < end:
        state(**kw)
        time.sleep(0.4)


def pump(proc: subprocess.Popen, log: Path) -> None:
    """Copia la salida del proceso a la ventana y a un registro en UTF-8."""
    with log.open("w", encoding="utf-8") as fh:
        for line in proc.stdout:
            print(line, end="", flush=True)
            fh.write(line)
            fh.flush()


def start(kind: str, secs: int, still: bool = False):
    if kind == "bot":
        args = ["scripts/bot.py", "--auto", str(secs), "--parar-si", str(STOP), "--traza"]
        if still:
            args.append("--quieto")
    elif kind == "panel":
        args = ["scripts/bot.py", "--parar-si", str(STOP), "--traza"]
        if still:
            args.append("--quieto")
    else:
        args = ["scripts/capturar.py", str(secs), "5", "5"]
    proc = subprocess.Popen([sys.executable, "-X", "utf8", "-u", "-W", "ignore", *args], cwd=str(ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    threading.Thread(target=pump, args=(proc, ROOT / "logs" / f"{kind}.log"), daemon=True).start()
    return proc


def close_game() -> None:
    """Pide al juego que se cierre y, si sigue abierto a los CLOSE_S segundos, lo fuerza."""
    if subprocess.run(["taskkill", "/IM", GAME_EXE], capture_output=True).returncode == 0:
        nap(CLOSE_S, corriendo=None, codigo=None)
    subprocess.run(["taskkill", "/F", "/IM", GAME_EXE], capture_output=True)    # sin efecto si ya cerró
    print("Juego cerrado.", flush=True)


def main() -> None:
    CTRL.mkdir(parents=True, exist_ok=True)
    for f in (ORDER, STOP):
        f.unlink(missing_ok=True)                   # nada pendiente de antes
    proc, kind, last = None, None, time.time()
    print(__doc__, flush=True)
    print("Consola lista. Esperando órdenes. (Ctrl+C o cerrar la ventana para terminar.)", flush=True)
    while True:
        running = proc is not None and proc.poll() is None
        if running:
            last = time.time()
        elif time.time() - last > IDLE_H * 3600:
            print(f"{IDLE_H:.0f} h sin órdenes: me cierro.", flush=True)
            break
        state(corriendo=kind if running else None, codigo=None if proc is None else proc.poll())
        if ORDER.exists():
            words = ORDER.read_text(encoding="utf-8", errors="replace").split()
            ORDER.unlink(missing_ok=True)
            last = time.time()
            cmd = words[0] if words else ""
            timed = (cmd in ("bot", "capturar") and len(words) in (2, 3) and words[1].isdigit()
                     and (len(words) == 2 or words[2] == "quieto"))
            if timed or words in (["panel"], ["panel", "quieto"]):
                if running:
                    print(f"Ya está corriendo '{kind}': para primero.", flush=True)
                else:
                    STOP.unlink(missing_ok=True)
                    kind = cmd
                    secs = min(max(int(words[1]), 5), MAX_S) if timed else 0       # el panel no caduca
                    print(f"\n=== {' '.join(words)} ===", flush=True)
                    proc = start(cmd, secs, words[-1] == "quieto")
            elif cmd == "cerrar_juego" and not running:
                close_game()
            elif cmd in ("parar", "salir"):
                if running:
                    STOP.write_text("1", encoding="utf-8")       # el bot suelta todo y sale solo
                    end = time.time() + 8
                    while proc.poll() is None and time.time() < end:
                        nap(0.4, corriendo=kind, codigo=None)
                    if proc.poll() is None:
                        proc.kill()
                if cmd == "salir":
                    break
            else:
                print(f"Orden no reconocida: {words}", flush=True)
        time.sleep(0.4)
    state(corriendo=None, cerrada=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except BaseException:                           # la ventana elevada se cierra sola: deja el motivo por escrito
        import traceback
        CTRL.mkdir(parents=True, exist_ok=True)
        (CTRL / "error_consola.txt").write_text(time.strftime("%H:%M:%S") + "\n" + traceback.format_exc(), encoding="utf-8")
        state(corriendo=None, cerrada=True)
        traceback.print_exc()
        input("La consola falló (detalle en logs/control/error_consola.txt). Pulsa Enter para cerrar.")
