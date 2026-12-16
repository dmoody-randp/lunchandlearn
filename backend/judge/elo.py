"""Elo math (SPEC section 5: initial 1500, K=32, draw = 0.5)."""

INITIAL_ELO = 1500.0
K_FACTOR = 32.0


def expected_score(rating_a, rating_b):
    """Probability-like expected score of A against B."""
    return 1.0 / (1.0 + 10.0 ** ((rating_b - rating_a) / 400.0))


def score_for(winner, side):
    """Actual score of `side` ('red'|'blue') given winner 'red'|'blue'|'draw'."""
    if winner == "draw":
        return 0.5
    if winner not in ("red", "blue"):
        raise ValueError("invalid winner: %r" % (winner,))
    return 1.0 if winner == side else 0.0


def update_ratings(rating_red, rating_blue, winner, k=K_FACTOR):
    """Return (new_red, new_blue, delta_red, delta_blue)."""
    s_red = score_for(winner, "red")
    s_blue = score_for(winner, "blue")
    e_red = expected_score(rating_red, rating_blue)
    e_blue = expected_score(rating_blue, rating_red)
    d_red = k * (s_red - e_red)
    d_blue = k * (s_blue - e_blue)
    return rating_red + d_red, rating_blue + d_blue, d_red, d_blue
