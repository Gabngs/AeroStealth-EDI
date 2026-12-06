"""Sesión larga con la consola de administrador abierta (la abre `.\\bot iniciar`). No necesita permisos.
Uso: py scripts/sesion.py [minutos=60, 0 = sin límite] [espera=15] [apagar]
Con `apagar`, si completa todos los minutos cierra el juego y apaga la PC.

Encadena arranques de 30 minutos como máximo, guarda cada registro y al final resume las muertes por minuto.
Vigila el registro: si sale la verificación anti-AFK suena una alarma hasta que TÚ la resuelvas (o 10 min). Si la
resuelves, la sesión sigue sola REANUDAR_S segundos después; si no, termina. Si el bot se detiene solo, avisa y termina.
Para cortar antes: `.\\bot parar`.

Apagado automático: si el juego se cierra solo (caída, desconexión, expulsión) sin que hayas parado la sesión, apaga
la PC con una cuenta atrás de APAGAR_S segundos. Se cancela con `.\\bot parar` (o `shutdown /a`)."""
import json
import shutil
import subprocess
import sys
import time
import winsound
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from orden import CTRL, read_state  # noqa: E402

LOG = ROOT / "logs" / "bot.log"
MAX_S = 1800                      # la consola no admite órdenes más largas
APAGAR_S = 120                    # cuenta atrás del apagado si el juego se cierra solo
REANUDAR_S = 10                   # margen para soltar el mouse tras resolver tú la verificación
GAME = "engine"                   # nombre del .exe del juego (config.yaml: capture.process_name)
try:
    from src.config import load_config
    GAME = str(load_config()["capture"].get("process_name") or GAME).lower().removesuffix(".exe")
except Exception:  # noqa: BLE001
    pass


def game_alive() -> bool:
    """¿Sigue abierto el proceso del juego? (la lista de procesos se lee aunque el juego vaya elevado)."""
    import psutil
    return any(GAME in (p.info["name"] or "").lower() for p in psutil.process_iter(["name"]))


def game_gone() -> bool:
    """Confirma el cierre: 4 lecturas seguidas sin juego (~10 s), para no apagar por un parpadeo."""
    for _ in range(4):
        if game_alive():
            return False
        time.sleep(2.5)
    return True


def shutdown_pc(reason: str = "el juego se cerró y no paraste la sesión") -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {reason.upper()}: la PC se apaga en {APAGAR_S} s. "
          "Para cancelarlo: .\\bot parar  (o: shutdown /a)", flush=True)
    for _ in range(3):
        winsound.Beep(600, 500)
    subprocess.run(["shutdown", "/s", "/t", str(APAGAR_S), "/c",
                    f"AeroStealth: {reason}. La PC se apaga en {APAGAR_S} s. Cancelar: .\\bot parar o shutdown /a"])


def close_game() -> None:
    """Pide a la consola de administrador que cierre el juego y espera (el apagado lo cerraría igualmente)."""
    send("cerrar_juego")
    for _ in range(15):
        time.sleep(2)
        if not game_alive():
            return
    print("El juego no se cerró: lo cerrará el apagado.", flush=True)


def send(order: str) -> None:
    (CTRL / "orden.txt").write_text(order, encoding="utf-8")


def alarm_until_solved() -> bool:
    """Pita mientras la ventana anti-AFK siga en pantalla. Solo mira si está: no la lee ni la toca.
    True si desapareció con el juego abierto (la resolviste); False si pasaron 10 min o se cerró el juego."""
    from src.afk_guard import afk_dialog_visible
    from src.capture import ScreenCapture
    from src.config import load_config
    cap = ScreenCapture(load_config()["capture"])
    end, gone = time.time() + 600, 0
    while time.time() < end and gone < 3:
        for _ in range(3):
            winsound.Beep(1300, 300)
        try:
            gone = 0 if afk_dialog_visible(cap.grab()) else gone + 1
        except RuntimeError:
            pass
        time.sleep(2)
    cap.close()
    return gone >= 3 and game_alive()


def segment(secs: int) -> str:
    """Un arranque del bot. Devuelve 'ok', 'afk', 'afk_resuelto', 'detenido', 'consola', 'juego' (se cerró el juego)
    o 'fallo'."""
    LOG.unlink(missing_ok=True)
    send(f"bot {secs}" + (" quieto" if "quieto" in sys.argv[3:] else ""))
    t0, started, lost = time.time(), False, 0
    while time.time() - t0 < secs + 120:
        time.sleep(3)
        state = read_state()
        if state is None:                           # la consola puede tardar unos segundos (cerrando el juego, parando)
            lost += 1
            if lost >= 7:                           # ~20 s sin señal: está cerrada de verdad
                return "consola"
            continue
        lost = 0
        if not game_alive() and game_gone():
            send("parar")
            return "juego"
        text = LOG.read_text(encoding="utf-8", errors="replace") if LOG.exists() else ""
        if "VERIFICACIÓN ANTI-AFK en pantalla" in text:
            print("VERIFICACIÓN ANTI-AFK: resuélvela tú.", flush=True)
            send("parar")                           # el bot ya está detenido: cerrar su proceso mientras avisas
            return "afk_resuelto" if alarm_until_solved() else "afk"
        if "Cerrando el programa" in text:          # lo cerraste tú (panel o tecla): no abrir otro tramo
            return "cerrado"
        if "me detengo" in text:
            for _ in range(4):
                winsound.Beep(900, 400)
            send("parar")
            return "detenido"
        started = started or state.get("corriendo") == "bot"
        if started and state.get("corriendo") is None:
            if text.rfind("[PANEL] Bot DETENIDO") > text.rfind("Bot ACTIVO"):
                return "pausado"                    # lo dejaste en pausa: no abrir otro tramo por sorpresa
            return "ok" if "Bot ACTIVO" in text else "fallo"
    return "fallo"


def summary(since: float) -> None:
    kills, secs = 0, 0.0
    for f in (ROOT / "logs" / "etapas").glob("*/stage_summary.jsonl"):
        if f.stat().st_mtime < since:
            continue
        for line in f.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            kills, secs = kills + row.get("kills", 0), secs + row.get("dur_s", 0)
    if secs:
        print(f"Resumen: {kills} muertes en {secs / 60:.1f} min activos ({kills / secs * 60:.1f}/min).", flush=True)


def main() -> None:
    minutes = float(sys.argv[1]) if len(sys.argv) > 1 else 60.0
    wait = float(sys.argv[2]) if len(sys.argv) > 2 else 15.0
    power_off = "apagar" in sys.argv[3:] and minutes > 0
    if read_state() is None:
        sys.exit("La consola de administrador no está abierta: usa .\\bot iniciar.")
    length = f"de {minutes:.0f} min" if minutes > 0 else "sin límite de tiempo"
    print(f"Sesión {length}. Empieza en {wait:.0f} s: ponte en posición, cierra ventanas y suelta el mouse.", flush=True)
    time.sleep(wait)
    winsound.Beep(1400, 300)
    since, left, part = time.time(), int(minutes * 60) if minutes > 0 else 10 ** 9, 0    # 0 = sin límite
    stamp = time.strftime("%Y%m%d_%H%M%S")
    armed = game_alive()              # solo vigila si el juego estaba abierto al empezar
    print("Apagado automático si el juego se cierra: " + ("ACTIVO." if armed else "no (el juego no está abierto)."),
          flush=True)
    if power_off:
        print(f"Al completar los {minutes:.0f} min: cierro el juego y apago la PC.", flush=True)
    result = None
    try:
        while left >= 30:
            part += 1
            secs = min(MAX_S, left)
            print(f"[{time.strftime('%H:%M:%S')}] Tramo {part}: {secs / 60:.0f} min.", flush=True)
            began = time.time()
            result = segment(secs)
            if LOG.exists():
                shutil.copy2(LOG, ROOT / "logs" / f"sesion_{stamp}_{part}.log")
            print(f"[{time.strftime('%H:%M:%S')}] Tramo {part} terminado: {result}.", flush=True)
            summary(since)
            if result == "afk_resuelto":
                print(f"Verificación resuelta: sigo en {REANUDAR_S} s. Suelta el mouse (.\\bot parar para cortar).",
                      flush=True)
                winsound.Beep(1400, 300)
                time.sleep(REANUDAR_S)
                left -= int(time.time() - began)
                continue
            if result != "ok":
                break
            left -= secs
    except KeyboardInterrupt:
        send("parar")
        print("Cortada por ti.")
        result = "cortada"
    winsound.Beep(700, 400)
    summary(since)
    if power_off and left < 30 and result in ("ok", "afk_resuelto"):
        close_game()
        shutdown_pc("sesión completada")
        return
    if armed and result not in ("cortada", "cerrado", "pausado") and (result == "juego" or game_gone()):
        shutdown_pc()


if __name__ == "__main__":
    main()
