# Pendientes (para la PC del juego)

Leer con Claude al empezar la sesión: «lee `docs/pendientes.md` y vamos en orden». Todo lo de aquí necesita el juego
abierto. Reemplaza a las guías y planes anteriores (siguen en el historial de git, commit `170a49a`).

## Prioridad actual (11-dic-2026): B-Gear

El A-Gear queda en pausa: los puntos 1 a 4 no se trabajan por ahora. Seguir por el punto 5. Excepción pedida por el usuario: el punto 6 (girar hacia donde hay más enemigos según el radar).

## 0. Limpieza de datos: hecha el 11-dic-2026

Se borraron 24,5 GB (casi todo `logs/traza/`), el dataset y modelo de calabazas, las versiones viejas del detector y
sus cuatro scripts. Quedan `models/sandias.pt`, `data/sandias/` y la grabación del B-Gear.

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

### Cómo grabar el farmeo

1. Entrar con el B-Gear y colocarse donde se farmea.
2. En la interfaz, pulsar **● Grabar**. Pitido agudo = empieza (a los 3 s). Al acabar, **■ Terminar grabación**
   (dos pitidos graves).
3. Farmear normal, sin cambiar de ventana. Incluir: activar el bombardeo, varias vueltas completas, una recarga y, si se
   puede, acercarse al borde hasta que salga «OUT OF FLYING AREA».
4. Al terminar se analiza sola (`scripts/analizar_vuelo.py`) y deja en la carpeta de la grabación `resumen.txt` (teclas, clic derecho, giros y
   rectas), `tramos.csv` y las hojas de cuadros `hoja_NN.jpg`.

Conviene grabar 2 o 3 veces para separar lo que es costumbre de lo que fue casualidad.

### Lo medido en la primera grabación (`data/raw/20261210_231708`, 6 min en Isla Sandías)

- Clic derecho apretado casi sin soltar (94 %).
- `s` apretada el 57 % del tiempo; espacio (turbo) el 20 %, en toques de ~1,3 s.
- Giros con `a`/`d` de ~1,2-1,4 s más correcciones cortas con el mouse. Entre los s 120 y 165 voló solo con mouse y `s`.
- Munición avanzada: de 4965 a 393 en 336 s (~14 por segundo). No se grabó ninguna recarga.
- Buffs una vez: tab, tab, 5, 6 (duran 5 min).
- Vida completa (17988) en todos los cuadros revisados.
- Arriba a la derecha salen las coordenadas `X: Y:`; la zona recorrida fue aprox. X 145-170, Y 110-155. El OCR de
  Windows no las lee bien (11 de 342): hay que leerlas por plantillas de dígitos, como la distancia.
- `models/sandias.pt` sí detecta desde el aire (3 o más enemigos en el 85 % de 61 cuadros, conf 0,3).

**Conclusión: viable.** Primera versión: mantener clic derecho, volar con `s` y giros cortos, y volver hacia el centro
cuando las coordenadas se salgan de la zona. Riesgo principal: chocar con el hotel, los cerros o el pingüino.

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

## 6. Girar hacia donde hay más enemigos (leyendo el radar)

Pedido por el usuario el 11-dic-2026 (el bot ya no se atasca por falta de ideas, sino porque gira a ciegas: tras un
choque o un giro mal puesto se queda mirando donde casi no hay enemigos y rinde ~18/min en vez de 31-34). Aplica al
A-Gear en tierra; la misma lógica de giro sirve después para el B-Gear (nota del punto 5: allí se decidió no depender
del radar; si esto funciona, reconsiderarlo).

### Qué se ve en el radar (arriba a la derecha; ejemplo en `assets/radar_ejemplo.png`)

- Círculo con el mapa de fondo. Triángulo amarillo en el centro = la nave; **cono claro hacia arriba = hacia dónde mira y lo que alcanza a ver la cámara** (ancho ≈ 55-60° en la captura de ejemplo: los pines dentro del cono son los enemigos que deberían salir en pantalla; medir el ángulo exacto con varias capturas y usarlo como definición de «delante» en el punto 3).
- **Pines rojos = enemigos** (en la captura de ejemplo ~20: casi todos detrás y a la derecha del cono, ninguno delante).
- **Altura relativa (dato del usuario, por confirmar):** cada pin es un círculo con una «antena». Rabito hacia abajo =
  el enemigo está más bajo que yo; hacia arriba = más alto; sin rabito = misma altura. En la captura de ejemplo casi
  todos tienen el rabito abajo y algunos arriba.
- El radar es **2D** (vista desde arriba): la distancia de los anillos es horizontal y la altura solo se ve por el
  rabito. Un enemigo cerca en el radar pero muy alto o bajo puede estar fuera del rango de 1350, que es en 3D.
- Anillos concéntricos = distancia. Las letras N/S/W giran con la cámara, así que el radar va siempre con «arriba = adelante».
- Ojo: con muchos enemigos cerca el fondo del radar se tiñe de rojo (visto a las 14:40). La detección por color debe
  buscar el **pin** (círculo rojo con rabito), no «todo lo rojo».

### Plan

1. **Leer el radar** (`src/radar.py`, nuevo): recortar el círculo (centro ≈ (1814, 105) a 1920 px de ancho, radio útil
   ≈ 55 px; escalar con `w / 1920`), aislar pines rojos por HSV + componentes conectados y devolver para cada uno ángulo
   (0° = adelante, + a la derecha), distancia relativa (radio/anillo) y **altura** (largo y sentido del rabito: −1 abajo,
   0 igual, +1 arriba). Confirmar con el usuario o con una captura en la que un enemigo esté claramente más alto o bajo.
2. **Calibrar** con capturas reales: guardar varias capturas con el radar y contar los pines a mano para validar; medir
   cuántos metros es cada anillo (el rango de fijado es 1350: solo importan los pines dentro de ese radio, y mejor los
   cercanos).
3. **Elegir el rumbo:** dividir en sectores de 45° y puntuar cada uno (suma de enemigos dentro de 1350, más peso a los
   cercanos). Usar la altura para descontar o ignorar a los que están muy por encima o por debajo (el rango de 1350 es
   en 3D y detrás de cerros o barrancos no se les pega). Si el sector de delante ya es el mejor o está a menos de un sector, no girar.
4. **Girar en bucle cerrado:** pulsar `d` o `a` (el más corto) en pasos cortos y releer el radar tras cada paso hasta que el
   sector elegido quede delante. Calibrar antes cuántos grados gira por segundo (medirlo con el desplazamiento de los
   pines en el radar o de la letra N). Sin Siege activo (Siege detiene la nave y mueve la cámara con el mouse).
5. **Integrarlo en `_turn_search` (`src/bot.py`):** hoy gira un paso de `turn_hold_s` hacia la derecha y vuelve a la
   izquierda (`turn_steps`), sin saber dónde hay enemigos. Cambiarlo por «si el radar dice que hay un sector mejor,
   girar hacia él; si el radar no se lee, el comportamiento actual». Mantener `TURN_COOLDOWN_S` y `TURN_AFTER_S`.
6. **Disparador extra:** si en el radar hay ≥ N enemigos en 1350 pero ninguno delante durante unos segundos, girar sin
   esperar a «pocos enemigos en pantalla» (hoy tarda en reaccionar y por eso se queda 30 min mal orientado).
7. **Seguridad:** no girar con Siege activo ni con el fijado en vida alta; tope de giros seguidos; registrar en `src/metrics.py`
   el sector elegido y los pines vistos para verificar que mejora las muertes/min.

Uso más amplio (usuario, 11-dic): el radar sirve para decidir **hacia dónde girar** y, solo si hace falta, reposicionarse
para seguir farmeando, en especial **después de un golpe o choque** que descoloque la nave: leer el radar, ver dónde está
el grupo y reorientarse solo, sin esperar a que alguien pulse D.

- **Movimiento mínimo:** se farmea en espacio abierto y el reposicionamiento es solo para orientar la cámara: **pulsos
  pequeños** de `d`/`a` y, como mucho, un toque corto de `w`/`s`. Nada de recorrer distancias largas (el rango de
  `allow_move` actual, w x3 / s x3, ya es de ese orden).
- **Cómo se nota un choque:** la nave recibe daño al chocar (los enemigos hacen mucho daño por colisión y pueden matar). El
  indicador es que **baja la vida/escudo sin que haya fuego enemigo**: leerlo del HUD (vida arriba a la izquierda,
  hoy 17132) y, al detectar la caída, parar el avance, reorientar con pulsos cortos y revisar el radar. Los bordes de
  bloque (tejados, escalones) son como un muro para la nave, que se atasca; no hay caídas, y el resto del terreno es
  transitable.
- La skill `collision_absorb` (menos daño por choque) reduce el riesgo mientras tanto.

Prueba: provocar un choque (o girar a mano a la dirección mala) y comprobar que el bot se reorienta solo en pocos
segundos y que las muertes/min vuelven a ~30.

Relacionado: la skill de choque (`collision_absorb`) ya está en `bot_skills.buffs` (11-dic); falta comprobar que el bot la
encuentra en alguna de las 3 barras.

## 7. Que la cadena de Siege dure más (observación del usuario, 11-dic-2026)

Con Siege el mouse gira la cámara **360°**: si apunta hacia una zona con muchos enemigos, el juego mata uno, fija otro y la
cadena sigue sola mientras no se suelte la mira. El usuario notó que el bot mata 3 o 4, suelta la mira y se pone a buscar
aunque haya enemigos, y que a veces **no los detecta bien**.

Medido en el log (17:22-18:01, ~39 min, `logs/bot.log`): 238 activaciones de Siege y 893 muertes = **3,75 muertes por
cadena**, lo que confirma lo que vio. Por qué se suelta (veces en esos 39 min):

| Motivo del log | Veces |
|---|---|
| «Fijado a N (rango 1350): fuera de alcance, lo suelto» | 274 |
| «Objetivo fuera de alcance: no disparo» | 205 |
| «Fijado fuera de la vista (barra sin flechas verdes)» | 78 |
| «Fijado sin daño en 3 s: suelto con shift» | 25 |
| «La cámara se fue» (casi sin enemigos / sin daño) | 30 |

Lo dominante es que el juego fija solo al **siguiente** y este queda más lejos de 1350: el bot lo suelta (apaga Siege, shift)
y cae en la búsqueda. Ideas, de más a menos barata:

1. **Empujar la cámara hacia el grupo antes de que termine la cadena:** tras cada muerte el bot ya «empuja» el mouse hacia
   el siguiente (`Siege en cadena: empujo (...)`); hacer que empuje hacia donde el **radar** (punto 6) muestra más pines
   dentro de 1350, no solo hacia la caja más cercana vista en pantalla. Así el siguiente que fije el juego estará en el grupo.
2. **No soltar por «fuera de alcance» si hay uno alcanzable cerca:** antes de apagar Siege, mirar si hay otra caja alcanzable
   y probar a empujar hacia ella (con Siege y fijado el mouse no cede, así que solo vale si el fijado ya murió).
3. **Detección:** revisar por qué se pierden enemigos (conf 0,3-0,5 a menudo). Guardar cuadros donde el radar muestra pines
   delante pero YOLO no da cajas, etiquetarlos y reentrenar (`py scripts/train_sandias.py`); más datos de noche y con la
   cámara inclinada.
4. **Medir:** contar muertes por cadena y motivo de cada suelta en `src/metrics.py`; el objetivo es pasar de 3,75 a 8+.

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
- **Entrenar Sandías:** `py scripts/train_sandias.py` (`--revisar` dibuja las cajas).
- **Etiquetado:** clases `enemigo` y `drop`; caja ajustada; no etiquetar lo que no se distingue; guardar también
  cuadros sin enemigos.
- **Rendimiento de referencia (Sandías):** usuario ~34 muertes/min, bot 31-33.
- `data/`, `models/` y `logs/` no viajan por git.
