"""Bounded QR followed by a small one-sided Jacobi SVD, using Float64 math.

Givens rotations reduce the tall design without forming X'X. Jacobi rotations
orthogonalize only the p-by-p triangular factor. Rank-deficient OLS uses its
minimum-norm pseudoinverse; Ridge uses the same singular directions.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

SOLVER_VERSION = "givens-qr-jacobi-svd/v1"


@dataclass(frozen=True)
class LinearFit:
    coefficients: tuple[float, ...]
    intercept: float
    rank: int
    singular_values: tuple[float, ...]
    condition_number: float | None
    cutoff: float
    warning: str | None


def _svd_columns(matrix: list[list[float]]) -> tuple[list[list[float]], list[list[float]]]:
    p = len(matrix)
    columns = [[matrix[i][j] for i in range(p)] for j in range(p)]
    vectors = [[float(i == j) for i in range(p)] for j in range(p)]
    for _ in range(max(32, 8*p)):
        changed = False
        for a in range(p):
            for b in range(a+1, p):
                x, y = columns[a], columns[b]
                aa, bb = math.fsum(v*v for v in x), math.fsum(v*v for v in y)
                ab = math.fsum(u*v for u, v in zip(x, y))
                if aa == 0 or bb == 0 or abs(ab) <= 2e-15 * math.sqrt(aa)*math.sqrt(bb):
                    continue
                tau = (bb-aa)/(2*ab)
                t = math.copysign(1.0, tau)/(abs(tau)+math.hypot(1.0, tau))
                c = 1/math.hypot(1.0, t)
                s = c*t
                columns[a] = [c*u-s*v for u, v in zip(x, y)]
                columns[b] = [s*u+c*v for u, v in zip(x, y)]
                va, vb = vectors[a], vectors[b]
                vectors[a] = [c*u-s*v for u, v in zip(va, vb)]
                vectors[b] = [s*u+c*v for u, v in zip(va, vb)]
                changed = True
        if not changed:
            return columns, vectors
    raise ValueError("SVD_DID_NOT_CONVERGE")


def fit_linear(
    x: Sequence[Sequence[float]], y: Sequence[float], *,
    alpha: float = 0.0, fit_intercept: bool = True, rtol: float = 1e-12,
) -> LinearFit:
    if not x or len(x) != len(y) or not x[0] or alpha < 0:
        raise ValueError("INVALID_DESIGN")
    n, p = len(x), len(x[0])
    if any(len(row) != p or any(not math.isfinite(v) for v in row) for row in x) or any(not math.isfinite(v) for v in y):
        raise ValueError("NONFINITE_DESIGN")
    means = [math.fsum(row[j] for row in x)/n if fit_intercept else 0.0 for j in range(p)]
    ymean = math.fsum(y)/n if fit_intercept else 0.0
    r = [[0.0]*p for _ in range(p)]
    qty = [0.0]*p
    for row, value in zip(x, y):
        work = [a-b for a, b in zip(row, means)]
        target = value-ymean
        for j in range(p):
            norm = math.hypot(r[j][j], work[j])
            if norm == 0:
                continue
            c, s = r[j][j]/norm, work[j]/norm
            for k in range(j, p):
                old = r[j][k]
                r[j][k], work[k] = c*old+s*work[k], -s*old+c*work[k]
            old = qty[j]
            qty[j], target = c*old+s*target, -s*old+c*target
    columns, vectors = _svd_columns(r)
    singular = [math.hypot(*col) for col in columns]
    cutoff = max(singular, default=0.0)*rtol
    rank = sum(s > cutoff for s in singular)
    beta = [0.0]*p
    for col, vec, s in zip(columns, vectors, singular):
        if (not alpha and s <= cutoff) or s == 0:
            continue
        multiplier = math.fsum(a*b for a, b in zip(col, qty))/(s*s+n*alpha)
        beta = [a+multiplier*b for a, b in zip(beta, vec)]
    intercept = ymean-math.fsum(a*b for a, b in zip(means, beta))
    if not all(math.isfinite(v) for v in [*beta, intercept]):
        raise ValueError("NONFINITE_FIT")
    condition = max(singular)/min(singular) if rank == p and min(singular) > 0 else None
    return LinearFit(tuple(beta), intercept, rank, tuple(sorted(singular, reverse=True)), condition, cutoff,
                     "RANK_DEFICIENT" if rank < p else None)


def predict(x: Sequence[float], coefficients: Sequence[float], intercept: float) -> float:
    return intercept+math.fsum(a*b for a, b in zip(x, coefficients))
