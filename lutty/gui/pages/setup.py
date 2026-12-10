"""① Setup: colour spaces, image size, lattice and advanced settings, with live validation."""

from __future__ import annotations

from typing import Optional

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMenu,
                               QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSpinBox,
                               QToolButton, QVBoxLayout, QWidget)

from ... import colorspaces as csp
from ... import presets as P
from ...diag import GOOD_LATTICE_SIZES, DiagConfig, DiagPlan, equivalent_command, plan
from ...layout import largest_lattice
from ...errors import LuttyError
from .. import help_text as H
from ..widgets import ERR, OK, WARN, CommandPanel, LayoutPreview

SIZE_PRESETS = [
    ("Custom", None),
    ("HD 1920×1080", (1920, 1080)),
    ("UHD 3840×2160", (3840, 2160)),
    ("2K DCI 2048×1080", (2048, 1080)),
    ("2K Scope 2048×858", (2048, 858)),
    ("2K Flat 1998×1080", (1998, 1080)),
    ("4K DCI 4096×2160", (4096, 2160)),
    ("720p 1280×720", (1280, 720)),
]
OUTPUT_SPACES = ["rec709", "srgb", "rec709_g22", "p3d65", "rec2020", "rec2100_pq", "rec2100_hlg"]


def _dspin(lo, hi, decimals, value=0.0, step=0.01):
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(decimals)
    s.setSingleStep(step)
    s.setValue(value)
    s.setKeyboardTracking(False)
    return s


class OverrideField(QWidget):
    """[x] override  [value]   - shows the computed default when not overridden."""
    changed = Signal()

    def __init__(self, tooltip: str, lo=-1e6, hi=1e6, decimals=6):
        super().__init__()
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        self.check = QCheckBox("Override")
        self.spin = _dspin(lo, hi, decimals)
        self.spin.setEnabled(False)
        self.default = QLabel()
        self.default.setStyleSheet("color:#999;")
        self.default.setMinimumWidth(0)
        self.default.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        h.addWidget(self.check)
        h.addWidget(self.spin, 1)
        h.addWidget(self.default, 2)
        for w in (self, self.check, self.spin):
            w.setToolTip(tooltip)
        self.check.toggled.connect(self._toggled)
        self.spin.valueChanged.connect(lambda _: self.changed.emit())

    def _toggled(self, on):
        self.spin.setEnabled(on)
        self.changed.emit()

    def value(self) -> Optional[float]:
        return self.spin.value() if self.check.isChecked() else None

    def set_value(self, v: Optional[float]):
        self.check.setChecked(v is not None)
        if v is not None:
            self.spin.setValue(v)
        self.spin.setEnabled(v is not None)

    def show_default(self, v: Optional[float], text: str = ""):
        if not self.check.isChecked() and v is not None:
            self.spin.blockSignals(True)
            self.spin.setValue(v)
            self.spin.blockSignals(False)
        self.default.setText(text)


class SetupPage(QWidget):
    generate_requested = Signal()
    config_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.plan: Optional[DiagPlan] = None
        self.error: str = ""
        self._loading = False
        self._timer = QTimer(self, singleShot=True, interval=120)
        self._timer.timeout.connect(self.validate)
        self._build()

    # ------------------------------------------------------------------ UI
    def _build(self):
        root = QHBoxLayout(self)
        left = QWidget()
        lv = QVBoxLayout(left)
        title = QLabel("<h2>① Setup</h2>Describe the black box's input and the probe images.")
        lv.addWidget(title)
        lv.addLayout(self._build_presets())

        # Black box
        box = QGroupBox("Black box")
        f = QFormLayout(box)
        self.space = QComboBox()
        for name, cs in csp.PRESETS.items():
            self.space.addItem(f"{name}  —  {cs.description}", name)
        self.space.addItem("custom  —  describe it yourself", "custom")
        self.space.addItem("OCIO  —  a colour space from an OCIO config", "ocio")
        self.space.setToolTip(H.INPUT_SPACE)
        self.space.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.space.setMinimumContentsLength(18)
        f.addRow("Input colour space", self.space)
        self.kind = QComboBox()
        self.kind.addItems(list(csp.KINDS))
        self.kind.setToolTip(H.CUSTOM_KIND)
        self.primaries = QLineEdit(placeholderText="e.g. AP1, Rec.709 (reference only)")
        self.primaries.setToolTip(H.PRIMARIES)
        self.description = QLineEdit(placeholderText="free text, stored in the project")
        self.custom_rows = [("Encoding kind", self.kind), ("Primaries", self.primaries),
                            ("Description", self.description)]
        for label, w in self.custom_rows:
            f.addRow(label, w)
        # input space from an OCIO config
        self.ocio_config = QComboBox(minimumContentsLength=24)
        self.ocio_config.setToolTip("Your show's config.ocio, $OCIO, or one of the ACES configs "
                                    "built into OpenColorIO")
        self.ocio_browse = QPushButton("Browse…")
        self.ocio_browse.clicked.connect(self._browse_ocio)
        row = QHBoxLayout()
        row.addWidget(self.ocio_config, 1)
        row.addWidget(self.ocio_browse)
        self.ocio_config_row = QWidget()
        self.ocio_config_row.setLayout(row)
        row.setContentsMargins(0, 0, 0, 0)
        self.ocio_space = QComboBox(minimumContentsLength=24, maxVisibleItems=25)
        self.ocio_space.setToolTip("The colour space the black box expects, as named in the "
                                   "config. Its kind (scene-linear / log / display) and curve "
                                   "come from OCIO.")
        self.ocio_kind = QComboBox()
        self.ocio_kind.addItem("auto (from the config)", None)
        for k in csp.KINDS:
            self.ocio_kind.addItem(k, k)
        self.ocio_kind.setToolTip("Override the kind OCIO reports, if the config gets it wrong")
        self.ocio_info = QLabel(wordWrap=True)
        self.ocio_info.setStyleSheet("color:#999;")
        self.ocio_rows = [("OCIO config", self.ocio_config_row), ("Colour space", self.ocio_space),
                          ("Kind", self.ocio_kind), ("", self.ocio_info)]
        for label, w in self.ocio_rows:
            f.addRow(label, w)
        self._fill_ocio_configs()
        self.output = QComboBox(editable=True)
        self.output.addItems(OUTPUT_SPACES)
        self.output.setToolTip(H.OUTPUT_SPACE)
        f.addRow("Output colour space", self.output)
        self._form_bb = f
        lv.addWidget(box)

        # Image
        box = QGroupBox("Probe images")
        f = QFormLayout(box)
        self.size_preset = QComboBox()
        for label, size in SIZE_PRESETS:
            self.size_preset.addItem(label, size)
        self.size_preset.setToolTip(H.SIZE)
        self.size_preset.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.size_preset.setMinimumContentsLength(10)
        self.width_ = QSpinBox(minimum=128, maximum=16384, suffix=" px", keyboardTracking=False)
        self.height_ = QSpinBox(minimum=128, maximum=16384, suffix=" px", keyboardTracking=False)
        for w in (self.width_, self.height_):
            w.setToolTip(H.SIZE)
        row = QHBoxLayout()
        row.addWidget(self.size_preset, 2)
        row.addWidget(QLabel("W"))
        row.addWidget(self.width_, 1)
        row.addWidget(QLabel("H"))
        row.addWidget(self.height_, 1)
        f.addRow("Image size", row)
        self.lattice = QSpinBox(minimum=2, maximum=129, keyboardTracking=False)
        self.lattice.setToolTip(H.LATTICE)
        self.lattice_info = QLabel()
        self.lattice_info.setStyleSheet("color:#999;")
        row = QHBoxLayout()
        row.addWidget(self.lattice)
        for n in (17, 33, 65):
            b = QPushButton(str(n))
            b.setFixedWidth(44)
            b.setToolTip(f"Use a {n}³ lattice")
            b.clicked.connect(lambda _=False, n=n: self.lattice.setValue(n))
            row.addWidget(b)
        row.addWidget(self.lattice_info, 1)
        f.addRow("Lattice size", row)
        lv.addWidget(box)

        # Advanced
        box = QGroupBox("Advanced")
        f = QFormLayout(box)
        self.domain_on = QCheckBox("Override")
        self.domain_lo = _dspin(-10, 10, 4)
        self.domain_hi = _dspin(-10, 10, 4, 1.0)
        self.domain_info = QLabel()
        self.domain_info.setStyleSheet("color:#999;")
        row = QHBoxLayout()
        row.addWidget(self.domain_on)
        row.addWidget(self.domain_lo)
        row.addWidget(QLabel("to"))
        row.addWidget(self.domain_hi)
        row.addStretch()
        for w in (self.domain_on, self.domain_lo, self.domain_hi):
            w.setToolTip(H.DOMAIN)
        f.addRow("Lattice domain", row)
        self.domain_info.setWordWrap(True)
        f.addRow("", self.domain_info)
        self.grey = OverrideField(H.GREY)
        self.bright = OverrideField(H.BRIGHT)
        self.dark = OverrideField(H.DARK)
        f.addRow("Mid-grey", self.grey)
        f.addRow("Bright surround", self.bright)
        f.addRow("Dark surround", self.dark)
        self.guard = QSpinBox(minimum=0, maximum=256, suffix=" px", keyboardTracking=False)
        self.guard.setToolTip(H.GUARD)
        self.seed = QSpinBox(minimum=0, maximum=2 ** 31 - 1, keyboardTracking=False)
        self.seed.setToolTip(H.SEED)
        self.half = QCheckBox("Half-float EXR (16-bit)")
        self.half.setToolTip(H.HALF)
        self.preview = QCheckBox("Write preview PNGs")
        self.preview.setToolTip(H.PREVIEW)
        row = QHBoxLayout()
        row.addWidget(QLabel("Guard band"))
        row.addWidget(self.guard)
        row.addWidget(QLabel("Seed"))
        row.addWidget(self.seed)
        row.addStretch()
        f.addRow(row)
        row = QHBoxLayout()
        row.addWidget(self.half)
        row.addWidget(self.preview)
        row.addStretch()
        f.addRow(row)
        lv.addWidget(box)
        lv.addStretch()

        scroll = QScrollArea(widgetResizable=True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(left)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        root.addWidget(scroll, 5)

        # Right column: preview, status, command, generate
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.addWidget(QLabel("<b>Layout preview</b>"))
        self.layout_preview = LayoutPreview()
        rv.addWidget(self.layout_preview, 3)
        self.status = QLabel(wordWrap=True, textFormat=Qt.TextFormat.RichText)
        self.status.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        rv.addWidget(self.status)
        self.quick_fix = QPushButton()
        self.quick_fix.setVisible(False)
        self.quick_fix.clicked.connect(self._apply_quick_fix)
        rv.addWidget(self.quick_fix, 0, Qt.AlignmentFlag.AlignLeft)
        rv.addStretch(1)
        self._fix_value = None
        rv.addWidget(QLabel("<b>Equivalent command</b>"))
        self.command = CommandPanel(H.COMMAND)
        rv.addWidget(self.command)
        self.folder_label = QLabel(wordWrap=True)
        self.folder_label.setStyleSheet("color:#999;")
        rv.addWidget(self.folder_label)
        self.generate_btn = QPushButton("Generate images  →")
        self.generate_btn.setObjectName("primary")
        self.generate_btn.setMinimumHeight(36)
        self.generate_btn.clicked.connect(self.generate_requested)
        rv.addWidget(self.generate_btn)
        root.addWidget(right, 4)

        # wiring
        self.space.currentIndexChanged.connect(self._space_changed)
        self.size_preset.currentIndexChanged.connect(self._preset_changed)
        for w in (self.width_, self.height_):
            w.valueChanged.connect(self._size_changed)
        for w in (self.lattice, self.guard, self.seed):
            w.valueChanged.connect(self._changed)
        for w in (self.domain_lo, self.domain_hi):
            w.valueChanged.connect(self._changed)
        self.domain_on.toggled.connect(self._domain_toggled)
        for w in (self.half, self.preview):
            w.toggled.connect(self._changed)
        self.kind.currentIndexChanged.connect(self._changed)
        self.ocio_config.currentIndexChanged.connect(self._ocio_config_changed)
        self.ocio_space.currentIndexChanged.connect(self._changed)
        self.ocio_kind.currentIndexChanged.connect(self._changed)
        for w in (self.primaries, self.description):
            w.textChanged.connect(self._changed)
        self.output.currentTextChanged.connect(self._changed)
        for w in (self.grey, self.bright, self.dark):
            w.changed.connect(self._changed)

    # ------------------------------------------------------------------ config <-> widgets
    def load_config(self, cfg: DiagConfig, folder: str = ""):
        self._loading = True
        try:
            i = self.space.findData(cfg.input_space if cfg.input_space in csp.PRESETS
                                    or cfg.input_space in ("custom", "ocio")
                                    else _lookup(cfg.input_space))
            self.space.setCurrentIndex(max(0, i))
            if cfg.input_space == "ocio":
                self._fill_ocio_configs(cfg.ocio_config or "")
                self._fill_ocio_spaces(cfg.ocio_colorspace)
                self.ocio_kind.setCurrentIndex(max(0, self.ocio_kind.findData(cfg.kind)))
            elif cfg.kind:
                self.kind.setCurrentText(cfg.kind)
            self.primaries.setText(cfg.primaries or "")
            self.description.setText(cfg.description or "")
            self.output.setCurrentText(cfg.output_space)
            self.width_.setValue(cfg.width)
            self.height_.setValue(cfg.height)
            self._sync_preset()
            self.lattice.setValue(cfg.lattice_size)
            self.domain_on.setChecked(cfg.domain is not None)
            if cfg.domain is not None:
                self.domain_lo.setValue(cfg.domain[0])
                self.domain_hi.setValue(cfg.domain[1])
            self.grey.set_value(cfg.grey)
            self.bright.set_value(cfg.bright)
            self.dark.set_value(cfg.dark)
            self.guard.setValue(cfg.guard)
            self.seed.setValue(cfg.seed)
            self.half.setChecked(cfg.half)
            self.preview.setChecked(cfg.preview)
            self.folder = folder or str(cfg.out_dir)
            self.folder_label.setText(f"Project folder: {self.folder}")
        finally:
            self._loading = False
        self._update_custom_rows()
        self._domain_toggled(self.domain_on.isChecked(), emit=False)
        self.validate()

    def current_config(self) -> DiagConfig:
        space = self.space.currentData()
        custom = space == "custom"
        ocio = space == "ocio"
        return DiagConfig(
            input_space=space, out_dir=getattr(self, "folder", "diagnostics"),
            ocio_config=(self.ocio_config.currentData() or None) if ocio else None,
            ocio_colorspace=self.ocio_space.currentData() if ocio else None,
            width=self.width_.value(), height=self.height_.value(),
            lattice_size=self.lattice.value(),
            output_space=self.output.currentText().strip() or "rec709",
            kind=self.kind.currentText() if custom else
            self.ocio_kind.currentData() if ocio else None,
            primaries=(self.primaries.text().strip() or None) if custom else None,
            description=self.description.text().strip() if custom else "",
            domain=(self.domain_lo.value(), self.domain_hi.value()) if self.domain_on.isChecked() else None,
            grey=self.grey.value(), bright=self.bright.value(), dark=self.dark.value(),
            guard=self.guard.value(), seed=self.seed.value(),
            half=self.half.isChecked(), preview=self.preview.isChecked())

    # ------------------------------------------------------------------ reactions
    def _changed(self, *_):
        if not self._loading:
            self._timer.start()

    def _space_changed(self, *_):
        self._update_custom_rows()
        if not self.domain_on.isChecked():
            self._show_default_domain()
        self._changed()

    def _update_custom_rows(self):
        space = self.space.currentData()
        for rows, on in ((self.custom_rows, space == "custom"), (self.ocio_rows, space == "ocio")):
            for label, w in rows:
                w.setVisible(on)
                lab = self._form_bb.labelForField(w)
                if lab:
                    lab.setVisible(on)
        if space == "ocio" and self.ocio_space.count() == 0:
            self._fill_ocio_spaces()

    # ------------------------------------------------------------------ OCIO
    def ask_ocio_file(self) -> Optional[str]:
        """File picker for a config (separate method so tests can replace it)."""
        f, _ = QFileDialog.getOpenFileName(self, "OCIO config", "", "OCIO config (*.ocio);;All (*)")
        return f or None

    def _fill_ocio_configs(self, want: Optional[str] = None):
        from ... import ocio
        cur = self.ocio_config.currentData() if want is None else want
        self.ocio_config.blockSignals(True)
        self.ocio_config.clear()
        env = ocio.env_config()
        if env:
            self.ocio_config.addItem(f"$OCIO  —  {env}", "")
        for uri, label in ocio.BUILTIN.items():
            self.ocio_config.addItem(label, uri)
        if cur and self.ocio_config.findData(cur) < 0:
            self.ocio_config.addItem(cur, cur)
        i = self.ocio_config.findData(cur) if cur is not None else -1
        self.ocio_config.setCurrentIndex(i if i >= 0 else 0)
        self.ocio_config.blockSignals(False)

    def _browse_ocio(self):
        f = self.ask_ocio_file()
        if f:
            self._fill_ocio_configs(f)
            self._ocio_config_changed()

    def _ocio_config_changed(self, *_):
        self._fill_ocio_spaces(self.ocio_space.currentData(), keep_missing=False)
        self._changed()

    def _fill_ocio_spaces(self, want: Optional[str] = None, keep_missing: bool = True):
        """keep_missing: show a saved colour space even if the config no longer has it."""
        from ... import ocio
        self.ocio_space.blockSignals(True)
        self.ocio_space.clear()
        err = ""
        try:
            spaces = ocio.colorspaces(self.ocio_config.currentData() or None)
        except LuttyError as e:
            spaces, err = [], str(e)
        for sp in spaces:
            kind = ocio.ENCODING_KIND.get(sp["encoding"], "?")
            fam = f"{sp['family']} / " if sp["family"] else ""
            self.ocio_space.addItem(f"{fam}{sp['name']}   ({kind})", sp["name"])
            self.ocio_space.setItemData(self.ocio_space.count() - 1,
                                        sp["description"] or sp["name"], Qt.ItemDataRole.ToolTipRole)
        if want and keep_missing and self.ocio_space.findData(want) < 0:
            self.ocio_space.addItem(f"{want}   (not in this config)", want)
        i = self.ocio_space.findData(want) if want else -1
        if i < 0:
            i = next((k for k in range(self.ocio_space.count())
                      if self.ocio_space.itemData(k) in ("ACEScg", "scene_linear")), 0)
        self.ocio_space.setCurrentIndex(i if self.ocio_space.count() else -1)
        self.ocio_space.blockSignals(False)
        self.ocio_info.setText(f"<span style='color:#ff6b6b'>{err}</span>" if err else "")

    def _domain_toggled(self, on, emit=True):
        self.domain_lo.setEnabled(on)
        self.domain_hi.setEnabled(on)
        if not on:
            self._show_default_domain()
        if emit:
            self._changed()

    def _show_default_domain(self):
        space = self.space.currentData()
        dom = (0.0, 1.0)
        if space not in ("custom", "ocio"):
            dom = csp.PRESETS[space].domain
        for w, v in ((self.domain_lo, dom[0]), (self.domain_hi, dom[1])):
            w.blockSignals(True)
            w.setValue(v)
            w.blockSignals(False)

    def _preset_changed(self, *_):
        size = self.size_preset.currentData()
        if size:
            self._loading = True
            self.width_.setValue(size[0])
            self.height_.setValue(size[1])
            self._loading = False
            self._changed()

    def _size_changed(self, *_):
        if self._loading:
            return
        self._sync_preset()
        self._changed()

    def _sync_preset(self):
        size = (self.width_.value(), self.height_.value())
        i = next((k for k in range(self.size_preset.count())
                  if self.size_preset.itemData(k) == size), 0)
        self.size_preset.blockSignals(True)
        self.size_preset.setCurrentIndex(i)
        self.size_preset.blockSignals(False)

    def _apply_quick_fix(self):
        if self._fix_value:
            self.lattice.setValue(self._fix_value)
            self.validate()

    # ------------------------------------------------------------------ presets
    def _build_presets(self):
        row = QHBoxLayout()
        row.addWidget(QLabel("Preset:"))
        self.preset = QComboBox(minimumContentsLength=30)
        self.preset.setToolTip("Saved settings. Choosing one replaces every setting below "
                               "(the project folder stays). Built-in and studio presets are "
                               "read-only; studio presets come from LUTTY_PRESETS_PATH.")
        self.preset.activated.connect(self._preset_chosen)
        row.addWidget(self.preset, 1)
        save = QPushButton("Save as…")
        save.setToolTip("Save the current settings as a preset of yours")
        save.clicked.connect(self.save_preset_dialog)
        row.addWidget(save)
        more = QToolButton(text="⋯")
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(more)
        self.delete_action = QAction("Delete preset", menu)
        self.delete_action.triggered.connect(self.delete_preset_dialog)
        menu.addAction(self.delete_action)
        menu.addSeparator()
        menu.addAction("Import presets…", self.import_presets_dialog)
        menu.addAction("Export this preset…", self.export_preset_dialog)
        menu.addSeparator()
        menu.addAction("Open presets folder", lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(P.config_dir()))))
        more.setMenu(menu)
        row.addWidget(more)
        self._presets: dict = {}
        self.reload_presets()
        return row

    def reload_presets(self):
        errors: list = []
        self._presets = P.all_presets(errors)
        self.preset.blockSignals(True)
        self.preset.clear()
        self.preset.addItem("(custom settings)", None)
        for src, label in ((P.USER_SOURCE, "yours"), (P.STUDIO_SOURCE, "studio"),
                           (P.BUILTIN_SOURCE, "built-in")):
            names = [n for n, p in self._presets.items() if p.source == src]
            if names:
                self.preset.insertSeparator(self.preset.count())
            for n in names:
                p = self._presets[n]
                self.preset.addItem(n + ("" if src == P.BUILTIN_SOURCE else f"   ({label})"), n)
                self.preset.setItemData(self.preset.count() - 1,
                                        f"{p.summary()}\n{label}"
                                        + (f": {p.path}" if p.path else ""),
                                        Qt.ItemDataRole.ToolTipRole)
        self.preset.blockSignals(False)
        for e in errors:
            self.error_message(f"Some presets could not be loaded:\n{e}")
        if hasattr(self, "width_"):
            self._sync_settings_preset(self.current_config())

    def current_preset(self) -> Optional[str]:
        return self.preset.currentData()

    def _sync_settings_preset(self, cfg: DiagConfig):
        """Show the preset these settings match, or '(custom settings)'."""
        s = P.settings_of(cfg)
        name = next((n for n, p in self._presets.items()
                     if p.source == P.USER_SOURCE and P.settings_of(p.config()) == s), None) or \
            next((n for n, p in self._presets.items() if P.settings_of(p.config()) == s), None)
        self.preset.blockSignals(True)
        self.preset.setCurrentIndex(max(0, self.preset.findData(name)) if name else 0)
        self.preset.blockSignals(False)
        p = self._presets.get(name) if name else None
        self.delete_action.setEnabled(bool(p and p.editable))

    def _preset_chosen(self, index: int):
        name = self.preset.itemData(index)
        if name:
            self.apply_preset(name)

    def apply_preset(self, name: str):
        cfg = self._presets[name].config(self.current_config())
        self.load_config(cfg, getattr(self, "folder", ""))

    def save_preset_dialog(self):
        suggested = self.current_preset() or self._suggest_name()
        if self.current_preset() and not self._presets[self.current_preset()].editable:
            suggested = suggested + " (mine)"
        name = self.ask_text("Save preset", "Name for these settings:", suggested)
        if not name:
            return
        name = name.strip()
        existing = self._presets.get(name)
        if existing is not None and existing.editable and not self.confirm(
                "Replace preset", f"Replace your preset '{name}' with the current settings?"):
            return
        try:
            P.save(name, self.current_config(), overwrite=existing is not None)
        except LuttyError as e:
            self.error_message(str(e))
            return
        self.reload_presets()

    def delete_preset_dialog(self):
        name = self.current_preset()
        if not name or not self._presets[name].editable:
            return
        if self.confirm("Delete preset", f"Delete your preset '{name}'? The current settings "
                        "stay as they are."):
            try:
                P.delete(name)
            except LuttyError as e:
                self.error_message(str(e))
            self.reload_presets()

    def import_presets_dialog(self):
        f, _ = QFileDialog.getOpenFileName(self, "Import presets", str(Path.home()),
                                           "lutty presets (*.json);;All files (*)")
        if not f:
            return
        try:
            names = P.import_file(Path(f))
        except LuttyError as e:
            self.error_message(str(e))
            return
        self.reload_presets()
        self.error_message(f"Imported {len(names)} preset(s)." if names else
                           "Nothing imported: every preset in that file already exists.",
                           title="Import presets")

    def export_preset_dialog(self):
        name = self.current_preset()
        if not name:
            self.error_message("Choose or save a preset first.", title="Export preset")
            return
        safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in name).strip()
        f, _ = QFileDialog.getSaveFileName(self, "Export preset", str(Path.home() / f"{safe}.json"),
                                           "lutty presets (*.json)")
        if f:
            try:
                P.export([name], Path(f))
            except (LuttyError, OSError) as e:
                self.error_message(str(e))

    def _suggest_name(self) -> str:
        c = self.current_config()
        return f"{c.input_space} · {c.width}×{c.height} · {c.lattice_size}³"

    # dialogs - replaced in tests
    def ask_text(self, title: str, label: str, default: str = "") -> Optional[str]:
        text, ok = QInputDialog.getText(self, title, label, QLineEdit.EchoMode.Normal, default)
        return text if ok else None

    def confirm(self, title: str, text: str) -> bool:
        return QMessageBox.question(self, title, text) == QMessageBox.StandardButton.Yes

    def error_message(self, text: str, title: str = "Presets"):
        QMessageBox.information(self, title, text)

    # ------------------------------------------------------------------ validation
    def validate(self):
        cfg = self.current_config()
        self.command.set_command(equivalent_command(cfg))
        try:
            self.plan, self.error = plan(cfg), ""
        except LuttyError as e:
            self.plan, self.error = None, str(e)
        self.layout_preview.set_plan(self.plan, self.error)
        self.generate_btn.setEnabled(self.plan is not None)
        if cfg.input_space == "ocio" and self.plan is not None and self.plan.space.ocio:
            o = self.plan.space.ocio
            self.ocio_info.setText(f"OCIO says: {o['encoding'] or 'no encoding'} · "
                                   f"{o['reference']}-referred → lutty treats it as "
                                   f"<b>{self.plan.space.kind}</b>; mid-grey at "
                                   f"{self.plan.refs['grey']['value']:.4g}")
        self._render_status(cfg)
        self._sync_settings_preset(cfg)
        self.config_changed.emit()

    def _render_status(self, cfg: DiagConfig):
        self.quick_fix.setVisible(False)
        if self.plan is None:
            self.status.setText(f"<p style='color:{ERR.name()}'><b>✗ Cannot generate</b><br>"
                                f"{_esc(self.error)}</p>")
            biggest = largest_lattice(cfg.width, cfg.height, cfg.guard) if cfg.width >= 128 \
                and cfg.height >= 128 else 0
            self.lattice_info.setText(f"max {biggest} at this size" if biggest >= 2 else
                                      "image too small for a lattice")
            nice = max((k for k in GOOD_LATTICE_SIZES if k <= biggest), default=0)
            if "lattice does not fit" in self.error and nice:
                self._fix_value = nice
                self.quick_fix.setText(f"Use a {nice}³ lattice")
                self.quick_fix.setVisible(True)
            return
        p, n = self.plan, cfg.lattice_size
        lo_v, hi_v = p.pixel_range
        r = p.refs
        self.lattice_info.setText(f"{n ** 3:,} colours · max {p.max_lattice} at this size")
        unit = "ACEScct" if p.space.shaper_name == "acescct" else "code values"
        self.domain_info.setText(f"{unit}: {p.lo:g} – {p.hi:g}  →  pixel values "
                                 f"{lo_v:.4g} – {hi_v:.4g}")
        for key, field in (("grey", self.grey), ("bright", self.bright), ("dark", self.dark)):
            src = r[key]["source"]
            field.show_default(r[key]["value"],
                               f"= {r[key]['value']:.5g}" + ("" if src == "user" else f"  ({src})"))
        lines = [f"<p style='color:{OK.name()}'><b>✓ Ready to generate</b></p>",
                 f"<b>{p.space.name}</b> ({p.space.kind}, {p.space.primaries}) · shaper "
                 f"{p.space.shaper_name}",
                 f"Lattice {n}³ = {n ** 3:,} colours in a {p.layout.width}×{p.layout.height} px "
                 f"block ({p.layout.cols}×{p.layout.rows} tiles)",
                 f"Input range covered: {lo_v:.4g} to {hi_v:.4g}",
                 f"Grey / bright / dark: {r['grey']['value']:.4g} / {r['bright']['value']:.4g} / "
                 f"{r['dark']['value']:.4g}"]
        for w in p.warnings:
            lines.append(f"<span style='color:{WARN.name()}'>⚠ {_esc(w)}</span>")
        self.status.setText("<br>".join(lines))


def _lookup(name: str) -> str:  # noqa: E302
    try:
        return csp.lookup(name).name
    except KeyError:
        return "acescg"


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
