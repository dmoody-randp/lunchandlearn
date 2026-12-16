import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402

import elo  # noqa: E402


def test_constants():
    assert elo.K_FACTOR == 32
    assert elo.INITIAL_ELO == 1500


def test_expected_equal_ratings_is_half():
    assert elo.expected_score(1500, 1500) == pytest.approx(0.5)


def test_expected_400_gap():
    assert elo.expected_score(1900, 1500) == pytest.approx(10 / 11)
    assert elo.expected_score(1500, 1900) == pytest.approx(1 / 11)


def test_win_from_equal_moves_16():
    nr, nb, dr, db = elo.update_ratings(1500, 1500, "red")
    assert (nr, nb) == pytest.approx((1516.0, 1484.0))
    assert (dr, db) == pytest.approx((16.0, -16.0))


def test_blue_win_symmetric():
    nr, nb, dr, db = elo.update_ratings(1500, 1500, "blue")
    assert (dr, db) == pytest.approx((-16.0, 16.0))


def test_draw_equal_ratings_no_change():
    nr, nb, dr, db = elo.update_ratings(1500, 1500, "draw")
    assert (nr, nb) == (1500.0, 1500.0)


def test_draw_moves_toward_lower_rated():
    nr, nb, dr, db = elo.update_ratings(1900, 1500, "draw")
    # E_red = 10/11; delta = 32 * (0.5 - 10/11)
    assert dr == pytest.approx(32 * (0.5 - 10 / 11))
    assert db == pytest.approx(-dr)


def test_upset_pays_more():
    _, _, dr, _ = elo.update_ratings(1500, 1900, "red")
    assert dr == pytest.approx(32 * (1 - 1 / 11))


def test_zero_sum():
    _, _, dr, db = elo.update_ratings(1623.4, 1411.9, "blue")
    assert dr + db == pytest.approx(0.0)


def test_invalid_winner():
    with pytest.raises(ValueError):
        elo.update_ratings(1500, 1500, "nobody")
