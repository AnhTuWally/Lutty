"""Steps that are not built yet."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget


class PlaceholderPage(QWidget):
    def __init__(self, title: str, text: str, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.addWidget(QLabel(f"<h2>{title}</h2>"))
        lab = QLabel(text, wordWrap=True)
        lab.setStyleSheet("color:#aaa;")
        v.addWidget(lab)
        v.addStretch()
        v.setAlignment(Qt.AlignmentFlag.AlignTop)
