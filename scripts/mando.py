"""Un solo mando para todo. Desde la carpeta del proyecto:

    .\\bot panel            abre la interfaz; tú inicias el bot (también: panel quieto)
    .\\bot iniciar          el bot juega sin límite de tiempo (empieza a los 15 s)
    .\\bot iniciar 60       el bot juega 60 minutos
    .\\bot iniciar 300 apagar   juega 300 min y, si los completa, cierra el juego y apaga la PC
    .\\bot iniciar quieto   (también: iniciar 60 quieto) nunca avanza ni retrocede: solo gira
    .\\bot parar            lo detiene, termina la sesión y cancela un apagado pendiente
    .\\bot grabar 180       graba 180 s mientras juegas tú (para entrenar)
    .\\bot estado           qué está en marcha
    .\\bot salir            cierra todo, incluida la consola de administrador

Solo la primera vez sale el aviso de Windows: se abre la consola de administrador y se queda abierta."""
import subprocess
import sys
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from orden import CTRL, read_state  # noqa: E402


def send(order: str) -> None:
    CTRL.mkdir(parents=True, exist_ok=True)
    (CTRL / "orden.txt").write_text(order, encoding="utf-8")


def sessions() -> list:
    """Procesos de sesión (sesion.py) abiertos."""
    out = []
    for p in psutil.process_iter(["name", "cmdline"]):
        if "py" in (p.info["name"] or "").lower() and any(a.endswith("sesion.py") for a in p.info["cmdline"] or []):
            out.append(p)
    return out


def wait_state(test, secs: float) -> bool:
    end = time.time() + secs
    while time.time() < end:
        if test(read_state()):
            return True
        time.sleep(0.5)
    return False


def powershell(command: str) -> bool:
    return subprocess.run(["powershell", "-NoProfile", "-Command", command], cwd=str(ROOT)).returncode == 0


def open_console() -> None:
    if read_state() is not None:
        return
    print("Abro la consola de administrador: acepta el aviso de Windows.", flush=True)
    ok = powershell(f"Start-Process -FilePath '{sys.executable}' -ArgumentList '-X utf8 -u scripts\\consola_admin.py' "
                    f"-WorkingDirectory '{ROOT}' -Verb RunAs")
    if not ok or not wait_state(lambda s: s is not None, 60):
        sys.exit("No se abrió la consola de administrador.")


def stop() -> None:
    """Termina las sesiones abiertas y detiene lo que esté corriendo en la consola."""
    for p in sessions():
        try:
            p.terminate()
        except psutil.Error:
            pass
    state = read_state()
    if state and state.get("corriendo"):
        send("parar")
        time.sleep(1.0)
        if not wait_state(lambda s: s is not None and s.get("corriendo") is None, 20):
            sys.exit("No se detuvo: usa el botón Cerrar del panel.")


def main() -> None:
    args = sys.argv[1:] or ["ayuda"]
    cmd = args[0].lower()
    number = args[1] if len(args) > 1 and args[1].isdigit() else None
    if cmd == "iniciar":
        extras = [a.lower() for a in args[1:]]
        power_off = "apagar" in extras
        still = "quieto" in extras
        if power_off and not int(number or 0):
            sys.exit("Para apagar al terminar indica los minutos: .\\bot iniciar 300 apagar")
        open_console()
        stop()
        minutes = number or "0"
        powershell(f"Start-Process -FilePath 'cmd' -ArgumentList '/k \"\"{sys.executable}\" -X utf8 -u -W ignore "
                   f"scripts\\sesion.py {minutes} 15{' apagar' if power_off else ''}{' quieto' if still else ''}\"' -WorkingDirectory '{ROOT}'")
        length = "sin límite" if minutes == "0" else f"{minutes} min"
        length += ", quieto: solo gira" if still else ""
        print(f"Bot en marcha ({length}) en 15 s: ve al juego y suelta el mouse. Para detenerlo: .\\bot parar")
    elif cmd == "panel":
        open_console()
        stop()
        send("panel quieto" if "quieto" in args[1:] else "panel")
        print("Interfaz abierta: inicia el bot desde el panel. Para cerrarla: .\\bot parar")
    elif cmd == "grabar":
        open_console()
        stop()
        send(f"capturar {number or '180'}")
        print(f"Grabo {number or '180'} s mientras juegas. Pitido agudo = empieza, dos graves = terminó.")
    elif cmd == "parar":
        stop()
        if subprocess.run(["shutdown", "/a"], capture_output=True).returncode == 0:
            print("Apagado de la PC cancelado.")
        print("Detenido.")
    elif cmd == "salir":
        stop()
        if read_state() is not None:
            send("salir")
        print("Todo cerrado.")
    elif cmd == "estado":
        state = read_state()
        print("Consola de administrador:", "abierta" if state else "cerrada")
        print("En marcha:", (state or {}).get("corriendo") or "nada")
        print("Sesión:", "abierta" if sessions() else "ninguna")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
