"""Envía una orden a la consola de administrador (consola_admin.py). No necesita permisos.
Uso: py scripts/orden.py panel | bot 180 | capturar 180 | parar | salir | estado"""
import json
import sys
import time
from pathlib import Path

CTRL = Path(__file__).resolve().parent.parent / "logs" / "control"


def read_state() -> dict | None:
    """Estado de la consola, o None si no está abierta (no actualiza su estado desde hace más de 3 s)."""
    for _ in range(5):
        try:
            s = json.loads((CTRL / "estado.json").read_text(encoding="utf-8"))
            break
        except (OSError, ValueError):
            time.sleep(0.05)              # la consola lo reescribe cada 0,4 s: una lectura puede pillarlo a medias
    else:
        return None
    return None if s.get("cerrada") or time.time() - s["t"] > 3 else s


def main() -> None:
    words = sys.argv[1:] or ["estado"]
    s = read_state()
    if s is None and words[0] != "parar":              # 'parar' espera hasta 8 s y la consola no refresca mientras
        sys.exit("La consola de administrador no está abierta: ejecuta .\\bot iniciar y acepta el aviso de Windows.")
    if words[0] == "estado":
        print(f"Consola abierta. En marcha: {s['corriendo'] or 'nada'}")
        return
    CTRL.mkdir(parents=True, exist_ok=True)
    (CTRL / "orden.txt").write_text(" ".join(words), encoding="utf-8")
    print("Orden enviada:", " ".join(words))


if __name__ == "__main__":
    main()
