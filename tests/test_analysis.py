from datetime import date, timedelta

import pytest

from app.analysis import Candidate, Contract, best_per_expiration, find_candidates, prob_otm_call

TODAY = date(2026, 11, 22)


def test_prob_otm_is_between_zero_and_one():
    p = prob_otm_call(spot=100, strike=110, implied_vol=0.3, years_to_expiry=30 / 365)
    assert 0.0 < p < 1.0


def test_further_otm_strike_is_safer():
    near = prob_otm_call(100, 105, 0.3, 30 / 365)
    far = prob_otm_call(100, 120, 0.3, 30 / 365)
    assert far > near


def test_higher_vol_is_riskier_for_otm_call():
    calm = prob_otm_call(100, 110, 0.2, 30 / 365)
    wild = prob_otm_call(100, 110, 0.6, 30 / 365)
    assert calm > wild


def test_atm_call_is_roughly_a_coin_flip():
    p = prob_otm_call(100, 100, 0.3, 30 / 365, rate=0.0)
    assert p == pytest.approx(0.5, abs=0.05)


def test_known_value():
    # S=100, K=110, sigma=0.25, T=0.5, r=0.04
    # d2 = (ln(100/110) + (0.04 - 0.5*0.25**2)*0.5) / (0.25*sqrt(0.5)) ~= -0.5144
    # P(OTM) = N(-d2) = N(0.5144) ~= 0.6965
    p = prob_otm_call(100, 110, 0.25, 0.5, rate=0.04)
    assert p == pytest.approx(0.6965, abs=0.001)


def test_expired_option_is_deterministic():
    assert prob_otm_call(100, 110, 0.3, 0.0) == 1.0
    assert prob_otm_call(120, 110, 0.3, 0.0) == 0.0


def test_invalid_inputs_raise():
    with pytest.raises(ValueError):
        prob_otm_call(0, 110, 0.3, 0.1)


def _contract(strike, bid=1.0, iv=0.3, days=30):
    return Contract(
        expiration=TODAY + timedelta(days=days),
        strike=strike,
        bid=bid,
        ask=bid + 0.1,
        implied_vol=iv,
    )


def test_find_candidates_filters_by_probability_and_sorts_by_yield():
    contracts = [_contract(105, bid=3.0), _contract(115, bid=0.8), _contract(130, bid=0.1)]
    results = find_candidates(100, contracts, min_prob_otm=0.80, today=TODAY)

    assert results, "expected at least one candidate"
    assert all(r.prob_otm >= 0.80 for r in results)
    yields = [r.annualized_yield for r in results]
    assert yields == sorted(yields, reverse=True)
    assert 105 not in [r.strike for r in results]  # too close to the money


def test_find_candidates_skips_itm_expired_and_unquoted():
    contracts = [
        _contract(95),  # ITM
        _contract(120, bid=0.0),  # no bid
        _contract(120, iv=0.0),  # unusable IV
        _contract(120, days=0),  # expires today
    ]
    assert find_candidates(100, contracts, 0.5, TODAY) == []


def test_find_candidates_validates_threshold():
    with pytest.raises(ValueError):
        find_candidates(100, [], min_prob_otm=1.5, today=TODAY)


def _cand(exp, strike, annualized, prob=0.9):
    dte = (exp - TODAY).days
    return Candidate(exp, dte, strike, 1.0, 1.1, 0.3, prob, annualized * dte / 365, annualized)


def test_best_per_expiration_picks_highest_annualized_and_sorts_by_date():
    near, far = TODAY + timedelta(days=7), TODAY + timedelta(days=30)
    rows = best_per_expiration([
        _cand(far, 115, 0.08), _cand(near, 105, 0.30), _cand(far, 120, 0.05), _cand(near, 110, 0.12),
    ])
    assert [(r.expiration, r.strike) for r in rows] == [(near, 105), (far, 115)]


def test_best_per_expiration_can_prefer_a_higher_strike():
    # AMZN 2026-11-25: the $267.50 call bid more than the $265 call, so it wins on
    # annualized return even though it is not the lowest qualifying strike.
    exp = TODAY + timedelta(days=3)
    rows = best_per_expiration([
        _cand(exp, 265.0, 0.334, prob=0.924),
        _cand(exp, 267.5, 0.344, prob=0.935),
        _cand(exp, 270.0, 0.182, prob=0.961),
    ])
    assert [r.strike for r in rows] == [267.5]


def test_best_per_expiration_tie_goes_to_safer_strike():
    exp = TODAY + timedelta(days=7)
    rows = best_per_expiration([_cand(exp, 105, 0.2, prob=0.85), _cand(exp, 110, 0.2, prob=0.92)])
    assert [r.strike for r in rows] == [110]


def test_best_per_expiration_empty():
    assert best_per_expiration([]) == []
