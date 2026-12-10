"""Start screen: new project, open project, recent projects."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget

from ..project import recent_projects


class WelcomePage(QWidget):
    new_requested = Signal()
    open_requested = Signal()
    open_path = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(60, 50, 60, 50)
        v.addWidget(QLabel("<h1>lutty</h1>"))
        v.addWidget(QLabel(
            "Build a LUT from a black-box colour transform: generate probe images, render them "
            "through the black box, then let lutty analyse the results.", wordWrap=True))
        row = QHBoxLayout()
        new = QPushButton("New project…")
        new.setObjectName("primary")
        new.setMinimumHeight(40)
        new.clicked.connect(self.new_requested)
        op = QPushButton("Open project…")
        op.setMinimumHeight(40)
        op.clicked.connect(self.open_requested)
        row.addWidget(new)
        row.addWidget(op)
        row.addStretch()
        v.addSpacing(16)
        v.addLayout(row)
        v.addSpacing(24)
        v.addWidget(QLabel("<b>Recent projects</b>"))
        self.recent = QListWidget()
        self.recent.itemActivated.connect(lambda it: self.open_path.emit(it.data(Qt.ItemDataRole.UserRole)))
        v.addWidget(self.recent, 1)
        self.refresh()

    def refresh(self):
        self.recent.clear()
        items = recent_projects()
        for p in items:
            it = QListWidgetItem(f"{p.name}    —    {p}")
            it.setData(Qt.ItemDataRole.UserRole, str(p))
            self.recent.addItem(it)
        if not items:
            it = QListWidgetItem("No recent projects")
            it.setFlags(Qt.ItemFlag.NoItemFlags)
            self.recent.addItem(it)
