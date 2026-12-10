#!/usr/bin/env python3
"""Valori di riferimento indipendenti per le estensioni di ``ntruth.power``.

Confronta i numeri di ntruth (stdlib) con riferimenti calcolati in modo
indipendente con scipy/numpy:

- formule esatte con le distribuzioni di scipy (``nct``, ``ncf``, ``chi2``) e,
  per la correlazione, la densita di Hotelling di r integrata numericamente
  (``hyp2f1`` + ``quad``), senza usare alcuna funzione interna di ntruth;
- Monte Carlo del test reale (Pearson, F di OLS, ANOVA a misure ripetute con e
  senza correzione di Greenhouse-Geisser, ``mannwhitneyu``, ``wilcoxon``,
  ``logrank``), con MCSE = sqrt(p (1 - p) / R).

Stampa una tabella: voce, configurazione, metodo di riferimento, valore
ntruth, riferimento, scarto, MCSE ed esito (entro 3 MCSE o entro la tolleranza
esatta). Le formule approssimate (A.R.E., Schoenfeld, ANCOVA con covariata
casuale, GG) sono riportate come sono: gli scarti non vengono "aggiustati".

Uso, dalla radice del repository (interprete con scipy e numpy):

    PYTHONPATH=packages /opt/homebrew/opt/python@3.12/libexec/bin/python3 \\
        scripts/verify_power_reference.py [--quick] [--json percorso.json]

``--quick`` riduce le repliche Monte Carlo (controllo rapido, MCSE piu ampie).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass

import numpy as np
from scipy import integrate, optimize, special, stats

from ntruth.power import effect_sizes as es
from ntruth.power import families_extra as fx
from ntruth.power.modes import PowerDesign, compromise, post_hoc, sensitivity
from ntruth.power.schema import PowerFamily

EXACT_TOL = 1e-6


@dataclass
class Row:
    section: str
    item: str
    config: str
    method: str
    ntruth: float
    reference: float
    gap: float
    mcse: float | None
    tolerance: float
    ok: bool


ROWS: list[Row] = []


def record(
    section: str,
    item: str,
    config: str,
    method: str,
    ntruth: float,
    reference: float,
    *,
    mcse: float | None = None,
    tolerance: float | None = None,
) -> None:
    ntruth, reference = float(ntruth), float(reference)
    mcse = None if mcse is None else float(mcse)
    gap = ntruth - reference
    tol = 3.0 * mcse if mcse is not None else (EXACT_TOL if tolerance is None else tolerance)
    ROWS.append(
        Row(section, item, config, method, ntruth, reference, gap, mcse, tol, bool(abs(gap) <= tol))
    )


def mc_rate(rejections: np.ndarray) -> tuple[float, float]:
    reps = rejections.size
    p = float(np.mean(rejections))
    return p, math.sqrt(max(p * (1.0 - p), 1.0 / reps) / reps)


# ---------------- Correlazione: densita di Hotelling ----------------


def hotelling_pdf_theta(theta: float, rho: float, n: int) -> float:
    """Densita di r = sin(theta) moltiplicata per dr/dtheta (Hotelling 1953)."""

    r = math.sin(theta)
    log_f = (
        math.log(n - 2)
        + special.gammaln(n - 1)
        - 0.5 * math.log(2.0 * math.pi)
        - special.gammaln(n - 0.5)
        + 0.5 * (n - 1) * math.log1p(-rho * rho)
        + (n - 3) * math.log(max(math.cos(theta), 1e-300))
        - (n - 1.5) * math.log1p(-rho * r)
    )
    return math.exp(log_f) * special.hyp2f1(0.5, 0.5, n - 0.5, (1.0 + rho * r) / 2.0)


def hotelling_cdf(c: float, rho: float, n: int) -> float:
    if c <= -1.0:
        return 0.0
    if c >= 1.0:
        return 1.0
    upper = math.asin(c)
    value, _ = integrate.quad(
        hotelling_pdf_theta,
        -math.pi / 2.0,
        upper,
        args=(rho, n),
        epsabs=1e-13,
        epsrel=1e-12,
        limit=200,
    )
    return value


def hotelling_ppf(p: float, rho: float, n: int) -> float:
    return optimize.brentq(
        lambda c: hotelling_cdf(c, rho, n) - p, -1 + 1e-12, 1 - 1e-12, xtol=1e-14
    )


def corr_critical(n: int, rho0: float, alpha: float, two_sided: bool, upper: bool):
    if two_sided:
        return hotelling_ppf(alpha / 2.0, rho0, n), hotelling_ppf(1.0 - alpha / 2.0, rho0, n)
    if upper:
        return None, hotelling_ppf(1.0 - alpha, rho0, n)
    return hotelling_ppf(alpha, rho0, n), None


def corr_power_ref(n: int, rho1: float, rho0: float, alpha: float, two_sided: bool) -> float:
    lo, hi = corr_critical(n, rho0, alpha, two_sided, rho1 > rho0)
    power = 0.0
    if lo is not None:
        power += hotelling_cdf(lo, rho1, n)
    if hi is not None:
        power += 1.0 - hotelling_cdf(hi, rho1, n)
    return power


def sample_r(rng: np.random.Generator, reps: int, n: int, rho: float) -> np.ndarray:
    x = rng.standard_normal((reps, n))
    e = rng.standard_normal((reps, n))
    y = rho * x + math.sqrt(1.0 - rho * rho) * e
    xc = x - x.mean(axis=1, keepdims=True)
    yc = y - y.mean(axis=1, keepdims=True)
    return (xc * yc).sum(axis=1) / np.sqrt((xc * xc).sum(axis=1) * (yc * yc).sum(axis=1))


def check_correlation(rng: np.random.Generator, reps: int) -> None:
    sec = "correlation"
    # Normalizzazione della densita di riferimento.
    for n, rho in [(5, 0.95), (30, -0.5), (100, 0.3)]:
        total = hotelling_cdf(1.0 - 1e-15, rho, n)
        record(
            sec,
            "hotelling density integrates to 1",
            f"n={n} rho={rho}",
            "quad of Hotelling density",
            1.0,
            total,
            tolerance=1e-8,
        )
    # CDF di r: ntruth (serie NB) contro integrazione della densita.
    for n, rho, c in [
        (10, 0.3, 0.1),
        (12, 0.6, 0.5),
        (30, -0.5, -0.2),
        (100, 0.95, 0.94),
        (3, 0.8, 0.0),
        (50, 0.0, 0.25),
    ]:
        record(
            sec,
            "r_cdf",
            f"n={n} rho={rho} c={c}",
            "quad of Hotelling density",
            fx.r_cdf(c, rho, n),
            hotelling_cdf(c, rho, n),
            tolerance=1e-9,
        )
    configs = [
        (84, 0.3, 0.0, 0.05, True),
        (90, 0.5, 0.2, 0.05, True),
        (30, -0.4, 0.0, 0.05, False),
        (12, 0.6, 0.0, 0.05, True),
        (50, 0.3, 0.6, 0.01, False),
    ]
    for n, rho1, rho0, alpha, two in configs:
        cfg = f"n={n} rho1={rho1} rho0={rho0} alpha={alpha} {'two' if two else 'one'}-sided"
        nt = fx.power_correlation(n, rho1, alpha, two, rho0).power
        ref = corr_power_ref(n, rho1, rho0, alpha, two)
        record(
            sec,
            "power (exact r)",
            cfg,
            "Hotelling density + brentq critical values",
            nt,
            ref,
            tolerance=1e-7,
        )
    # N a priori: la potenza di riferimento a N-1 e sotto il target, a N sopra.
    for rho1, rho0, target in [(0.3, 0.0, 0.8), (0.5, 0.2, 0.9), (0.1, 0.0, 0.8)]:
        solved = fx.solve_n_correlation(rho1, 0.05, target, True, rho0).n_total
        below = corr_power_ref(solved - 1, rho1, rho0, 0.05, True)
        at = corr_power_ref(solved, rho1, rho0, 0.05, True)
        cfg = f"rho1={rho1} rho0={rho0} power={target} two-sided -> N={solved}"
        record(
            sec,
            "a priori N bracket",
            cfg,
            "reference power(N-1) < target <= power(N)",
            1.0,
            float(below < target <= at),
            tolerance=0.0,
        )
    # Monte Carlo del test reale.
    n, rho1 = 84, 0.3
    r = sample_r(rng, reps, n, rho1)
    t = r * np.sqrt((n - 2) / (1.0 - r * r))
    p = 2.0 * stats.t.sf(np.abs(t), n - 2)
    rate, se = mc_rate(p < 0.05)
    record(
        sec,
        "power (exact r) vs Pearson test",
        f"n={n} rho1={rho1} rho0=0 two-sided",
        f"MC {reps} reps, Pearson t test",
        fx.power_correlation(n, rho1, 0.05, True).power,
        rate,
        mcse=se,
    )
    n, rho1, rho0 = 90, 0.5, 0.2
    lo, hi = corr_critical(n, rho0, 0.05, True, True)
    r = sample_r(rng, reps, n, rho1)
    rate, se = mc_rate((r <= lo) | (r >= hi))
    record(
        sec,
        "power (exact r) vs exact-critical test",
        f"n={n} rho1={rho1} rho0={rho0}",
        f"MC {reps} reps, critical r from Hotelling density",
        fx.power_correlation(n, rho1, 0.05, True, rho0).power,
        rate,
        mcse=se,
    )
    r = sample_r(rng, reps, n, rho0)
    rate, se = mc_rate((r <= lo) | (r >= hi))
    record(
        sec,
        "type I error at rho0",
        f"n={n} rho0={rho0}",
        f"MC {reps} reps, critical r from Hotelling density",
        0.05,
        rate,
        mcse=se,
    )
    # Fisher z: potenza approssimata contro il test z di Fisher simulato.
    for n, rho1, rho0 in [(85, 0.3, 0.0), (40, 0.5, 0.2)]:
        r = sample_r(rng, reps, n, rho1)
        z = (np.arctanh(r) - math.atanh(rho0)) * math.sqrt(n - 3)
        rate, se = mc_rate(np.abs(z) > stats.norm.ppf(0.975))
        nt = fx.power_correlation(n, rho1, 0.05, True, rho0, fx.CorrelationMethod.FISHER_Z).power
        record(
            sec,
            "power (Fisher z) vs Fisher z test",
            f"n={n} rho1={rho1} rho0={rho0}",
            f"MC {reps} reps, Fisher z test",
            nt,
            rate,
            mcse=se,
        )


# ---------------- ANCOVA ----------------


def ols_rss(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    xtx = np.einsum("rni,rnj->rij", x, x)
    xty = np.einsum("rni,rn->ri", x, y)
    beta = np.linalg.solve(xtx, xty[..., None])[..., 0]
    resid = y - np.einsum("rni,ri->rn", x, beta)
    return (resid * resid).sum(axis=1)


def group_means(k: int, f: float) -> np.ndarray:
    raw = np.linspace(-1.0, 1.0, k)
    raw -= raw.mean()
    return raw * f / math.sqrt(np.mean(raw * raw))


def check_ancova(rng: np.random.Generator, reps: int) -> None:
    sec = "ancova"
    for n_total, k, c, f in [(159, 3, 1, 0.25), (40, 2, 2, 0.4), (90, 3, 3, 0.35)]:
        df1, df2 = k - 1, n_total - k - c
        lam = f * f * n_total
        ref = float(stats.ncf.sf(stats.f.ppf(0.95, df1, df2), df1, df2, lam))
        nt = fx.power_ancova(n_total, k, c, f, 0.05).power
        record(
            sec,
            "power (formula)",
            f"N={n_total} k={k} cov={c} f={f}",
            "scipy.stats.ncf, lambda=f^2 N, df=(k-1, N-k-cov)",
            nt,
            ref,
            tolerance=1e-7,
        )
    # MC del test F di OLS con covariate casuali (potenza non condizionata).
    for n_total, k, c, f, r_eff in [(159, 3, 1, 0.25, reps), (40, 2, 2, 0.4, reps)]:
        per = n_total // k
        groups = np.repeat(np.arange(k), per)
        mu = group_means(k, f)[groups]
        dummies = np.stack([(groups == g).astype(float) for g in range(1, k)], axis=1)
        cov = rng.standard_normal((r_eff, n_total, c))
        y = mu[None, :] + cov @ np.full(c, 0.5) + rng.standard_normal((r_eff, n_total))
        ones = np.ones((r_eff, n_total, 1))
        full = np.concatenate(
            [ones, np.broadcast_to(dummies, (r_eff, n_total, k - 1)), cov], axis=2
        )
        reduced = np.concatenate([ones, cov], axis=2)
        rss_f = ols_rss(full, y)
        rss_r = ols_rss(reduced, y)
        df1, df2 = k - 1, n_total - k - c
        stat = ((rss_r - rss_f) / df1) / (rss_f / df2)
        rate, se = mc_rate(stat > stats.f.ppf(0.95, df1, df2))
        record(
            sec,
            "power vs OLS F test",
            f"N={n_total} k={k} cov={c} f={f}",
            f"MC {r_eff} reps, OLS F, covariates N(0,1) random (unconditional)",
            fx.power_ancova(n_total, k, c, f, 0.05).power,
            rate,
            mcse=se,
        )


# ---------------- ANOVA a misure ripetute ----------------


def rm_data(rng, reps, n_per_group, k, m, rho, cell_means, cov=None):
    n_total = n_per_group * k
    if cov is None:
        u = rng.standard_normal((reps, n_total, 1)) * math.sqrt(rho)
        e = rng.standard_normal((reps, n_total, m)) * math.sqrt(1.0 - rho)
        noise = u + e
    else:
        chol = np.linalg.cholesky(cov)
        noise = rng.standard_normal((reps, n_total, m)) @ chol.T
    groups = np.repeat(np.arange(k), n_per_group)
    return noise + cell_means[groups][None, :, :], groups


def rm_f_tests(y: np.ndarray, groups: np.ndarray, k: int):
    """F per between, within e interazione (ANOVA mista classica, gruppi bilanciati)."""

    _, n_total, m = y.shape
    n_g = n_total // k
    grand = y.mean(axis=(1, 2))
    subj = y.mean(axis=2)
    time = y.mean(axis=1)
    cell = np.stack([y[:, groups == g, :].mean(axis=1) for g in range(k)], axis=1)
    gmean = cell.mean(axis=2)
    ss_b = n_g * m * ((gmean - grand[:, None]) ** 2).sum(axis=1)
    subj_gmean = gmean[:, groups]
    ss_s = m * ((subj - subj_gmean) ** 2).sum(axis=1)
    ss_t = n_total * ((time - grand[:, None]) ** 2).sum(axis=1)
    inter = cell - gmean[:, :, None] - time[:, None, :] + grand[:, None, None]
    ss_gt = n_g * (inter**2).sum(axis=(1, 2))
    fitted = cell[:, groups, :] + subj[:, :, None] - subj_gmean[:, :, None]
    ss_e = ((y - fitted) ** 2).sum(axis=(1, 2))
    df_b, df_s = k - 1, n_total - k
    df_t, df_gt, df_e = m - 1, (k - 1) * (m - 1), (n_total - k) * (m - 1)
    f_b = (ss_b / max(df_b, 1)) / (ss_s / df_s)
    f_t = (ss_t / df_t) / (ss_e / df_e)
    f_gt = (ss_gt / max(df_gt, 1)) / (ss_e / df_e)
    return f_b, f_t, f_gt, (df_b, df_s, df_t, df_gt, df_e)


def check_rm_anova(rng: np.random.Generator, reps: int) -> None:
    sec = "rm_anova"
    within, between, inter = fx.RmEffect.WITHIN, fx.RmEffect.BETWEEN, fx.RmEffect.INTERACTION
    cases = [
        (within, 28, 1, 3, 0.5, 1.0, 0.25),
        (between, 86, 2, 3, 0.5, 1.0, 0.25),
        (inter, 28, 2, 3, 0.5, 1.0, 0.25),
        (within, 30, 1, 4, 0.6, 0.7, 0.2),
        (inter, 45, 3, 4, 0.3, 0.8, 0.2),
    ]
    for effect, n_total, k, m, rho, eps, f in cases:
        if effect is between:
            lam = f * f * n_total * m / (1.0 + (m - 1) * rho)
            df1, df2 = k - 1, n_total - k
        else:
            lam = f * f * n_total * m * eps / (1.0 - rho)
            q = (m - 1) if effect is within else (k - 1) * (m - 1)
            df1, df2 = q * eps, (n_total - k) * (m - 1) * eps
        ref = float(stats.ncf.sf(stats.f.ppf(0.95, df1, df2), df1, df2, lam))
        nt = fx.power_rm_anova(effect, n_total, k, m, rho, eps, f, 0.05).power
        record(
            sec,
            f"{effect.value.lower()} power (formula)",
            f"N={n_total} k={k} m={m} rho={rho} eps={eps} f={f}",
            "scipy.stats.ncf with G*Power 3.1 default lambda/df",
            nt,
            ref,
            tolerance=1e-7,
        )
    # MC del test classico con simmetria composta (eps = 1).
    m, rho, f = 3, 0.5, 0.25
    a = group_means(m, f)  # SD (divisore m) = f
    y, groups = rm_data(rng, reps, 28, 1, m, rho, a[None, :])
    _, f_t, _, dfs = rm_f_tests(y, groups, 1)
    rate, se = mc_rate(f_t > stats.f.ppf(0.95, dfs[2], dfs[4]))
    record(
        sec,
        "within power vs RM F test",
        "N=28 k=1 m=3 rho=0.5 f=0.25",
        f"MC {reps} reps, univariate RM F, compound symmetry",
        fx.power_rm_anova(within, 28, 1, 3, rho, 1.0, f, 0.05).power,
        rate,
        mcse=se,
    )
    gm = group_means(2, f)
    y, groups = rm_data(rng, reps, 43, 2, m, rho, np.repeat(gm[:, None], m, axis=1))
    f_b, _, _, dfs = rm_f_tests(y, groups, 2)
    rate, se = mc_rate(f_b > stats.f.ppf(0.95, dfs[0], dfs[1]))
    record(
        sec,
        "between power vs mixed-ANOVA F",
        "N=86 k=2 m=3 rho=0.5 f=0.25",
        f"MC {reps} reps, between-subjects F on subject means",
        fx.power_rm_anova(between, 86, 2, 3, rho, 1.0, f, 0.05).power,
        rate,
        mcse=se,
    )
    pattern = np.array([[-1.0, 0.0, 1.0], [1.0, 0.0, -1.0]])
    pattern *= f / math.sqrt(np.mean(pattern**2))
    y, groups = rm_data(rng, reps, 14, 2, m, rho, pattern)
    _, _, f_gt, dfs = rm_f_tests(y, groups, 2)
    rate, se = mc_rate(f_gt > stats.f.ppf(0.95, dfs[3], dfs[4]))
    record(
        sec,
        "interaction power vs mixed-ANOVA F",
        "N=28 k=2 m=3 rho=0.5 f=0.25",
        f"MC {reps} reps, group x time F, compound symmetry",
        fx.power_rm_anova(inter, 28, 2, 3, rho, 1.0, f, 0.05).power,
        rate,
        mcse=se,
    )
    # Caso non sferico: AR(1), test con correzione GG stimata.
    m, phi, f = 4, 0.7, 0.25
    idx = np.arange(m)
    cov = phi ** np.abs(idx[:, None] - idx[None, :])
    contrasts = np.linalg.qr(np.vstack([np.ones(m), np.eye(m)[:-1]]).T)[0][:, 1:].T
    s_c = contrasts @ cov @ contrasts.T
    eps_pop = float(np.trace(s_c) ** 2 / ((m - 1) * np.trace(s_c @ s_c)))
    rho_bar = float((cov.sum() - m) / (m * (m - 1)))
    solved = fx.solve_n_rm_anova(within, 1, m, rho_bar, eps_pop, f, 0.05, 0.8)
    n_total = solved.n_total
    a = group_means(m, f)
    y, _ = rm_data(rng, reps, n_total, 1, m, rho_bar, a[None, :], cov=cov)
    yc = y @ contrasts.T
    mean_c = yc.mean(axis=1)
    dev = yc - mean_c[:, None, :]
    s_hat = np.einsum("rni,rnj->rij", dev, dev) / (n_total - 1)
    tr = np.trace(s_hat, axis1=1, axis2=2)
    tr2 = np.einsum("rij,rji->r", s_hat, s_hat)
    eps_hat = np.clip(tr * tr / ((m - 1) * tr2), 1.0 / (m - 1), 1.0)
    stat = (n_total * (mean_c**2).sum(axis=1) / (m - 1)) / (tr / (m - 1))
    p = stats.f.sf(stat, eps_hat * (m - 1), eps_hat * (n_total - 1) * (m - 1))
    rate, se = mc_rate(p < 0.05)
    record(
        sec,
        "within power vs GG-corrected test (AR(1))",
        f"N={n_total} m={m} phi={phi} eps={eps_pop:.4f} mean rho={rho_bar:.4f} f={f}",
        f"MC {reps} reps, GG-corrected RM F, AR(1) covariance",
        fx.power_rm_anova(within, n_total, 1, m, rho_bar, eps_pop, f, 0.05).power,
        rate,
        mcse=se,
    )


# ---------------- Test di rango (A.R.E.) ----------------


def parent_sample(rng, name: str, shape) -> np.ndarray:
    if name == "NORMAL":
        return rng.standard_normal(shape)
    if name == "LOGISTIC":
        return rng.logistic(0.0, math.sqrt(3.0) / math.pi, shape)
    if name == "LAPLACE":
        return rng.laplace(0.0, 1.0 / math.sqrt(2.0), shape)
    if name == "MIN_ARE":
        # Densita parabolica 3/(20 sqrt 5) (5 - x^2) su |x| <= sqrt 5 (varianza 1),
        # per accettazione-rifiuto da U(-1, 1) con probabilita 1 - u^2.
        size = int(np.prod(shape))
        out = np.empty(0)
        while out.size < size:
            u = rng.uniform(-1.0, 1.0, 2 * size)
            keep = rng.uniform(0.0, 1.0, 2 * size) < 1.0 - u * u
            out = np.concatenate([out, u[keep]])
        return (out[:size] * math.sqrt(5.0)).reshape(shape)
    raise ValueError(name)


def check_rank(rng: np.random.Generator, reps: int) -> None:
    sec = "rank_are"
    for parent in ["NORMAL", "LOGISTIC", "LAPLACE", "MIN_ARE"]:
        x = parent_sample(rng, parent, (200_000,))
        record(
            sec,
            "parent variance",
            parent,
            "sample variance 200000 draws (sanity)",
            1.0,
            float(np.var(x)),
            tolerance=0.02,
        )
    wmw_cases = [
        ("NORMAL", 67, 0.5),
        ("LOGISTIC", 40, 0.6),
        ("LAPLACE", 30, 0.6),
        ("MIN_ARE", 50, 0.6),
        ("NORMAL", 8, 1.2),
    ]
    for parent, n, d in wmw_cases:
        are = fx.ARE_BY_PARENT[fx.ParentDistribution(parent)]
        nt = fx.power_wilcoxon_mann_whitney(n, n, d, 0.05, True, are).power
        x = parent_sample(rng, parent, (reps, n))
        y = parent_sample(rng, parent, (reps, n)) + d
        p = stats.mannwhitneyu(x, y, alternative="two-sided", axis=1).pvalue
        rate, se = mc_rate(p < 0.05)
        record(
            sec,
            "WMW power (A.R.E.)",
            f"{parent} n={n}/group d={d}",
            f"MC {reps} reps, scipy.stats.mannwhitneyu (method auto)",
            nt,
            rate,
            mcse=se,
        )
    sr_cases = [("NORMAL", 35, 0.5), ("LAPLACE", 25, 0.55), ("NORMAL", 10, 1.0)]
    for parent, n, dz in sr_cases:
        are = fx.ARE_BY_PARENT[fx.ParentDistribution(parent)]
        nt = fx.power_wilcoxon_signed_rank(n, dz, 0.05, True, are).power
        z = parent_sample(rng, parent, (reps, n)) + dz
        p = stats.wilcoxon(z, alternative="two-sided", axis=1).pvalue
        rate, se = mc_rate(p < 0.05)
        record(
            sec,
            "signed-rank power (A.R.E.)",
            f"{parent} n={n} dz={dz}",
            f"MC {reps} reps, scipy.stats.wilcoxon (method auto)",
            nt,
            rate,
            mcse=se,
        )


# ---------------- Log-rank (Schoenfeld) ----------------


def check_logrank(rng: np.random.Generator, reps: int) -> None:
    sec = "logrank"
    for hr, p_event, target in [(0.6, 0.7, 0.8), (0.5, 0.5, 0.8)]:
        solved = fx.solve_n_logrank(hr, p_event, 0.05, target, True)
        n1, n2 = solved.n_per_group

        def pooled(c: float, hr: float = hr) -> float:
            return 0.5 * ((1.0 - math.exp(-c)) + (1.0 - math.exp(-hr * c)))

        cutoff = optimize.brentq(lambda c, p=p_event: pooled(c) - p, 1e-9, 1e6)
        z_crit = stats.norm.ppf(0.975)
        schoenfeld = (z_crit + stats.norm.ppf(target)) ** 2 / (0.25 * math.log(hr) ** 2)
        record(
            sec,
            "Schoenfeld events (formula)",
            f"HR={hr} power={target} two-sided",
            "(z_a/2 + z_b)^2 / (p1 p2 ln^2 HR) with scipy.stats.norm",
            fx.schoenfeld_events(hr, 0.05, target, True),
            schoenfeld,
            tolerance=1e-8,
        )
        rejections = np.empty(reps, dtype=bool)
        events = np.empty(reps)
        for i in range(reps):
            t1 = rng.exponential(1.0, n1)
            t2 = rng.exponential(1.0 / hr, n2)
            obs1, obs2 = np.minimum(t1, cutoff), np.minimum(t2, cutoff)
            cens1, cens2 = t1 > cutoff, t2 > cutoff
            res = stats.logrank(
                stats.CensoredData.right_censored(obs1, cens1),
                stats.CensoredData.right_censored(obs2, cens2),
            )
            rejections[i] = res.pvalue < 0.05
            events[i] = (~cens1).sum() + (~cens2).sum()
        rate, se = mc_rate(rejections)
        nt = fx.power_logrank(n1, n2, hr, p_event, 0.05, True).power
        record(
            sec,
            "power vs log-rank test",
            f"HR={hr} P(event)={p_event} N={n1 + n2} (events needed {schoenfeld:.1f})",
            f"MC {reps} reps, scipy.stats.logrank, exponential, admin censoring",
            nt,
            rate,
            mcse=se,
        )
        record(
            sec,
            "expected events vs simulated",
            f"HR={hr} P(event)={p_event} N={n1 + n2}",
            f"MC {reps} reps, mean observed events",
            solved.expected_events,
            float(events.mean()),
            mcse=float(events.std(ddof=1) / math.sqrt(reps)),
        )


# ---------------- Modalita ----------------


def t2_power(d: float, n1: int, n2: int, alpha: float) -> float:
    df = n1 + n2 - 2
    delta = d * math.sqrt(n1 * n2 / (n1 + n2))
    crit = stats.t.ppf(1.0 - alpha / 2.0, df)
    return float(stats.nct.sf(crit, df, delta) + stats.nct.cdf(-crit, df, delta))


def anova_power(f: float, k: int, n: int, alpha: float) -> float:
    total = k * n
    crit = stats.f.ppf(1.0 - alpha, k - 1, total - k)
    return float(stats.ncf.sf(crit, k - 1, total - k, f * f * total))


def ncf_power(df1: float, df2: float, lam: float, alpha: float = 0.05) -> float:
    return float(stats.ncf.sf(stats.f.ppf(1.0 - alpha, df1, df2), df1, df2, lam))


def are_t_power(delta: float, df: float, alpha: float = 0.05) -> float:
    crit = stats.t.ppf(1.0 - alpha / 2.0, df)
    return float(stats.nct.sf(crit, df, delta) + stats.nct.cdf(-crit, df, delta))


def check_a_priori_brackets() -> None:
    """N a priori della facciata: potenza di riferimento (scipy) a N - passo < 0.8 <= a N."""

    sec = "a_priori"
    are = 3.0 / math.pi

    def rm(
        effect: str,
        n: int,
        k: int,
        m: int = 3,
        rho: float = 0.5,
        f: float = 0.25,
        eps: float = 1.0,
    ) -> float:
        if effect == "between":
            return ncf_power(k - 1, n - k, f * f * n * m / (1.0 + (m - 1) * rho))
        q = (m - 1) if effect == "within" else (k - 1) * (m - 1)
        lam = f * f * n * m * eps / (1.0 - rho)
        return ncf_power(q * eps, (n - k) * (m - 1) * eps, lam)

    def logrank_power(n: int, hr: float = 0.7, p_event: float = 0.6) -> float:
        nc = abs(math.log(hr)) * math.sqrt(n * p_event * 0.25)
        return float(stats.norm.cdf(nc - stats.norm.ppf(0.975)))

    def fisher_power(n: int, r: float = 0.3) -> float:
        nc = float(np.arctanh(r)) * math.sqrt(n - 3)
        crit = stats.norm.ppf(0.975)
        return float(stats.norm.cdf(nc - crit) + stats.norm.cdf(-nc - crit))

    # AR(1) phi = 0.7, m = 4: epsilon di Greenhouse-Geisser di popolazione (numpy)
    idx = np.arange(4)
    cov = 0.7 ** np.abs(idx[:, None] - idx[None, :])
    contrasts = np.linalg.qr(np.vstack([np.ones(4), np.eye(4)[:-1]]).T)[0][:, 1:].T
    s_c = contrasts @ cov @ contrasts.T
    eps_ar1 = float(np.trace(s_c) ** 2 / (3 * np.trace(s_c @ s_c)))

    cases: list[tuple[str, str, int, int, Callable[[int], float]]] = [
        ("T_TWO_SAMPLE", "d=0.5", 128, 2, lambda n: t2_power(0.5, n // 2, n // 2, 0.05)),
        ("ANCOVA", "k=3 cov=1 f=0.25", 159, 3, lambda n: ncf_power(2, n - 4, 0.0625 * n)),
        ("RM_ANOVA_WITHIN", "k=1 m=3 rho=0.5 f=0.25", 28, 1, lambda n: rm("within", n, 1)),
        ("RM_ANOVA_BETWEEN", "k=2 m=3 rho=0.5 f=0.25", 86, 2, lambda n: rm("between", n, 2)),
        ("RM_ANOVA_INTERACTION", "k=2 m=3 rho=0.5 f=0.25", 28, 2, lambda n: rm("inter", n, 2)),
        (
            "WILCOXON_MANN_WHITNEY",
            "d=0.5 normal A.R.E.",
            134,
            2,
            lambda n: are_t_power(0.5 * math.sqrt(are * (n // 2) / 2.0), are * n - 2.0),
        ),
        (
            "WILCOXON_SIGNED_RANK",
            "dz=0.5 normal A.R.E.",
            35,
            1,
            lambda n: are_t_power(0.5 * math.sqrt(are * n), are * n - 1.0),
        ),
        ("LOGRANK", "HR=0.7 P(event)=0.6", 412, 2, logrank_power),
        ("LOGRANK", "HR=0.6 P(event)=0.7", 172, 2, lambda n: logrank_power(n, 0.6, 0.7)),
        ("LOGRANK", "HR=0.5 P(event)=0.5", 132, 2, lambda n: logrank_power(n, 0.5, 0.5)),
        ("CORRELATION FISHER_Z", "rho=0.3 rho0=0", 85, 1, fisher_power),
        (
            "RM_ANOVA_WITHIN",
            f"k=1 m=4 rho=0.5705 eps={eps_ar1:.10f} f=0.25",
            24,
            1,
            lambda n: rm("within", n, 1, m=4, rho=0.5705, eps=eps_ar1),
        ),
    ]
    for family, cfg, n_total, step, power in cases:
        below, at = power(n_total - step), power(n_total)
        record(
            sec,
            f"{family} N bracket",
            f"{cfg} power=0.8 alpha=0.05 two-sided -> N={n_total}",
            f"scipy power(N-{step})={below:.5f} < 0.8 <= power(N)={at:.5f}",
            1.0,
            float(below < 0.8 <= at),
            tolerance=0.0,
        )
    z_sum = stats.norm.ppf(0.975) + stats.norm.ppf(0.8)
    events_ref = math.ceil(z_sum**2 / (0.25 * math.log(0.7) ** 2) - 1e-9)
    record(
        sec,
        "LOGRANK required events",
        "HR=0.7 power=0.8 alpha=0.05 two-sided",
        "ceil((z_a/2 + z_b)^2 / (p1 p2 ln^2 HR)) with scipy.stats.norm",
        fx.solve_n_logrank(0.7, 0.6, 0.05, 0.8, True).required_events,
        events_ref,
        tolerance=0.0,
    )


def check_modes() -> None:
    sec = "modes"
    t2 = PowerFamily.T_TWO_SAMPLE
    anova = PowerFamily.ANOVA_ONEWAY
    res = post_hoc(t2, PowerDesign(), effect=0.5, alpha=0.05, n_per_group=(20, 20))
    record(
        sec,
        "post hoc t2",
        "d=0.5 n=20/20 alpha=0.05",
        "scipy.stats.nct, both tails",
        res.power or 0.0,
        t2_power(0.5, 20, 20, 0.05),
        tolerance=1e-8,
    )
    res = post_hoc(anova, PowerDesign(n_groups_k=3), effect=0.25, alpha=0.05, n_per_group=(20,))
    record(
        sec,
        "post hoc anova",
        "f=0.25 k=3 n=20/group",
        "scipy.stats.ncf, lambda=f^2 N",
        res.power or 0.0,
        anova_power(0.25, 3, 20, 0.05),
        tolerance=1e-8,
    )
    res = post_hoc(
        t2, PowerDesign(), effect=0.5, alpha=0.05, n_per_group=(20, 20), multiplicity_m=3
    )
    record(
        sec,
        "post hoc t2 Bonferroni m=3",
        "d=0.5 n=20/20",
        "scipy.stats.nct, alpha/3",
        res.power or 0.0,
        t2_power(0.5, 20, 20, 0.05 / 3),
        tolerance=1e-8,
    )
    res = sensitivity(t2, PowerDesign(), alpha=0.05, target_power=0.8, n_per_group=(8, 8))
    ref = optimize.brentq(lambda d: t2_power(d, 8, 8, 0.05) - 0.8, 0.01, 4.0, xtol=1e-12)
    record(
        sec,
        "sensitivity t2",
        "n=8/8 power=0.8",
        "brentq on scipy.stats.nct power",
        res.effect or 0.0,
        ref,
        tolerance=1e-6,
    )
    res = sensitivity(
        anova, PowerDesign(n_groups_k=3), alpha=0.05, target_power=0.9, n_per_group=(20,)
    )
    ref = optimize.brentq(lambda f: anova_power(f, 3, 20, 0.05) - 0.9, 0.01, 2.0, xtol=1e-12)
    record(
        sec,
        "sensitivity anova",
        "k=3 n=20/group power=0.9",
        "brentq on scipy.stats.ncf",
        res.effect or 0.0,
        ref,
        tolerance=1e-6,
    )
    res = sensitivity(
        PowerFamily.CORRELATION, PowerDesign(), alpha=0.05, target_power=0.8, n_total=30
    )
    ref = optimize.brentq(
        lambda r: corr_power_ref(30, r, 0.0, 0.05, True) - 0.8, 0.05, 0.95, xtol=1e-10
    )
    record(
        sec,
        "sensitivity correlation",
        "n=30 power=0.8 two-sided",
        "brentq on Hotelling-density power",
        res.effect or 0.0,
        ref,
        tolerance=1e-6,
    )
    for q in (1.0, 4.0):
        res = compromise(t2, PowerDesign(), effect=0.5, q_ratio=q, n_per_group=(20, 20))
        ref = optimize.brentq(
            lambda a, q=q: (1.0 - t2_power(0.5, 20, 20, a)) - q * a, 1e-9, 0.999, xtol=1e-14
        )
        record(
            sec,
            "compromise t2 alpha",
            f"d=0.5 n=20/20 q={q}",
            "brentq on beta(alpha) = q alpha, scipy.stats.nct",
            res.alpha_nominal,
            ref,
            tolerance=1e-7,
        )
    res = compromise(anova, PowerDesign(n_groups_k=3), effect=0.25, q_ratio=4.0, n_per_group=(20,))
    ref = optimize.brentq(
        lambda a: (1.0 - anova_power(0.25, 3, 20, a)) - 4.0 * a, 1e-9, 0.2, xtol=1e-14
    )
    record(
        sec,
        "compromise anova alpha",
        "f=0.25 k=3 n=20/group q=4",
        "brentq on beta(alpha) = q alpha, scipy.stats.ncf",
        res.alpha_nominal,
        ref,
        tolerance=1e-7,
    )


# ---------------- Effect size ----------------


def check_effect_sizes() -> None:
    sec = "effect_sizes"
    sp = math.sqrt((7 * 2.0**2 + 7 * 2.5**2) / 14)
    record(
        sec,
        "d_from_means",
        "10, 8, sd 2/2.5, n 8/8",
        "numpy pooled SD",
        es.d_from_means(10, 8, 2.0, 2.5, 8, 8).value,
        (10 - 8) / sp,
        tolerance=1e-12,
    )
    df = 20
    j = math.exp(special.gammaln(df / 2) - 0.5 * math.log(df / 2) - special.gammaln((df - 1) / 2))
    record(
        sec,
        "hedges_g",
        "d=0.8 n=10/12",
        "exact J with scipy.special.gammaln",
        es.hedges_g(0.8, 10, 12).value,
        0.8 * j,
        tolerance=1e-12,
    )
    record(
        sec,
        "d_from_t",
        "t=2.5 n=12/14",
        "t sqrt(1/n1 + 1/n2)",
        es.d_from_t(2.5, 12, 14).value,
        2.5 * math.sqrt(1 / 12 + 1 / 14),
        tolerance=1e-12,
    )
    record(
        sec,
        "dz_from_paired_t",
        "t=3.1 n=15",
        "t / sqrt(n)",
        es.dz_from_paired_t(3.1, 15).value,
        3.1 / math.sqrt(15),
        tolerance=1e-12,
    )
    rng = np.random.default_rng(7)
    diffs = rng.normal(1.0, 2.0, 50)
    record(
        sec,
        "dz_from_differences",
        "50 simulated differences, seed 7",
        "numpy mean / sd(ddof=1)",
        es.dz_from_differences(float(diffs.mean()), float(diffs.std(ddof=1))).value,
        float(diffs.mean() / diffs.std(ddof=1)),
        tolerance=1e-12,
    )
    record(
        sec,
        "dz_from_d_and_correlation",
        "d=0.5 r=0.6",
        "d / sqrt(2 (1 - r))",
        es.dz_from_d_and_correlation(0.5, 0.6).value,
        0.5 / math.sqrt(0.8),
        tolerance=1e-12,
    )
    means = np.array([10.0, 12.0, 14.0])
    record(
        sec,
        "f_from_means",
        "means 10/12/14 sd 4",
        "numpy population SD of means / sd",
        es.f_from_means(list(means), 4.0).value,
        float(np.std(means) / 4.0),
        tolerance=1e-12,
    )
    ns = np.array([5, 10, 15])
    wm = float(np.average(means, weights=ns))
    ref = math.sqrt(float(np.average((means - wm) ** 2, weights=ns))) / 4.0
    record(
        sec,
        "f_from_means weighted",
        "means 10/12/14 n 5/10/15 sd 4",
        "numpy weighted SD",
        es.f_from_means(list(means), 4.0, list(ns)).value,
        ref,
        tolerance=1e-12,
    )
    record(
        sec,
        "f_from_eta_squared",
        "eta2=0.06",
        "sqrt(eta2 / (1 - eta2))",
        es.f_from_eta_squared(0.06).value,
        math.sqrt(0.06 / 0.94),
        tolerance=1e-12,
    )
    record(
        sec,
        "f2_from_r_squared",
        "R2=0.2",
        "R2 / (1 - R2)",
        es.f2_from_r_squared(0.2).value,
        0.25,
        tolerance=1e-12,
    )
    record(
        sec,
        "f2_from_r_squared_change",
        "R2 0.3 vs 0.2",
        "(R2f - R2r) / (1 - R2f)",
        es.f2_from_r_squared_change(0.3, 0.2).value,
        0.1 / 0.7,
        tolerance=1e-12,
    )
    p1, p0 = np.array([0.4, 0.35, 0.25]), np.array([1 / 3, 1 / 3, 1 / 3])
    chi = stats.chisquare(p1 * 1000, p0 * 1000).statistic
    record(
        sec,
        "w_from_proportions",
        "0.40/0.35/0.25 vs uniform",
        "sqrt(scipy.stats.chisquare / N), N=1000",
        es.w_from_proportions(list(p1), list(p0)).value,
        math.sqrt(chi / 1000),
        tolerance=1e-12,
    )
    table = np.array([[0.30, 0.20], [0.15, 0.35]])
    chi2 = stats.chi2_contingency(table * 1000, correction=False).statistic
    record(
        sec,
        "w_from_table",
        "2x2 joint proportions",
        "sqrt(scipy.stats.chi2_contingency(correction=False) / N), N=1000",
        es.w_from_table([list(row) for row in table]).value,
        math.sqrt(chi2 / 1000),
        tolerance=1e-12,
    )
    record(
        sec,
        "d_from_r",
        "r=0.3",
        "2 r / sqrt(1 - r^2)",
        es.d_from_r(0.3).value,
        0.6 / math.sqrt(0.91),
        tolerance=1e-12,
    )
    record(
        sec,
        "r_from_d",
        "d=0.5 n=10/30",
        "d / sqrt(d^2 + (n1+n2)^2/(n1 n2))",
        es.r_from_d(0.5, 10, 30).value,
        0.5 / math.sqrt(0.25 + 40**2 / 300),
        tolerance=1e-12,
    )
    ucl = 2.0 * math.sqrt(11 / stats.chi2.ppf(0.2, 11))
    record(
        sec,
        "pilot_sd_upper_limit",
        "sd=2 n=12 conf=0.8",
        "scipy.stats.chi2.ppf",
        es.pilot_sd_upper_limit(2.0, 12, 0.8).value,
        ucl,
        tolerance=1e-9,
    )
    record(
        sec,
        "pilot_conservative_d",
        "diff=1.5 sd=2 n=12 conf=0.8",
        "diff / UCL",
        es.pilot_conservative_d(1.5, 2.0, 12, 0.8).value,
        1.5 / ucl,
        tolerance=1e-9,
    )
    scale = math.sqrt(1 / 10 + 1 / 10)
    t_obs = 0.8 / scale
    lower = optimize.brentq(lambda dl: stats.nct.cdf(t_obs, 18, dl) - 0.975, -10, 10, xtol=1e-13)
    upper = optimize.brentq(lambda dl: stats.nct.cdf(t_obs, 18, dl) - 0.025, -10, 20, xtol=1e-13)
    ci = es.d_confidence_interval(0.8, 10, 10, 0.95)
    record(
        sec,
        "d_confidence_interval lower",
        "d=0.8 n=10/10 conf=0.95",
        "scipy.stats.nct inversion + brentq",
        ci.value,
        lower * scale,
        tolerance=1e-7,
    )
    record(
        sec,
        "d_confidence_interval upper",
        "d=0.8 n=10/10 conf=0.95",
        "scipy.stats.nct inversion + brentq",
        ci.details["upper"],
        upper * scale,
        tolerance=1e-7,
    )


# ---------------- Esecuzione ----------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--quick", action="store_true", help="meno repliche Monte Carlo")
    parser.add_argument("--json", help="scrive le righe in JSON")
    parser.add_argument("--seed", type=int, default=20261202)
    args = parser.parse_args(argv)
    reps = 4000 if args.quick else 20000
    logrank_reps = 1000 if args.quick else 20000
    rng = np.random.default_rng(args.seed)
    steps: list[tuple[str, Callable[[], None]]] = [
        ("correlation", lambda: check_correlation(rng, reps)),
        ("ancova", lambda: check_ancova(rng, reps)),
        ("rm_anova", lambda: check_rm_anova(rng, reps)),
        ("rank_are", lambda: check_rank(rng, reps)),
        ("logrank", lambda: check_logrank(rng, logrank_reps)),
        ("a_priori", check_a_priori_brackets),
        ("modes", check_modes),
        ("effect_sizes", check_effect_sizes),
    ]
    for name, step in steps:
        started = time.time()
        step()
        print(f"[{name}] {time.time() - started:.1f}s", file=sys.stderr)
    print(f"seed={args.seed} reps={reps} logrank_reps={logrank_reps}")
    header = (
        f"{'section':12} {'item':44} {'ntruth':>11} {'reference':>11} {'gap':>10} "
        f"{'mcse':>8} ok  config | method"
    )
    print(header)
    for row in ROWS:
        mcse = "-" if row.mcse is None else f"{row.mcse:.4f}"
        print(
            f"{row.section:12} {row.item[:44]:44} {row.ntruth:11.6f} {row.reference:11.6f} "
            f"{row.gap:10.2e} {mcse:>8} {'yes' if row.ok else 'NO ':3} {row.config} | "
            f"{row.method}"
        )
    failed = [row for row in ROWS if not row.ok]
    print(f"rows={len(ROWS)} outside_tolerance={len(failed)}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump([asdict(row) for row in ROWS], handle, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
