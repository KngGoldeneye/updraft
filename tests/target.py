"""A small real app for the desktop tests. It prints its state as JSON lines."""
import json
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QLineEdit, QPlainTextEdit, QPushButton, QSlider, QWidget
from PySide6.QtCore import Qt

app = QApplication(sys.argv)
w = QWidget()
w.setWindowTitle("Target")
w.setGeometry(0, 0, 800, 500)
state = {"clicks": [], "text": "", "slider": 0, "scroll": 0}


def out(**kw):
    state.update(kw)
    print(json.dumps(state), flush=True)


field = QLineEdit(w)
field.setGeometry(50, 50, 400, 40)
field.textChanged.connect(lambda t: out(text=t))
for i, name in enumerate(("Apply", "Send")):
    b = QPushButton(name, w)
    b.setGeometry(50 + i * 150, 120, 120, 40)
    b.clicked.connect(lambda _=0, n=name: (state["clicks"].append(n), out()))
s = QSlider(Qt.Orientation.Horizontal, w)
s.setGeometry(50, 200, 400, 30)
s.setRange(0, 100)
s.valueChanged.connect(lambda v: out(slider=v))
area = QPlainTextEdit("\n".join(map(str, range(300))), w)
area.setGeometry(500, 50, 250, 300)
area.verticalScrollBar().valueChanged.connect(lambda v: out(scroll=v))
cover = QWidget(w)
cover.setStyleSheet("background: black")
cover.setGeometry(50, 120, 120, 40)
cover.hide()
if "--cover" in sys.argv:
    QTimer.singleShot(1500, cover.show)
w.show()
QTimer.singleShot(300, out)
app.exec()
