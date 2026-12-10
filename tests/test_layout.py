import numpy as np
import pytest

from lutty.layout import SAFE_INSET, largest_lattice, make_tile_layout


@pytest.mark.parametrize("w,h,n", [(1920, 1080, 33), (1920, 1080, 65), (3840, 2160, 65),
                                   (1000, 1600, 33), (640, 480, 33), (300, 300, 17),
                                   (2048, 858, 33)])
def test_layout_fits_and_is_unique(w, h, n):
    lay = make_tile_layout(n, w, h, guard=16)
    assert lay is not None
    xs, ys = lay.positions()
    assert len(set(zip(xs.tolist(), ys.tolist()))) == n ** 3          # one pixel per point
    assert xs.min() >= SAFE_INSET + 16 and xs.max() < w - SAFE_INSET - 16
    assert ys.min() >= SAFE_INSET + 16 and ys.max() < h - SAFE_INSET - 16


def test_too_big_and_largest():
    assert make_tile_layout(65, 640, 480, 16) is None
    big = largest_lattice(640, 480, 16)
    assert make_tile_layout(big, 640, 480, 16) is not None
    assert make_tile_layout(big + 1, 640, 480, 16) is None


def test_red_fastest_order():
    lay = make_tile_layout(5, 600, 400)
    xs, ys = lay.positions()
    assert xs[1] - xs[0] == 1 and ys[1] == ys[0]          # r+1: next pixel to the right
    assert ys[5] - ys[0] == 1 and xs[5] == xs[0]          # g+1: next row
