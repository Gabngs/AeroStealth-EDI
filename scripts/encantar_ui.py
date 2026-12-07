"""Interfaz del encantador (envuelve scripts/encantar.py). Ejecutar como administrador, con el Laboratorio abierto.
  py scripts/encantar_ui.py
La ventana va arriba a la izquierda para no tapar el inventario ni los tooltips (el bot lee la pantalla)."""
import ctypes
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:  # noqa: BLE001
    pass

from PySide6.QtCore import QProcess, Qt  # noqa: E402
from PySide6.QtWidgets import (QApplication, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,  # noqa: E402
                               QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from src.capture import find_hwnd  # noqa: E402
from src.config import ROOT, load_config  # noqa: E402


class EnchantWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.cfg = load_config()
        self.metas = self.cfg["encantar"]["metas"]
        self.setWindowTitle("Encantador")
        self.setWindowFlags(Qt.Window | Qt.WindowStaysOnTopHint)

        self.meta = QComboBox()
        self.meta.addItems(list(self.metas))
        self.prefix, self.suffix, self.stats = QLineEdit(), QLineEdit(), QLineEdit()
        self.stats.setPlaceholderText("punteria>=40, ataque>=40")
        self.tries = QSpinBox()
        self.tries.setRange(1, 1000)
        form = QFormLayout()
        for label, widget in (("Meta", self.meta), ("Prefijo", self.prefix), ("Sufijo", self.suffix),
                              ("Números", self.stats), ("Intentos", self.tries)):
            form.addRow(label, widget)

        self.b_start, self.b_stop = QPushButton("▶ Iniciar"), QPushButton("■ Detener")
        self.b_start.clicked.connect(self.start)
        self.b_stop.clicked.connect(self.stop)
        self.b_stop.setEnabled(False)
        buttons = QHBoxLayout()
        buttons.addWidget(self.b_start)
        buttons.addWidget(self.b_stop)

        note = QLabel("Cada intento gasta cartas.\nParada: botón lateral del mouse.")
        self.out = QPlainTextEdit()
        self.out.setReadOnly(True)

        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(note)
        lay.addLayout(buttons)
        lay.addWidget(self.out)

        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self.read_output)
        self.proc.finished.connect(self.finished)

        self.meta.currentTextChanged.connect(self.load_meta)
        self.load_meta(self.meta.currentText())
        self.resize(300, 480)
        self.move(0, 0)

    def load_meta(self, name: str) -> None:
        g = self.metas.get(name, {})
        self.prefix.setText(g.get("prefix", ""))
        self.suffix.setText(g.get("suffix", ""))
        self.stats.setText(", ".join(f"{k}{v}" for k, v in (g.get("stats") or {}).items()))

    def goal_args(self) -> list[str] | None:
        args = []
        for flag, field in (("--prefijo", self.prefix), ("--sufijo", self.suffix)):
            if field.text().strip():
                args += [flag, field.text().strip()]
        for cond in filter(None, (c.strip() for c in self.stats.text().split(","))):
            if not re.fullmatch(r"\w+\s*(>=|<=|==|>|<)\s*-?\d+", cond):
                self.out.appendPlainText(f"Condición inválida: {cond}")
                return None
            args += ["--stat", cond]
        if not args:
            self.out.appendPlainText("Pon al menos un prefijo, sufijo o número.")
            return None
        return args

    def start(self) -> None:
        args = self.goal_args()
        if args is None:
            return
        hwnd = find_hwnd(self.cfg["capture"])
        if not hwnd:
            self.out.appendPlainText("No encuentro la ventana del juego.")
            return
        ctypes.windll.user32.SetForegroundWindow(hwnd)      # lo hace la ventana que recibió el clic: Windows lo permite
        self.out.clear()
        self.b_start.setEnabled(False)
        self.b_stop.setEnabled(True)
        script = str(ROOT / "scripts" / "encantar.py")
        self.proc.start(sys.executable, ["-X", "utf8", "-u", "-W", "ignore", script,
                                         "--max", str(self.tries.value()), *args])

    def read_output(self) -> None:
        text = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        self.out.appendPlainText(text.rstrip())

    def stop(self) -> None:
        self.proc.kill()
        self.out.appendPlainText("Detenido desde la interfaz.")

    def finished(self, code: int, _status) -> None:
        self.out.appendPlainText(f"— terminado (código {code}) —")
        self.b_start.setEnabled(True)
        self.b_stop.setEnabled(False)

    def closeEvent(self, event) -> None:
        if self.proc.state() != QProcess.NotRunning:
            self.proc.kill()
            self.proc.waitForFinished(2000)
        event.accept()


def main() -> None:
    app = QApplication(sys.argv)
    window = EnchantWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
