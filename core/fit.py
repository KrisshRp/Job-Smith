"""Small pure-Python numeric helpers: ridge regression, rank correlation, cross-validation. No dependencies."""
import math


def solve(A, b):
    """Solve A x = b by Gaussian elimination with partial pivoting."""
    n = len(A)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(M[r][c]))
        if abs(M[p][c]) < 1e-12:
            raise ValueError("singular system")
        M[c], M[p] = M[p], M[c]
        for r in range(c + 1, n):
            f = M[r][c] / M[c][c]
            for k in range(c, n + 1):
                M[r][k] -= f * M[c][k]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (M[r][n] - sum(M[r][k] * x[k] for k in range(r + 1, n))) / M[r][r]
    return x


def ridge(X, y, lam=1.0, prior=None):
    """Weights w (with a bias as the LAST column, unpenalised) minimising |Xw-y|^2 + lam*|w-prior|^2.
    X rows must already end with a constant 1. `prior` shrinks toward given weights instead of zero."""
    d = len(X[0])
    prior = prior or [0.0] * d
    A = [[sum(r[i] * r[j] for r in X) + (lam if i == j and i < d - 1 else 0.0) for j in range(d)] for i in range(d)]
    b = [sum(r[i] * t for r, t in zip(X, y)) + (lam * prior[i] if i < d - 1 else 0.0) for i in range(d)]
    return solve(A, b)


def predict(X, w):
    return [sum(a * b for a, b in zip(r, w)) for r in X]


def sigmoid(z):
    return 1 / (1 + math.exp(-z)) if z > -30 else 0.0


def logit(p, eps=0.03):
    p = min(max(p, eps), 1 - eps)
    return math.log(p / (1 - p))


def _ranks(v):
    order = sorted(range(len(v)), key=lambda i: v[i])
    ranks = [0.0] * len(v)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1  # average rank for ties
        i = j + 1
    return ranks


def spearman(a, b):
    ra, rb = _ranks(a), _ranks(b)
    n = len(a)
    ma, mb = sum(ra) / n, sum(rb) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = math.sqrt(sum((x - ma) ** 2 for x in ra))
    vb = math.sqrt(sum((y - mb) ** 2 for y in rb))
    return cov / (va * vb) if va and vb else 0.0


def top_overlap(pred, truth, k=20):
    """Share of the k best by truth that are also in the k best by prediction."""
    k = min(k, len(pred))
    top = lambda v: set(sorted(range(len(v)), key=lambda i: -v[i])[:k])
    return len(top(pred) & top(truth)) / k


def kfold_predict(X, y, lam, k=5, prior=None, post=None):
    """Out-of-fold predictions (each row predicted by a model that never saw it). Deterministic folds: i % k."""
    out = [0.0] * len(X)
    for f in range(k):
        tr = [i for i in range(len(X)) if i % k != f]
        te = [i for i in range(len(X)) if i % k == f]
        w = ridge([X[i] for i in tr], [y[i] for i in tr], lam, prior)
        if post:
            w = post(w, [X[i] for i in tr], [y[i] for i in tr])
        for i, p in zip(te, predict([X[i] for i in te], w)):
            out[i] = p
    return out
