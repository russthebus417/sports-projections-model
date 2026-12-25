"""Tests for v23_sim_prototype.py. Run with pytest, or: python3 -B tests/test_v23_sim_prototype.py"""
import math
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import v23_sim_prototype as v  # noqa: E402

N = 25_000
GAMES = {
    "NFL": dict(proj_margin_home=-3.0, proj_total=44.5),
    "NBA": dict(proj_margin_home=4.5, proj_total=226.5),
    "NHL": dict(mu_home=3.2, mu_away=2.6),
    "MLB": dict(mu_home=4.6, mu_away=4.1),
}
LINES = {"NFL": (-3.0, 44.0), "NBA": (-4.0, 226.0), "NHL": (-1.5, 6.0), "MLB": (-1.5, 8.0)}
ALTS = {"NFL": [-7.5, -6.5, -3.5, -2.5, 0.5, 3.5], "NBA": [-10.5, -4.5, 0.5, 5.5],
        "NHL": [-2.5, -1.5, 1.5, 2.5], "MLB": [-2.5, -1.5, 1.5, 2.5]}
ALTT = {"NFL": [37.5, 41.0, 47.5, 51.0], "NBA": [215.5, 220.0, 230.5], "NHL": [4.5, 5.5, 6.5, 7.5],
        "MLB": [6.5, 7.5, 8.5, 9.5, 10.5]}


def sim(sport, gid=None, n=N, **kw):
    return v.simulate_game(v.GameInput(sport, gid or f"{sport}-test", n_sims=n, **GAMES[sport], **kw))


SIMS = {s: sim(s) for s in GAMES}


def test_normalization_all_sports_all_lines():
    for sport, s in SIMS.items():
        sp, tl = LINES[sport]
        ev = v.evaluate_simulation(s, spread_home=sp, total_line=tl, alt_spreads=ALTS[sport], alt_totals=ALTT[sport])
        outs = list(ev.moneyline.values())
        for d in ev.spreads.values():
            outs += list(d.values())
        for d in ev.totals.values():
            outs += list(d.values())
        for o in outs:
            assert abs(o.total_prob - 1.0) < 1e-12, (sport, o)
            assert min(o.p_win, o.p_push, o.p_loss) >= -1e-15
        if sport != "NFL":
            assert np.all(s.margin != 0), sport


def test_half_point_lines_have_no_push():
    for sport, s in SIMS.items():
        assert v.settle_spread(s.home_scores, s.away_scores, -2.5).p_push == 0
        assert v.settle_total(s.home_scores, s.away_scores, 0.5 + math.floor(s.total.mean())).p_push == 0


def test_cross_market_consistency():
    for sport, s in SIMS.items():
        H, A = s.home_scores, s.away_scores
        ml = v.settle_moneyline(H, A, sport, "home")
        if sport != "NFL":
            sp = v.settle_spread(H, A, 0.5, "home")  # home +0.5 covers iff home wins, tie-free
            assert abs(sp.p_win - ml.p_win) < 1e-15, sport
            sp2 = v.settle_spread(H, A, -0.5, "home")
            assert abs(sp2.p_win - ml.p_win) < 1e-15, sport
        else:
            # NFL: home -0.5 wins iff home wins; ML push = tie
            assert abs(v.settle_spread(H, A, -0.5).p_win - ml.p_win) < 1e-15
        # monotonicity: home cover prob non-decreasing as home gets more points
        lines = sorted(ALTS[sport] + [-20.5, 20.5])
        covers = [v.settle_spread(H, A, x).p_win for x in lines]
        assert all(covers[i] <= covers[i + 1] + 1e-15 for i in range(len(covers) - 1)), (sport, covers)
        tl = sorted(ALTT[sport])
        overs = [v.settle_total(H, A, x).p_win for x in tl]
        assert all(overs[i] >= overs[i + 1] - 1e-15 for i in range(len(overs) - 1)), (sport, overs)
        # exact equivalence between draws and reported probabilities
        x = -3.0
        o = v.settle_spread(H, A, x)
        m = H - A
        assert o.p_win == np.mean(m + x > 0) and o.p_push == np.mean(m + x == 0)
        assert abs(o.p_cond - o.p_win / (o.p_win + o.p_loss)) < 1e-15
        # fair odds consistent with conditional probability
        fd = v.fair_decimal_push_aware(o.p_win, o.p_loss)
        assert abs(fd - (1 - o.p_push) / o.p_win) < 1e-12
        assert abs(v.american_to_decimal(o.fair_american) - fd) < 1e-9
        assert o.ci95[0] <= o.p_cond <= o.ci95[1]


def test_nfl_key_numbers_preserved_and_margin_untouched():
    s = SIMS["NFL"]
    km, pm = s.meta["margin_support"], s.meta["margin_pmf"]
    m = s.margin
    for k in (3, 7, 6, 10, 14, -3, -7):
        emp = np.mean(m == k)
        tgt = pm[km == k][0]
        assert abs(emp - tgt) < 0.006, (k, emp, tgt)
    ks, base = v.discretized_normal(-3.0, v.PRIORS["NFL"]["sigma_margin"], -80, 80)
    assert pm[km == 3][0] > 1.3 * base[ks == 3][0]
    assert pm[km == 7][0] > 1.2 * base[ks == 7][0]
    # repair adjusts totals only: margin equals the inverse-CDF margin draw
    rng = np.random.Generator(np.random.PCG64(s.seed))
    z = v.antithetic_normals(rng, s.n_sims, 3)
    um, ut = v.copula_pair(z[:, 0:2], s.meta["rho_mt"])
    M = v._inv_cdf(um, v._cdf(pm), km)
    assert np.array_equal(M, m)
    assert np.all(s.home_scores >= 0) and np.all(s.away_scores >= 0)


def test_total_mean_preserved_by_repair():
    for sport in ("NFL", "NBA"):
        s = SIMS[sport]
        kt, pt = s.meta["total_support"], s.meta["total_pmf"]
        target = float(np.sum(kt * pt))
        assert abs(float(s.total.mean()) - target) < 0.25, (sport, s.total.mean(), target)
        emp = np.array([np.mean(s.total == k) for k in kt])
        assert np.max(np.abs(emp - pt)) < 0.01, (sport, np.max(np.abs(emp - pt)))


def test_nba_margin_matches_tie_free_pmf():
    s = SIMS["NBA"]
    km, pm = s.meta["margin_support"], s.meta["margin_pmf"]
    assert pm[km == 0][0] == 0
    assert abs(np.sum(km * pm) - 4.5) < 1e-6
    emp = np.array([np.mean(s.margin == k) for k in km])
    assert np.max(np.abs(emp - pm)) < 0.006


def test_count_sport_resolution():
    h = SIMS["NHL"]
    assert np.all(np.abs(h.margin) >= 1)
    b = SIMS["MLB"]
    assert np.all(np.abs(b.margin) >= 1)
    p = sim("NHL", "nhl-playoff", playoff=True)
    assert np.all(p.margin != 0)
    # puck line -1.5 win implies moneyline win
    assert np.all(~(h.margin >= 2) | (h.margin > 0))


def test_antithetic_determinism():
    for sport in GAMES:
        a = sim(sport, "same-id")
        b = sim(sport, "same-id")
        c = sim(sport, "other-id")
        assert np.array_equal(a.home_scores, b.home_scores) and np.array_equal(a.away_scores, b.away_scores)
        assert not (np.array_equal(a.home_scores, c.home_scores) and np.array_equal(a.away_scores, c.away_scores))
    for n in (101, 1000, 1001):
        z = v.antithetic_normals(np.random.Generator(np.random.PCG64(1)), n, 3)
        assert z.shape == (n, 3)
        h = (n + 1) // 2
        assert np.allclose(z[: n - h] * -1, z[h:])


def test_antithetic_variance_reduction():
    # Monte Carlo SE of P(home win) across seeds, antithetic vs plain sampling
    def plain(seed, n):
        rng = np.random.Generator(np.random.PCG64(seed))
        z = rng.standard_normal((n, 2))
        um, ut = v.copula_pair(z, 0.0)
        km, pm = v.nfl_margin_pmf(-3.0)
        return np.mean(v._inv_cdf(um, v._cdf(pm), km) > 0)
    anti = [np.mean(sim("NFL", f"anti-{i}").margin > 0) for i in range(60)]
    pl = [plain(1000 + i, N) for i in range(60)]
    assert np.std(anti) < np.std(pl), (np.std(anti), np.std(pl))


def test_availability_mixture_law_of_total_variance():
    a = sim("NBA", "star-in")
    b = v.simulate_game(v.GameInput("NBA", "star-out", proj_margin_home=1.5, proj_total=222.5, n_sims=N))
    p_play = 0.55
    mix = v.mix_availability_scenarios([v.Scenario("in", p_play, a.home_scores, a.away_scores),
                                        v.Scenario("out", 1 - p_play, b.home_scores, b.away_scores)],
                                       "NBA", spread_home=-3.5, total_line=224.5)
    for var, d in mix.scores.items():
        vs = d["var"]
        assert abs(vs.total - (vs.within + vs.between)) < 1e-9
        pooled = {"margin": mix.pooled_home - mix.pooled_away, "total": mix.pooled_home + mix.pooled_away,
                  "home": mix.pooled_home, "away": mix.pooled_away}[var].astype(float)
        assert abs(vs.total - v._wvar(pooled, mix.pooled_weights)) < 1e-6, var
    pin = v.settle_moneyline(a.home_scores, a.away_scores, "NBA").p_cond
    pout = v.settle_moneyline(b.home_scores, b.away_scores, "NBA").p_cond
    pr = mix.probabilities["ml_home"]
    assert abs(pr["p"] - v.two_scenario_mixture(p_play, pin, pout)) < 1e-12
    assert abs(pr["total"] - (pr["aleatoric_within"] + pr["var_between"])) < 1e-12
    assert abs(pr["total"] - pr["p"] * (1 - pr["p"])) < 1e-12
    assert pr["var_between"] > 0
    # multiple independent questionable players
    grid = v.scenario_grid([("starA", 0.5), ("starB", 0.75)])
    assert len(grid) == 4 and abs(sum(g[1] for g in grid) - 1) < 1e-12
    try:
        v.mix_availability_scenarios([v.Scenario("x", 0.6, a.home_scores, a.away_scores)])
        raise AssertionError("weights not summing to 1 should fail")
    except ValueError:
        pass


def test_uncertainty_and_kelly():
    base = v.data_quality_variance(0.95, 10, 120, False, 500, 250)
    assert v.data_quality_variance(0.6, 10, 120, False, 500, 250) > base
    assert v.data_quality_variance(0.95, 100, 120, False, 500, 250) > base
    assert v.data_quality_variance(0.95, 10, 120, True, 500, 250) > base
    assert v.data_quality_variance(0.95, 10, 120, False, 50, 250) > base
    d1 = v.predictive_variance(0.25, 0.0005, 0.0002)
    d2 = v.predictive_variance(0.25, 0.0020, 0.0002)
    assert d2.total > d1.total and abs(d1.total - (0.25 + 0.0005 + 0.0002)) < 1e-15
    d = 1 + 100 / 110
    stakes = [v.uncertainty_kelly(0.56, 0.0, 0.44, d, vp, cap_bet=1.0).stake for vp in (0.0, 0.0005, 0.002, 0.01)]
    assert all(stakes[i] > stakes[i + 1] for i in range(len(stakes) - 1)), stakes
    more_dq = v.uncertainty_kelly(0.56, 0.0, 0.44, d, 0.0005 + 0.001).stake
    assert more_dq < v.uncertainty_kelly(0.56, 0.0, 0.44, d, 0.0005).stake
    # push-aware formula
    f = v.push_aware_kelly(0.50, 0.42, d)
    assert abs(f - ((d - 1) * 0.50 - 0.42) / ((d - 1) * 0.92)) < 1e-12
    # caps
    big = v.uncertainty_kelly(0.70, 0.0, 0.30, d, 0.0)
    assert big.stake <= 0.010 + 1e-15 and big.capped_by == "per_bet"
    g = v.uncertainty_kelly(0.56, 0.0, 0.44, d, 0.0, cap_game_remaining=0.002)
    assert g.stake <= 0.002 + 1e-15
    day = v.uncertainty_kelly(0.56, 0.0, 0.44, d, 0.0, cap_day_remaining=0.001)
    assert day.stake <= 0.001 + 1e-15
    q = v.uncertainty_kelly(0.58, 0.0, 0.42, d, 0.0003, cap_bet=1.0)
    assert q.stake > 0 and q.after_fraction <= 0.25 * q.full_kelly + 1e-15
    # zero / negative edge
    assert v.uncertainty_kelly(0.50, 0.0, 0.50, d, 0.0).stake == 0
    assert v.uncertainty_kelly(0.45, 0.0, 0.55, d, 0.0).stake == 0
    assert v.uncertainty_kelly(0.70, 0.0, 0.30, d, 0.0, suspect=True).stake == 0
    capped = v.apply_exposure_caps([0.01, 0.01, 0.01, 0.01, 0.01, 0.01], ["a", "a", "b", "c", "d", "e"])
    assert sum(capped[:2]) <= 0.015 + 1e-12 and sum(capped) <= 0.05 + 1e-12


def benchmark(n):
    out = {}
    for sport in GAMES:
        sim(sport, f"warm-{sport}", n=1000)
        best = float("inf")
        for r in range(3):
            t0 = time.perf_counter()
            sim(sport, f"bench-{sport}-{r}", n=n)
            best = min(best, time.perf_counter() - t0)
        out[sport] = best * 1000
    return out


def test_runtime_under_50ms_at_25k():
    t = benchmark(25_000)
    for sport, ms in t.items():
        assert ms < 50.0, (sport, ms)


def _main():
    tests = [(k, f) for k, f in sorted(globals().items()) if k.startswith("test_") and callable(f)]
    passed, failed = 0, []
    for name, fn in tests:
        try:
            fn()
            passed += 1
            print(f"PASS {name}")
        except Exception as e:  # noqa: BLE001
            failed.append(name)
            print(f"FAIL {name}: {e!r}")
    for n in (25_000, 50_000):
        t = benchmark(n)
        print(f"TIMINGS N={n}: " + ", ".join(f"{s} {ms:.2f} ms" for s, ms in t.items()))
    print(f"{passed} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_main())
