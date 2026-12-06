"""The semantic map: one point per repository, placed by embedding similarity, and the clusters on it. Pure numpy.

Projection: the mean chunk vector of each repository -> PCA to 30 dimensions -> a UMAP-style layout (exact kNN graph with
fuzzy weights, then stochastic gradient descent with attraction along edges and sampled repulsion) -> k-means on the layout
for the clusters. Everything draws from one seeded generator, so the same vectors give the same map."""
import math
import re
from collections import Counter

import numpy as np

SEED = 42
PCA_DIMS = 50
NEIGHBOURS = 10
EDGES_PER_NODE = 4
MAX_EDGES = 8000
EPOCHS = 400
NEGATIVES = 5
A, B = 1.577, 0.895  # the UMAP curve fitted for min_dist 0.1, spread 1
MAX_CLUSTERS = 20
PER_CLUSTER = 180  # repositories per cluster the choice of k aims at
STOP = set(
    "the and for with that this from your you are can any all has have not but use used using into over more most than their them "
    "its out how what when where who why will make made get set new one two via per based simple fast easy powerful open source "
    "tool tools written library framework project repository repo github app apps code build builds building running run".split()
)


def pca(x, dims):
    centered = x - x.mean(axis=0)
    _, _, vt = np.linalg.svd(centered, full_matrices=False)
    return centered @ vt[:dims].T


def knn(x, k):
    """Indices and cosine distances of each row's k nearest other rows (exact)."""
    unit = x / np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-12)
    sim = unit @ unit.T
    np.fill_diagonal(sim, -np.inf)
    idx = np.argpartition(-sim, k - 1, axis=1)[:, :k]
    s = np.take_along_axis(sim, idx, axis=1)
    order = np.argsort(-s, axis=1)
    return np.take_along_axis(idx, order, axis=1), np.maximum(1 - np.take_along_axis(s, order, axis=1), 0)


def graph(idx, dist):
    """Symmetric fuzzy edge weights as (rows, cols, weights): each point's own scale is found so its neighbours' weights sum to log2(k)."""
    n, k = idx.shape
    rho = dist[:, 0:1]
    target = math.log2(k)
    lo, hi = np.full((n, 1), 1e-6), np.full((n, 1), 1e3)
    for _ in range(40):
        mid = (lo + hi) / 2
        total = np.exp(-np.maximum(dist - rho, 0) / mid).sum(axis=1, keepdims=True)
        big = total > target
        hi = np.where(big, mid, hi)
        lo = np.where(big, lo, mid)
    w = np.exp(-np.maximum(dist - rho, 0) / ((lo + hi) / 2))
    rows = np.repeat(np.arange(n), k)
    dense = {}
    for r, c, v in zip(rows.tolist(), idx.ravel().tolist(), w.ravel().tolist()):  # symmetrise: a + b - ab
        key = (r, c) if r < c else (c, r)
        dense[key] = dense[key] + v - dense[key] * v if key in dense else v
    keys = np.array(list(dense), dtype=np.int64)
    return keys[:, 0], keys[:, 1], np.array(list(dense.values()), dtype=np.float64)


def layout(vectors, seed=SEED, neighbours=None):
    """vectors (n, d) -> (n, 2) coordinates scaled into 0..1 (one scale for both axes, so distances keep their proportions).
    neighbours: an optional list that receives (indices, distances) of the nearest-neighbour graph the layout was built from."""
    n = len(vectors)
    if n == 0:
        return np.zeros((0, 2))
    if n < 4:
        return np.array([[0.5 + 0.2 * math.cos(2 * math.pi * i / n), 0.5 + 0.2 * math.sin(2 * math.pi * i / n)] for i in range(n)])
    rng = np.random.default_rng(seed)
    x = pca(np.asarray(vectors, dtype=np.float64), min(PCA_DIMS, n - 1))
    k = min(NEIGHBOURS, n - 1)
    near = knn(x, k)
    if neighbours is not None:
        neighbours.append(near)
    rows, cols, w = graph(*near)
    y = x[:, :2] / (x[:, :2].std() or 1) * 5 if x.shape[1] >= 2 else rng.normal(size=(n, 2))
    y = y + rng.normal(scale=1e-3, size=y.shape)
    keep = w >= w.max() / EPOCHS  # an edge lighter than one update per run would never be sampled
    rows, cols, w = rows[keep], cols[keep], w[keep]
    for epoch in range(EPOCHS):
        alpha = 1 - epoch / EPOCHS
        pick = rng.random(len(w)) < w / w.max()
        i, j = rows[pick], cols[pick]
        d = y[i] - y[j]
        d2 = (d * d).sum(axis=1, keepdims=True)
        coef = np.where(d2 > 0, -2 * A * B * np.power(np.maximum(d2, 1e-12), B - 1) / (1 + A * np.power(np.maximum(d2, 1e-12), B)), 0)
        g = np.clip(coef * d, -4, 4) * alpha
        y_new = y.copy()
        for axis in (0, 1):
            y_new[:, axis] += np.bincount(i, g[:, axis], n) - np.bincount(j, g[:, axis], n)
        i_rep = np.repeat(i, NEGATIVES)
        neg = rng.integers(0, n, size=len(i_rep))
        d = y[i_rep] - y[neg]
        d2 = (d * d).sum(axis=1, keepdims=True)
        coef = np.where(i_rep[:, None] != neg[:, None], 2 * B / ((0.001 + d2) * (1 + A * np.power(d2 + 1e-12, B))), 0)
        g = np.clip(coef * d, -4, 4) * alpha
        for axis in (0, 1):
            y_new[:, axis] += np.bincount(i_rep, g[:, axis], n)
        y = y_new
    return unit_square(squeeze(y))


def squeeze(y):
    """Pull far-away islands in: beyond the 65th percentile of the distance from the median centre the distance grows
    only logarithmically (order and direction kept), so a few detached groups cannot shrink everything else to a corner."""
    u = y - np.median(y, axis=0)
    r = np.linalg.norm(u, axis=1)
    s = np.percentile(r, 65) or 1.0
    squeezed = np.where(r <= s, r, s + s * np.log1p((r - s) / s))
    return u * (squeezed / np.maximum(r, 1e-12))[:, None]


def unit_square(y, pad=0.04):
    """Centre and scale into 0..1 with one scale for both axes, so distances keep their proportions."""
    lo, hi = y.min(axis=0), y.max(axis=0)
    span = float((hi - lo).max()) or 1.0
    return (y - (lo + hi) / 2) / span * (1 - 2 * pad) + 0.5


def kmeans(points, k, seed=SEED, iters=60):
    """Labels and centres: k-means++ start, Lloyd steps."""
    n = len(points)
    rng = np.random.default_rng(seed)
    centres = [points[rng.integers(n)]]
    for _ in range(1, k):
        d2 = np.min(((points[:, None, :] - np.array(centres)[None]) ** 2).sum(axis=2), axis=1)
        total = d2.sum()
        centres.append(points[rng.choice(n, p=d2 / total) if total > 0 else rng.integers(n)])
    centres = np.array(centres)
    labels = np.zeros(n, dtype=int)
    for _ in range(iters):
        labels = ((points[:, None, :] - centres[None]) ** 2).sum(axis=2).argmin(axis=1)
        moved = np.array([points[labels == c].mean(axis=0) if (labels == c).any() else centres[c] for c in range(k)])
        if np.allclose(moved, centres):
            break
        centres = moved
    return labels, centres


def terms(item):
    """The words one repository is described by: its topics (as written) and the words of its description, each once."""
    found = {t.lower() for t in item.get("topics") or []}
    found |= {w for w in re.findall(r"[^\W\d_][\w+#.-]{2,}", (item.get("description") or "").lower()) if w not in STOP}
    return found


def label(member_terms, document_freq, total, taken=()):
    """Up to three words that set a cluster apart: frequent among its repositories, rare overall."""
    inside = Counter(t for ts in member_terms for t in ts)
    scored = sorted(
        ((c * math.log(total / document_freq[t]), t) for t, c in inside.items() if c >= 2 and document_freq[t] < total * 0.5),
        key=lambda s: (-s[0], s[1]),
    )
    chosen = []
    for _, t in scored:
        if not any(t in c or c in t for c in chosen):
            chosen.append(t)
        if len(chosen) == 3:
            break
    return " · ".join(chosen)


def edges(idx, dist, per_node=EDGES_PER_NODE, cap=MAX_EDGES):
    """[i, j, similarity] with i < j: each point's strongest `per_node` neighbours, joined into undirected pairs, at most `cap` of them (the strongest)."""
    best = {}
    for i in range(len(idx)):
        for j, d in list(zip(idx[i].tolist(), dist[i].tolist()))[:per_node]:  # knn rows are sorted nearest first
            key = (i, j) if i < j else (j, i)
            best[key] = max(best.get(key, 0.0), 1 - d)
    top = sorted(best.items(), key=lambda kv: (-kv[1], kv[0]))[:cap]
    return [[i, j, round(w, 3)] for (i, j), w in sorted(top)]


def build(items, vectors):
    """items: card dicts (with topics, description); vectors: (n, d) rows in the same order.
    Returns the points (x, y, cluster per item), the clusters (id, label, x, y, size) and the edges (item index pair, similarity)."""
    n = len(items)
    if n == 0:
        return [], [], []
    found = []
    xy = layout(vectors, neighbours=found)
    k = min(n, max(1, min(MAX_CLUSTERS, round(n / PER_CLUSTER))))
    labels, centres = kmeans(xy, k)
    member_terms = [terms(it) for it in items]
    document_freq = Counter(t for ts in member_terms for t in ts)
    clusters = []
    for c in range(k):
        members = np.flatnonzero(labels == c)
        if not len(members):
            continue
        clusters.append({
            "id": c, "label": label([member_terms[m] for m in members], document_freq, n),
            "x": round(float(xy[members, 0].mean()), 4), "y": round(float(xy[members, 1].mean()), 4), "size": int(len(members)),
        })
    points = [{"x": round(float(xy[i, 0]), 4), "y": round(float(xy[i, 1]), 4), "cluster": int(labels[i])} for i in range(n)]
    return points, clusters, edges(*found[0]) if found else []
