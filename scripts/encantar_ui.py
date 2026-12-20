"""Interfaz del encantador (envuelve scripts/encantar.py), con el Laboratorio abierto. Pide permisos de administrador sola.
  encantador.bat  (doble clic)  o  py scripts/encantar_ui.py
La ventana va arriba a la izquierda para no tapar el inventario ni los tooltips (el bot lee la pantalla)."""
import ctypes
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
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QCompleter, QFormLayout, QHBoxLayout, QLabel, QLineEdit,  # noqa: E402
                               QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from src import catalogo  # noqa: E402
from src.capture import find_hwnd  # noqa: E402
from src.config import ROOT, load_config  # noqa: E402
sys.path.insert(0, str(ROOT / "scripts"))
from encantar import load_selection, save_selection  # noqa: E402

CARDS = (("rem_prefix", "Quitar prefijo"), ("rem_suffix", "Quitar sufijo"),
         ("gamble_prefix", "Gamble prefijo"), ("gamble_suffix", "Gamble sufijo"))
UPGRADE_CARDS = (("protect", "Protección (Item Protect)"), ("chance", "Enchant Chance"))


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
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.picks = {part: set(v) for part, v in (goal.get("bonos") or {}).items()}
        self.bonus_rows = {part: QVBoxLayout() for part in ("prefijo", "sufijo")}
        self.shown = {}
        self.tries = QSpinBox()
        self.tries.setRange(0, 10000)
        self.tries.setSpecialValueText("Hasta encontrarlo")
        self.tries.setValue(goal.get("limit", 0))
        self.names_by_kind = dict(goal.get("por_tipo") or {})
        self.last_kind = self.kind.currentText()
        form = QFormLayout()
        for label, widget in (("Tipo", self.kind), ("Prefijo", self.prefix), ("", self.bonus_rows["prefijo"]), ("Sufijo", self.suffix), ("", self.bonus_rows["sufijo"]), ("Máx. intentos", self.tries)):
            form.addRow(label, widget) if label else form.addRow(widget)      # los bonos usan todo el ancho
        self.cards_panel = QWidget()
        cards = QFormLayout(self.cards_panel)
        cards.setContentsMargins(0, 0, 0, 0)
        self.cards, self.card_buttons = {}, []
        for key, label in (*CARDS, *UPGRADE_CARDS):
            field = QLineEdit((self.sel.get("cards") or {}).get(key, ""))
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
        self.b_cards.setChecked(not all(self.cards[k].text().strip() for k, _ in CARDS))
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
        self.target = QSpinBox()
        self.target.setRange(11, 15)
        self.target.setValue(15)
        self.use_chance = QCheckBox("Enchant Chance +15 % (solo de +14 a +15)")
        self.use_chance.toggled.connect(self.validate)
        self.b_up_probe = QPushButton("Probar mejora sin gastar (no pulsa ✓)")
        self.b_up_probe.clicked.connect(lambda: self.upgrade(probe=True))
        self.b_up = QPushButton("⬆ Subir de nivel (con protección; si falla, repite)")
        self.b_up.clicked.connect(lambda: self.upgrade())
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

        lay = QVBoxLayout(self)
        lay.addWidget(self.weapon)
        lay.addWidget(self.b_weapon)
        lay.addLayout(form)
        lay.addWidget(self.only["prefijo"])
        lay.addWidget(self.only["sufijo"])
        lay.addWidget(self.info)
        lay.addWidget(self.b_cards)
        lay.addWidget(self.cards_panel)
        lay.addWidget(note)
        lay.addWidget(self.status)
        lay.addWidget(self.b_probe)
        lay.addLayout(buttons)
        up_row = QHBoxLayout()
        up_row.addWidget(QLabel("Subir hasta +"))
        up_row.addWidget(self.target)
        up_row.addWidget(self.use_chance)
        lay.addLayout(up_row)
        lay.addWidget(self.b_up_probe)
        lay.addWidget(self.b_up)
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
        for field in self.cards.values():
            field.textChanged.connect(self.validate)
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
        self.names_by_kind[self.last_kind] = [self.prefix.currentText(), self.suffix.currentText()]
        self.last_kind = kind
        for box, text in zip((self.prefix, self.suffix), self.names_by_kind.get(kind, ["", ""])):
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
        for part, name in names.items():
            if items and name and catalogo.find(items, part, arma, name) is None:
                out.append(f"«{name}» no existe como {part} de {kind.lower()}: elígelo de la lista.")
        for key, label in CARDS:
            side = "prefijo" if key.endswith("prefix") else "sufijo"
            if names[side] and not self.cards[key].text().strip():
                out.append(f"Falta la carta «{label}».")
        return out

    def upgrade_problems(self) -> list[str]:
        out = []
        if not self.sel.get("weapon"):
            out.append("Fija el arma.")
        if not self.cards["protect"].text().strip():
            out.append("Fija la carta de protección: sin ella no subo de nivel.")
        if self.use_chance.isChecked() and not self.cards["chance"].text().strip():
            out.append("Fija la carta Enchant Chance o desmarca la casilla.")
        return out

    def upgrade(self, probe: bool = False) -> None:
        problems = self.upgrade_problems()
        if problems:
            self.out.appendPlainText("\n".join(problems))
            return
        self.run_script(["--mejorar", str(self.target.value()), "--max", str(self.tries.value()),
                         *(["--suerte"] if self.use_chance.isChecked() else []), *(["--probar"] if probe else [])])

    def validate(self, *_) -> None:
        problems = self.problems()
        self.status.setText("\n".join(f"⚠ {p}" for p in problems) if problems else "✔ Listo para empezar.")
        ready = not problems and self.proc.state() == QProcess.NotRunning
        self.b_start.setEnabled(ready)
        self.b_probe.setEnabled(ready)
        for b in (self.b_up, self.b_up_probe):
            b.setEnabled(self.proc.state() == QProcess.NotRunning and not self.upgrade_problems())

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
        for box, part in ((self.prefix, "prefijo"), (self.suffix, "sufijo")):
            text = box.currentText()
            box.blockSignals(True)
            box.clear()
            box.addItems(catalogo.names(items, part, arma))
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
        self.prefix.setEnabled(solo != "sufijo")
        self.suffix.setEnabled(solo != "prefijo")

    def names(self) -> dict:
        solo = self.solo()
        return {"prefijo": "" if solo == "sufijo" else self.prefix.currentText().strip(),
                "sufijo": "" if solo == "prefijo" else self.suffix.currentText().strip()}

    def stat_goal(self, only: str | None = None) -> dict:
        """Números que deben leerse con los bonos marcados (only: lo de una sola parte)."""
        items, arma = self.current_items()
        return catalogo.goal_stats(items, arma, {part: (name, self.picks.get(part, set()))
                                                 for part, name in self.names().items() if only in (None, part)})

    def build_bonus(self, part: str, name: str) -> None:
        """Casillas con los bonos que trae ese fix según la API."""
        items, arma = self.current_items()
        item = catalogo.find(items, part, arma, name)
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

    def manual_parts(self) -> list[str]:
        """Partes con un bono marcado que no sé leer: ahí decide el usuario."""
        items, arma = self.current_items()
        out = []
        for part, name in self.names().items():
            item = catalogo.find(items, part, arma, name)
            if item and any(b["bono"] in self.picks.get(part, ()) and not catalogo.checkable(b) for b in item["bonos"]):
                out.append(part)
        return out

    def pick(self, part: str, number: int, on: bool) -> None:
        (self.picks[part].add if on else self.picks[part].discard)(number)
        self.show_info()

    def show_info(self, *_) -> None:
        items, _arma = self.current_items()
        if not items:
            self.validate()
            return
        for part, name in self.names().items():
            self.build_bonus(part, name)
        want = ", ".join(f"{k} {v}" for k, v in self.stat_goal().items())
        manual = " Al salir, me detengo para que revises los bonos marcados que no leo." if self.manual_parts() else ""
        self.info.setText(f"Para terminar: los nombres{' y ' + want if want else ''}.{manual}")
        self.b_discard.setVisible(False)
        self.validate()

    def show_weapon(self) -> None:
        w = self.sel.get("weapon")
        self.weapon.setText(f"Objeto: {w['name']}\nBase: {w['base']} · UID {w['uid']}" if w else "Objeto: sin fijar")

    def save(self) -> None:
        self.sel["cards"] = {k: f.text().strip() for k, f in self.cards.items()}
        self.sel["goal"] = {"solo": self.solo(), "kind": self.kind.currentText(), "prefix": self.prefix.currentText().strip(),
                            "suffix": self.suffix.currentText().strip(),
                            "bonos": {k: sorted(v) for k, v in self.picks.items()}, "limit": self.tries.value(),
                            "por_tipo": self.names_by_kind}
        save_selection(self.sel)

    def goal_args(self) -> list[str] | None:
        args = []
        names = self.names()
        for flag, part in (("--prefijo", "prefijo"), ("--sufijo", "sufijo")):
            if names[part]:
                args += [flag, names[part]]
        if not args:
            self.out.appendPlainText("Pon al menos un prefijo o un sufijo.")
            return None
        if self.solo():
            args += ["--solo", self.solo()]
        total = self.stat_goal()
        args += ["--tipo", self.kind.currentText()]
        if total and not all(names.values()):          # la otra parte es libre: su aporte contamina el total
            for part in ("prefijo", "sufijo"):         # -> se mide lo que AÑADE la parte pedida (arma sin ella vs con ella)
                if names[part]:
                    for key, cond in self.stat_goal(only=part).items():
                        args += [f"--delta-{part}", f"{key}{cond}"]
            total = {}
        for key, cond in total.items():
            args += ["--stat", f"{key}{cond}"]
        if total:                                      # lo que debe traer cada parte por separado
            for part in ("prefijo", "sufijo"):
                for key, cond in self.stat_goal(only=part).items():
                    args += [f"--parte-{part}", f"{key}{cond}"]
        for part in self.manual_parts():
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
            self.prefix.setEnabled(False)
            self.suffix.setEnabled(False)
        else:
            self.apply_only()
        self.b_start.setEnabled(not busy and not self.problems())
        self.b_probe.setEnabled(self.b_start.isEnabled())
        for b in (self.b_up, self.b_up_probe):
            b.setEnabled(not busy and not self.upgrade_problems())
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
            self.cards[kind].setText(data["title"])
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


def main() -> None:
    if not ctypes.windll.shell32.IsUserAnAdmin():      # el juego corre elevado: me relanzo como administrador
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        ctypes.windll.shell32.ShellExecuteW(None, "runas", str(pythonw), f'-X utf8 -W ignore "{Path(__file__).resolve()}"',
                                            str(ROOT), 1)
        return
    app = QApplication(sys.argv)
    window = EnchantWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
