#!/usr/bin/env bash
# Único punto de arranque: ./start.sh [minutos]
# Abre iniciar_bot.bat, que pide administrador (el juego corre elevado) y lanza la interfaz del bot.
# Con minutos (ej. ./start.sh 20) el bot se inicia solo y se cierra a ese tiempo.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
# 'start' de cmd lo separa de esta terminal; el .bat se eleva a sí mismo si hace falta.
cmd //c start "" iniciar_bot.bat "$@"
