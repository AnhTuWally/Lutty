import numpy as np
import pytest

from lutty import colorspaces as csp
from lutty.errors import LuttyError
from lutty.lut import Lut, load, read_cube, write_clf, write_cube

RNG = np.random.default_rng(7)


def identity_3d(n):
    t = np.linspace(0, 1, n)
    b, g, r = np.meshgrid(t, t, t, indexing="ij")
    return np.stack([r, g, b], -1)


def test_cube_roundtrip_3d_and_1d(tmp_path):
    lut = Lut("3d", RNG.random((5, 5, 5, 3)), (0.05, 1.2), "acescct", "t", ["hello"])
    write_cube(tmp_path / "a.cube", lut)
    back = read_cube(tmp_path / "a.cube")
    assert back.kind == "3d" and back.size == 5 and back.shaper == "acescct"
    assert back.domain == (0.05, 1.2) and back.comments == ["hello"] and back.title == "t"
    assert np.abs(back.table - lut.table).max() < 1e-6
    lut1 = Lut("1d", np.cumsum(RNG.random((64, 3)), 0), (-0.1, 1.3))
    write_cube(tmp_path / "b.cube", lut1)
    back = load(tmp_path / "b.cube")
    assert back.kind == "1d" and back.shaper == "identity" and back.domain == (-0.1, 1.3)
    assert np.abs(back.table - lut1.table).max() < 1e-5
    assert load(tmp_path / "b.cube", shaper="acescct").shaper == "acescct"


def test_read_resolve_cube_and_errors(tmp_path):
    p = tmp_path / "r.cube"
    p.write_text("LUT_3D_SIZE 2\nLUT_3D_INPUT_RANGE 0 2\n" +
                 "\n".join(f"{r} {g} {b}" for b in (0, 1) for g in (0, 1) for r in (0, 1)))
    lut = read_cube(p)
    assert lut.domain == (0.0, 2.0)
    assert np.allclose(lut.apply_u([[1.0, 0.5, 2.0]]), [[0.5, 0.25, 1.0]])
    p.write_text("LUT_3D_SIZE 2\n0 0 0\n")
    with pytest.raises(LuttyError, match="expected 8 rows"):
        read_cube(p)
    p.write_text("LUT_1D_SIZE 2\nLUT_3D_SIZE 2\n")
    with pytest.raises(LuttyError, match="both a 1D shaper and a 3D"):
        read_cube(p)
    with pytest.raises(LuttyError, match=".cube"):
        load(tmp_path / "x.clf")


def test_apply_nodes_identity_and_clamping():
    t = RNG.random((9, 9, 9, 3))
    lut = Lut("3d", t, (0.0, 1.0))
    i = np.array([[2, 5, 7]])
    assert np.allclose(lut.apply_u(i / 8.0), t[7, 5, 2][None])          # [b,g,r] indexing
    ident = Lut("3d", identity_3d(5), (-0.5, 1.5))
    x = RNG.uniform(-0.5, 1.5, (100, 3))
    assert np.allclose(ident.apply_u(x), (x + 0.5) / 2)
    assert np.allclose(ident.apply_u([[-3.0, 9.0, np.nan]]), [[0.0, 1.0, 0.25]])
    lin = np.array([[0.18, 0.18, 0.18]])
    assert np.allclose(ident.apply(lin), (0.18 + 0.5) / 2)           # identity: no encoding
    sh = Lut("3d", identity_3d(5), (-0.5, 1.5), "acescct")
    assert np.allclose(sh.apply(lin), (csp.acescct_encode(lin) + 0.5) / 2, atol=1e-6)


def test_lut_validation():
    with pytest.raises(LuttyError):
        Lut("3d", np.zeros((4, 4, 3, 3)))
    with pytest.raises(LuttyError):
        Lut("1d", np.zeros((4, 2)))
    with pytest.raises(LuttyError):
        Lut("2d", np.zeros((4, 3)))
    with pytest.raises(LuttyError):
        Lut("1d", np.zeros((4, 3)), (1.0, 1.0))
    with pytest.raises(LuttyError):
        Lut("1d", np.zeros((4, 3)), shaper="log")


@pytest.mark.parametrize("domain", [(0.0, 1.0), (0.05, 1.2)])
def test_cube_and_clf_match_opencolorio(tmp_path, domain):
    O = pytest.importorskip("PyOpenColorIO")
    lut = Lut("3d", RNG.random((9, 9, 9, 3)), domain, "acescct")
    tag = f"{domain[1]}".replace(".", "_")          # OCIO caches files by path
    write_cube(tmp_path / f"a{tag}.cube", lut)
    write_clf(tmp_path / f"a{tag}.clf", lut, "test", ["a & <b>"], "ACEScg", "rec709")
    lin = np.concatenate([RNG.uniform(-0.01, 0.02, (300, 3)), np.exp(RNG.uniform(-6, 5, (700, 3)))])

    def ocio(path, px):
        p = O.Config.CreateRaw().getProcessor(
            O.FileTransform(src=str(path), interpolation=O.INTERP_TETRAHEDRAL)).getDefaultCPUProcessor()
        a = np.ascontiguousarray(px, np.float32).copy()
        p.applyRGB(a)
        return a
    ref = lut.apply(lin)
    assert np.abs(ocio(tmp_path / f"a{tag}.clf", lin) - ref).max() < 0.05 / 1023
    u = csp.acescct_encode(lin)
    assert np.abs(ocio(tmp_path / f"a{tag}.cube", u) - ref).max() < 0.01 / 1023
    # 1D with an extended domain
    l1 = Lut("1d", np.cumsum(RNG.random((256, 3)), 0) / 100, (-0.1, 1.2))
    write_cube(tmp_path / f"b{tag}.cube", l1)
    write_clf(tmp_path / f"b{tag}.clf", l1, "t")
    x = RNG.uniform(-0.3, 1.4, (1000, 3))
    for f in (f"b{tag}.cube", f"b{tag}.clf"):
        assert np.abs(ocio(tmp_path / f, x) - l1.apply(x)).max() < 0.01 / 1023
