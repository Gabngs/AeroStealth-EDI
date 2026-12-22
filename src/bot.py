"""Bot de farmeo en tierra: elige una calabaza, desliza el cursor (que es la mira del juego) hasta ella,
dispara con el arma estándar y la mata; si no hay daño se mueve para despejar la línea.
Se inicia/detiene con el botón (toggle_key). Detecta y dibuja siempre; solo actúa cuando está activo.
Si sale la verificación anti-AFK se detiene y avisa; no la resuelve."""
import atexit
import ctypes
import json
import math
import random
import threading
import time
import winsound
from ctypes import wintypes

import cv2
import numpy as np

from .afk_guard import afk_dialog_visible
from .capture import ScreenCapture, find_hwnd
from .config import ROOT
from .control import Controls, is_foreground, user32
from .hud import (_bar_match, ammo_counts, damage_numbers, green_arrows, heat_bar, missing_buffs, red_arrows, siege_active,
                  skill_key, target_distance, target_hp)
from .killswitch import Toggle
from .metrics import Metrics
from .overlay_widget import visible_rect

try:                                    # coordenadas físicas: la mira es el cursor y Windows escala al 125 %
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:  # noqa: BLE001
    pass

ARROWS_LOST_S = 0.5      # barra de vida arriba pero sin flechas verdes (el fijado salió de cámara) durante esto: soltar
NO_DAMAGE_S = 3.0        # mira fijada pero sin bajar la vida del objetivo durante este tiempo: soltarla con shift
AVOID_S = 6.0            # tras soltar un objetivo que no se deja matar, no se vuelve a elegir durante este tiempo
LOCK_PX = 40             # el cursor está "sobre" el enemigo si está a menos de estos píxeles de su centro
DRIFT_NO_DAMAGE_S = 5.0  # en Siege sin bajarle vida a nada durante esto: la cámara se fue; quitar Siege la devuelve
DRIFT_FEW_S = 3.0        # lo mismo si durante esto se ven menos de DRIFT_MIN_BOXES enemigos
DRIFT_MIN_BOXES = 4
DRIFT_MIN_SIEGE_S = 8.0  # "pocos enemigos" solo cuenta con Siege activo al menos esto (evita encender y apagar sin parar)
RECENTER_S = 2.5         # en Siege, tiempo máximo para centrar un fijado antes de contar "sin daño"
HEAT_STOP = 0.12         # barra de calor (fracción que queda) a la que se suelta el clic
HEAT_RESUME = 0.6        # y a la que se vuelve a disparar
NEW_TARGET_HP = 0.15     # subida de la vida del objetivo que significa "ahora hay otro fijado"
DYING_HP = 0.35          # si el anterior estaba por debajo de esto, se cuenta como eliminado
AFK_CHECK_S = 1.0        # la comprobación anti-AFK es cara: una vez por segundo
AFK_CONFIRM = 3          # comprobaciones seguidas para darla por real (mientras tanto el bot no actúa)
HUD_ZONES = [(0.0, 0.0, 1.0, 0.09), (0.0, 0.0, 0.21, 0.18), (0.89, 0.0, 1.0, 0.31),     # fracciones x1, y1, x2, y2:
             (0.0, 0.855, 0.20, 1.0), (0.82, 0.855, 1.0, 1.0), (0.40, 0.94, 0.60, 1.0),  # una caja ahí no es un enemigo
             (0.87, 0.38, 1.0, 0.50)]                                                    # panel de eventos (FFA)
SELF_ZONE = (0.42, 0.47, 0.58, 0.77)     # sin Siege (tercera persona) ahí está siempre el personaje propio
TURN_MIN_BOXES = 3       # giro de búsqueda: con menos enemigos a la vista que esto...
TURN_AFTER_S = 1.5       # ...durante este tiempo y sin nada fijado, girar la nave
TURN_COOLDOWN_S = 3.0    # tiempo mínimo entre giros: dar tiempo a ver y atacar lo nuevo
TURN_OUT_OF_RANGE = 3    # también si se fijan tantos fuera de alcance seguidos sin hacer daño
HUD_LOST_S = 5.0         # sin contador de munición durante esto (ciudad, hangar, carga): no tocar nada
MAX_RECOVERIES = 5       # veces seguidas que se recupera de "sin daño" teniendo munición antes de detenerse
ON_TARGET_PX = 70        # el cursor está sobre el fijado si está a menos de esto del centro de las flechas verdes
KNOWN_TTL_S = 25.0       # tiempo que se recuerda una calabaza que ya no se ve (casi no se mueven)
DEAD_S = 4.0             # tras matar una, no volver a su sitio durante este tiempo (reaparece)
LOST_TICKS = 4          # ciclos sin barra de vida antes de dar el objetivo por muerto o soltado
HOVER_S = 2.5            # cursor sobre un enemigo sin que se fije en este tiempo: no se deja (lejos u obstáculo), elegir otro
MAX_FAILS = 3            # objetivos seguidos sin daño: parar y avisar (probablemente sin munición)
USER_PAUSE_S = 0.6      # si el usuario mueve el mouse, el bot deja de apuntar durante este tiempo
USER_MOVE_PX = 25        # movimiento entre dos pasos del bot (8 ms) que se toma como "lo movió el usuario"
SIEGE_SETTLE_S = 0.9     # tiempo que tarda Siege en apagarse del todo; sin mover el mouse durante ese tiempo
MOVE_WINDOW_S = 0.8      # ventana en la que se mide si las flechas verdes (el enemigo) se desplazan
MOVE_PX = 18             # desplazamiento en esa ventana que se toma como "el enemigo se mueve"
DOUBT_CONF = 0.4         # por debajo: detección dudosa; la mira va a comprobarla y si no se fija en HOVER_DOUBT_S se descarta
HOVER_DOUBT_S = 1.2
AMMO_LOW = 0             # munición estándar (el número leído) igual o por debajo de esto: recargar
AMMO_CONFIRM = 2         # lecturas seguidas con ese número antes de recargar (una lectura suelta puede fallar)
RELOAD_OK = 100          # contador por encima de esto = la recarga funcionó
MAX_RELOADS = 5          # recargas seguidas sin que suba el contador antes de detenerse (¿sin cajas?)
MAINT_EVERY_S = 2.0      # cada cuánto se revisan munición y buffs (solo sin enemigo fijado)
BUFF_RETRY_S = 45.0      # tras lanzar buffs no se reintenta antes de esto: las habilidades tienen tiempo de reuso
AMMO_RETRY_S = 3.0       # tiempo mínimo entre dos usos de la caja de recarga
FIRE_MAX_S = 28.0        # el arma se recalienta a los ~30 s de disparo continuo (30-35 s según el arma): parar un poco antes
COOL_S = 15.0            # pausa para que se enfríe; sin disparar se enfría al doble de lo que se calienta (30 s de fuego = 15 s de pausa)
BAR_SETTLE_S = 0.5       # tiempo que tarda en cambiar la barra con tab
MAX_HEAT = 2             # recalentamientos seguidos antes de dar el objetivo por imposible
TEST_HOLD_S = 1.0        # modo prueba: segundos que se mantiene el fijado antes de soltarlo con shift
TEST_RELEASE_S = 1.5     # modo prueba: tras soltar, tiempo para llevar la mira a otro enemigo
AGGRO_MATCH_PX = 90     # una caja del modelo a menos de esto del punto de las flechas rojas es el que me marca
AGGRO_FAR_MUTE_S = 20.0  # si el que me marca está fuera de alcance, no priorizarlo durante este tiempo
AGGRO_CONF = 0.91        # conf de la caja sintética creada desde las flechas rojas (sirve de marca)
SIEGE_SPEED = 0.3       # con Siege el mouse mueve la cámara: a 0.3 de velocidad para que no gire y gire
NUDGE_EVERY_S = 0.04     # tiempo mínimo entre empujes del mouse hacia el siguiente enemigo
NUDGE_PX = 110           # empuje máximo del mouse por ciclo
NUDGE_MIN_PX = 9         # empuje mínimo (cerca del objetivo)
CHAIN_EXCLUDE_PX = 55    # solo el propio fijado (a menos de esto de las flechas verdes) no cuenta como "siguiente"; los vecinos sí
SIEGE_EMPTY_S = 1.0      # en Siege sin ningún enemigo a la vista durante este tiempo: apagar Siege
SIEGE_TRANSIT_MAX_S = 2.5   # en Siege sin fijar a nadie durante este tiempo: apagar Siege (evita quedarse dando vueltas)
SIEGE_NO_DAMAGE_S = 2.0     # en Siege, fijado sin daño durante este tiempo: soltarlo (puede ser una escoba lejana que arrastra la cámara)
RECLICK_S = 1.2             # fijado sin bajarle vida: soltar y volver a pulsar el clic (Siege o el recalentamiento pueden cortar el disparo)
MANEUVER_MIN_S = 360.0   # reposicionarse cada 6-8 min: w x3, s x3, a x2, d x2 (queda en el mismo sitio)
MANEUVER_MAX_S = 480.0
TICK_HOLD_S = 0.25       # un "tic" de tecla
TICK_GAP_S = 0.15
SCAN_AFTER_S = 1.5       # sin enemigos detectados durante este tiempo: barrer la pantalla con la mira
SCAN_POINTS = [(0.5, 0.45), (0.25, 0.4), (0.15, 0.55), (0.35, 0.3), (0.5, 0.3), (0.65, 0.3), (0.85, 0.55), (0.75, 0.4),
               (0.65, 0.55), (0.5, 0.55), (0.35, 0.55)]   # fracciones del cuadro; evita el HUD de las esquinas y la nave
SCAN_STEP_S = 1.2        # tiempo en cada punto del barrido
STATS_EVERY_S = 60.0     # resumen en el log (sesiones largas)
SWITCH_RATIO = 0.7       # histéresis (plan 1a): solo se cambia de objetivo si el nuevo está a < esta fracción de la distancia del actual al cursor
MIN_DWELL_S = 0.6        # y no antes de este tiempo desde la última elección
SAME_TARGET_PX = 150     # una caja a menos de esto del objetivo elegido es "el mismo"
K_MIN_SAMPLES = 4        # lecturas reales de distancia (con su caja) antes de fiarse de la estimación por tamaño
K_WINDOW = 40            # lecturas recientes que se guardan por modo de cámara (con y sin Siege)
REACH_MARGIN = 1.2       # un enemigo cuya distancia estimada pasa de rango x esto se da por inalcanzable
TIER_RATIO = 0.7         # prioridad por tamaño: solo compiten los de al menos esta fracción del lado de la caja más grande (la más cercana)
LOST_VIEW_S = 20.0       # sin ver ningún enemigo ni matar durante esto (p. ej. te chocaron y miras al piso): reiniciar la cámara
LOST_VIEW_COOLDOWN_S = 45.0
FAR_TURN_S = 1.5         # todos los visibles inalcanzables durante esto: girar a buscar otros

# Parámetros ajustables desde config.yaml -> tuning: (nombre: (mín, máx)); los valores fuera de rango se recortan.
# Teclas, anti-AFK, killswitch y límites de seguridad (MAX_FAILS, calor) NO están aquí a propósito.
TUNABLE = {
    "ARROWS_LOST_S": (0.3, 2.0),
    "SWITCH_RATIO": (0.3, 1.0), "MIN_DWELL_S": (0.0, 2.0), "AMMO_LOW": (0, 500),
    "HOVER_S": (1.0, 5.0), "HOVER_DOUBT_S": (0.5, 3.0), "DOUBT_CONF": (0.2, 0.7),
    "MOVE_PX": (8, 40), "MOVE_WINDOW_S": (0.4, 1.5),
    "SIEGE_TRANSIT_MAX_S": (1.0, 5.0), "SIEGE_EMPTY_S": (0.5, 3.0), "SIEGE_NO_DAMAGE_S": (1.0, 4.0),
    "SCAN_AFTER_S": (0.5, 4.0), "SCAN_STEP_S": (0.5, 3.0),
    "NUDGE_PX": (40, 200), "NUDGE_MIN_PX": (3, 20),
    "DEAD_S": (1.0, 10.0), "KNOWN_TTL_S": (5.0, 60.0),
}


def apply_tuning(tuning: dict | None, log=print) -> dict:
    """Aplica la sección `tuning:` de config.yaml a las constantes del módulo (Fase 2). Devuelve lo aplicado."""
    applied = {}
    for k, v in (tuning or {}).items():
        k = str(k).upper()
        if k not in TUNABLE or not isinstance(v, (int, float)) or isinstance(v, bool):
            log(f"[tuning] '{k}' ignorado (no es un parámetro ajustable).")
            continue
        lo, hi = TUNABLE[k]
        globals()[k] = type(globals()[k])(min(max(v, lo), hi))
        applied[k] = globals()[k]
    return applied


class Aim(threading.Thread):
    """Desliza el cursor hacia un destino (en píxeles de pantalla) a ~120 Hz, frenando al llegar."""

    def __init__(self):
        super().__init__(daemon=True, name="aim")
        self.target: tuple[float, float] | None = None
        self.stop = False
        self.user_until = 0.0
        self.last_delta = 0.0

    @property
    def user_active(self) -> bool:
        return time.time() < self.user_until

    def set_target(self, xy) -> None:
        self.target = xy

    def run(self) -> None:
        pt = wintypes.POINT()
        last = None                                              # dónde dejó el cursor este hilo la última vez
        while not self.stop:
            tgt = self.target
            if tgt is not None:
                user32.GetCursorPos(ctypes.byref(pt))
                moved = math.hypot(pt.x - last[0], pt.y - last[1]) if last is not None else 0.0
                if moved > USER_MOVE_PX:
                    self.user_until = time.time() + USER_PAUSE_S      # el usuario movió el mouse: le cedo el control
                    self.last_delta = moved
                if time.time() < self.user_until:
                    last = (pt.x, pt.y)
                    time.sleep(0.02)
                    continue
                dx, dy = tgt[0] - pt.x, tgt[1] - pt.y
                d = math.hypot(dx, dy)
                if d > 1.5:
                    step = min(max(d * 0.2, 3.0), 45.0)       # ease-out: rápido lejos, suave cerca
                    step = min(step, d)
                    last = (round(pt.x + dx / d * step), round(pt.y + dy / d * step))
                    user32.SetCursorPos(*last)
            else:
                last = None
            time.sleep(0.008)


class Bot:
    def __init__(self, cfg: dict, view_cb=None):
        from ultralytics import YOLO
        self.cfg = cfg
        applied = apply_tuning(cfg.get("tuning"), self.log)
        if applied:
            self.log(f"[tuning] aplicado: {applied}")
        d = cfg["detector"]
        self.model = YOLO(str(ROOT / d["yolo_weights"]))
        self.conf, self.max_det = d["conf"], d.get("max_det", 10)
        self.imgsz, self.min_box = d.get("imgsz", 800), d.get("min_box_px", 0)
        self.trace_dir, self._trace_t = None, 0.0                    # scripts/bot.py --traza: guarda lo que ve, 1 vez por segundo
        self.cap = ScreenCapture(cfg["capture"])
        self.ctl = Controls()
        atexit.register(self.ctl.release_all)                       # nunca dejar un clic o tecla pegados
        self.toggle = Toggle(cfg["controls"].get("toggle_key", "period"), log=self.log,
                             active_if=lambda: is_foreground(find_hwnd(cfg["capture"])))   # "." solo con el juego al frente
        self.aim = Aim()
        self.aim.start()
        self.panel_rect = None                                       # (x1, y1, x2, y2) del panel en píxeles de pantalla
        self.view_cb = view_cb
        self._last_boxes: list = []
        self.stop = False
        self.idle = False                   # el panel está en Fixear / Encantar: no se captura ni se detecta
        self.msg = "Iniciando…"
        self.fps = 0.0
        self._afk_next, self._afk_hits, self._afk_job = 0.0, None, None
        self._last_msg: dict[str, float] = {}
        self.test_lock, self.test_n = False, 0                       # modo prueba de fijado (scripts/bot.py --fijar): sin disparar
        mc = cfg.get("metrics") or {}
        self.m = Metrics(ROOT, enabled=mc.get("enabled", True), stage_s=float(mc.get("stage_s", 300)),
                         meta={"device": self._device_info(), "tuning": applied})
        self.log(f"Dispositivo de inferencia: {self.m.meta['device']}")
        self._reset()

    # ---------- utilidades ----------
    def _device_info(self) -> str:
        try:
            import torch
            cuda = torch.cuda.is_available()
            dev = next(self.model.model.parameters()).device
            return f"cuda={cuda}, modelo en {dev}" + (f" ({torch.cuda.get_device_name(0)})" if cuda else "")
        except Exception as e:  # noqa: BLE001
            return f"desconocido ({e})"

    def log(self, msg: str) -> None:
        print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)

    def say(self, key: str, msg: str, every: float = 1.5) -> None:
        """Log con límite de frecuencia por tipo de mensaje; también va al cartel de la capa."""
        self.msg = msg
        now = time.time()
        if now - self._last_msg.get(key, 0) >= every:
            self._last_msg[key] = now
            self.log(msg)

    def _reset(self) -> None:
        self.known = []                         # mapa de calabazas: [x, y, última vez vista]; no se mueven casi nunca
        self.dead = []                          # ((x, y), cuándo) de las que acabo de matar
        self.tracks = []                        # seguimiento de enemigos entre cuadros (estabiliza las cajas)
        self.last_hp = None
        self.hp_t = time.time()
        self.stuck = 0
        self.kills = 0
        self.target_c = None
        self.avoid = None                       # ((x, y), hasta cuándo): objetivo soltado por no dejarse matar
        self.release_until = 0.0                # tras soltar la mira: sin disparar, para que apunte a otro y no re-fije el mismo
        self.aggro = []                         # enemigos que me marcan (flechas rojas): prioridad
        self.none_ticks = 0                     # ciclos seguidos sin leer la barra de vida (evita dar por muerto por un parpadeo)
        self.fails = 0                          # objetivos seguidos soltados sin haberles hecho daño
        self.hover_t = None                     # desde cuándo el cursor está sobre un enemigo sin que se fije
        self.siege_on, self.siege_t, self.siege_hold = False, 0.0, 0.0   # Siege solo si el enemigo se mueve
        self.siege_check_t, self.far_reads = 0.0, 0
        self._afk_hits, self._afk_next, self.off_t = None, 0.0, None
        self.progress_t = self.crowd_t = time.time()    # último daño hecho y último momento con enemigos a la vista
        self.recoveries, self.hud_t = 0, 0.0          # hud_t: último momento con el contador de munición a la vista
        self.allow_move = self.cfg["controls"].get("allow_move", True)
        c = self.cfg["controls"]
        self.turn_scan, self.turn_hold = c.get("turn_scan", False), float(c.get("turn_hold_s", 0.5))
        self.turn_steps = int(c.get("turn_steps", 3))
        self.aggro_mute = 0.0                                       # hasta cuándo ignorar las flechas rojas (marcan a uno fuera de alcance)
        self.turn_side = c.get("turn_side", "d")                    # hacia qué lado del punto de partida están los bichos
        self.turn_pos, self.turn_dir, self.turn_next = 0, 1, 0.0    # pasos girados desde el inicio y sentido (1 = d)
        self.few_t, self.oor_streak = time.time(), 0
        self.heat, self.hot = None, False
        self.fire_s, self.heat_t = 0.0, time.time()                 # segundos de fuego acumulados (calor del arma)
        self._diag_saved = False
        self.use_siege = self.cfg["controls"].get("use_siege", True)
        self.siege_chain = self.cfg["controls"].get("siege_chain", True)   # false: Siege solo si el enemigo fijado se mueve
        self.fresh_boxes: list = []
        self.ammo = (None, None)                # (estándar, avanzada) leídas del HUD
        self.ammo_t, self.maint_t = 0.0, 0.0
        self.ammo_std, self.zero_hits, self.reload_tries = None, 0, 0   # última munición leída y lecturas seguidas en 0
        self.dmg_t = 0.0                        # última vez que se vieron números de daño sobre el fijado
        self.buff_cool = self.ammo_cool = 0.0
        self.cool_until, self.heat_tries = 0.0, 0   # arma recalentada: sin disparar hasta entonces
        self.on_target_t = 0.0                  # última vez que el cursor estuvo sobre el fijado
        self.noarrow_t, self.noarrow_n = None, 0   # desde cuándo (y cuántos cuadros) hay barra de vida sin flechas verdes
        self.reclick_at, self.click_t = 0.0, 0.0
        self.transit_t, self.nudge_t = None, 0.0   # desde cuándo está en Siege buscando el siguiente sin fijar a nadie
        self.arrow_hist = []                    # posiciones recientes de las flechas verdes (detecta enemigo en movimiento)
        now = time.time()
        self.next_maneuver = now + random.uniform(MANEUVER_MIN_S, MANEUVER_MAX_S)
        self.empty_since = None                 # desde cuándo no hay ningún enemigo a la vista
        self.scan_i, self.scan_t = 0, 0.0       # barrido de la mira cuando no hay detecciones
        self.t_start, self.stats_t = now, now + STATS_EVERY_S
        self.choice_c, self.choice_t = None, 0.0   # objetivo elegido por _choose (histéresis, plan 1a)
        self.lock_dist, self.dist_t, self.oor_until = None, 0.0, 0.0   # distancia al fijado (número bajo el anillo)
        self.dist_crops = 0
        self.dist_k = {False: [], True: []}     # lecturas de distancia x lado mayor de la caja (cte. de la escala), por Siege
        self.seen_t, self.lost_next = time.time(), 0.0   # último momento con enemigos a la vista / cooldown del reinicio de cámara
        self.far_since = None                   # desde cuándo todos los enemigos visibles se estiman fuera de alcance
        self.range_std = float((self.cfg["controls"].get("radar", {}).get("gear_A", {}) or {}).get("lock_range_std", 1350))

    def shutdown(self) -> None:
        self.stop = True
        self.aim.stop = True
        self.aim.set_target(None)
        self.ctl.release_all()

    def _grab(self, timeout: float = 20.0):
        end = time.time() + timeout
        while True:
            try:
                return self.cap.grab()
            except RuntimeError:
                if time.time() > end or self.stop:
                    raise
                time.sleep(0.1)

    def _detect(self, frame) -> list:
        r = self.model.predict(frame, conf=self.conf, imgsz=self.imgsz, max_det=self.max_det, verbose=False)[0]
        h, w = frame.shape[:2]
        out = []
        for b in r.boxes:
            x1, y1, x2, y2 = b.xyxy[0].tolist()
            cx, cy = (x1 + x2) / 2 / w, (y1 + y2) / 2 / h
            if max(x2 - x1, y2 - y1) < self.min_box * w / 1920:      # diminuto = fuera de alcance
                continue
            zones = HUD_ZONES if self.siege_on else HUD_ZONES + [SELF_ZONE]
            if any(zx1 <= cx <= zx2 and zy1 <= cy <= zy2 for zx1, zy1, zx2, zy2 in zones):
                continue
            out.append((x1, y1, x2, y2, float(b.conf[0])))
        return out

    def _track(self, boxes: list) -> list:
        """Asocia las detecciones con enemigos ya vistos (<80 px), suaviza su posición y solo devuelve los que se
        ven en 3 cuadros o más: así la caja no tiembla y un falso de un solo cuadro no manda el cursor al aire."""
        a = 0.35
        for t in self.tracks:
            t["seen"] = False
        for b in boxes:
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            best, bd = None, 80.0
            for t in self.tracks:
                d = math.hypot(t["c"][0] - cx, t["c"][1] - cy)
                if not t["seen"] and d < bd:
                    best, bd = t, d
            if best is not None:
                best["c"] = (best["c"][0] * (1 - a) + cx * a, best["c"][1] * (1 - a) + cy * a)
                best["wh"] = (best["wh"][0] * (1 - a) + (b[2] - b[0]) * a, best["wh"][1] * (1 - a) + (b[3] - b[1]) * a)
                best.update(age=best["age"] + 1, miss=0, seen=True, conf=b[4])
            else:
                self.tracks.append({"c": (cx, cy), "wh": (b[2] - b[0], b[3] - b[1]), "age": 1, "miss": 0, "seen": True, "conf": b[4]})
        for t in self.tracks:
            if not t["seen"]:
                t["miss"] += 1
        self.tracks = [t for t in self.tracks if t["miss"] <= 5]
        stable = [t for t in self.tracks if t["age"] >= 3 and t["miss"] <= 2]
        now = time.time()
        for t in stable:                                             # actualiza el mapa de ubicaciones
            for k in self.known:
                if math.hypot(k[0] - t["c"][0], k[1] - t["c"][1]) < 60:
                    k[0], k[1], k[2] = k[0] * 0.8 + t["c"][0] * 0.2, k[1] * 0.8 + t["c"][1] * 0.2, now
                    break
            else:
                self.known.append([t["c"][0], t["c"][1], now])
        self.known = [k for k in self.known if now - k[2] < KNOWN_TTL_S]
        def box(t):
            return (t["c"][0] - t["wh"][0] / 2, t["c"][1] - t["wh"][1] / 2, t["c"][0] + t["wh"][0] / 2,
                    t["c"][1] + t["wh"][1] / 2, t["conf"])
        self.fresh_boxes = [box(t) for t in stable if t["miss"] == 0]    # vistos en este cuadro (en Siege la cámara se mueve)
        if self.siege_on:                                            # la cámara gira: sin esperar 3 cuadros ni suavizar
            self.fresh_boxes = [b for b in boxes if b[4] >= DOUBT_CONF]
            return self.fresh_boxes
        return [box(t) for t in stable]

    def warmup(self) -> None:
        """Calienta la captura y el modelo para que el primer ciclo con el bot activo ya responda."""
        self.msg = "Calentando captura y modelo…"
        while True:                                          # la interfaz puede abrirse antes que el juego
            try:
                frame = self._grab()
                break
            except RuntimeError as e:
                if self.stop:
                    return
                self.say("juego", f"Esperando al juego: {e}", 30)
        self._detect(frame)
        self._detect(frame)
        afk_dialog_visible(frame)
        self.msg = "Listo"
        self.log("Listo. Pulsa el botón de inicio/parada para empezar.")

    # ---------- coordenadas: cuadro <-> pantalla ----------
    def _win(self):
        hwnd = find_hwnd(self.cfg["capture"])
        return (hwnd, *visible_rect(hwnd)) if hwnd else (None, 0, 0, 1, 1)

    def to_screen(self, fx: float, fy: float, frame) -> tuple[float, float]:
        _, x, y, w, h = self._win()
        return x + fx * w / frame.shape[1], y + fy * h / frame.shape[0]

    def cursor_in_frame(self, frame):
        """Posición del cursor (= la mira) en coordenadas del cuadro."""
        _, x, y, w, h = self._win()
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        fx, fy = (pt.x - x) * frame.shape[1] / w, (pt.y - y) * frame.shape[0] / h
        return (fx, fy) if 0 <= fx < frame.shape[1] and 0 <= fy < frame.shape[0] else None

    # ---------- bucle ----------
    def run(self) -> None:
        active, t_prev = False, time.time()
        try:
            self.warmup()
            while not self.stop:
                if self.idle and not active:
                    time.sleep(0.2)
                    continue
                t_loop = time.perf_counter()
                try:
                    with self.m.timer("grab"):
                        frame = self._grab(2.0)
                except RuntimeError:
                    continue
                with self.m.timer("hp"):
                    hp = target_hp(frame)
                if active and self.last_hp is not None and hp is not None and not self.siege_on:    # disparando a uno fijado: sin YOLO (más fps, el clic no se corta)
                    boxes = self._last_boxes
                else:
                    with self.m.timer("detect"):
                        boxes = self._last_boxes = self._track(self._detect(frame))   # cajas estables, sin temblor ni falsos de un cuadro
                cur = self.cursor_in_frame(frame)
                now = time.time()
                self.fps = 0.9 * self.fps + 0.1 / max(now - t_prev, 1e-6)
                t_prev = now

                if self.toggle.running and not active:
                    active = True
                    self._reset()
                    self.m.start()
                    self.log("Bot ACTIVO.")
                    hwnd = find_hwnd(self.cfg["capture"])
                    if hwnd:
                        user32.SetForegroundWindow(hwnd)
                        time.sleep(0.3)
                elif not self.toggle.running and active:
                    active = False
                    self.m.stop()
                    self.aim.set_target(None)
                    self.ctl.release_all()
                    self.msg = f"Detenido · calabazas eliminadas: {self.kills}"
                    self.log(f"Bot detenido. Calabazas eliminadas: {self.kills}")
                if active:
                    with self.m.timer("step"):
                        self.step(frame, boxes, cur, hp)
                elif not self.msg.startswith("Detenido"):
                    self.msg = "Esperando el botón de inicio"
                self.publish(frame, boxes, cur, active)
                if active and self.trace_dir is not None:
                    self._trace(frame, boxes, cur, hp)
                if active:
                    self.m.timers["loop"].append(time.perf_counter() - t_loop)
        finally:
            self.m.stop()
            self.shutdown()

    def publish(self, frame, boxes, cur, active: bool) -> None:
        if self.view_cb:
            self.view_cb({"boxes": boxes, "fw": frame.shape[1], "fh": frame.shape[0], "fps": self.fps,
                          "active": active, "msg": self.msg, "target": self.target_c, "reticle": cur})

    # ---------- un paso con el bot activo ----------
    def _cursor_on_panel(self) -> bool:
        if not self.panel_rect:
            return False
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        x1, y1, x2, y2 = self.panel_rect
        return x1 - 6 <= pt.x <= x2 + 6 and y1 - 6 <= pt.y <= y2 + 6

    def _afk_dialog(self, frame) -> int | None:
        """Comprobaciones seguidas en las que se ve la verificación anti-AFK (0 = no se ve; None = aún sin comprobar).
        La comprobación tarda ~250 ms, así que va en un hilo para no frenar el bucle."""
        now = time.time()
        if now >= self._afk_next and not (self._afk_job and self._afk_job.is_alive()):
            self._afk_next = now + AFK_CHECK_S
            self._afk_job = threading.Thread(target=self._afk_check, args=(frame.copy(),), daemon=True, name="afk")
            self._afk_job.start()
        return self._afk_hits

    def _afk_check(self, frame) -> None:
        self._afk_hits = (self._afk_hits or 0) + 1 if afk_dialog_visible(frame) else 0
        if self._afk_hits == 1:                                      # se guarda para comprobar si era real
            out = ROOT / "logs" / "afk"
            out.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(out / f"{time.strftime('%Y%m%d_%H%M%S')}.png"), frame)

    def _trace(self, frame, boxes, cur, hp) -> None:
        now = time.time()
        if now - self._trace_t < 3.0:
            return
        self._trace_t = now
        name = str(self.trace_dir / f"{int(now * 1000)}")
        cv2.imwrite(name + ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
        with open(name + ".json", "w", encoding="utf-8") as fh:
            json.dump({"boxes": [[round(v, 2) for v in b] for b in boxes], "cursor": cur, "hp": hp, "siege": self.siege_on,
                       "target": self.target_c, "kills": self.kills, "msg": self.msg, "ammo": self.ammo,
                       "dmg": now - self.dmg_t < 1.0}, fh, default=float)

    def step(self, frame, boxes, cur, hp) -> None:
        hwnd = find_hwnd(self.cfg["capture"])
        if not is_foreground(hwnd):
            self.aim.set_target(None)
            self.ctl.release_all()
            self.say("foco", "El juego no tiene el foco: en pausa (haz clic en su ventana).", 3)
            return
        if self._cursor_on_panel() or self.aim.user_active:
            self.ctl.button_up("left")                               # el usuario está usando el mouse (p. ej. el panel)
            why = "cursor sobre el panel" if self._cursor_on_panel() else f"movimiento de {self.aim.last_delta:.0f} px"
            self.say("usuario", f"Mouse en uso ({why}): el bot espera.", 3)
            return
        afk = self._afk_dialog(frame)
        if afk is None:                                              # recién activado: no actuar sin la primera comprobación
            return
        if afk:
            self.aim.set_target(None)
            self.ctl.release_all()
            if afk < AFK_CONFIRM:
                self.say("afk", "Posible verificación anti-AFK: espero a confirmarlo sin tocar nada.", 1.0)
                return
            self.toggle.running = False
            self.msg = "VERIFICACIÓN ANTI-AFK: resuélvela tú"
            self.log("VERIFICACIÓN ANTI-AFK en pantalla: bot detenido. Resuélvela tú y vuelve a iniciarlo.")
            for _ in range(3):
                winsound.Beep(1200, 250)
            return
        low = self.ammo_std is not None and self.ammo_std < RELOAD_OK * 3
        if time.time() - self.ammo_t >= (0.5 if low else 1.0):       # con poca munición se mira más seguido
            self.ammo_t = time.time()
            self._read_ammo(frame)
        if any(v is not None for v in self.ammo):                    # cualquiera de los dos contadores: el HUD está
            self.hud_t = time.time()
        if time.time() - self.hud_t > HUD_LOST_S:                    # en la ciudad o en un menú los clics mueven objetos
            self.aim.set_target(None)
            self.ctl.release_all()
            self.last_hp = None
            self.say("hud", "No veo el contador de munición (¿ciudad, hangar o carga?): en pausa sin tocar nada.", 5)
            return
        self._sync_siege(frame, time.time())
        self._heat_tick(time.time(), frame)                          # calor del arma: la barra naranja (o el tiempo si no se lee)
        if self._ammo_low() and not self.test_lock:                  # sin balas no hay nada más que hacer: recargar ya
            self.m.tick(self.last_hp is not None, self.siege_on, True)
            self.reload()
            return
        if self._mode_step(frame, boxes, cur, hp):                   # modos alternativos (p. ej. vuelo con Air Siege): src/air_mode.py
            return
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)                 # una sola conversión para las dos búsquedas de flechas
        self.red_n = getattr(self, "red_n", 0) + 1
        if self.red_n % 3 == 1:                                      # los carteles rojos cambian despacio: 1 de cada 3 cuadros basta
            self.aggro = [] if time.time() < self.aggro_mute else red_arrows(frame, hsv)                               # quién me marca (el enemigo está ~100 px bajo el cartel)
        arrows = green_arrows(frame, hsv)                                 # fijado = flechas verdes a los costados (+ barra de vida)
        seen = hp is not None or arrows is not None
        self.none_ticks = 0 if seen else self.none_ticks + 1
        locked = seen or (self.last_hp is not None and self.none_ticks < LOST_TICKS)   # un parpadeo no cuenta como "murió"
        on_lock = arrows is not None and cur is not None and math.hypot(arrows[0] - cur[0], arrows[1] - cur[1]) < ON_TARGET_PX
        self.m.tick(locked, self.siege_on, self._ammo_low())
        if not self.test_lock and self._arrows_lost(time.time(), hp, arrows):
            return
        if boxes or locked:
            self.seen_t = time.time()
        if not self.test_lock and (self._drift_check(time.time(), boxes) or self._lost_view(time.time(), locked)):
            return
        if self.test_lock:                                           # modo prueba de fijado: sin disparar ni Siege ni mantenimiento
            if locked and time.time() >= self.release_until:
                self.test_attack(hp if hp is not None else 1.0, arrows)
            else:
                self.search(frame, boxes, cur)
            return
        if self._turn_search(time.time(), boxes, locked):
            return
        self._periodic(frame)                                        # buffs y resumen: también con Siege y con algo fijado
        if locked and (time.time() >= self.release_until or on_lock):    # el cursor sobre un fijado manda: no ir a otro
            self.attack(frame, hp if hp is not None else (self.last_hp if self.last_hp is not None else 1.0), arrows, cur)
        else:                                                        # sin objetivo, o recién soltado: buscar otro
            self.search(frame, boxes, cur)

    def _arrows_lost(self, now: float, hp, arrows) -> bool:
        """La barra de vida de arriba sigue aunque el fijado salga de cámara, y el bot se quedaba disparando y girando.
        Sin flechas verdes (ni números de daño) durante ARROWS_LOST_S: apagar Siege y soltar con shift.
        Devuelve True si ha usado este ciclo."""
        if arrows is not None or hp is None or now < self.release_until:
            self.noarrow_t = None
            return False
        if self.noarrow_t is None:
            self.noarrow_t, self.noarrow_n = now, 0
        self.noarrow_n += 1
        if self.noarrow_n < 3 or now - max(self.noarrow_t, self.dmg_t) < ARROWS_LOST_S:
            return False                                     # un parpadeo (o el salto al siguiente de la cadena) no cuenta
        self.aim.set_target(None)
        self.ctl.button_up("left")
        if self.siege_on:                                    # con Siege activo shift no suelta la mira
            self.siege(False)
            if self.siege_on:                                # recién pulsada la tecla: se reintenta en el siguiente ciclo
                return True
            time.sleep(0.4)
        self.ctl.tap("shift", 0.1)
        self.log("Fijado fuera de la vista (barra sin flechas verdes): suelto y busco otro.")
        self.m.count("lock_lost")
        self.m.event("lock_lost")
        done = time.time()
        self.release_until = done + 1.5
        self.siege_hold = done + SIEGE_SETTLE_S
        self.last_hp = self.target_c = self.choice_c = self.noarrow_t = None   # soltado, no muerto
        self.on_target_t, self.none_ticks = 0.0, LOST_TICKS
        self.known, self.tracks, self.arrow_hist = [], [], []
        self.transit_t = self.empty_since = None
        return True

    def _mode_step(self, frame, boxes, cur, hp) -> bool:
        """Gancho para subclases: True si ya resolvieron este ciclo y no debe seguir la lógica de tierra."""
        return False

    def _sync_siege(self, frame, now: float) -> None:
        """Siege se lee de la pantalla (su icono en la fila de buffs): la bandera interna se desincronizaba si el juego
        lo cancelaba o si lo pulsaba el usuario. Tras pulsar la tecla se espera a que el icono cambie."""
        if now - self.siege_check_t < 0.4 or now - self.siege_t < 1.2:
            return
        self.siege_check_t = now
        on = siege_active(frame)
        if on is None or on == self.siege_on:
            return
        self.siege_on = on
        self.known, self.tracks, self.arrow_hist = [], [], []        # la perspectiva cambia con Siege: reaprender
        self.transit_t = self.empty_since = None
        self.log(f"Siege según la pantalla: {'ACTIVO' if on else 'apagado'}.")

    def _drift_check(self, now: float, boxes: list) -> bool:
        """Con Siege el mouse gira la cámara y puede acabar mirando al mar o a un obstáculo. Si deja de hacer daño o casi
        no ve enemigos, se quita Siege (la cámara vuelve detrás del personaje) y se suelta la mira; la cadena lo vuelve a
        activar al fijar el siguiente. Devuelve True si lo ha hecho."""
        if not self.siege_on or now < self.cool_until:
            self.progress_t = self.crowd_t = now
            return False
        if len(boxes) >= DRIFT_MIN_BOXES:
            self.crowd_t = now
        if now - self.progress_t > DRIFT_NO_DAMAGE_S:
            why = f"{DRIFT_NO_DAMAGE_S:.0f} s sin hacer daño"
        elif now - self.crowd_t > DRIFT_FEW_S and now - self.siege_t > DRIFT_MIN_SIEGE_S:
            why = "casi sin enemigos a la vista"
        else:
            return False
        self.aim.set_target(None)
        self.ctl.button_up("left")
        self.siege(False)
        if self.siege_on:                                    # recién pulsada la tecla: se reintenta en el siguiente ciclo
            return False
        self.log(f"La cámara se fue ({why}): quito Siege para recuperar la vista.")
        self.m.count("drift_resets")
        self.m.event("drift_reset", why=why)
        time.sleep(0.4)
        self.ctl.tap("shift", 0.1)
        self.last_hp = self.target_c = self.choice_c = None
        self.known, self.tracks, self.arrow_hist = [], [], []
        self.transit_t = self.empty_since = None
        self.siege_hold = time.time() + SIEGE_SETTLE_S
        return True

    def _lost_view(self, now: float, locked: bool) -> bool:
        """Si te chocan la nave se desplaza y la cámara puede quedar mirando al piso o al cielo: sin ver enemigos ni matar
        durante LOST_VIEW_S, Siege on/off devuelve la cámara detrás del personaje y se vuelve a empezar a girar."""
        if locked or not self.use_siege or now - self.seen_t < LOST_VIEW_S or now < self.lost_next or now < self.siege_hold:
            return False
        self.lost_next = now + LOST_VIEW_COOLDOWN_S
        self.aim.set_target(None)
        self.ctl.button_up("left")
        self.log(f"{LOST_VIEW_S:.0f} s sin ver enemigos (¿me chocaron y miro al piso?): reinicio la cámara con Siege on/off.")
        self.m.count("lost_view")
        self.m.event("lost_view")
        if not self.siege_on:
            self.siege(True)
            time.sleep(0.9)
        self.siege(False)
        time.sleep(0.9)
        self.siege_hold = time.time() + SIEGE_SETTLE_S
        self.known, self.tracks, self.arrow_hist = [], [], []
        self.seen_t = time.time() - LOST_VIEW_S / 2          # si sigue sin verse nada, reintenta pronto (con cooldown)
        return True

    def _turn_search(self, now: float, boxes: list, locked: bool) -> bool:
        """Zona limpia (pocos enemigos o todos fuera de alcance): girar la nave a buscar más. Va hacia la derecha (d) hasta
        turn_steps pasos y vuelve a la izquierda (a) hasta el punto de partida, así no se aleja de la zona. En tierra a/d
        solo giran, no desplazan. Siege detiene la nave: antes se quita. Devuelve True si ha usado este ciclo."""
        far = self.oor_streak >= TURN_OUT_OF_RANGE or bool(boxes and self.far_since and now - self.far_since >= FAR_TURN_S)
        if not self.turn_scan or (not far and (locked or len(self._reachable(boxes)) >= TURN_MIN_BOXES)):
            self.few_t = now
            return False
        if now < self.turn_next or now < self.siege_hold or (not far and now - self.few_t < TURN_AFTER_S):
            return False
        self.aim.set_target(None)
        self.ctl.button_up("left")
        if self.siege_on:
            if self.siege_t and now - self.siege_t < DRIFT_MIN_SIEGE_S and not far:
                return False                                 # recién activado: puede estar llegando al siguiente
            self.siege(False)
            if self.siege_on:
                return True
            time.sleep(0.4)
        if locked:
            self.ctl.tap("shift", 0.1)
        if not self.toggle.running:
            return True
        other = "a" if self.turn_side == "d" else "d"
        key = self.turn_side if self.turn_dir > 0 else other
        self.ctl.tap(key, self.turn_hold)
        self.turn_pos += self.turn_dir
        if self.turn_pos >= self.turn_steps:
            self.turn_dir = -1
        elif self.turn_pos <= 0:
            self.turn_dir = 1
        why = "enemigos fuera de alcance" if far else "pocos enemigos a la vista"
        self.log(f"Giro con {key} ({why}); posición {self.turn_pos}/{self.turn_steps}.")
        self.m.count("turns")
        self.m.event("turn", key=key, pos=self.turn_pos, why=why)
        done = time.time()
        self.turn_next, self.few_t, self.oor_streak = done + TURN_COOLDOWN_S, done, 0
        self.far_since = None
        self.siege_hold = done + SIEGE_SETTLE_S
        self.known, self.tracks, self.dead, self.arrow_hist = [], [], [], []      # otra vista: aprender de nuevo
        self.avoid = self.choice_c = self.target_c = self.last_hp = None
        self.transit_t = self.empty_since = None
        return True

    # ---------- mantenimiento ----------
    def _periodic(self, frame) -> None:
        """Resumen en el log, buffs y, cada 6-8 min, el vaivén de reposicionamiento (este, sin fijado ni Siege)."""
        now = time.time()
        if now >= self.stats_t:
            self.stats_t = now + STATS_EVERY_S
            mins = (now - self.t_start) / 60
            lat = self.m.timers["loop"]
            ms = f", ciclo {1000 * sum(lat[-200:]) / len(lat[-200:]):.0f} ms" if lat else ""
            self.log(f"[{mins:.1f} min] eliminados: {self.kills} ({self.kills / max(mins, 1e-6):.1f}/min), fps {self.fps:.0f}{ms}")
        if self.allow_move and now >= self.next_maneuver and self.last_hp is None and not self.siege_on:
            self.maneuver()
        else:
            self.maintain(frame)

    def maintain(self, frame) -> None:
        """Vuelve a lanzar los buffs que no estén activos. Las habilidades funcionan con Siege activo (tab cambia de barra)."""
        now = time.time()
        if now < self.maint_t or now < self.siege_hold:
            return
        self.maint_t = now + MAINT_EVERY_S
        names = (self.cfg["controls"].get("bot_skills") or {}).get("buffs") or ["fire_shot", "concentration"]
        miss = missing_buffs(frame, names)
        if miss and now >= self.buff_cool:
            self.buff_cool = now + BUFF_RETRY_S
            self.log(f"Buffs sin activar: {', '.join(miss)}. Los lanzo.")
            self.m.count("buff_casts")
            self.m.event("buffs", missing=miss)
            self.cast([(n, 0.6) for n in miss])                       # en reuso el icono sale oscuro: 0.6-0.7

    def _read_ammo(self, frame) -> None:
        self.ammo = ammo_counts(frame)
        std = self.ammo[0]
        if std is None:                                              # lectura fallida: ni confirma ni desmiente
            return
        self.ammo_std = std
        self.zero_hits = self.zero_hits + 1 if std <= AMMO_LOW else 0
        if std > RELOAD_OK:
            self.reload_tries = 0

    def _ammo_low(self) -> bool:
        return self.zero_hits >= AMMO_CONFIRM

    def reload(self) -> None:
        """Usa la caja de recarga en el acto, con o sin Siege y con o sin enemigo fijado. Si el contador no sube, las
        siguientes lecturas vuelven a confirmar el 0 y se reintenta; tras MAX_RELOADS seguidas se detiene y avisa."""
        now = time.time()
        self.aim.set_target(None)
        self.ctl.button_up("left")
        self.hp_t = self.progress_t = self.crowd_t = now             # no es un objetivo que no se deja matar
        if now < self.ammo_cool:
            self.say("recarga", f"Munición en {self.ammo_std}: esperando a que suba el contador.", 2.0)
            return
        if self.reload_tries >= MAX_RELOADS:
            self.toggle.running = False
            self.msg = "La recarga no funciona: ¿sin cajas?"
            self.log(f"La recarga no sube el contador tras {MAX_RELOADS} intentos: me detengo. ¿Quedan cajas de recarga?")
            for _ in range(3):
                winsound.Beep(900, 250)
            return
        self.reload_tries += 1
        self.msg = "Recargando…"
        self.log(f"Munición estándar en {self.ammo_std}: uso la caja de recarga (intento {self.reload_tries}).")
        self.m.count("reloads")
        self.m.event("reload", ammo=self.ammo_std, siege=self.siege_on, tries=self.reload_tries)
        self.cast([("ammo_recharge_box", 0.7)])      # con el contador enmascarado, el icono real da ~0.9 y otro slot ~0.2
        self.ammo_cool = time.time() + AMMO_RETRY_S
        self.zero_hits, self.ammo_std, self.ammo_t = 0, None, time.time() + 0.5   # releer con el contador ya al día

    def cast(self, skills) -> None:
        """Busca cada habilidad por su icono recorriendo las 3 barras con tab y pulsa su tecla (el slot sale de la posición)."""
        self.aim.set_target(None)
        self.ctl.button_up("left")
        for name, thr in skills:
            for _ in range(3):
                if not self.toggle.running or self.stop:
                    return
                try:
                    fr = self._grab(2.0)
                except RuntimeError:
                    return
                key = skill_key(fr, name, thr)
                if not key:                                          # diagnóstico: puntuaciones y captura de lo que ve el bot
                    h, w = fr.shape[:2]
                    strip = fr[int(0.86 * h):h, int(0.38 * w):int(0.64 * w)]
                    sg, sx = _bar_match(strip, "siege_mode", w / 1920.0)
                    sc, sxx = _bar_match(strip, name, w / 1920.0)
                    self.log(f"[diag] {name}: marco {w}x{h}, siege {sg:.2f}@{sx}, {name} {sc:.2f}@{sxx} (umbral {thr})")
                    if not self._diag_saved:
                        self._diag_saved = True
                        import cv2
                        cv2.imwrite(str(ROOT / "logs" / "diag_barra.png"), fr)
                if key:
                    self.ctl.tap(key, 0.08)
                    self.log(f"{name}: tecla {key}.")
                    time.sleep(0.5)
                    break
                self.ctl.tap("tab", 0.08)                            # esta barra no la tiene: la siguiente (1 -> 2 -> 3 -> 1)
                time.sleep(BAR_SETTLE_S)
            else:
                self.log(f"No encontré {name} en ninguna barra (¿en reuso?): lo intento más tarde.")
        self.hp_t = self.progress_t = self.crowd_t = time.time()     # el tiempo cambiando de barra no es "sin daño"

    def _ticks(self, key: str, n: int) -> bool:
        for _ in range(n):
            if not self.toggle.running or self.stop:
                return False
            self.ctl.tap(key, TICK_HOLD_S)
            time.sleep(TICK_GAP_S)
        return True

    def maneuver(self) -> None:
        """w x3, s x3 (vuelve al mismo sitio) y a x2, d x2 (la misma vista): cambia un poco la escena sin desplazarse."""
        self.log("Reposicionamiento: w x3, s x3, a x2, d x2.")
        self.msg = "Reposicionando…"
        self.aim.set_target(None)
        self.ctl.button_up("left")
        self._ticks("w", 3) and self._ticks("s", 3) and self._ticks("a", 2) and self._ticks("d", 2)
        self.ctl.release_all()
        self.known, self.tracks, self.dead = [], [], []                # la escena cambió un poco: se vuelve a aprender
        self.next_maneuver = time.time() + random.uniform(MANEUVER_MIN_S, MANEUVER_MAX_S)

    # ---------- modo prueba de fijado ----------
    def test_attack(self, hp: float, arrows) -> None:
        """Solo comprueba el fijado: sin clic. Con el objetivo fijado espera TEST_HOLD_S, lo suelta con shift y deja que
        search() mueva la mira a otro enemigo (el soltado queda en `avoid`)."""
        now = time.time()
        self.ctl.button_up("left")
        self.aim.set_target(None)
        if self.last_hp is None:
            self.last_hp, self.hp_t = hp, now
            self.test_n += 1
            self.log(f"[PRUEBA] Fijado #{self.test_n} (vida {hp:.0%}, flechas {'sí' if arrows is not None else 'no'}).")
        self.say("prueba", f"Prueba: fijado #{self.test_n}, lo suelto en {max(0.0, TEST_HOLD_S - (now - self.hp_t)):.1f} s.")
        if now - self.hp_t >= TEST_HOLD_S:
            self.ctl.tap("shift", 0.1)
            self.release_until = now + TEST_RELEASE_S
            tc = arrows if arrows is not None else self.target_c
            if tc is not None:
                self.avoid = (tc, now + AVOID_S)
            self.last_hp = self.target_c = self.hover_t = None
            self.log("[PRUEBA] Suelto con shift y busco otro (sin disparar).")

    def _heat_tick(self, now: float, frame=None) -> None:
        """Calor del arma. Manda la barra naranja: se suelta el clic al quedar HEAT_STOP y se vuelve en HEAT_RESUME. Si
        nunca se ha podido leer, modelo por tiempo: con el clic pulsado sube; suelto baja al doble de rápido y al llegar a
        FIRE_MAX_S se suelta COOL_S segundos. attack() respeta cool_until en los dos casos."""
        bar = heat_bar(frame) if frame is not None else None
        if bar is not None:
            self.heat = bar
            if not self.hot and bar <= HEAT_STOP:
                self.hot = True
                self.m.count("heats")
                self.m.event("heat", bar=round(bar, 2))
                self.log(f"Arma caliente (barra al {bar:.0%}): suelto el clic hasta el {HEAT_RESUME:.0%}.")
            elif self.hot and bar >= HEAT_RESUME:
                self.hot, self.cool_until = False, 0.0
            if self.hot:
                self.cool_until = now + 0.5
        if self.heat is not None:                                    # la barra se lee: el modelo por tiempo no se usa
            self.heat_t = now
            return
        dt = min(now - self.heat_t, 0.5)
        self.heat_t = now
        if "left" in self.ctl.buttons_down:
            self.fire_s += dt
            if self.fire_s >= FIRE_MAX_S and now >= self.cool_until:
                self.cool_until = now + COOL_S
                self.m.count("heats")
                self.m.event("heat", fire_s=round(self.fire_s, 1))
                self.log(f"Arma caliente tras {self.fire_s:.0f} s de fuego: suelto el clic {COOL_S:.0f} s.")
        else:
            self.fire_s = max(0.0, self.fire_s - dt * FIRE_MAX_S / COOL_S)

    # ---------- ataque ----------
    def attack(self, frame, hp: float, arrows=None, cur=None) -> None:
        """Enemigo fijado (el juego lo fija solo al pasar el cursor): disparar con el arma estándar hasta que muera.
        Sin Siege el cursor se mueve libre: si no está sobre el fijado, se desliza hasta las flechas verdes."""
        now = time.time()
        self.hover_t = None
        if now < self.cool_until:                                    # arma recalentada: clic suelto hasta que se enfríe
            self.ctl.button_up("left")
            self.hp_t = now
            self.say("calor", "Arma recalentada: espero a que se enfríe.", 2.0)
            return
        anchor = arrows if arrows is not None else (cur if self.siege_on else None)    # en Siege la mira está en el fijado
        if damage_numbers(frame, anchor):                            # la mejor señal de que le está pegando
            self.dmg_t = self.hp_t = self.progress_t = now
            self.stuck = self.fails = self.heat_tries = self.recoveries = self.oor_streak = 0
        dist = self._lock_distance(frame, arrows, now)
        hitting = now - self.dmg_t < 1.0
        if arrows is not None and not hitting and (self.far_reads >= 2 or now < self.oor_until):    # dos lecturas: un texto encima engaña a una
            self._out_of_range(frame, dist, arrows, now)                    # fuera del rango del arma estándar: no disparar, soltar e ir a otro
            return
        on_target = arrows is not None and cur is not None and math.hypot(arrows[0] - cur[0], arrows[1] - cur[1]) < ON_TARGET_PX
        if self.siege_on:                                            # Siege: la mira queda atada al fijado; se sigue disparando y el
            self.aim.set_target(None)                                # mouse se va empujando hacia el siguiente enemigo (se libera al morir)
            self.ctl.button_down("left")
            if (self.reclick_at and now >= self.reclick_at) or (now - self.hp_t > RECLICK_S and now - self.click_t > RECLICK_S):
                self.reclick_at, self.click_t = 0.0, now             # sin daño: soltar y volver a pulsar (el clic pudo cortarse)
                self.ctl.button_up("left")
                time.sleep(0.05)
                self.ctl.button_down("left")
                self.m.count("reclics")
                self.m.event("reclic", siege=self.siege_on)
                self.log("Reclic: sigue fijado y no baja la vida.")
            self.transit_t = None
            if arrows is not None:
                self.target_c = arrows                               # el fijado de ahora (para anotarlo como muerto)
            # centrado no se empuja el mouse (al morir, el juego fija solo el siguiente de la zona); descentrado sí:
            # los disparos salen hacia la mira y no le harían daño
            if arrows is not None and cur is not None and math.hypot(arrows[0] - cur[0], arrows[1] - cur[1]) >= ON_TARGET_PX:
                self.off_t = self.off_t or now
                self._siege_push(cur, [(arrows[0] - 1, arrows[1] - 1, arrows[0] + 1, arrows[1] + 1, 1.0)])
                if now - self.off_t < RECENTER_S:                    # mientras se centra, no cuenta como "sin daño"
                    self.hp_t = now
            else:
                self.off_t = None
        elif on_target or now - self.on_target_t < 1.5:              # un parpadeo de las flechas no suelta el clic: se mantiene
            self.aim.set_target(None)
            self.ctl.button_down("left")
            if on_target:
                self.on_target_t = now
                self._watch_motion(arrows, now)
                if self.siege_chain and not self.siege_on and self._candidates(arrows):       # hay más enemigos: Siege en cadena (mata uno y ya va al siguiente)
                    self.log("Hay más enemigos a la vista: Siege en cadena.")
                    self.siege(True)
        else:
            self.ctl.button_up("left")                               # fijado pero el cursor no está encima: no disparar
            self.aim.set_target(self.to_screen(*arrows, frame) if arrows is not None else None)
        if self.last_hp is None:
            self.last_hp, self.hp_t, self.stuck = hp, now, 0
            self.m.locked_on()
            self.log(f"Enemigo fijado, vida {hp:.0%}. Disparo.")
        if hp < self.last_hp - 0.004 or (hp > self.last_hp + NEW_TARGET_HP and self.last_hp < DYING_HP):
            self.progress_t, self.recoveries, self.oor_streak = now, 0, 0     # daño hecho o muerte
        if hp > self.last_hp + NEW_TARGET_HP:                        # la vida sube de golpe: el juego ya fijó a otro
            if self.last_hp < DYING_HP:
                self.kills += 1
                self.log(f"Enemigo eliminado, el juego fijó el siguiente (total {self.kills}).")
                self.m.kill(dist=self.lock_dist)
                self.m.locked_on()
            self.last_hp, self.hp_t, self.stuck, self.fails, self.heat_tries = hp, now, 0, 0, 0
        elif hp < self.last_hp - 0.004:
            self.last_hp, self.hp_t, self.stuck, self.fails, self.heat_tries = hp, now, 0, 0, 0
        elif now - self.hp_t > (SIEGE_NO_DAMAGE_S if self.siege_on else NO_DAMAGE_S):
            self.unstick()
            self.hp_t = now
        self.say("vida", f"Disparando · vida del objetivo {hp:.0%}")

    def _lock_distance(self, frame, arrows, now: float):
        """Lee el número de distancia bajo el fijado (3 veces por segundo). Si no se puede leer guarda unos recortes
        (logs/dist_crops) para aprender los dígitos que falten con scripts/aprender_distancia.py."""
        if arrows is None:
            self.lock_dist, self.far_reads = None, 0
            return None
        if now - self.dist_t >= 0.3:
            self.dist_t = now
            d = target_distance(frame, arrows)
            if d is None and self.dist_crops < 30:
                self.dist_crops += 1
                h, w = frame.shape[:2]
                x, y = int(arrows[0]), int(arrows[1])
                out = ROOT / "logs" / "dist_crops"
                out.mkdir(parents=True, exist_ok=True)
                cv2.imwrite(str(out / f"{time.strftime('%H%M%S')}_{x}_{y}.png"), frame[y + int(40 * h / 1080):y + int(110 * h / 1080), max(0, x - 80):x + 80])
            self.lock_dist = d
            self.far_reads = self.far_reads + 1 if d is not None and d > self.range_std else 0
            self._learn_scale(d, arrows)
        return self.lock_dist

    def _learn_scale(self, dist, arrows) -> None:
        """Cada lectura real de distancia con su caja da una constante K = distancia x lado de la caja (el tamaño en pantalla
        es inversamente proporcional a la distancia). Con ella se estima la distancia de los enemigos que aún no se fijan."""
        if dist is None or arrows is None or not self.fresh_boxes:
            return
        b = min(self.fresh_boxes, key=lambda c: math.hypot((c[0] + c[2]) / 2 - arrows[0], (c[1] + c[3]) / 2 - arrows[1]))
        if math.hypot((b[0] + b[2]) / 2 - arrows[0], (b[1] + b[3]) / 2 - arrows[1]) > 70:
            return
        side = max(b[2] - b[0], b[3] - b[1])
        if side >= self.min_box and dist > 0:
            ks = self.dist_k[self.siege_on]
            ks.append(dist * side)
            del ks[:-K_WINDOW]

    def _scale(self):
        ks = self.dist_k[self.siege_on]
        return float(np.median(ks)) if len(ks) >= K_MIN_SAMPLES else None

    def est_dist(self, b):
        """Distancia estimada a una caja por su tamaño, o None si aún no hay calibración."""
        k = self._scale()
        return None if k is None else k / max(b[2] - b[0], b[3] - b[1], 1.0)

    def _reachable(self, boxes: list) -> list:
        """Cajas que se estima dentro del rango del arma estándar. Sin calibración, todas (se comprueba al fijar)."""
        if self._scale() is None:
            return boxes
        lim = self.range_std * REACH_MARGIN
        return [b for b in boxes if b[4] == AGGRO_CONF or self.est_dist(b) <= lim]

    def _out_of_range(self, frame, dist, arrows, now: float) -> None:
        """El fijado está más lejos que lock_range_std: disparar no hace daño. Suelta con shift (una vez por segundo) y
        mueve la mira al enemigo más cercano que quede."""
        self.ctl.button_up("left")
        self.hp_t = now
        if now >= self.oor_until:
            self.oor_until = now + 1.0
            self.log(f"Fijado a {dist} (rango {self.range_std:.0f}): fuera de alcance, lo suelto y busco otro.")
            self.m.count("out_of_range")
            self.oor_streak += 1
            self.m.event("out_of_range", dist=dist)
            if self.siege_on:
                self.siege(False)
                time.sleep(0.5)
            self.ctl.tap("shift", 0.1)
            self.release_until = now + 1.5
            self.avoid = (arrows, now + AVOID_S)
            if any(math.hypot(arrows[0] - ax, arrows[1] - ay) < 200 for ax, ay in self.aggro):   # p. ej. partes del pingüino
                self.aggro, self.aggro_mute = [], now + AGGRO_FAR_MUTE_S
                self.log(f"El que me marca está fuera de alcance: ignoro las flechas rojas {AGGRO_FAR_MUTE_S:.0f} s.")
            self.choice_c = self.target_c = self.last_hp = None      # soltado, no muerto: que no cuente como eliminado
        cands = self._candidates(arrows)
        cur_xy = self.aim.target
        if cands and cur_xy is None:
            b = min(cands, key=lambda c: math.hypot((c[0] + c[2]) / 2 - arrows[0], (c[1] + c[3]) / 2 - arrows[1]))
            self.aim.set_target(self.to_screen((b[0] + b[2]) / 2, (b[1] + b[3]) / 2, frame))
        self.say("rango", f"Objetivo fuera de alcance ({dist}): no disparo.", 2.0)

    def _candidates(self, exclude=None) -> list:
        """Enemigos detectados a los que ir después: sin los recién muertos ni el que está fijado (`exclude`)."""
        now = time.time()
        out = []
        for b in self.fresh_boxes:
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if exclude is not None and math.hypot(cx - exclude[0], cy - exclude[1]) < CHAIN_EXCLUDE_PX:
                continue
            if any(now - d[1] < DEAD_S and math.hypot(cx - d[0][0], cy - d[0][1]) < 70 for d in self.dead):
                continue
            if self.avoid and now < self.avoid[1] and math.hypot(cx - self.avoid[0][0], cy - self.avoid[0][1]) < CHAIN_EXCLUDE_PX:
                continue                                             # el que no se dejó matar (obstáculo, fuera de alcance)
            out.append(b)
        return out

    def _siege_push(self, cur, cands) -> bool:
        """Con Siege el mouse mueve la cámara: empujes cortos en línea recta hacia el siguiente enemigo (el más cercano
        a la mira). Con uno fijado la mira no cede, así que el empuje queda listo para cuando muera."""
        now = time.time()
        if not cands or cur is None:
            return False
        b = min(self._closest_tier(cands), key=lambda c: math.hypot((c[0] + c[2]) / 2 - cur[0], (c[1] + c[3]) / 2 - cur[1]))
        tx, ty = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        dist = math.hypot(tx - cur[0], ty - cur[1])
        if dist >= LOCK_PX and now - self.nudge_t >= NUDGE_EVERY_S:
            self.nudge_t = now
            gain = 0.6 if dist > 160 else 0.22                       # salto rápido si está lejos, ajuste fino al llegar
            nx = int(max(-NUDGE_PX, min(NUDGE_PX, (tx - cur[0]) * gain)) * SIEGE_SPEED)
            ny = int(max(-NUDGE_PX, min(NUDGE_PX, (ty - cur[1]) * gain)) * SIEGE_SPEED)
            mag = math.hypot(nx, ny)
            if mag < NUDGE_MIN_PX:                                   # cerca el empuje se hacía diminuto y no llegaba nunca: mínimo
                nx, ny = round((tx - cur[0]) / dist * NUDGE_MIN_PX), round((ty - cur[1]) / dist * NUDGE_MIN_PX)
            self.ctl.move_rel(nx, ny, steps=3, total=0.03)
            self.say("cadena", f"Siege en cadena: empujo ({nx:+d},{ny:+d}) hacia el siguiente, a {dist:.0f} px.", 1.0)
        return True

    def _siege_off(self, why: str) -> None:
        """Apaga Siege (y espera a que se asiente) cuando ya no hay a quién ir: nunca dejar la cámara girando sin objetivo."""
        self.aim.set_target(None)
        if self.siege_on:
            self.log(f"Apago Siege: {why}.")
            self.siege(False)
        if not self.siege_on:
            self.siege_hold = time.time() + SIEGE_SETTLE_S
            self.known, self.tracks = [], []                         # la perspectiva cambió con Siege: reaprender
            self.transit_t = self.empty_since = None

    def _watch_motion(self, arrows, now: float) -> None:
        """Los enemigos casi no se mueven y la cámara está quieta: si las flechas verdes se desplazan, el enemigo se
        mueve y cuesta darle; se activa Siege (más daño y la mira se queda en él) hasta matarlo."""
        self.arrow_hist = [h for h in self.arrow_hist if now - h[0] < MOVE_WINDOW_S] + [(now, arrows[0], arrows[1])]
        t0, x0, y0 = self.arrow_hist[0]
        if now - t0 >= MOVE_WINDOW_S * 0.7 and math.hypot(arrows[0] - x0, arrows[1] - y0) > MOVE_PX:
            self.log("El enemigo se mueve: activo Siege hasta matarlo.")
            self.siege(True)

    def siege(self, on: bool) -> None:
        """Siege Mode (tecla 1) es un interruptor: solo se pulsa si hay que cambiar de estado."""
        if self.siege_on == on or time.time() - self.siege_t < 0.8 or (on and not self.use_siege):
            return
        self.ctl.tap(self.cfg["controls"].get("siege_key", "1"), 0.08)
        self.siege_on, self.siege_t = on, time.time()
        self.reclick_at = self.siege_t + 0.7                         # al cambiar de modo el juego corta el disparo: volver a pulsar
        self.arrow_hist = []
        self.log("Siege Mode ACTIVADO." if on else "Siege Mode desactivado.")

    def unstick(self) -> None:
        """Fijado pero sin daño (no lo ve, hay un obstáculo o no hay munición): soltar con shift y
        elegir otro. Si pasa varias veces seguidas, parar y avisar."""
        self.ctl.button_up("left")
        if not self.toggle.running:
            return
        std = self.ammo_std
        hot_bar = self.heat < 0.25 if self.heat is not None else self.fire_s >= FIRE_MAX_S * 0.8
        if hot_bar and self.heat_tries < MAX_HEAT:  # casi recalentada: soltar el clic y esperar
            self.heat_tries += 1
            self.cool_until = time.time() + COOL_S
            self.log(f"Sin daño con munición ({std}) y {self.fire_s:.0f} s de fuego seguido: suelto el clic {COOL_S:.0f} s.")
            return
        self.stuck += 1
        self.choice_c = None                                         # el objetivo se suelta: la histéresis empieza de cero
        self.m.count("unsticks")
        self.m.event("unstick", ammo=std, siege=self.siege_on, dist=self.lock_dist)
        self.fails += 1
        self.log(f"Fijado sin daño en {NO_DAMAGE_S:.0f} s: suelto con shift y busco otro objetivo.")
        # con Siege activo shift no suelta la mira: se apaga Siege, se suelta y la cadena lo vuelve a activar
        if self.siege_on:
            self.siege(False)
            self.transit_t = None
            time.sleep(0.5)
        self.ctl.tap("shift", 0.1)
        self.release_until = time.time() + 1.5
        if self.target_c is not None:
            self.avoid = (self.target_c, time.time() + AVOID_S)      # que no vuelva a elegir ese mismo enseguida
        if self.fails >= MAX_FAILS and (std is None or std > AMMO_LOW) and self.recoveries < MAX_RECOVERIES:
            self.recoveries += 1                                     # hay munición: obstáculos, no falta de balas
            self.fails = self.stuck = 0
            self.avoid = None
            self.log(f"{MAX_FAILS} objetivos sin daño con munición ({std}): sigo con otros ({self.recoveries}/{MAX_RECOVERIES}).")
        elif self.fails >= MAX_FAILS:
            self.toggle.running = False
            self.msg = "Sin daño repetido: ¿sin munición?"
            self.log(f"{MAX_FAILS} objetivos seguidos sin daño: me detengo. Revisa la munición del arma estándar (arriba a la izquierda).")
            for _ in range(3):
                winsound.Beep(900, 250)
        elif self.stuck >= 2 and self.allow_move:
            self.log("Sigue sin daño: avanzo un poco para despejar la línea.")
            self.ctl.tap("w", 0.6)
        self.last_hp = None

    # ---------- búsqueda y puntería ----------
    def search(self, frame, boxes, cur) -> None:
        if self.last_hp is not None:                                 # había uno fijado y ya no hay barra: murió y la mira se soltó sola
            self.kills += 1
            self.log(f"Enemigo eliminado (total {self.kills}).")
            self.m.kill(dist=self.lock_dist)
            self.choice_c = None
            if self.target_c is not None:
                self.dead.append((self.target_c, time.time()))
                tc = self.target_c                                   # y borrarla del mapa: si no, volvía como "fantasma"
                self.known = [k for k in self.known if math.hypot(k[0] - tc[0], k[1] - tc[1]) > 90]
            self.last_hp = None
            self.target_c = None
            self.fails = 0
        self.ctl.button_up("left")
        now = time.time()
        if now < self.siege_hold:
            return
        self.dead = [d for d in self.dead if now - d[1] < DEAD_S]
        for kx, ky, _ in self.known if not boxes and not self.siege_on else []:            # recordadas solo si no veo ninguna real (nunca antes que una detectada)
            if all(math.hypot(kx - (b[0] + b[2]) / 2, ky - (b[1] + b[3]) / 2) > 60 for b in boxes)                     and all(math.hypot(kx - d[0][0], ky - d[0][1]) > 70 for d in self.dead):
                boxes = boxes + [(kx - 40, ky - 55, kx + 40, ky + 55, 0.5)]
        boxes = [b for b in boxes if all(math.hypot((b[0] + b[2]) / 2 - d[0][0], (b[1] + b[3]) / 2 - d[0][1]) > 70 for d in self.dead)]
        boxes = self._with_aggro(boxes)                              # los que me marcan (flechas rojas) entran aunque el modelo no los vea
        near = self._reachable(boxes)
        if boxes and not near:                                       # hay enemigos pero todos lejos: no perseguirlos, buscar otros
            self.far_since = self.far_since or now
            self.say("lejos", f"{len(boxes)} enemigos a la vista, todos fuera de alcance (rango {self.range_std:.0f}).", 3)
        else:
            self.far_since = None
        boxes = near
        if self.siege_on:                                            # Siege en cadena: sin soltarlo entre enemigos, pero sin quedarse girando
            self.transit_t = self.transit_t or now
            boxes = [b for b in boxes if b in self.fresh_boxes or b[4] == AGGRO_CONF]        # solo lo visto ahora: la cámara se mueve
            if boxes:
                self.empty_since = None
                self._siege_push(cur, boxes)
                if now - self.transit_t > SIEGE_TRANSIT_MAX_S:
                    self._siege_off(f"{SIEGE_TRANSIT_MAX_S:.0f} s sin fijar a nadie")
            else:
                self.empty_since = self.empty_since or now
                if now - self.empty_since > SIEGE_EMPTY_S:
                    self._siege_off("no quedan enemigos a la vista")
            return
        if not boxes:
            self.target_c = None
            if self.far_since:                                       # todos lejos: no barrer la mira (fijaría lejanos); gira _turn_search
                self.aim.set_target(None)
                return
            self.scan(frame)
            return
        self.empty_since = None
        x1, y1, x2, y2, c = self._choose(boxes, cur)
        tx, ty = (x1 + x2) / 2, (y1 + y2) / 2
        self.target_c = (tx, ty)
        if not self.toggle.running:
            return
        self.aim.set_target(self.to_screen(tx, ty, frame))           # el hilo desliza el cursor hasta allí
        dist = math.hypot(tx - cur[0], ty - cur[1]) if cur is not None else None
        if dist is not None and dist < LOCK_PX:
            # el cursor ya está sobre el enemigo: el juego lo fija solo. Si no se fija, no se deja (lejos u obstáculo)
            now = time.time()
            self.hover_t = self.hover_t or now
            self.say("fijar", f"Cursor sobre el enemigo (conf {c:.2f}): esperando que el juego lo fije.")
            if now - self.hover_t > (HOVER_DOUBT_S if c < DOUBT_CONF else HOVER_S):
                self.log("No se fija (¿lejos u obstáculo?): elijo otro enemigo.")
                self.m.count("no_fix")
                self.m.event("no_fix", conf=round(c, 2))
                self.choice_c = None
                self.avoid = ((tx, ty), now + AVOID_S)
                self.target_c = None
                self.hover_t = None
        else:
            self.hover_t = None
            err = "" if dist is None else f", a {dist:.0f} px"
            self.say("apunto", f"Apunto a enemigo (conf {c:.2f}){err}.", 1.0)

    def scan(self, frame) -> None:
        """El modelo no ve nada: pasear la mira por la escena. Los enemigos no se mueven y todo lo que la mira marque
        (flechas verdes) se ataca, aunque el modelo no lo conozca."""
        now = time.time()
        self.empty_since = self.empty_since or now
        if now - self.empty_since < SCAN_AFTER_S:
            self.aim.set_target(None)
            self.say("nada", "Sin enemigos a la vista.", 3)
            return
        if now - self.scan_t >= SCAN_STEP_S:
            self.scan_t = now
            self.scan_i = (self.scan_i + 1) % len(SCAN_POINTS)
        fx, fy = SCAN_POINTS[self.scan_i]
        self.aim.set_target(self.to_screen(fx * frame.shape[1], fy * frame.shape[0], frame))
        self.say("barrido", "Sin detecciones: barro la escena con la mira para que marque lo que haya.", 3)

    def _with_aggro(self, boxes):
        """Añade una caja sintética (conf AGGRO_CONF) por cada enemigo que me marca (flechas rojas) y que el modelo no
        detectó o no coincide con ninguna caja; ni los recién muertos ni el soltado por no fijarse."""
        out, now = list(boxes), time.time()
        for ax, ay in self.aggro:
            if any(math.hypot((b[0] + b[2]) / 2 - ax, (b[1] + b[3]) / 2 - ay) < AGGRO_MATCH_PX for b in boxes):
                continue
            if any(now - d[1] < DEAD_S and math.hypot(ax - d[0][0], ay - d[0][1]) < 70 for d in self.dead):
                continue
            if self.avoid and now < self.avoid[1] and math.hypot(ax - self.avoid[0][0], ay - self.avoid[0][1]) < 120:
                continue
            out.append((ax - 40, ay - 55, ax + 40, ay + 55, AGGRO_CONF))
        return out

    @staticmethod
    def _closest_tier(boxes: list) -> list:
        """Cuanto más grande la caja, más cerca está el enemigo: se matan primero los más cercanos (los del tramo grande)."""
        if len(boxes) < 2:
            return boxes
        side = lambda b: max(b[2] - b[0], b[3] - b[1])  # noqa: E731
        top = max(side(b) for b in boxes)
        return [b for b in boxes if side(b) >= TIER_RATIO * top]

    def _choose(self, boxes, cur=None):
        """Primero los que me marcan (flechas rojas); luego el más CERCANO al cursor (así recorre los enemigos en línea);
        si ya había uno elegido, se queda con ese."""
        def center(b):
            return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        if self.avoid and time.time() < self.avoid[1]:               # descarta el objetivo soltado, si hay otros
            ax, ay = self.avoid[0]
            others = [b for b in boxes if math.hypot(center(b)[0] - ax, center(b)[1] - ay) > 120]
            boxes = others or boxes
        if self.aggro:
            pri = [b for b in boxes if any(math.hypot(center(b)[0] - ax, center(b)[1] - ay) < AGGRO_MATCH_PX for ax, ay in self.aggro)]
            boxes = pri or boxes
        if cur is not None:
            best = min(self._closest_tier(boxes), key=lambda b: math.hypot(center(b)[0] - cur[0], center(b)[1] - cur[1]))
        else:
            best = max(boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
        now = time.time()
        pick, kept = best, False
        if self.choice_c is not None:                                # histéresis (plan 1a): conservar el elegido salvo mejora clara
            cc = self.choice_c
            near = min(boxes, key=lambda b: math.hypot(center(b)[0] - cc[0], center(b)[1] - cc[1]))
            if math.hypot(center(near)[0] - cc[0], center(near)[1] - cc[1]) < SAME_TARGET_PX:
                pick, kept = near, True                              # sigue el mismo objetivo (o su caja más próxima)
                if near is not best and cur is not None:
                    d_best = math.hypot(center(best)[0] - cur[0], center(best)[1] - cur[1])
                    d_near = math.hypot(center(near)[0] - cur[0], center(near)[1] - cur[1])
                    bigger = max(best[2] - best[0], best[3] - best[1]) > 1.3 * max(near[2] - near[0], near[3] - near[1])
                    if now - self.choice_t >= MIN_DWELL_S and (d_best < SWITCH_RATIO * d_near or bigger):
                        pick, kept = best, False
                        self.m.switch()
                        self.m.event("switch", d_old=round(d_near), d_new=round(d_best))
        if not kept:
            self.choice_t = now                                      # elección nueva (tras matar, soltar, perderlo o cambiar)
        self.choice_c = center(pick)
        return pick
