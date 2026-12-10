"""A lutty project is simply a diagnostics folder (manifest.json + images + outputs/)."""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QSettings, Signal

from ..diag import NAMES, DiagConfig, load_manifest
from ..errors import LuttyError
from ..images import READ_EXTENSIONS

# Settings that do not change the generated images (ignored when comparing).
_COSMETIC = {"out_dir", "preview"}
STATE_FILE = "lutty_gui.json"
OLD_STATE_FILE = "luter_gui.json"     # written before the rename to Lutty


def config_from_manifest(m: dict, folder: Path) -> DiagConfig:
    """Settings a manifest was generated with (also for manifests written by lutty 0.1)."""
    if "config" in m:
        cfg = DiagConfig.from_dict(m["config"])
    else:
        sp = m["input_space"]
        refs = m.get("reference_values", {})
        user = lambda k: refs.get(k, {}).get("value") if refs.get(k, {}).get("source") == "user" else None
        cfg = DiagConfig(
            input_space=sp["name"], kind=sp["kind"] if sp["name"] == "custom" else None,
            width=m["canvas"]["width"], height=m["canvas"]["height"],
            lattice_size=m["lattice"]["size"], output_space=m.get("output_space", "rec709"),
            domain=(m["domain"]["lo"], m["domain"]["hi"]) if tuple(sp.get("default_domain", (0, 1)))
            != (m["domain"]["lo"], m["domain"]["hi"]) else None,
            grey=user("grey"), bright=user("bright"), dark=user("dark"),
            guard=m["lattice"].get("guard_band_px", 16), seed=m["shuffle"]["seed"],
            half=m.get("pixel_type") == "half")
    cfg.out_dir = str(folder)
    return cfg


class Project(QObject):
    changed = Signal()

    def __init__(self, folder: Path, config: DiagConfig, manifest: Optional[dict] = None):
        super().__init__()
        self.folder = Path(folder)
        self.config = config
        self.config.out_dir = str(self.folder)
        self.manifest = manifest
        self.state = self._load_state()

    # ---- construction
    @classmethod
    def new(cls, folder: Path | str) -> "Project":
        folder = Path(folder)
        if (folder / "manifest.json").exists():
            raise LuttyError(f"{folder} already contains a lutty project - use Open instead")
        return cls(folder, DiagConfig(out_dir=str(folder)))

    @classmethod
    def open(cls, folder: Path | str) -> "Project":
        folder = Path(folder)
        m = load_manifest(folder)
        return cls(folder, config_from_manifest(m, folder), m)

    # ---- state
    @property
    def name(self) -> str:
        return self.folder.name

    @property
    def generated(self) -> bool:
        return self.manifest is not None and all(
            (self.folder / f"{n}.exr").is_file() for n in NAMES)

    @property
    def generated_config(self) -> Optional[DiagConfig]:
        return config_from_manifest(self.manifest, self.folder) if self.manifest else None

    def config_matches_generated(self) -> bool:
        g = self.generated_config
        if g is None:
            return False
        a, b = self.config.to_dict(), g.to_dict()
        return all(a[k] == b[k] for k in a if k not in _COSMETIC)

    @property
    def outputs_dir(self) -> Path:
        return self.folder / "outputs"

    def output_files(self) -> list[Path]:
        d = self.outputs_dir
        if not d.is_dir():
            return []
        return sorted(p for p in d.iterdir() if p.is_file() and p.suffix.lower() in READ_EXTENSIONS)

    def move_outputs_aside(self) -> Optional[Path]:
        """Move existing renders to outputs_old_<timestamp>/ (never deletes anything)."""
        files = self.output_files()
        if not files:
            return None
        dest = self.folder / f"outputs_old_{datetime.now():%Y%m%d_%H%M%S}"
        dest.mkdir()
        for f in files:
            shutil.move(str(f), dest / f.name)
        return dest

    # ---- GUI state (outputs folder, slot assignments, checklist) - per project
    def _load_state(self) -> dict:
        p = self.folder / STATE_FILE
        if not p.is_file() and (self.folder / OLD_STATE_FILE).is_file():
            p = self.folder / OLD_STATE_FILE
        try:
            return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def save_state(self):
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            (self.folder / STATE_FILE).write_text(json.dumps(self.state, indent=2), encoding="utf-8")
        except OSError:
            pass                       # state is a convenience; never fail on it

    def _rel(self, path: Path) -> str:
        try:
            return str(Path(path).resolve().relative_to(self.folder.resolve()))
        except ValueError:
            return str(Path(path).resolve())

    def _abs(self, s: str) -> Path:
        p = Path(s)
        return p if p.is_absolute() else self.folder / p

    def get_outputs_dir(self) -> Path:
        s = self.state.get("outputs_dir")
        return self._abs(s) if s else self.outputs_dir

    def set_outputs_dir(self, path: Path):
        self.state["outputs_dir"] = self._rel(path)
        self.save_state()

    def manual_assignments(self) -> dict[str, Path]:
        return {k: self._abs(v) for k, v in self.state.get("assignments", {}).items()}

    def set_manual_assignment(self, slot: str, path: Optional[Path]):
        a = self.state.setdefault("assignments", {})
        if path is None:
            a.pop(slot, None)
        else:
            a[slot] = self._rel(path)
        self.save_state()

    @property
    def analysis_dir(self) -> Path:
        return self.folder / "analysis"

    def load_report(self) -> Optional[dict]:
        p = self.analysis_dir / "report.json"
        try:
            return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
        except (OSError, json.JSONDecodeError):
            return None

    def set_generated(self, manifest: dict):
        self.manifest = manifest
        self.changed.emit()


# ---- recent projects

def _settings() -> QSettings:
    return QSettings("lutty", "lutty")


def recent_projects(limit: int = 8) -> list[Path]:
    items = _settings().value("recent", []) or []
    if isinstance(items, str):
        items = [items]
    return [Path(p) for p in items if (Path(p) / "manifest.json").is_file()][:limit]


def add_recent(folder: Path):
    items = [str(folder)] + [str(p) for p in recent_projects(20) if Path(p) != Path(folder)]
    _settings().setValue("recent", items[:8])
