"""Interfaz única superpuesta, con tres vistas (Farmear / Fixear / Encantar): elegir tarea, movimiento y duración, Iniciar / Pausar / Cerrar y Grabar tu partida.
Va translúcida en la esquina superior izquierda del juego y NO roba el foco al hacer clic, así el juego sigue al frente. Por eso todo son
botones (un cuadro de texto necesitaría el foco). Con el bot activo se oculta (la mira es el cursor y el panel estorbaría); la tecla de
pausa (".") lo detiene y lo vuelve a mostrar. Al grabar o encantar se encoge a una sola fila."""
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QProcess, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .capture import find_hwnd
from .config import ROOT
from .control import user32
from .overlay_widget import visible_rect

TASKS = [("tierra", "Farmear"), ("aire", "Farmear en vuelo"), ("fijar", "Probar fijado")]
VIEWS = [("farm", "Farmear"), ("fixear", "Fixear"), ("encantar", "Encantar")]     # vistas de la misma interfaz
MOVES = [("quieto", "Quieto"), ("girar", "Solo girar"), ("libre", "Libre")]
MOVE_HELP = {"quieto": "Solo mueve el mouse: no pulsa W/A/S/D.",
             "girar": "Gira con A/D a buscar enemigos; no avanza ni retrocede.",
             "libre": "Gira y además puede avanzar y retroceder (cuidado en tejados y bordes)."}
MINUTES = [0, 15, 30, 60, 90, 120, 180, 240, 300]      # 0 = sin límite
TRIES = [1, 5, 10, 25, 50, 100, 200, 500]
SHUTDOWN_S = 120                                       # cuenta atrás del apagado, para poder cancelarlo
REC_MAX_S, REC_FPS, REC_WAIT_S = 1800, 5, 3            # grabación: tope, cuadros por segundo y espera inicial
REC_STOP = ROOT / "logs" / "control" / "parar_grabacion.flag"
PANEL_BG = (20, 24, 32, 165)
LAB_BG = (24, 28, 38, 240)                             # en Fixear / Encantar el fondo es casi opaco                           # fondo translúcido (RGBA)
PANEL_TOP = 0.18                                       # altura (fracción del juego): justo debajo de la vida y la munición

_STYLE = """
QLabel { color: #e4e9f0; font: 9pt 'Segoe UI'; }
QPushButton { color: white; background: rgba(60, 70, 90, 190); border: 0; border-radius: 6px; padding: 4px 10px; font: bold 9pt 'Segoe UI'; }
QPushButton:hover { background: #3d475b; }
QPushButton:checked { background: #2f6fd0; }
QPushButton#start { background: #1f9d55; } QPushButton#start:hover { background: #27b866; }
QPushButton#pause { background: #c98a12; } QPushButton#pause:hover { background: #e0a020; }
QPushButton#close { background: #b3362f; } QPushButton#close:hover { background: #cf463e; }
QPushButton#rec { background: #7a3fc4; } QPushButton#rec:hover { background: #9150e0; }
QPushButton:disabled, QPushButton#start:disabled, QPushButton#pause:disabled, QPushButton#rec:disabled {
    background: rgba(68, 75, 88, 150); color: #9aa3b2; }
"""


def apply_options(bot, task: str, move: str, use_siege: bool = True) -> None:
    """Pasa la tarea y el movimiento elegidos al bot. Se escribe también en cfg porque _reset() lo relee al activarse."""
    c = bot.cfg["controls"]
    c["allow_move"] = bot.allow_move = move == "libre"
    c["turn_scan"] = bot.turn_scan = move != "quieto"
    bot.air_enabled = task == "aire"
    bot.test_lock = task == "fijar"
    c["use_siege"] = bot.use_siege = use_siege and task != "fijar"


def move_from_config(controls: dict) -> str:
    if controls.get("allow_move", True):
        return "libre"
    return "girar" if controls.get("turn_scan", False) else "quieto"


class _NoFarm:
    """Lo que el panel necesita mientras no se ha pedido farmear: ni modelo, ni captura, ni capa sobre el juego."""
    msg, panel_rect = "", None

    def __init__(self, cfg: dict):
        self.cfg, self.toggle = cfg, SimpleNamespace(running=False)

    def log(self, msg: str) -> None:
        print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)

    def shutdown(self) -> None:
        pass


class ControlPanel(QWidget):
    def __init__(self, cfg: dict, make_farm, quit_cb, task: str = "tierra", move: str | None = None, view: str = "fixear"):
        """make_farm() -> (capa, crear_bot): solo se llama al elegir «Farmear»; crear_bot() tarda y corre en otro hilo."""
        super().__init__()
        self.cfg, self.quit_cb, self.make_farm = cfg, quit_cb, make_farm
        self.bot, self.overlay = _NoFarm(cfg), None
        self.loading, self._loaded = False, None           # el bot se crea en segundo plano (_load_bot)
        self.task, self.move_mode = task, move or move_from_config(cfg["controls"])
        self.use_siege = cfg["controls"].get("use_siege", True)
        self.metas = list((cfg.get("encantar") or {}).get("metas") or {})
        self.meta_i, self.tries_i, self.min_i = 0, 0, 0
        self.left_s, self.last_tick = 0.0, time.time()
        self.view = "farm"
        self.pages: dict = {}                              # vistas Fixear / Encantar, creadas al abrirlas
        self.recorder: subprocess.Popen | None = None
        self.rec_t0 = 0.0
        self.shutting_down = False
        self._compact = None

        self.setObjectName("panel")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setStyleSheet(_STYLE)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(4)

        self.row_view, self.view_buttons = self._choice_row("Vista", VIEWS, self.view, self.set_view)
        lay.addWidget(self.row_view)
        self.lab_box = QWidget()                           # aquí viven las páginas Fixear / Encantar
        QVBoxLayout(self.lab_box).setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.lab_box)
        self.lab_box.hide()

        top = QHBoxLayout()
        self.b_start = self._button("▶ Iniciar", self.on_start, "start")
        self.b_pause = self._button("⏸ Pausar", self.on_pause, "pause")
        self.b_close = self._button("✕ Cerrar", self.on_close, "close")
        self.b_rec = self._button("● Grabar", self.on_record, "rec")
        self.info = QLabel("")
        for w in (self.b_start, self.b_pause, self.b_rec, self.b_close, self.info):
            top.addWidget(w)
        lay.addLayout(top)

        self.row_task, self.task_buttons = self._choice_row("Tarea", TASKS, self.task, self.set_task)
        self.row_move, _ = self._choice_row("Movimiento", MOVES, self.move_mode, self.set_move)
        self.move_help = QLabel("")
        self.row_time = self._row("Duración")
        self.b_less = self._button("−", lambda: self.step_minutes(-1))
        self.l_time = QLabel("")
        self.l_time.setMinimumWidth(80)
        self.l_time.setAlignment(Qt.AlignCenter)
        self.b_more = self._button("+", lambda: self.step_minutes(1))
        self.b_off = self._button("Apagar PC al terminar", lambda: None)
        self.b_off.setCheckable(True)
        for w in (self.b_less, self.l_time, self.b_more, self.b_off):
            self.row_time.layout().addWidget(w)
        self.row_time.layout().addStretch()

        self.row_enchant = self._row("Meta")
        self.b_meta = self._button("", self.next_meta)
        self.l_tries = QLabel("")
        self.l_tries.setMinimumWidth(80)
        self.l_tries.setAlignment(Qt.AlignCenter)
        for w in (self.b_meta, self._button("−", lambda: self.step_tries(-1)), self.l_tries,
                  self._button("+", lambda: self.step_tries(1))):
            self.row_enchant.layout().addWidget(w)
        self.row_enchant.layout().addStretch()

        self.b_cancel_off = self._button("Cancelar apagado de la PC", self.cancel_shutdown, "close")
        for w in (self.row_task, self.row_move, self.move_help, self.row_time, self.row_enchant, self.b_cancel_off):
            lay.addWidget(w)

        self.apply()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(100)
        if view == "farm":
            self._farm(True)
        else:
            self.set_view(view)

    def paintEvent(self, _) -> None:
        p = QPainter(self)                                # a mano: la hoja de estilos no pinta una ventana translúcida
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(*(PANEL_BG if self.view == "farm" else LAB_BG)))
        p.drawRoundedRect(self.rect(), 10, 10)

    # ---- construcción ----
    def _button(self, text: str, slot, name: str = "") -> QPushButton:
        b = QPushButton(text)
        b.setObjectName(name)
        b.setFocusPolicy(Qt.NoFocus)                      # el clic no activa el panel: el foco sigue en el juego
        b.clicked.connect(lambda _=False: slot())
        return b

    def _row(self, title: str) -> QWidget:
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        label = QLabel(title)
        label.setFixedWidth(72)
        h.addWidget(label)
        return row

    def _choice_row(self, title: str, options, current: str, slot):
        row = self._row(title)
        group = QButtonGroup(row)
        buttons = {}
        for key, text in options:
            b = self._button(text, lambda k=key: slot(k))
            b.setCheckable(True)
            b.setChecked(key == current)
            group.addButton(b)
            row.layout().addWidget(b)
            buttons[key] = b
        row.layout().addStretch()
        return row, buttons

    # ---- opciones ----
    def set_task(self, task: str) -> None:
        self.task = task
        self.apply()

    def set_move(self, move: str) -> None:
        self.move_mode = move
        self.apply()

    def step_minutes(self, d: int) -> None:
        self.min_i = min(max(self.min_i + d, 0), len(MINUTES) - 1)
        self.apply()

    def step_tries(self, d: int) -> None:
        self.tries_i = min(max(self.tries_i + d, 0), len(TRIES) - 1)
        self.apply()

    def next_meta(self) -> None:
        self.meta_i = (self.meta_i + 1) % max(len(self.metas), 1)
        self.apply()

    def apply(self) -> None:
        """Refresca los textos y pasa las opciones al bot. Cambiar la duración reinicia la cuenta."""
        apply_options(self.bot, self.task, self.move_mode, self.use_siege)
        minutes = MINUTES[self.min_i]
        self.left_s = minutes * 60.0
        self.l_time.setText(f"{minutes} min" if minutes else "Sin límite")
        self.b_off.setEnabled(bool(minutes))
        if not minutes:
            self.b_off.setChecked(False)
        self.b_meta.setText(self.metas[self.meta_i] if self.metas else "(sin metas)")
        n = TRIES[self.tries_i]
        self.l_tries.setText(f"{n} intento{'s' if n > 1 else ''}")
        self.move_help.setText(MOVE_HELP[self.move_mode] if self.task == "tierra" else "")
        self._compact = None                              # recalcular qué filas se ven

    # ---- vistas ----
    def _farm(self, on: bool) -> None:
        """Enciende o apaga el rastreo (captura, detector y capa de cajas y mira). Se crea la primera vez que se pide."""
        if on and self.overlay is None:
            self.overlay, create_bot = self.make_farm()
            self._load_bot(create_bot)
        elif on and isinstance(self.bot, _NoFarm) and not self.loading:    # la carga anterior falló: reintentar
            self._load_bot(self.make_farm()[1])
        if self.overlay is not None:
            self.bot.idle = not on
            self.overlay.set_enabled(on)

    def _load_bot(self, create_bot) -> None:
        """Cargar el modelo tarda varios segundos: en el hilo de la interfaz Windows la daba por colgada."""
        self.loading = True
        self.bot.msg = "Iniciando…"                        # --auto / --start esperan a que cambie

        def work() -> None:
            try:
                self._loaded = create_bot()
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                self._loaded = e

        threading.Thread(target=work, daemon=True, name="cargar").start()

    def _finish_loading(self) -> None:
        """Recoge (ya en el hilo de la interfaz) el bot que se creó en segundo plano."""
        result, self._loaded, self.loading = self._loaded, None, False
        if isinstance(result, Exception):
            self.bot.msg = ""
            self.bot.log(f"[PANEL] No se pudo preparar el farmeo: {result}")
            self.info.setText("Error al cargar (ver logs)")
            return
        self.bot = result
        self.bot.idle = self.view != "farm"
        self.info.setText("")
        self.apply()

    def _page(self, key: str):
        """Crea (la primera vez) la página Fixear o Encantar y la deja dentro de la interfaz, ya no como ventana."""
        if key not in self.pages:
            sys.path.insert(0, str(ROOT / "scripts"))
            if key == "fixear":
                from encantar_ui import EnchantWindow as Page
            else:
                from mejorar_ui import MejoraWindow as Page
            page = Page()
            page.setWindowFlags(Qt.Widget)
            page.hide()
            self.lab_box.layout().addWidget(page)
            self.pages[key] = page
        return self.pages[key]

    def set_view(self, view: str) -> None:
        if view != self.view:
            if self.enchanting() or self.recording():
                self.bot.log("[PANEL] Termina primero lo que está en marcha: los dos mueven el mouse.")
            else:
                self.bot.toggle.running = False
                if view != "farm":
                    for page in self.pages.values():
                        page.setVisible(False)
                    self._page(view).show()
                self.view = view
                self._farm(view == "farm")
                lab = view != "farm"
                flags = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                self.setWindowFlags(flags if lab else flags | Qt.WindowDoesNotAcceptFocus)   # los campos de texto necesitan el foco
                self.setAttribute(Qt.WA_ShowWithoutActivating, not lab)
                self.apply()
        self.view_buttons[self.view].setChecked(True)

    # ---- acciones ----
    def enchanting(self) -> bool:
        return any(p.proc.state() != QProcess.NotRunning for p in self.pages.values())

    def on_start(self) -> None:
        if self.loading:
            return
        if self.enchanting():
            self.bot.log("[PANEL] Hay un encantado en marcha: los dos mueven el mouse.")
            return
        if MINUTES[self.min_i] and self.left_s <= 0:      # la sesión anterior se completó: empezar otra
            self.left_s = MINUTES[self.min_i] * 60.0
        self.bot.toggle.running = True
        self.bot.log(f"[PANEL] Bot INICIADO ({self.task}, {self.move_mode}, {self.l_time.text()})")

    def on_pause(self) -> None:
        if self.enchanting():
            self.stop_enchant()
            self.bot.log("[PANEL] Encantador detenido")
        self.stop_record()
        self.bot.toggle.running = False
        self.bot.log("[PANEL] Bot DETENIDO")

    def on_close(self) -> None:
        self.close_pages()
        self.stop_record()
        self.bot.log("[PANEL] Cerrando el programa.")
        self.quit_cb()

    def close_pages(self) -> None:
        """Guarda lo elegido en Fixear / Encantar y detiene lo que estén haciendo."""
        for page in self.pages.values():
            page.save()
        self.stop_enchant()

    def _script(self, name: str, *args: str) -> subprocess.Popen:
        return subprocess.Popen(
            [sys.executable, "-X", "utf8", "-u", "-W", "ignore", str(ROOT / "scripts" / name), *args],
            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")

    def _pump(self, proc: subprocess.Popen, tag: str) -> None:
        for line in proc.stdout:
            if line.strip():
                self.bot.log(f"[{tag}] {line.rstrip()}")
                self.bot.msg = line.strip()[:60]
        self.bot.log(f"[{tag}] Terminado (código {proc.wait()}).")

    def stop_enchant(self) -> None:
        for page in self.pages.values():
            if page.proc.state() != QProcess.NotRunning:
                page.proc.kill()
                page.proc.waitForFinished(2000)

    # ---- grabar tu partida ----
    def recording(self) -> bool:
        return self.recorder is not None and self.recorder.poll() is None

    def on_record(self) -> None:
        """Empieza a grabar lo que haces tú; el mismo botón termina. El bot queda detenido mientras tanto."""
        if self.recording():
            self.stop_record()
            return
        if not find_hwnd(self.cfg["capture"]):
            self.bot.log("[GRABAR] No encuentro la ventana del juego.")
            return
        self.bot.toggle.running = False
        REC_STOP.parent.mkdir(parents=True, exist_ok=True)
        REC_STOP.unlink(missing_ok=True)
        self.recorder = self._script("capturar.py", str(REC_MAX_S), str(REC_FPS), str(REC_WAIT_S),
                                     "--parar-si", str(REC_STOP))
        self.rec_t0 = time.time() + REC_WAIT_S
        threading.Thread(target=self._follow_record, args=(self.recorder,), daemon=True, name="grabar").start()

    def stop_record(self) -> None:
        if self.recording():
            REC_STOP.write_text("1", encoding="utf-8")    # el grabador cierra sus archivos y sale solo

    def _follow_record(self, proc: subprocess.Popen) -> None:
        self._pump(proc, "GRABAR")
        analysis = self._script("analizar_vuelo.py")       # resumen de la grabación recién hecha
        self._pump(analysis, "ANÁLISIS")

    # ---- duración y apagado ----
    def count_time(self, now: float) -> None:
        """Descuenta solo el tiempo con el bot activo; al llegar a cero lo detiene y, si se pidió, apaga la PC."""
        dt, self.last_tick = now - self.last_tick, now
        if not self.bot.toggle.running or not MINUTES[self.min_i]:
            return
        self.left_s -= dt
        if self.left_s > 0:
            return
        self.left_s = 0.0
        self.bot.toggle.running = False
        self.bot.log(f"[PANEL] Tiempo cumplido ({MINUTES[self.min_i]} min): bot detenido.")
        if self.b_off.isChecked():
            self.shutdown_pc()

    def shutdown_pc(self) -> None:
        self.shutting_down = True
        self._compact = None
        self.bot.log(f"[PANEL] La PC se apaga en {SHUTDOWN_S} s.")
        subprocess.run(["shutdown", "/s", "/t", str(SHUTDOWN_S), "/c", "AeroStealth: sesión completada."])

    def cancel_shutdown(self) -> None:
        subprocess.run(["shutdown", "/a"])
        self.shutting_down = False
        self._compact = None
        self.bot.log("[PANEL] Apagado cancelado.")

    # ---- seguimiento de la ventana del juego ----
    def _layout_for(self, busy: bool) -> None:
        key = (busy, self.view)
        if key == self._compact:
            return
        self._compact = key
        farm = self.view == "farm"
        calm = farm and not busy
        self.row_view.setVisible(not busy)
        for w in (self.b_start, self.b_pause, self.b_rec, self.info):
            w.setVisible(farm)
        self.row_task.setVisible(calm)
        self.row_move.setVisible(calm and self.task == "tierra")
        self.move_help.setVisible(calm and bool(self.move_help.text()))
        self.row_time.setVisible(calm)
        self.row_enchant.setVisible(False)                # las metas fijas de config.yaml ya no se usan
        self.lab_box.setVisible(not farm)
        self.b_cancel_off.setVisible(self.shutting_down)
        self.layout().activate()
        if farm:
            self.setMinimumHeight(0)
            self.setMaximumHeight(16777215)
            self.adjustSize()
        else:                                             # nunca más alto que la pantalla (con escala de Windows caben menos px)
            self.setFixedHeight(self.screen().availableGeometry().height())
        self.update()
        if not self.isVisible():
            self.show()                                   # cambiar los flags de la ventana la oculta

    def tick(self) -> None:
        if self._loaded is not None:
            self._finish_loading()
        self.count_time(time.time())
        recording = self.recording()
        if self.enchanting() or recording or self.view != "farm":
            self.bot.toggle.running = False               # la tecla "." no arranca el bot mientras se encanta, graba o se está en Fixear / Encantar
        running = self.bot.toggle.running
        busy = running or recording
        for b in self.view_buttons.values():
            b.setEnabled(not (self.enchanting() or recording))
        self.b_rec.setText("■ Terminar grabación" if recording else "● Grabar")
        self.b_rec.setEnabled(recording or not busy)
        self._layout_for(busy)
        self.b_start.setEnabled(not busy and not isinstance(self.bot, _NoFarm))
        self.b_pause.setEnabled(busy)
        total = MINUTES[self.min_i] * 60
        timed = 0 < self.left_s < total       # sesión a medias (en pausa)
        text = f"quedan {int(self.left_s // 60)}:{int(self.left_s % 60):02d}" if timed else ""
        if recording:
            t = time.time() - self.rec_t0
            text = f"empieza en {-t:.0f} s" if t < 0 else f"grabando {int(t // 60)}:{int(t % 60):02d}"
        elif self.loading:
            text = "Cargando…"
        elif isinstance(self.bot, _NoFarm) and self.overlay is not None:
            text = "Error al cargar (ver logs)"
        if text != self.info.text():
            self.info.setText(text)
            self.adjustSize()

        hwnd = find_hwnd(self.cfg["capture"])
        if running or (hwnd and user32.IsIconic(hwnd)):   # bot activo: fuera de la pantalla, para no tapar a la mira
            self.hide()
            self.bot.panel_rect = None
            return
        dpr = self.screen().devicePixelRatio()
        if hwnd:                                          # esquina superior izquierda del juego
            x, y, _, h = visible_rect(hwnd)
            if self.view == "farm":
                self.move(round((x + 8) / dpr), round((y + h * PANEL_TOP) / dpr))
            else:                                         # Fixear / Encantar: pegado a la esquina, como la antigua ventana
                self.move(round(x / dpr), round(y / dpr))
        else:                                             # juego cerrado: esquina superior izquierda de la pantalla
            g = self.screen().availableGeometry()
            self.move(g.left() + 8, g.top() + 8)
        if not self.isVisible():
            self.show()
        g = self.geometry()
        self.bot.panel_rect = (g.x() * dpr, g.y() * dpr, (g.x() + g.width()) * dpr, (g.y() + g.height()) * dpr)
