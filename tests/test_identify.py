import pytest

from lutty.diag import NAMES, load_manifest
from lutty.identify import check_slot, identify
from lutty.images import find_output, load_image


@pytest.mark.parametrize("scenario,opts", [
    ("clean", {}), ("sharpen", {"sharpen": 0.8}), ("noise", {"noise": 0.003}),
    ("autoexp", {"auto_exposure": True}),
])
def test_each_output_identified(diag, render, scenario, opts):
    out = render(scenario, **opts)
    m = load_manifest(diag)
    for name in NAMES:
        img, _ = load_image(find_output(out, name))
        ok, msg = check_slot(img, m, name)
        assert ok, f"{scenario}/{name}: {msg}"


def test_swapped_file_detected(diag, render):
    out = render("clean")
    m = load_manifest(diag)
    img, _ = load_image(find_output(out, "03_lattice_shuffled"))
    ok, msg = check_slot(img, m, "01_lattice")
    assert not ok and "03_lattice_shuffled" in msg
    cands, _ = identify(load_image(find_output(out, "01_lattice"))[0], m)
    assert set(cands) == {"01_lattice", "02_lattice_repeat"}


def test_old_manifest_without_fingerprints(diag):
    """Folders written by lutty 0.1 have no fingerprints; they are derived instead."""
    from lutty.identify import fingerprints
    m = load_manifest(diag)
    old = {**m, "files": [{k: v for k, v in f.items() if k != "fingerprint"} for f in m["files"]]}
    assert fingerprints(old) == fingerprints(m)
