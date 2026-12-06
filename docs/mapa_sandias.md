# Mapa Isla Sandías: estado (2026-11-28)

## Cómo se juega este mapa
- Personaje quieto a nivel del suelo; se mata con **Siege**. Con Siege el cursor queda fijo en el centro y mover el
  mouse gira la cámara. Al morir el fijado, **el juego fija solo al siguiente** de la zona donde se apunta.
- Fijado y rango se leen del HUD (reglas); la red (YOLO) solo hace falta para **ver** a los enemigos.
- Palmeras y el pingüino bloquean disparos: fijado sin que baje la vida = soltar y evitar ese sitio.
- Barra 2: Siege en la 1, caja de recarga en la 6. Barra 3: `fire_shot` en la 6, `concentration` en la 7.

## Cómo se usa: un solo mando
Desde la carpeta del proyecto, en un terminal: `.\bot iniciar` (sin límite; `.\bot iniciar 60` = 60 min), `.\bot parar`,
`.\bot grabar 180`, `.\bot estado`, `.\bot salir`. La primera vez sale un aviso de Windows y queda abierta la consola
de administrador; mientras está abierta, el código de la carpeta se ejecuta como administrador en cada arranque
(`.\bot salir` al terminar; se cierra sola tras 3 h sin órdenes).
La sesión encadena tramos de 30 min, suena una alarma si sale el anti-AFK y resume las muertes por minuto. Seguros: sin
contador de munición (ciudad, hangar) el bot no toca nada; `controls.allow_move: false` impide usar w/s.
Cada tramo guarda en `logs/traza/<fecha>/` un cuadro y las decisiones cada 3 s; el registro va a `logs/bot.log`.

## Giro de búsqueda (idea del usuario)
Con menos de 3 enemigos a la vista y nada fijado (o 3 fijados fuera de alcance) quita Siege y gira con `d`; tras
`turn_steps` giros vuelve con `a` hasta el punto de partida. Config: `turn_scan`, `turn_hold_s`, `turn_steps`.
Probado solo con entradas simuladas.

## Detector (`models/sandias.pt`)
- 2026-11-28 noche: se añadieron 14 recortes negativos (arma en Siege, personaje propio, edificio) porque los marcaba
  como enemigos; sin Siege se ignora además la zona del personaje (`SELF_ZONE`). En los 3 de validación: recall 0,83,
  precisión 0,88. Versiones anteriores en `models/sandias_v1.pt` y `sandias_v2.pt`.
- Versión actual: 33 recortes (22 de día y 11 de noche o con tanques cercanos). En los 3 de validación (solo de día):
  recall 0,86 y precisión 0,82 (la anterior, `models/sandias_v1.pt`: 0,78 y 0,86).
- Primera versión: 22 recortes de 640x384 con 204 cajas puestas a mano por Claude (`data/sandias/etiquetas_mano.txt`), **sin revisar
  por el usuario**. 3 recortes de validación (54 cajas): mAP50 0,87, precisión 0,86, recall 0,78. Muestra pequeña.
- Entrenar: `py scripts/train_sandias.py` (unos 4 min en la GTX 1650). `--revisar` dibuja las cajas.
- Inferencia a 1280: ~34 ms. Se ve que se le escapan tanques muy cercanos a la cámara: faltan ejemplos.
- Calabazas: `yolo_weights: models/best.pt`, `imgsz: 800`, `conf: 0.2`, `max_det: 10`.

## Pruebas contra el juego
| Prueba | Duración | Muertes/min | Cambio probado |
|---|---|---|---|
| Referencia: usuario | 180 s | ~34 (estimado) | — |
| 1 | 40 s | 12 (inflado) | modelo nuevo |
| 2 | 60 s | 28 | no soltar cuando el juego salta al siguiente; no empujar con fijado centrado |
| 3 | 90 s | 27 | calor por la barra real |
| 4 | 90 s | 33 | anti-AFK en un hilo (el ciclo pasó de 130 a 85 ms); recentrar el fijado en Siege |
| 5 | 180 s | 33 (98 muertes) | los mismos cambios; incluye 1 recarga a ~95 balas y 1 enfriamiento |
| 6 | 119 s sin intervención | 31 (61 muertes) | modelo con noche y tanques cercanos; reinicio de cámara (no llegó a activarse) |

En la prueba 6 el ritmo bajó de 34 a 27 muertes/min entre el primer y el segundo minuto, con 1-4 enemigos a la vista:
la cámara se desvía poco a poco. Después se subió el umbral del reinicio a menos de 4 enemigos durante 3 s (con
Siege activo 8 s o más). **Ese umbral no está probado.**

Munición por muerte: usuario 22,6; bot 25-29 en las pruebas 3 y 4 (las muertes contadas son reales).
Los resultados de cada prueba salen de `logs/etapas/<fecha>/stage_summary.jsonl`.

## Munición y daño (2026-11-29)
- La recarga la decide el **número**: dos lecturas seguidas en 0. Por debajo de 100 el icono y los dígitos parpadean en
  rojo, así que el color no se usa. La caja se usa con Siege activo y con objetivo fijado; tras 5 intentos sin que suba
  el contador, el bot se detiene.
- Los dígitos se comparan con muestras reales (`assets/digit_samples.npz`): en 645 cuadros guardados se lee el 98 %.
- **Números de daño** (3 dígitos naranjas sobre el fijado, `hud.damage_numbers`): mientras salen, no hay reclic, no se
  suelta el objetivo ni se trata como fuera de alcance.
- Los buffs se lanzan también con Siege activo (tab cambia de barra).

## HUD en pantalla completa
Lectores anclados a la barra naranja de munición (sirven en ventana y pantalla completa). Siege activo se lee de su
icono en la fila de buffs.

## Salto de vista al activar Siege
No es un zoom uniforme: la cámara pasa a primera persona (lo lejano ~1,05, lo cercano ~1,34). Al cambiar de modo se
descartan las pistas y se detecta de nuevo (`_sync_siege`).

## Anti-AFK
El bot nunca resuelve ni escribe la verificación: se detiene y avisa. La autorización del GM en `docs/` no la menciona.
Hubo falsos positivos en este mapa (4 de 701 cuadros); ahora debe verse en 3 comprobaciones seguidas y mientras tanto
el bot no actúa. El primer cuadro sospechoso se guarda en `logs/afk/`. Falta una captura de una verificación real.

**2026-11-30:** la sesión de la mañana terminó por una falsa alarma: el edificio de franjas blancas puntuaba 0,71-0,81
contra la plantilla (los 19 cuadros guardados de los días 29 y 30 lo eran). Ahora además se exigen las letras amarillas
del título: 0 de 19 activan y 190 de 190 ventanas simuladas (plantilla pegada) se detectan; **sin probar con una
verificación real**. Si la resuelves tú dentro de los 10 min de alarma, `sesion.py` sigue sola (tampoco probado en el juego).

## Detección por movimiento (`src/perception/motion.py`)
Descartada para este mapa (cubría el 28 % de los fijados). No está conectada al bot.

## Pendiente
- Más etiquetas (tanques cercanos, vista de noche, cuadros de `logs/traza/`) y reentrenar.
- Cámara que se desvía hacia el pingüino o el mar y se queda con pocos enemigos.
- Arma avanzada (clic derecho), que el usuario usa y el bot no.
- Recoger drops. Red de decisión (`diseno_red.md`).

## Mapa Santuario Nevado (2026-12-03): enemigos dispersos
Los enemigos están muy lejos (el número bajo el anillo marca 2000-4000; el rango estándar es 1350). El bot calibra
`K = distancia leída x lado de la caja` con cada fijado (`_learn_scale`) y con la mediana (>= 4 lecturas, por modo Siege)
estima la distancia de los demás (`est_dist`). Los que pasan de rango x 1,2 se descartan (`_reachable`); si todos quedan
fuera durante 1,5 s, gira con a/d a buscar otros (`far_since`, `FAR_TURN_S`) en vez de barrer la mira. Sin calibración
se comporta como antes (se comprueba al fijar). Primera prueba real (3 min): 5 muertes, fuera de alcance detectado y
giros bien. Sesión lanzada: `.ot iniciar 180 apagar`.
