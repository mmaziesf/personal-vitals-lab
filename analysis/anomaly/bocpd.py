"""Bayesian online changepoint detection (Adams & MacKay 2007) on the multivariate percentile series.

Regime context only (not an alerter): long-lasting baseline shifts, e.g. a new training block,
a move, or a device change. Independent Normal-Gamma model per dimension; missing dimensions
are skipped. Input dimensions are normal scores of each feature's Era-B-wide directional
percentile (retrospective, so not causal; used for context, never for alerts).
Personal research only; not a medical device.
"""

from __future__ import annotations

import numpy as np
from scipy.special import gammaln


def _student_logpdf(x, mu, kappa, alpha, beta):
    nu = 2 * alpha
    var = beta * (kappa + 1) / (alpha * kappa)
    return (gammaln((nu + 1) / 2) - gammaln(nu / 2) - 0.5 * np.log(nu * np.pi * var)
            - (nu + 1) / 2 * np.log1p((x - mu) ** 2 / (nu * var)))


def bocpd(X: np.ndarray, hazard: float = 1 / 120, mu0: float = 0.0, kappa0: float = 1.0,
          alpha0: float = 2.0, beta0: float = 2.0, rmax: int = 500) -> np.ndarray:
    """Return the MAP run length per row (rows with no observed dimension carry the last value)."""
    T, D = X.shape
    mu = np.full((1, D), mu0)
    kappa = np.full((1, D), kappa0)
    alpha = np.full((1, D), alpha0)
    beta = np.full((1, D), beta0)
    logR = np.array([0.0])
    map_rl = np.zeros(T, dtype=int)
    lh, l1h = np.log(hazard), np.log1p(-hazard)
    for t in range(T):
        x = X[t]
        obs = np.isfinite(x)
        if not obs.any():
            map_rl[t] = map_rl[t - 1] + 1 if t else 0
            continue
        pred = _student_logpdf(x[obs][None, :], mu[:, obs], kappa[:, obs], alpha[:, obs], beta[:, obs]).sum(axis=1)
        growth = logR + pred + l1h
        cp = np.logaddexp.reduce(logR + pred + lh)
        logR = np.concatenate([[cp], growth])
        logR -= np.logaddexp.reduce(logR)
        xo = x[obs]
        mu_o, k_o, a_o, b_o = mu[:, obs], kappa[:, obs], alpha[:, obs], beta[:, obs]
        new_mu = (k_o * mu_o + xo) / (k_o + 1)
        new_b = b_o + k_o * (xo - mu_o) ** 2 / (2 * (k_o + 1))
        mu2, k2, a2, b2 = mu.copy(), kappa.copy(), alpha.copy(), beta.copy()
        mu2[:, obs], k2[:, obs], a2[:, obs], b2[:, obs] = new_mu, k_o + 1, a_o + 0.5, new_b
        mu = np.vstack([np.full((1, D), mu0), mu2])
        kappa = np.vstack([np.full((1, D), kappa0), k2])
        alpha = np.vstack([np.full((1, D), alpha0), a2])
        beta = np.vstack([np.full((1, D), beta0), b2])
        if len(logR) > rmax:
            logR, mu, kappa, alpha, beta = logR[:rmax], mu[:rmax], kappa[:rmax], alpha[:rmax], beta[:rmax]
            logR -= np.logaddexp.reduce(logR)
        map_rl[t] = int(np.argmax(logR))
    return map_rl


def changepoints(map_rl: np.ndarray, min_seg: int = 14, drop: int = 10) -> list[int]:
    """Row indices where a new regime starts: the MAP run length collapses and the new segment
    lasts >= min_seg rows."""
    cands = []
    for t in range(1, len(map_rl)):
        if map_rl[t] < map_rl[t - 1] - drop:
            cands.append(max(0, t - int(map_rl[t])))
    cands = sorted(set(cands))
    keep = []
    for i, c in enumerate(cands):
        nxt = cands[i + 1] if i + 1 < len(cands) else len(map_rl)
        if nxt - c >= min_seg and c >= min_seg and (not keep or c - keep[-1] >= min_seg):
            keep.append(c)
    return keep
