"""Pure pricing/probability logic. No network, no framework imports.

Keeping this module dependency-free makes it trivial to unit test and to reuse
later from background workers or alternative algorithms.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

DEFAULT_RISK_FREE_RATE = 0.04


@dataclass(frozen=True)
class Contract:
    """One call option as returned by a data provider."""

    expiration: date
    strike: float
    bid: float
    ask: float
    implied_vol: float  # annualized, e.g. 0.35 == 35%


@dataclass(frozen=True)
class Candidate:
    """A call that satisfies the user's probability criterion."""

    expiration: date
    days_to_expiry: int
    strike: float
    bid: float
    ask: float
    implied_vol: float
    prob_otm: float  # 0..1
    premium_yield: float  # bid / spot, over the holding period
    annualized_yield: float  # simple annualization of premium_yield


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def prob_otm_call(
    spot: float,
    strike: float,
    implied_vol: float,
    years_to_expiry: float,
    rate: float = DEFAULT_RISK_FREE_RATE,
) -> float:
    """Model probability that a call finishes out of the money.

    Uses the Black-Scholes risk-neutral probability P(S_T <= K) = N(-d2).
    This is a model estimate built on implied volatility, not a guarantee.
    """
    if spot <= 0 or strike <= 0:
        raise ValueError("spot and strike must be positive")

    # Degenerate cases: no time or no volatility left -> outcome is deterministic.
    if years_to_expiry <= 0 or implied_vol <= 0:
        forward = spot * math.exp(rate * max(years_to_expiry, 0.0))
        return 1.0 if forward <= strike else 0.0

    vol_sqrt_t = implied_vol * math.sqrt(years_to_expiry)
    d2 = (
        math.log(spot / strike) + (rate - 0.5 * implied_vol**2) * years_to_expiry
    ) / vol_sqrt_t
    return _norm_cdf(-d2)


def find_candidates(
    spot: float,
    contracts: list[Contract],
    min_prob_otm: float,
    today: date,
    rate: float = DEFAULT_RISK_FREE_RATE,
) -> list[Candidate]:
    """Return out-of-the-money calls whose P(expire OTM) >= min_prob_otm.

    Results are sorted by annualized yield, highest first.
    """
    if not 0.0 < min_prob_otm < 1.0:
        raise ValueError("min_prob_otm must be between 0 and 1 (exclusive)")

    results: list[Candidate] = []
    for c in contracts:
        dte = (c.expiration - today).days
        if dte < 1:
            continue
        if c.strike <= spot:  # only consider OTM strikes
            continue
        if c.bid <= 0 or c.implied_vol <= 0:  # no market / unusable IV
            continue

        prob = prob_otm_call(spot, c.strike, c.implied_vol, dte / 365.0, rate)
        if prob < min_prob_otm:
            continue

        premium_yield = c.bid / spot
        results.append(
            Candidate(
                expiration=c.expiration,
                days_to_expiry=dte,
                strike=c.strike,
                bid=c.bid,
                ask=c.ask,
                implied_vol=c.implied_vol,
                prob_otm=prob,
                premium_yield=premium_yield,
                annualized_yield=premium_yield * 365.0 / dte,
            )
        )

    results.sort(key=lambda r: r.annualized_yield, reverse=True)
    return results


def best_per_expiration(candidates: list[Candidate]) -> list[Candidate]:
    """One row per expiration: the qualifying call with the highest annualized return.

    This is usually the lowest qualifying strike, but not always: quotes are not
    perfectly monotonic, so a higher strike can carry a higher bid (more premium and
    a safer strike). Ties go to the higher probability of expiring OTM.
    Sorted by expiration, soonest first.
    """
    best: dict[date, Candidate] = {}
    for c in candidates:
        current = best.get(c.expiration)
        if current is None or (c.annualized_yield, c.prob_otm) > (
            current.annualized_yield,
            current.prob_otm,
        ):
            best[c.expiration] = c
    return [best[exp] for exp in sorted(best)]
