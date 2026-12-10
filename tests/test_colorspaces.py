import numpy as np
import pytest

from lutty import colorspaces as csp

MID_GREY = {  # published code values for linear 0.18
    "acescct": 0.4135, "acescc": 0.4135, "arri_logc3": 0.3910,
    "arri_logc4": 0.2784, "sony_slog3": 0.4106,
}


@pytest.mark.parametrize("name,expected", MID_GREY.items())
def test_mid_grey(name, expected):
    assert csp.lookup(name).from_linear(0.18) == pytest.approx(expected, abs=5e-4)


@pytest.mark.parametrize("name", [n for n, c in csp.PRESETS.items() if c.to_linear is not None])
def test_round_trip(name):
    cs = csp.lookup(name)
    x = np.linspace(*cs.domain, 501)
    assert np.allclose(cs.from_linear(cs.to_linear(x)), x, atol=1e-5)


def test_acescct_shaper_range():
    cs = csp.lookup("acescg")
    assert cs.shaper_name == "acescct"
    assert float(cs.shaper_decode(1.0)) == pytest.approx(222.86, rel=1e-3)
    assert float(cs.shaper_decode(0.0)) == pytest.approx(-0.006917, rel=1e-3)


def test_aliases_and_unknown():
    assert csp.lookup("LogC4").name == "arri_logc4"
    assert csp.lookup("lin_srgb").name == "lin_rec709"
    with pytest.raises(KeyError):
        csp.lookup("nope")
