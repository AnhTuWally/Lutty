import pytest

from lutty.diag import DiagConfig, generate
from lutty.simulate import SimOptions, render_folder

SMALL = dict(width=960, height=540, lattice_size=17, preview=False)


@pytest.fixture(scope="session")
def diag(tmp_path_factory):
    """A small ACEScg diagnostics folder, shared by all tests (treat as read-only)."""
    out = tmp_path_factory.mktemp("diag")
    generate(DiagConfig(input_space="acescg", out_dir=out, **SMALL))
    return out


@pytest.fixture(scope="session")
def render(diag, tmp_path_factory):
    """render(name, fmt='png16', **SimOptions) -> outputs folder (cached per scenario)."""
    cache = {}

    def _render(name, fmt="png16", **opts):
        if name not in cache:
            out = tmp_path_factory.mktemp(f"out_{name}")
            render_folder(diag, out, SimOptions(seed=1, **opts), fmt)
            cache[name] = out
        return cache[name]
    return _render


@pytest.fixture(autouse=True)
def isolated_presets(tmp_path, monkeypatch):
    """Never touch the real user's presets; no studio presets unless a test sets them."""
    monkeypatch.setenv("LUTTY_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.delenv("LUTTY_PRESETS_PATH", raising=False)
