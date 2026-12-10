"""Modo aéreo: orbitar en círculos y matar con Air Siege Mode (config: controls.air, lanzar con --aire).

Ciclo (sin tocar la lógica de tierra de Bot):
  - Sin objetivo: la nave orbita (mantiene a/d pulsada, alterna el sentido de vez en cuando para no salirse del mapa),
    el cursor vuelve cerca del centro de la pantalla y se elige el enemigo más cercano al centro.
  - Con el cursor sobre un enemigo (o ya fijado): se activa Air Siege (se busca su icono recorriendo las barras con tab)
    y se dispara con el clic izquierdo hasta que muere; sin daño durante `no_damage_s` se suelta con shift.
  - Al morir se apaga Air Siege (interruptor) y se vuelve a orbitar.
La nave debe estar ya en vuelo: el bot no despega ni aterriza (espacio es turbo en vuelo)."""
import math
import random
import time

import cv2

from .bot import AVOID_S, DOUBT_CONF, HOVER_DOUBT_S, HOVER_S, LOCK_PX, Bot
from .hud import BUFF_THR, buff_scores, green_arrows

SIEGE_NAME = "air_siege_mode"


class AirBot(Bot):
    def __init__(self, cfg: dict, view_cb=None):
        super().__init__(cfg, view_cb)
        a = (cfg["controls"].get("air") or {})
        self.air_orbit_key = a.get("orbit_key", "d")
        self.air_flip_s = tuple(a.get("flip_s", [25, 45]))        # cada cuántos segundos se invierte el sentido del giro
        self.air_engage_px = float(a.get("engage_px", 650))       # solo enemigos a menos de esto del centro (a 1920 de ancho)
        self.air_center = tuple(a.get("center", [0.5, 0.42]))     # dónde se deja el cursor sin objetivo (fracción del cuadro)
        self.air_no_damage_s = float(a.get("no_damage_s", 3.5))
        self.air_off_after_kill = bool(a.get("siege_off_after_kill", True))
        self.air_orbit_while_locked = bool(a.get("orbit_while_locked", False))
        self.air_on, self.air_t, self.air_check_t = False, 0.0, 0.0
        self.orbit_sign, self.orbit_flip_t = 1, time.time() + random.uniform(*self.air_flip_s)
        self.air_hp_t, self.air_last_hp = time.time(), None
        self.air_kills = 0
        self.air_enabled = True                                    # la interfaz lo apaga para farmear en tierra

    # ---------- utilidades ----------
    def _orbit_key(self) -> str:
        other = {"d": "a", "a": "d"}[self.air_orbit_key]
        return self.air_orbit_key if self.orbit_sign > 0 else other

    def _orbit(self, on: bool) -> None:
        key = self._orbit_key()
        for k in ("a", "d"):
            if k != key or not on:
                self.ctl.key_up(k)
        if on:
            self.ctl.key_down(key)

    def _sync_air(self, frame, now: float) -> None:
        if now - self.air_check_t < 0.4 or now - self.air_t < 1.2:
            return
        self.air_check_t = now
        sc = buff_scores(frame, [SIEGE_NAME])
        if sc is not None:
            self.air_on = sc[SIEGE_NAME] >= BUFF_THR

    def _toggle_air(self, want: bool) -> None:
        """Air Siege es un interruptor: se pulsa su tecla (buscada por icono en las barras) solo si hace falta."""
        if self.air_on == want or time.time() - self.air_t < 1.0:
            return
        self._orbit(False)
        self.cast([(SIEGE_NAME, 0.8)])
        self.air_t = time.time()
        self.air_on = want                                          # _sync_air lo corrige con el icono de buffs si no se activó
        self.log(f"Air Siege {'ACTIVADO' if want else 'desactivado'}.")

    def _center_screen(self, frame):
        return self.to_screen(self.air_center[0] * frame.shape[1], self.air_center[1] * frame.shape[0], frame)

    # ---------- lógica del modo ----------
    def _mode_step(self, frame, boxes, cur, hp) -> bool:
        if not self.air_enabled:
            return False
        now = time.time()
        self._sync_air(frame, now)
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        arrows = green_arrows(frame, hsv)
        locked = hp is not None or arrows is not None
        h, w = frame.shape[:2]

        if now >= self.orbit_flip_t:                                # invertir el giro: la nave no se aleja siempre hacia el mismo lado
            self.orbit_sign *= -1
            self.orbit_flip_t = now + random.uniform(*self.air_flip_s)
            self.log(f"Órbita: cambio de sentido ({self._orbit_key()}).")

        if locked:
            self.hover_t = None
            if not self.air_on:
                self._toggle_air(True)
                return True
            self.aim.set_target(None)                               # Air Siege ata la mira al fijado
            self._orbit(self.air_orbit_while_locked)
            self.ctl.button_down("left")
            hp_v = hp if hp is not None else (self.air_last_hp if self.air_last_hp is not None else 1.0)
            if self.air_last_hp is None:
                self.air_last_hp, self.air_hp_t = hp_v, now
                self.log(f"Enemigo fijado, vida {hp_v:.0%}. Air Siege disparando.")
            elif hp_v < self.air_last_hp - 0.004 or hp_v > self.air_last_hp + 0.15:
                if hp_v > self.air_last_hp + 0.15 and self.air_last_hp < 0.35:
                    self.air_kills += 1
                    self.kills += 1
                    self.log(f"Enemigo eliminado (total {self.kills}).")
                self.air_last_hp, self.air_hp_t = hp_v, now
            elif now - self.air_hp_t > self.air_no_damage_s:
                self.log(f"Fijado sin daño en {self.air_no_damage_s:.1f} s: suelto con shift.")
                self.ctl.button_up("left")
                self.ctl.tap("shift", 0.08)
                self.avoid = (self.target_c, now + AVOID_S) if self.target_c else None
                self._toggle_air(False)
                self.air_last_hp, self.air_hp_t = None, now
            self.say("vida", f"Air Siege · vida del objetivo {hp_v:.0%}")
            return True

        # sin nada fijado
        if self.air_last_hp is not None:                            # había uno fijado y ya no: murió o se soltó
            if self.air_last_hp < 0.35:
                self.air_kills += 1
                self.kills += 1
                self.log(f"Enemigo eliminado (total {self.kills}).")
            self.air_last_hp = None
        self.ctl.button_up("left")
        if self.air_on and self.air_off_after_kill and not self.hover_t:
            self._toggle_air(False)
            return True
        self._orbit(True)
        self.maintain(frame)                                        # buffs (con la nave orbitando)

        center = self._center_screen(frame)
        cx, cy = self.air_center[0] * w, self.air_center[1] * h
        reach = self.air_engage_px * w / 1920
        avoid = self.avoid if self.avoid and now < self.avoid[1] else None
        cands = [b for b in boxes if math.hypot((b[0] + b[2]) / 2 - cx, (b[1] + b[3]) / 2 - cy) < reach
                 and not (avoid and avoid[0] and math.hypot((b[0] + b[2]) / 2 - avoid[0][0],
                                                            (b[1] + b[3]) / 2 - avoid[0][1]) < 70)]
        if not cands:
            self.hover_t = None
            self.target_c = None
            self.aim.set_target(center)                             # el cursor vuelve cerca del centro y sigue orbitando
            self.say("orbita", "Orbitando: sin enemigos cerca del centro.", 5)
            return True
        b = min(cands, key=lambda b: math.hypot((b[0] + b[2]) / 2 - cx, (b[1] + b[3]) / 2 - cy))
        tx, ty = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        self.target_c = (tx, ty)
        self.aim.set_target(self.to_screen(tx, ty, frame))
        dist = math.hypot(tx - cur[0], ty - cur[1]) if cur is not None else None
        if dist is not None and dist < LOCK_PX:
            self.hover_t = self.hover_t or now
            self._orbit(False)                                      # quieto sobre el objetivo hasta que se fije
            if now - self.hover_t > 0.4 and not self.air_on:
                self._toggle_air(True)                              # Air Siege fija al enemigo bajo la mira
                return True
            if now - self.hover_t > (HOVER_DOUBT_S if b[4] < DOUBT_CONF else HOVER_S) + 1.0:
                self.log("No se fija (¿lejos u obstáculo?): elijo otro enemigo.")
                self.avoid = ((tx, ty), now + AVOID_S)
                self.hover_t = None
                self.target_c = None
                self._toggle_air(False)
            else:
                self.say("fijar", f"Cursor sobre el enemigo (conf {b[4]:.2f}): esperando que se fije.")
        else:
            self.hover_t = None
            self.say("apunto", f"Apunto a enemigo (conf {b[4]:.2f}).", 1.0)
        return True
