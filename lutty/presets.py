"""Settings presets for the diagnostic images ("ACEScg · HD · 33³" and your own).

Three sources, later ones winning on a name clash:
  built-in   shipped with lutty (read-only)
  studio     JSON files listed in LUTTY_PRESETS_PATH (os.pathsep separated, read-only) -
             for sharing a pipeline's presets with the whole team
  user       presets.json in the user's config folder (save / delete here)

A preset stores every DiagConfig setting except the output folder.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Optional

from .diag import DiagConfig, plan
from .errors import LuttyError

FORMAT = "lutty_presets"
OLD_FORMATS = {"luter_presets"}        # files written before the rename to Lutty
VERSION = 1
EXCLUDED = {"out_dir"}
FIELDS = [f.name for f in fields(DiagConfig) if f.name not in EXCLUDED]

BUILTIN_SOURCE, STUDIO_SOURCE, USER_SOURCE = "built-in", "studio", "user"


def _b(space, w, h, n, out="rec709", **kw) -> dict:
    return {"input_space": space, "width": w, "height": h, "lattice_size": n,
            "output_space": out, **kw}


BUILTIN: dict[str, dict] = {
    "ACEScg · HD 1920×1080 · 33³": _b("acescg", 1920, 1080, 33),
    "ACEScg · UHD 3840×2160 · 65³": _b("acescg", 3840, 2160, 65),
    "ACES2065-1 · HD 1920×1080 · 33³": _b("aces2065-1", 1920, 1080, 33),
    "ACEScct · HD 1920×1080 · 33³": _b("acescct", 1920, 1080, 33),
    "Linear Rec.709 · HD 1920×1080 · 33³": _b("lin_rec709", 1920, 1080, 33),
    "ARRI LogC4 · HD 1920×1080 · 33³": _b("arri_logc4", 1920, 1080, 33),
    "Sony S-Log3 · HD 1920×1080 · 33³": _b("sony_slog3", 1920, 1080, 33),
    "sRGB display → display · HD · 17³": _b("srgb", 1920, 1080, 17, "srgb"),
}


@dataclass
class Preset:
    name: str
    settings: dict
    source: str                         # built-in / studio / user
    path: Optional[Path] = None         # file it came from (studio / user)

    @property
    def editable(self) -> bool:
        return self.source == USER_SOURCE

    def config(self, base: Optional[DiagConfig] = None) -> DiagConfig:
        """The preset applied to ``base`` (whose output folder is kept)."""
        return apply(self.settings, base)

    def summary(self) -> str:
        s = self.settings
        return (f"{s.get('input_space', '?')} → {s.get('output_space', 'rec709')}, "
                f"{s.get('width', '?')}×{s.get('height', '?')}, {s.get('lattice_size', '?')}³")


# --------------------------------------------------------------------------- locations

def config_dir() -> Path:
    """Per-user config folder (no third-party dependency)."""
    env = os.environ.get("LUTTY_CONFIG_DIR")
    if env:
        return Path(env)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming"
        return Path(base) / "lutty"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "lutty"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "lutty"


def user_file() -> Path:
    return config_dir() / "presets.json"


def studio_files() -> list[Path]:
    env = os.environ.get("LUTTY_PRESETS_PATH", "")
    return [Path(p) for p in env.split(os.pathsep) if p.strip()]


# --------------------------------------------------------------------------- (de)serialising

def settings_of(cfg: DiagConfig) -> dict:
    d = cfg.to_dict()
    out = {k: d[k] for k in FIELDS}
    if out.get("domain") is not None:
        out["domain"] = list(out["domain"])
    return out


def apply(settings: dict, base: Optional[DiagConfig] = None) -> DiagConfig:
    base = base or DiagConfig()
    d = base.to_dict()
    # a preset fully describes the settings: fields it leaves out go back to their defaults
    defaults = DiagConfig().to_dict()
    for k in FIELDS:
        d[k] = settings.get(k, defaults[k])
    return DiagConfig.from_dict(d)


def _read_file(path: Path) -> dict[str, dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise LuttyError(f"cannot read presets file {path}: {e}") from None
    if not isinstance(data, dict) or data.get("format") not in {FORMAT} | OLD_FORMATS:
        raise LuttyError(f"{path} is not a lutty presets file")
    presets = data.get("presets", {})
    if not isinstance(presets, dict):
        raise LuttyError(f"{path}: 'presets' must be an object")
    return {str(k): {f: v for f, v in s.items() if f in FIELDS}
            for k, s in presets.items() if isinstance(s, dict)}


def _write_file(path: Path, presets: dict[str, dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"format": FORMAT, "version": VERSION, "presets": presets},
                              indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)                                   # atomic: never a half-written file


# --------------------------------------------------------------------------- API

def all_presets(errors: Optional[list] = None) -> dict[str, Preset]:
    """Every preset by name. Unreadable studio / user files are skipped and reported in
    ``errors`` (if given) rather than breaking the app."""
    out = {n: Preset(n, s, BUILTIN_SOURCE) for n, s in BUILTIN.items()}
    for path, source in [(p, STUDIO_SOURCE) for p in studio_files()] + [(user_file(), USER_SOURCE)]:
        try:
            for n, s in _read_file(path).items():
                out[n] = Preset(n, s, source, path)
        except LuttyError as e:
            if errors is not None:
                errors.append(str(e))
    return out


def get(name: str) -> Preset:
    p = all_presets().get(name)
    if p is None:
        close = [n for n in all_presets() if name.lower() in n.lower()]
        if len(close) == 1:
            return all_presets()[close[0]]
        raise LuttyError(f"unknown preset '{name}'" +
                         (f" - did you mean one of: {', '.join(close)}" if close else
                          " (see --list-presets)"))
    return p


def find_matching(cfg: DiagConfig) -> Optional[str]:
    """Name of a preset with exactly these settings, if any (user presets first)."""
    s = settings_of(cfg)
    ps = all_presets()
    for src in (USER_SOURCE, STUDIO_SOURCE, BUILTIN_SOURCE):
        for n, p in ps.items():
            if p.source == src and settings_of(p.config()) == s:
                return n
    return None


def save(name: str, cfg: DiagConfig, overwrite: bool = False) -> Preset:
    name = name.strip()
    if not name:
        raise LuttyError("a preset needs a name")
    existing = all_presets().get(name)
    if existing is not None and not existing.editable:
        raise LuttyError(f"'{name}' is a {existing.source} preset - choose another name")
    if existing is not None and not overwrite:
        raise LuttyError(f"a preset called '{name}' already exists")
    plan(cfg)                                           # never save settings that cannot work
    presets = _read_file(user_file())
    presets[name] = settings_of(cfg)
    _write_file(user_file(), presets)
    return Preset(name, presets[name], USER_SOURCE, user_file())


def delete(name: str):
    p = all_presets().get(name)
    if p is None:
        raise LuttyError(f"unknown preset '{name}'")
    if not p.editable:
        raise LuttyError(f"'{name}' is a {p.source} preset and cannot be deleted here")
    presets = _read_file(user_file())
    presets.pop(name, None)
    _write_file(user_file(), presets)


def export(names: list[str], path: Path):
    ps = all_presets()
    missing = [n for n in names if n not in ps]
    if missing:
        raise LuttyError(f"unknown preset(s): {', '.join(missing)}")
    _write_file(Path(path), {n: ps[n].settings for n in names})


def import_file(path: Path, overwrite: bool = False) -> list[str]:
    """Copy the presets of a file into the user's presets. Returns the names imported;
    names that already exist are skipped unless ``overwrite``."""
    incoming = _read_file(Path(path))
    if not incoming and not Path(path).is_file():
        raise LuttyError(f"no such file: {path}")
    current, ps = _read_file(user_file()), all_presets()
    done = []
    for n, s in incoming.items():
        if n in ps and (not ps[n].editable or not overwrite):
            continue
        try:
            plan(apply(s))
        except LuttyError as e:
            raise LuttyError(f"preset '{n}' in {path}: {e}") from None
        current[n] = s
        done.append(n)
    _write_file(user_file(), current)
    return done


def describe() -> str:
    lines = []
    for n, p in all_presets().items():
        lines.append(f"  {n:<40} {p.summary()}  [{p.source}]")
    return "\n".join(lines)
