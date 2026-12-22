"""Vista «Encantar» (subir de nivel) del panel. Envuelve scripts/mejorar.py."""
import ctypes
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:  # noqa: BLE001
    pass

from PySide6.QtCore import QProcess, Qt  # noqa: E402
from PySide6.QtWidgets import (QCheckBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,  # noqa: E402
                               QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from src.capture import find_hwnd  # noqa: E402
from src.config import ROOT, load_config  # noqa: E402
sys.path.insert(0, str(ROOT / "scripts"))
from encantar import load_selection, save_selection  # noqa: E402
from mejorar import CARDS, CHANCE_ORDER, SELECTION  # noqa: E402


class MejoraWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.cfg = load_config()
        self.sel = load_selection(SELECTION)
        self.setWindowTitle("Encantar (subir de nivel)")
        self.setWindowFlags(Qt.Window | Qt.WindowStaysOnTopHint)

        self.weapon = QLabel()
        self.weapon.setWordWrap(True)
        b_weapon = QPushButton("Fijar arma")
        b_weapon.clicked.connect(lambda: self.capture("weapon"))
        self.fields, self.fix_buttons = {}, [b_weapon]
        form = QFormLayout()
        for key, label in CARDS:
            field = QLineEdit((self.sel.get("cards") or {}).get(key, ""))
            field.textChanged.connect(self.validate)
            button = QPushButton("Fijar")
            button.clicked.connect(lambda _=False, k=key: self.capture(k))
            row = QHBoxLayout()
            row.addWidget(field)
            row.addWidget(button)
            form.addRow(label, row)
            self.fields[key] = field
            self.fix_buttons.append(button)
        opts = self.sel.get("opts") or {}
        self.target = QSpinBox()
        self.target.setRange(11, 15)
        self.target.setValue(opts.get("target", 15))
        self.tries = QSpinBox()
        self.tries.setRange(0, 10000)
        self.tries.setSpecialValueText("Hasta lograrlo")
        self.tries.setValue(opts.get("tries", 0))
        self.luck = QCheckBox("Usar Enchant Chance solo en el salto +14 → +15")
        self.luck.setChecked(opts.get("luck", True))
        form.addRow("Subir hasta +", self.target)
        form.addRow("Máx. intentos", self.tries)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.b_probe = QPushButton("Probar sin gastar (no pulsa ✓)")
        self.b_probe.clicked.connect(lambda: self.start(probe=True))
        self.b_start = QPushButton("⬆ Subir de nivel (con protección; si falla, repite)")
        self.b_start.clicked.connect(lambda: self.start())
        self.b_stop = QPushButton("■ Detener")
        self.b_stop.clicked.connect(self.stop)
        self.b_stop.setEnabled(False)
        note = QLabel("«Fijar»: pulsa y deja el mouse 5 s sobre el objeto del inventario. Solo caben protector + UNA carta "
                      "de probabilidad (se prefiere la +25 %). Sin la protección fijada no se encanta.\n"
                      "Parada: clic derecho o botón lateral del mouse.")
        note.setWordWrap(True)
        self.out = QPlainTextEdit()
        self.out.setReadOnly(True)

        lay = QVBoxLayout(self)
        lay.addWidget(self.weapon)
        lay.addWidget(b_weapon)
        lay.addLayout(form)
        lay.addWidget(self.luck)
        lay.addWidget(note)
        lay.addWidget(self.status)
        lay.addWidget(self.b_probe)
        lay.addWidget(self.b_start)
        lay.addWidget(self.b_stop)
        lay.addWidget(self.out)

        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self.read_output)
        self.proc.finished.connect(self.finished)
        self.show_weapon()
        self.validate()
        self.setFixedWidth(430)
        self.resize(430, 760)
        self.move(0, 0)

    def show_weapon(self) -> None:
        w = self.sel.get("weapon")
        self.weapon.setText(f"Arma: {w['name']}\nBase: {w['base']} · UID {w['uid']}" if w else "Arma: sin fijar")

    def problems(self) -> list[str]:
        out = []
        if not self.sel.get("weapon"):
            out.append("Fija el arma.")
        for key, label in CARDS[:2]:
            if not self.fields[key].text().strip():
                out.append(f"Fija «{label}».")
        if self.luck.isChecked() and not any(self.fields[k].text().strip() for k in CHANCE_ORDER):
            out.append("Fija una carta Enchant Chance o desmarca la casilla.")
        return out

    def validate(self, *_) -> None:
        problems = self.problems()
        self.status.setText("\n".join(f"⚠ {p}" for p in problems) if problems else "✔ Listo.")
        ready = not problems and self.proc.state() == QProcess.NotRunning
        self.b_start.setEnabled(ready)
        self.b_probe.setEnabled(ready)

    def save(self) -> None:
        self.sel["cards"] = {k: f.text().strip() for k, f in self.fields.items()}
        self.sel["opts"] = {"target": self.target.value(), "tries": self.tries.value(), "luck": self.luck.isChecked()}
        save_selection(self.sel, SELECTION)

    def run_script(self, args: list[str]) -> None:
        hwnd = find_hwnd(self.cfg["capture"])
        if not hwnd:
            self.out.appendPlainText("No encuentro la ventana del juego.")
            return
        self.save()
        ctypes.windll.user32.SetForegroundWindow(hwnd)
        self.out.clear()
        self.set_busy(True)
        python = str(Path(sys.executable).with_name("python.exe"))
        self.proc.start(python, ["-X", "utf8", "-u", "-W", "ignore", str(ROOT / "scripts" / "mejorar.py"), *args])

    def set_busy(self, busy: bool) -> None:
        for b in (*self.fix_buttons, self.target, self.tries, self.luck, *self.fields.values()):
            b.setEnabled(not busy)
        self.b_start.setEnabled(not busy and not self.problems())
        self.b_probe.setEnabled(self.b_start.isEnabled())
        self.b_stop.setEnabled(busy)

    def start(self, *_, probe: bool = False) -> None:
        if self.problems():
            self.validate()
            return
        self.run_script(["--hasta", str(self.target.value()), "--max", str(self.tries.value()),
                         *(["--suerte"] if self.luck.isChecked() else []), *(["--probar"] if probe else [])])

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
        else:
            self.fields[kind].setText(data["title"])
        self.save()
        self.validate()
        self.out.appendPlainText("Fijado.")

    def read_output(self) -> None:
        while self.proc.canReadLine():
            line = bytes(self.proc.readLine()).decode("utf-8", "replace").rstrip()
            (ROOT / "logs").mkdir(exist_ok=True)
            with open(ROOT / "logs" / "mejorar.log", "a", encoding="utf-8") as log:
                log.write(f"{time.strftime('%d-%m %H:%M:%S')} {line}" + chr(10))
            if line.startswith("CAPTURA "):
                self.apply_capture(json.loads(line[8:]))
            elif line:
                self.out.appendPlainText(line)

    def stop(self) -> None:
        self.proc.kill()
        self.out.appendPlainText("Detenido desde la interfaz.")

    def finished(self, code: int, _status) -> None:
        self.out.appendPlainText(f"— terminado (código {code}) —")
        self.set_busy(False)
        self.validate()

    def closeEvent(self, event) -> None:
        self.save()
        if self.proc.state() != QProcess.NotRunning:
            self.proc.kill()
            self.proc.waitForFinished(2000)
        event.accept()
