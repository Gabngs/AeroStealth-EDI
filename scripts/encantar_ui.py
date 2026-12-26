"""Interfaz del encantador (envuelve scripts/encantar.py), con el Laboratorio abierto. Es la vista «Fixear» del panel.
Va arriba a la izquierda para no tapar el inventario ni los tooltips (el bot lee la pantalla)."""
import ctypes
import itertools
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:  # noqa: BLE001
    pass

from PySide6.QtCore import QProcess, Qt, Signal  # noqa: E402
from PySide6.QtWidgets import (QCheckBox, QComboBox, QCompleter, QFormLayout, QHBoxLayout, QLabel,  # noqa: E402
                               QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from src import catalogo  # noqa: E402
from src.capture import find_hwnd  # noqa: E402
from src.config import ROOT, load_config  # noqa: E402
sys.path.insert(0, str(ROOT / "scripts"))
from encantar import keep_card, load_selection, save_selection, use_card  # noqa: E402

CARDS = (("rem_prefix", "Quitar prefijo"), ("rem_suffix", "Quitar sufijo"),
         ("gamble_prefix", "Gamble prefijo"), ("gamble_suffix", "Gamble sufijo"))


def _name_box(text: str) -> QComboBox:
    """Lista que se filtra al escribir y que también acepta nombres que no estén."""
    box = QComboBox()
    box.setEditable(True)
    box.setInsertPolicy(QComboBox.NoInsert)
    box.completer().setFilterMode(Qt.MatchContains)
    box.completer().setCompletionMode(QCompleter.PopupCompletion)
    box.setCurrentText(text)
    return box


class EnchantWindow(QWidget):
    catalog_ready = Signal(str, object)
    def __init__(self):
        super().__init__()
        self.cfg = load_config()
        self.sel = load_selection()
        self.setWindowTitle("Encantador")
        self.setWindowFlags(Qt.Window | Qt.WindowStaysOnTopHint)

        self.weapon = QLabel()
        self.weapon.setWordWrap(True)
        self.b_weapon = QPushButton("Fijar arma o armadura")
        self.b_weapon.clicked.connect(lambda: self.capture("weapon"))
        goal = self.sel.get("goal") or {}
        self.items = {}
        self.kind = QComboBox()
        self.kind.addItems(list(catalogo.TIPOS))
        self.kind.setCurrentText(goal.get("kind", "Arma primaria"))
        self.prefix = _name_box(goal.get("prefix", ""))
        self.suffix = _name_box(goal.get("suffix", ""))
        alt = goal.get("alt") or {}                # «o también»: otro nombre que igualmente vale
        self.alts = {"prefijo": _name_box(alt.get("prefijo", "")), "sufijo": _name_box(alt.get("sufijo", ""))}
        for box in self.alts.values():
            box.lineEdit().setPlaceholderText("(opcional) otro que también vale")
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.picks = {part: set(v) for part, v in (goal.get("bonos") or {}).items()}
        self.bonus_rows = {slot: QVBoxLayout() for slot in ("prefijo", "prefijo2", "sufijo", "sufijo2")}
        self.shown = {}
        self.tries = QSpinBox()
        self.tries.setRange(0, 10000)
        self.tries.setSpecialValueText("Hasta encontrarlo")
        self.tries.setValue(goal.get("limit", 0))
        self.names_by_kind = dict(goal.get("por_tipo") or {})
        self.last_kind = self.kind.currentText()
        form = QFormLayout()
        for label, widget in (("Tipo", self.kind), ("Prefijo", self.prefix), ("", self.bonus_rows["prefijo"]), ("o también", self.alts["prefijo"]), ("", self.bonus_rows["prefijo2"]), ("Sufijo", self.suffix), ("", self.bonus_rows["sufijo"]), ("o también", self.alts["sufijo"]), ("", self.bonus_rows["sufijo2"]), ("Máx. intentos", self.tries)):
            form.addRow(label, widget) if label else form.addRow(widget)      # los bonos usan todo el ancho
        self.cards_panel = QWidget()
        cards = QFormLayout(self.cards_panel)
        cards.setContentsMargins(0, 0, 0, 0)
        self.cards, self.card_buttons = {}, []
        self.card_dir = ROOT / self.cfg["encantar"]["templates"]
        for key, label in CARDS:
            title = (self.sel.get("cards") or {}).get(key, "")
            keep_card(self.sel, key, title, self.card_dir)          # la que ya estaba fijada entra en la biblioteca
            field = QComboBox()                                     # las cartas fijadas: se elige cuál usar
            field.addItems(self.sel.get("library", {}).get(key, []))
            field.setCurrentText(title)
            field.setMinimumWidth(230)
            button = QPushButton("Fijar")
            button.clicked.connect(lambda _=False, k=key: self.capture(k))
            row = QHBoxLayout()
            row.addWidget(field)
            row.addWidget(button)
            cards.addRow(label, row)
            self.cards[key] = field
            self.card_buttons.append(button)
        self.b_cards = QPushButton()
        self.b_cards.setCheckable(True)
        self.b_cards.toggled.connect(self.show_cards)
        self.b_cards.setChecked(not all(f.currentText() for f in self.cards.values()))
        self.show_cards(self.b_cards.isChecked())
        self.b_discard = QPushButton("No trae el bono: seguir")
        self.b_discard.clicked.connect(lambda: self.start(discard=True))
        self.b_discard.setVisible(False)
        self.b_probe = QPushButton("Probar sin gastar (no pulsa ✓)")
        self.b_probe.clicked.connect(lambda: self.start(probe=True))
        self.only = {"prefijo": QCheckBox("Solo prefijo (no toco el sufijo)"), "sufijo": QCheckBox("Solo sufijo (no toco el prefijo)")}
        for part, box in self.only.items():
            box.setChecked(goal.get("solo") == part)
            box.toggled.connect(lambda on, p=part: self.set_only(p, on))
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.show_weapon()

        self.b_start, self.b_stop = QPushButton("▶ Iniciar"), QPushButton("■ Detener")
        self.b_start.clicked.connect(self.start)
        self.b_stop.clicked.connect(self.stop)
        self.b_stop.setEnabled(False)
        buttons = QHBoxLayout()
        buttons.addWidget(self.b_start)
        buttons.addWidget(self.b_stop)

        note = QLabel("«Fijar»: pulsa y deja el mouse 5 s sobre el objeto del inventario.\n"
                      "Cada intento gasta cartas. Parada: botón lateral del mouse.")
        note.setWordWrap(True)
        self.out = QPlainTextEdit()
        self.out.setReadOnly(True)
        self.out.setFixedHeight(110)

        lay = QVBoxLayout(self)
        lay.addWidget(self.weapon)
        lay.addWidget(self.b_weapon)
        options = QWidget()                      # con alternativas y bonos no cabe en la pantalla: esta zona hace scroll
        inner = QVBoxLayout(options)
        inner.setContentsMargins(0, 0, 4, 0)
        inner.addLayout(form)
        inner.addWidget(self.only["prefijo"])
        inner.addWidget(self.only["sufijo"])
        inner.addStretch()
        self.opts_area = QScrollArea()
        self.opts_area.setWidgetResizable(True)
        self.opts_area.setFrameShape(QScrollArea.NoFrame)
        self.opts_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.opts_area.setWidget(options)
        self.opts_area.setMinimumHeight(120)     # ocupa lo que sobre: en una pantalla baja, el registro se sigue viendo
        lay.addWidget(self.opts_area, 1)
        lay.addWidget(self.info)                 # el resumen de la meta, siempre a la vista
        lay.addWidget(self.b_cards)
        lay.addWidget(self.cards_panel)
        lay.addWidget(note)
        lay.addWidget(self.status)
        lay.addWidget(self.b_probe)
        lay.addLayout(buttons)
        lay.addWidget(self.b_discard)
        lay.addWidget(self.out)

        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self.read_output)
        self.proc.finished.connect(self.finished)

        self.catalog_ready.connect(self.set_catalog)
        self.kind.currentTextChanged.connect(self.change_kind)
        self.prefix.currentTextChanged.connect(self.show_info)
        self.suffix.currentTextChanged.connect(self.show_info)
        for box in self.alts.values():
            box.currentTextChanged.connect(self.show_info)
        for key, field in self.cards.items():
            field.currentTextChanged.connect(lambda title, k=key: self.choose_card(k, title))
        self.load_catalog()
        self.apply_only()
        self.validate()
        self.setFixedWidth(430)                  # más ancha tapa el inventario y el bot no lo ve
        self.resize(430, 820)
        self.move(0, 0)

    def show_cards(self, visible: bool) -> None:
        self.cards_panel.setVisible(visible)
        self.b_cards.setText(("▼" if visible else "▶") + " Cartas")

    def change_kind(self, kind: str) -> None:
        """Cada tipo recuerda sus nombres: un fix de arma no se queda puesto en la armadura."""
        boxes = (self.prefix, self.suffix, *self.alts.values())
        self.names_by_kind[self.last_kind] = [box.currentText() for box in boxes]
        self.last_kind = kind
        saved = self.names_by_kind.get(kind, [])
        for box, text in zip(boxes, [*saved, "", "", "", ""]):
            box.blockSignals(True)
            box.setCurrentText(text)
            box.blockSignals(False)
        self.picks, self.shown = {}, {}
        for layout in self.bonus_rows.values():
            self.clear_layout(layout)
        self.load_catalog()
        self.validate()

    @staticmethod
    def clear_layout(layout) -> None:
        while layout.count():
            layout.takeAt(0).widget().deleteLater()

    def problems(self) -> list[str]:
        """Lo que impide empezar sin arriesgar cartas."""
        out = []
        weapon, kind = self.sel.get("weapon"), self.kind.currentText()
        if not weapon:
            out.append("Fija el arma o armadura.")
        elif (weapon.get("kind", "arma") == "armadura") != (kind == "Armadura"):
            out.append(f"El objeto fijado es {weapon.get('kind', 'arma')} y el tipo elegido es «{kind}».")
        names = self.names()
        if not any(names.values()):
            out.append("Elige un prefijo o un sufijo.")
        items, arma = self.current_items()
        for slot, name in self.slot_names().items():
            part = slot.rstrip("2")
            if items and name and catalogo.find(items, part, arma, name) is None:
                out.append(f"«{name}» no existe como {part} de {kind.lower()}: elígelo de la lista.")
        for key, label in CARDS:
            side = "prefijo" if key.endswith("prefix") else "sufijo"
            if names[side] and not self.cards[key].currentText():
                out.append(f"Falta la carta «{label}».")
        return out

    def validate(self, *_) -> None:
        problems = self.problems()
        self.status.setText("\n".join(f"⚠ {p}" for p in problems) if problems else "✔ Listo para empezar.")
        ready = not problems and self.proc.state() == QProcess.NotRunning
        self.b_start.setEnabled(ready)
        self.b_probe.setEnabled(ready)

    def load_catalog(self, *_) -> None:
        tipo = catalogo.TIPOS[self.kind.currentText()][0]
        if tipo in self.items:
            self.fill_names()
            return
        self.info.setText("Cargando lista de fixes…")

        def work() -> None:
            try:
                self.catalog_ready.emit(tipo, catalogo.load(tipo))
            except Exception as e:  # noqa: BLE001  (sin red: se escribe a mano)
                self.catalog_ready.emit(tipo, str(e))

        threading.Thread(target=work, daemon=True).start()

    def set_catalog(self, tipo: str, items) -> None:
        if isinstance(items, str):
            self.info.setText(f"Sin lista de fixes ({items}). Escribe los nombres.")
            return
        self.items[tipo] = items
        self.fill_names()

    def current_items(self) -> tuple[list, str | None]:
        tipo, arma = catalogo.TIPOS[self.kind.currentText()]
        return self.items.get(tipo, []), arma

    def fill_names(self, *_) -> None:
        items, arma = self.current_items()
        for box, part, empty in ((self.prefix, "prefijo", []), (self.suffix, "sufijo", []),
                                 (self.alts["prefijo"], "prefijo", [""]), (self.alts["sufijo"], "sufijo", [""])):
            text = box.currentText()
            box.blockSignals(True)
            box.clear()
            box.addItems(empty + catalogo.names(items, part, arma))     # la alternativa se puede dejar en blanco
            box.setCurrentText(text)
            box.blockSignals(False)
        self.show_info()

    def solo(self) -> str | None:
        return next((p for p, b in self.only.items() if b.isChecked()), None)

    def set_only(self, part: str, on: bool) -> None:
        if on:
            for p, b in self.only.items():
                if p != part:
                    b.blockSignals(True)
                    b.setChecked(False)
                    b.blockSignals(False)
        self.apply_only()
        self.show_info()

    def apply_only(self) -> None:
        """Con «solo X», el otro lado se deshabilita: no se pide su nombre ni sus cartas y el script no puede tocarlo."""
        solo = self.solo()
        for box, part in ((self.prefix, "prefijo"), (self.alts["prefijo"], "prefijo"),
                          (self.suffix, "sufijo"), (self.alts["sufijo"], "sufijo")):
            box.setEnabled(solo in (None, part))

    def slot_names(self) -> dict:
        """Nombre escrito en cada hueco: «prefijo» / «sufijo» y sus alternativas «…2»."""
        solo = self.solo()
        boxes = {"prefijo": self.prefix, "prefijo2": self.alts["prefijo"],
                 "sufijo": self.suffix, "sufijo2": self.alts["sufijo"]}
        return {slot: box.currentText().strip() if solo in (None, slot.rstrip("2")) else "" for slot, box in boxes.items()}

    def options(self, part: str) -> list[str]:
        """Huecos con nombre de esa parte: cualquiera de ellos vale (solo puede salir uno)."""
        names = self.slot_names()
        return [s for s in (part, part + "2") if names[s]] or [part]

    def chosen(self) -> list[tuple[str, str]]:
        """Todas las combinaciones prefijo+sufijo que se dan por buenas."""
        return list(itertools.product(self.options("prefijo"), self.options("sufijo")))

    def names(self, combo: tuple | None = None) -> dict:
        names = self.slot_names()
        return {slot.rstrip("2"): names[slot] for slot in combo or self.chosen()[0]}

    def stat_goal(self, only: str | None = None, combo: tuple | None = None) -> dict:
        """Números que deben leerse con los bonos marcados (only: lo de una sola parte)."""
        items, arma = self.current_items()
        names = self.slot_names()
        return catalogo.goal_stats(items, arma, {slot.rstrip("2"): (names[slot], self.picks.get(slot, set()))
                                                 for slot in combo or self.chosen()[0] if only in (None, slot.rstrip("2"))})

    def build_bonus(self, slot: str, name: str) -> None:
        """Casillas con los bonos que trae ese fix según la API."""
        items, arma = self.current_items()
        item = catalogo.find(items, slot.rstrip("2"), arma, name)
        part = slot                                              # cada hueco tiene sus propias casillas
        key = (self.kind.currentText(), name.lower())
        if self.shown.get(part) == key:
            return
        previous = self.shown.get(part)
        self.shown[part] = key
        layout = self.bonus_rows[part]
        self.clear_layout(layout)
        if item is None:
            layout.addWidget(QLabel("no está en la lista" if name else ""))
            return
        base = QLabel(catalogo.fmt(item["stats"]))
        base.setWordWrap(True)
        layout.addWidget(base)
        usable = {b["bono"] for b in item["bonos"] if catalogo.checkable(b)}
        if previous or part not in self.picks:                      # fix nuevo: marco el bono 1 si lo puedo leer
            self.picks[part] = usable & {1}
        self.picks[part] &= {b["bono"] for b in item["bonos"]}
        for b in item["bonos"]:
            number = b["bono"]
            box = QCheckBox(f"bono {number}: " + catalogo.fmt(b["stats"]))
            box.setChecked(number in self.picks[part])
            if number not in usable:
                box.setToolTip("No sé leer este bono: me detengo cuando salgan los nombres y lo miras tú")
                box.setText(box.text() + " · revisas tú")
            box.toggled.connect(lambda on, p=part, n=number: self.pick(p, n, on))
            layout.addWidget(box)

    def manual_parts(self, combo: tuple | None = None) -> list[str]:
        """Partes con un bono marcado que no sé leer: ahí decide el usuario."""
        items, arma = self.current_items()
        names, out = self.slot_names(), []
        for slot in combo or self.chosen()[0]:
            item = catalogo.find(items, slot.rstrip("2"), arma, names[slot])
            if item and any(b["bono"] in self.picks.get(slot, ()) and not catalogo.checkable(b) for b in item["bonos"]):
                out.append(slot.rstrip("2"))
        return out

    def pick(self, part: str, number: int, on: bool) -> None:
        (self.picks[part].add if on else self.picks[part].discard)(number)
        self.show_info()

    def show_info(self, *_) -> None:
        items, _arma = self.current_items()
        if not items:
            self.validate()
            return
        names = self.slot_names()
        for slot, name in names.items():
            self.build_bonus(slot, name)
        sides = []
        for part in ("prefijo", "sufijo"):
            options = []
            for slot in self.options(part):
                if names[slot]:
                    want = ", ".join(f"{k} {v}" for k, v in self.stat_goal(combo=(slot,)).items())
                    options.append(f"«{names[slot]}»" + (f" ({want})" if want else ""))
            if options:
                sides.append(f"{part} " + " o ".join(options))
        manual = (" Al salir, me detengo para que revises los bonos marcados que no leo."
                  if any(self.manual_parts(c) for c in self.chosen()) else "")
        self.info.setText(f"Para terminar: {'; '.join(sides)}.{manual}")
        self.b_discard.setVisible(False)
        self.validate()

    def show_weapon(self) -> None:
        w = self.sel.get("weapon")
        self.weapon.setText(f"Objeto: {w['name']}\nBase: {w['base']} · UID {w['uid']}" if w else "Objeto: sin fijar")

    def save(self) -> None:
        self.sel["cards"] = {k: f.currentText() for k, f in self.cards.items()}
        self.sel["goal"] = {"solo": self.solo(), "kind": self.kind.currentText(), "prefix": self.prefix.currentText().strip(),
                            "suffix": self.suffix.currentText().strip(),
                            "alt": {k: b.currentText().strip() for k, b in self.alts.items()},
                            "bonos": {k: sorted(v) for k, v in self.picks.items()}, "limit": self.tries.value(),
                            "por_tipo": self.names_by_kind}
        save_selection(self.sel)

    def goal_args(self) -> list[str] | None:
        if not any(self.names().values()):
            self.out.appendPlainText("Pon al menos un prefijo o un sufijo.")
            return None
        combos = self.chosen()
        args = self.combo_args(combos[0])
        if self.solo():
            args += ["--solo", self.solo()]
        args += ["--tipo", self.kind.currentText()]
        if len(combos) > 1:
            args += ["--variantes", json.dumps([self.combo_args(c) for c in combos], ensure_ascii=False)]
        return args

    def combo_args(self, combo: tuple) -> list[str]:
        """La meta de una combinación concreta de prefijo y sufijo."""
        args = []
        names = self.names(combo)
        for flag, part in (("--prefijo", "prefijo"), ("--sufijo", "sufijo")):
            if names[part]:
                args += [flag, names[part]]
        total = self.stat_goal(combo=combo)
        if total and not all(names.values()):          # la otra parte es libre: su aporte contamina el total
            for part in ("prefijo", "sufijo"):         # -> se mide lo que AÑADE la parte pedida (arma sin ella vs con ella)
                if names[part]:
                    for key, cond in self.stat_goal(only=part, combo=combo).items():
                        args += [f"--delta-{part}", f"{key}{cond}"]
            total = {}
        for key, cond in total.items():
            args += ["--stat", f"{key}{cond}"]
        if total:                                      # lo que debe traer cada parte por separado
            for part in ("prefijo", "sufijo"):
                for key, cond in self.stat_goal(only=part, combo=combo).items():
                    args += [f"--parte-{part}", f"{key}{cond}"]
        for part in self.manual_parts(combo):
            args += ["--revisar", part]
        return args

    def run_script(self, args: list[str]) -> None:
        hwnd = find_hwnd(self.cfg["capture"])
        if not hwnd:
            self.out.appendPlainText("No encuentro la ventana del juego.")
            return
        self.save()
        ctypes.windll.user32.SetForegroundWindow(hwnd)      # lo hace la ventana que recibió el clic: Windows lo permite
        self.out.clear()
        self.set_busy(True)
        script = str(ROOT / "scripts" / "encantar.py")
        python = str(Path(sys.executable).with_name("python.exe"))      # la interfaz puede correr con pythonw
        self.proc.start(python, ["-X", "utf8", "-u", "-W", "ignore", script, *args])

    def set_busy(self, busy: bool) -> None:
        for b in (self.b_weapon, *self.card_buttons, self.kind, self.tries, *self.only.values()):
            b.setEnabled(not busy)
        if busy:
            for box in (self.prefix, self.suffix, *self.alts.values()):
                box.setEnabled(False)
        else:
            self.apply_only()
        self.b_start.setEnabled(not busy and not self.problems())
        self.b_probe.setEnabled(self.b_start.isEnabled())
        self.b_stop.setEnabled(busy)

    def start(self, *_, discard: bool = False, probe: bool = False) -> None:
        if self.problems():
            self.validate()
            return
        goal = self.goal_args()
        if goal is None:
            return
        self.b_discard.setVisible(False)
        self.run_script(["--max", str(self.tries.value()), *goal, *(["--descartar"] if discard else []), *(["--probar"] if probe else [])])

    def choose_card(self, key: str, title: str) -> None:
        use_card(key, title, self.card_dir)
        self.save()
        self.validate()

    def capture(self, kind: str) -> None:
        self.run_script(["--capturar", kind])

    def apply_capture(self, payload: dict) -> None:
        kind, data = payload["kind"], payload["data"]
        if not data:
            self.out.appendPlainText("No pude leerlo. Deja el mouse sobre el objeto del inventario (no el equipado) "
                                     "hasta que termine la cuenta.")
            return
        if kind == "weapon":
            self.sel["weapon"] = data
            self.show_weapon()
            if data.get("kind") == "armadura":
                self.kind.setCurrentText("Armadura")
            elif self.kind.currentText() == "Armadura":
                self.kind.setCurrentText("Arma primaria")
        else:
            title, field = data["title"], self.cards[kind]
            keep_card(self.sel, kind, title, self.card_dir)        # el icono recién capturado
            field.blockSignals(True)
            if field.findText(title) < 0:
                field.addItem(title)
            field.setCurrentText(title)
            field.blockSignals(False)
        self.save()
        self.validate()
        self.out.appendPlainText("Fijado.")

    def read_output(self) -> None:
        while self.proc.canReadLine():
            line = bytes(self.proc.readLine()).decode("utf-8", "replace").rstrip()
            (ROOT / "logs").mkdir(exist_ok=True)
            with open(ROOT / "logs" / "encantar.log", "a", encoding="utf-8") as log:
                log.write(f"{time.strftime('%d-%m %H:%M:%S')} {line}" + chr(10))
            if line.startswith("CAPTURA "):
                self.apply_capture(json.loads(line[8:]))
            elif line == "REVISAR":
                self.b_discard.setVisible(True)
            elif line:
                self.out.appendPlainText(line)

    def stop(self) -> None:
        self.proc.kill()
        self.out.appendPlainText("Detenido desde la interfaz.")

    def finished(self, code: int, _status) -> None:
        self.out.appendPlainText(f"— terminado (código {code}) —")
        self.set_busy(False)

    def closeEvent(self, event) -> None:
        self.save()
        if self.proc.state() != QProcess.NotRunning:
            self.proc.kill()
            self.proc.waitForFinished(2000)
        event.accept()
