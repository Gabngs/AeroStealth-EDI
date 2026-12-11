# Pendientes (para la PC del juego)

Leer con Claude al empezar la sesión: «lee `docs/pendientes.md` y vamos en orden». Todo lo de aquí necesita el juego
abierto. Reemplaza a las guías y planes anteriores (siguen en el historial de git, commit `170a49a`).

## 0. Primero: limpiar datos que ya no se usan

Claude, al leer este documento:

1. Haz un inventario de `data/`, `models/` y `logs/` con el tamaño de cada carpeta o archivo.
2. Comprueba cuáles se usan hoy (`detector.yolo_weights` en `config.yaml` y las rutas de `scripts/` y `src/`).
3. Muéstrale al usuario la lista de lo que borrarías y por qué, y **borra solo cuando lo confirme**. Estas carpetas
   están en `.gitignore`: lo borrado no se recupera.
4. Si un script solo servía para un dataset borrado, propón borrarlo también.

Punto de partida (verificar en esa PC):

| Qué | Para qué era | Propuesta |
|---|---|---|
| `models/sandias.pt` | detector que usa `config.yaml` hoy | conservar |
| `data/sandias/` | recortes y etiquetas para reentrenar `sandias.pt` | conservar mientras se use YOLO |
| `models/best.pt` | detector de calabazas | borrar si ya no se farmea ese mapa |
| `models/sandias_v1.pt`, `sandias_v2.pt` | versiones anteriores | borrar |
| `data/propuestas/`, `data/boot_set/`, `data/auto/`, `data/auto2/`, `data/train_set/` | dataset de calabazas (`bootstrap_calabazas.py`, `build_dataset.py`, `autolabel.py`, `train_auto.py`) | borrar junto con esos scripts |
| `data/raw/` | grabaciones de sesiones | borrar las antiguas; guardar alguna reciente para probar el punto 3 |
| `data/labeled/` | correcciones hechas en la interfaz de etiquetado | preguntar |
| `logs/traza/`, `logs/afk/`, `logs/dist_crops/`, `logs/sesion_*.log`, `logs/etapas/` | registros | borrar los antiguos |

## 1. Probar lo implementado el 2026-12-10 (probado solo con simulaciones)

- **Soltar cuando el fijado sale de cámara** (`_arrows_lost` en `src/bot.py`): con la barra de vida arriba y sin
  flechas verdes durante 0,5 s, apaga Siege y pulsa shift.
  - Debe cortar las vueltas disparando.
  - No debe cortar la cadena de Siege al pasar de un enemigo al de atrás. En el log, si «Fijado fuera de la vista»
    sale con el enemigo en pantalla, subir `tuning: {arrows_lost_s: 0.8}` en `config.yaml`.
  - Confirmar que shift quita la barra de vida de arriba.
  - Solo está en el modo de tierra; en vuelo (`src/air_mode.py`) falta aplicarlo si hace falta.
- **Interfaz única** (`iniciar_bot.bat`, `src/panel.py`): probar cada tarea, los tres movimientos, la duración, el
  apagado (y su botón de cancelar) y que ningún clic en el panel le quite el foco al juego.
  - El panel no tiene la alarma anti-AFK con reanudación ni el apagado si el juego se cierra solo; eso sigue en
    `.\bot iniciar` (`scripts/sesion.py`).
  - Para encantar con prefijo, sufijo o números a medida sigue `py scripts/encantar_ui.py`.

## 2. Detector de movimiento con seguimiento

Objetivo: farmear sin entrenar una imagen por enemigo.

Ciclo acordado:

1. **Buscar y apuntar sin Siege.** Candidatos = lo que se mueve (`src/perception/motion.py`, hoy sin conectar) más lo
   que YOLO reconozca. Primero los más grandes: son los más cercanos y chocan al A-Gear.
2. **Apuntar un poco por delante.** Los enemigos van en óvalos suaves, sin giros bruscos salvo cuando atacan.
3. **Validar con la mira.** Las flechas verdes salen al instante: sin ellas en ~0,2 s, siguiente candidato (hoy se
   espera hasta 2,5 s, `HOVER_S`).
4. **Con flechas, Siege de inmediato.** Hoy con un enemigo solo se espera a medir si se mueve (`_watch_motion`) y se
   da por «encima» el cursor a 70 px (`ON_TARGET_PX`): probar con ~30 px.
5. **Cadena en Siege:** disparo continuo mientras haya fijado. Ya funciona bien, no tocar. Un enemigo no debería
   durar más de 2 s.

Notas técnicas:

- El detector de movimiento descubre; **el seguimiento cuadro a cuadro va aparte** (flujo óptico de OpenCV sobre el
  recorte elegido). El detector compara con cuadros de hace 0,2 y 0,45 s y no devuelve nada si la cámara gira.
- La cámara solo se mueve cuando gira la nave o, en Siege, con el mouse: descubrir fuera de Siege.
- En el mapa Sandías el movimiento solo cubría el 28 % de los fijados: dejar YOLO de apoyo para los casi quietos.
- El suavizado de `_track` (`a = 0.35`) hace que la mira vaya detrás de un enemigo en movimiento.

## 3. La mira como señal de que se le puede hacer daño

Cuando el enemigo está al alcance del arma estándar, la mira cambia (el usuario la describe en rojo; en
`assets/reticle.png` se ve anillo blanco con puntas naranjas).

- Capturas completas necesarias: la mira **cuando sí** hace daño y **cuando no**, varias de cada una.
- Con eso, una función en `src/hud.py` que decida si disparar, en lugar de depender solo del número de distancia y de
  los números de daño.

## 4. Red neuronal de decisión

Estado: **sin implementar**; hoy todo son reglas. Empezarla cuando los puntos 1 a 3 funcionen, porque aprendería
imitando al bot.

Decidido con el usuario:

- No entrena sola: sesión de 2-5 min → pausa → el usuario corrige → se reentrena. Versiones de pesos por sesión y
  vuelta atrás si empeora.
- Pequeña y modular (numpy, pesos en `.npz`). Primera decisión: **a quién atacar primero** según agro y distancia.
- Las reglas actuales son el maestro inicial y la red de seguridad (killswitch, anti-AFK, calor, límites).

Pasos:

1. Registrar en `src/metrics.py` las entradas (distancia y ángulo a la mira, tamaño, velocidad, fijado, vida del
   objetivo, agro, munición, calor, tiempo sin objetivo, Siege) y la decisión tomada.
2. Validar el agro: `red_arrows()` de `src/hud.py` con capturas de **una** flecha (duda, 0,5), **dos** flechas (1) y de
   un enemigo fijado (debe dar 0).
3. Grabar partidas del usuario: `py scripts/grabar_manual.py 120 data/manual_01.csv`.
4. `src/decision_net.py`, visor de nodos y pesos y botones de corrección en la interfaz.

## 5. Que farmee el B-Gear (bombardero)

Estado: sin empezar. El bot de hoy solo juega con el A-Gear.

### Cómo se diferencian los gears (según el usuario)

| Gear | Movimiento | Daño principal |
|---|---|---|
| A (el actual) | tanque que también vuela; en tierra gira la torreta libremente | arma estándar, que va donde está el mouse. La avanzada sale recta, no gira, y necesita la mira de arma avanzada sobre el enemigo |
| B, M, I | naves: siempre vuelan, no pueden aterrizar | arma avanzada |

Según wikis de fans (no oficiales, pueden estar desactualizadas): B es el bombardero, I el interceptor y M el de
apoyo. El B tiene dos habilidades propias, *Ground Bombing Mode* (los misiles caen como bombas, sin necesidad de
fijar, y dañan en área) y *Air Bombing Mode* (los lanza hacia adelante), y gastan munición del arma avanzada
([gears](https://aceonline.fandom.com/wiki/Gears), [skills del B](https://airrivals.fandom.com/wiki/B-Gear_Air_Skills)).

### Cómo debe farmear (según el usuario)

1. Activa la habilidad de bombardeo (las habilidades se activan igual que en el A-Gear): los misiles caen en una mira
   sobre el suelo.
2. **Clic derecho siempre** (arma avanzada).
3. Vuela hacia adelante y **pulsa S de rato en rato** para ir lento, sin bajar la mira ni apuntar a cada enemigo.
4. Da vueltas sobre los enemigos, **girando lo mínimo**. Girar es lo más difícil.
5. Recarga igual que el A-Gear.

Son pocas acciones y no necesita fijar objetivos ni la lógica de Siege.

**Enfoque decidido:** guiar los giros con **tiempos de vuelo y enemigos detectados en pantalla**. No depender del radar:
se ve pequeño y confuso a la resolución del juego, incluso para el usuario.

### Qué hace falta (en casa)

- Capturas del usuario: la mira de bombardeo en el suelo, con enemigos debajo y sin ellos; el HUD completo del
  B-Gear; la barra de habilidades; el aviso «OUT OF FLYING AREA».
- Medir: cuánto volar recto antes de girar, cuánto dura cada giro y cada cuánto pulsar S.
- Confirmar: nombre de la habilidad, si es un interruptor, si hay recalentamiento y a qué altura volar para no chocar.
- Icono de la habilidad en `assets/skills/`.

### Idea de implementación

- Un modo nuevo aparte (como `src/air_mode.py`), sin tocar la lógica del A-Gear, y una opción en la interfaz.
- Patrón de vuelo por tiempos (recto, giro corto, recto) y corregirlo según dónde se detecten enemigos en pantalla:
  girar suave hacia el grupo más grande y volver a pasar por encima. Si no se ve ninguno, seguir el patrón.
- Recarga leyendo el contador del arma **avanzada** (hoy solo se recarga el estándar).
- Paradas de seguridad: borde del mapa, vida baja, sin munición, anti-AFK.
- `gear_select` en `config.yaml` solo entra con el A-Gear: añadir la plantilla del nombre del B. M e I después,
  cuando el B funcione.

## Otros pendientes

- Cooldown real por skill (hoy `BUFF_RETRY_S` fijo). El texto «4min» sobre el icono es el tiempo que falta para
  reactivarla.
- En Sandías la cámara se desvía hacia el pingüino o el mar y quedan pocos enemigos; el umbral de reinicio
  (menos de 4 durante 3 s) no está probado.
- La detección anti-AFK corregida no se ha probado con una verificación real. El bot solo se detiene y avisa; no la
  resuelve.
- Arma avanzada (clic derecho): el bot no la usa. Recoger drops (texto amarillo; en vuelo con Q): tampoco.
- Gears I, M y B: faltan sus rangos de radar en `config.yaml`.

## Referencia

- **Arrancar:** doble clic en `iniciar_bot.bat`. `.` inicia o pausa, `+` cierra. `.\bot iniciar [min] [apagar]` para
  sesiones largas.
- **Siege:** detiene la nave y el mouse gira la cámara. Solo fija si la mira está sobre el enemigo al activarlo. Al
  morir el fijado el juego fija solo al siguiente. Con Siege activo shift no suelta la mira: apagarlo antes.
- **Fijado:** flechas verdes + barra de vida arriba. La barra sigue aunque el enemigo salga de cámara.
- **Rango estándar (A-Gear):** 1350; el número bajo el anillo es la distancia.
- **Entrenar Sandías:** `py scripts/train_sandias.py` (`--revisar` dibuja las cajas). Calabazas: `models/best.pt`,
  `imgsz: 800`, `conf: 0.2`, `max_det: 10`.
- **Etiquetado:** clases `enemigo` y `drop`; caja ajustada; no etiquetar lo que no se distingue; guardar también
  cuadros sin enemigos.
- **Rendimiento de referencia (Sandías):** usuario ~34 muertes/min, bot 31-33.
- `data/`, `models/` y `logs/` no viajan por git.
