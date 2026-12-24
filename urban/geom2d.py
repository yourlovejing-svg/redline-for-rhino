"""Small, dependency-free 2D geometry kernel for plan-level urban design checks.

Everything works on plain tuples ``(x, y)`` in model units (metres in practice). It must run inside
Rhino 8 (CPython 3.9, no shapely) and in tests, so it uses only the standard library.

What is here and why:
- polygon basics: signed area, centroid, orientation, convexity, point-in-polygon;
- distances: point-segment, segment-segment, polygon-polygon (0 when they touch or overlap);
- ``clip_area``: intersection area of two polygons (exact when either is convex, sampled otherwise) — used for
  overlaps (parcel vs open space, building vs flood zone) and parcel IoU (split / merge detection);
- ``min_width``: narrowest crossing of a strip-like polygon (green finger pinch detection), with the pinch point;
- ``convex_hull`` and ``oriented_box``: building footprints from preview meshes, block face lengths;
- ``segment_intersection`` and ``split_network``: street centrelines -> planar graph nodes and edges.
"""
from __future__ import annotations

import math
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

Pt = Tuple[float, float]
Poly = List[Pt]

EPS = 1e-9


# ------------------------------------------------------------------------------------------------ basics
def as_pt(p: Sequence[float]) -> Pt:
    return (float(p[0]), float(p[1]))


def clean_ring(pts: Iterable[Sequence[float]], tol: float = 1e-6) -> Poly:
    """Drop a closing duplicate and consecutive duplicates; returns an open ring (first != last)."""
    out: Poly = []
    for p in pts:
        q = as_pt(p)
        if out and abs(out[-1][0] - q[0]) <= tol and abs(out[-1][1] - q[1]) <= tol:
            continue
        out.append(q)
    if len(out) > 1 and abs(out[0][0] - out[-1][0]) <= tol and abs(out[0][1] - out[-1][1]) <= tol:
        out.pop()
    return out


def signed_area(poly: Sequence[Pt]) -> float:
    n = len(poly)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return 0.5 * s


def area(poly: Sequence[Pt]) -> float:
    return abs(signed_area(poly))


def ccw(poly: Sequence[Pt]) -> Poly:
    """Counter-clockwise copy of the ring."""
    p = list(poly)
    return p if signed_area(p) >= 0 else p[::-1]


def centroid(poly: Sequence[Pt]) -> Pt:
    n = len(poly)
    if n == 0:
        return (0.0, 0.0)
    a = signed_area(poly)
    if abs(a) < EPS:
        return (sum(p[0] for p in poly) / n, sum(p[1] for p in poly) / n)
    cx = cy = 0.0
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        c = x1 * y2 - x2 * y1
        cx += (x1 + x2) * c
        cy += (y1 + y2) * c
    return (cx / (6.0 * a), cy / (6.0 * a))


def bounds(pts: Sequence[Pt]) -> Tuple[float, float, float, float]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def bounds_overlap(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float],
                   pad: float = 0.0) -> bool:
    return not (a[2] + pad < b[0] or b[2] + pad < a[0] or a[3] + pad < b[1] or b[3] + pad < a[1])


def perimeter(poly: Sequence[Pt], closed: bool = True) -> float:
    n = len(poly)
    if n < 2:
        return 0.0
    m = n if closed else n - 1
    return sum(dist(poly[i], poly[(i + 1) % n]) for i in range(m))


def dist(a: Pt, b: Pt) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def is_convex(poly: Sequence[Pt], tol: float = 1e-9) -> bool:
    n = len(poly)
    if n < 4:
        return n == 3
    sign = 0
    for i in range(n):
        ax, ay = poly[i]
        bx, by = poly[(i + 1) % n]
        cx, cy = poly[(i + 2) % n]
        cr = (bx - ax) * (cy - by) - (by - ay) * (cx - bx)
        if abs(cr) <= tol:
            continue
        s = 1 if cr > 0 else -1
        if sign == 0:
            sign = s
        elif s != sign:
            return False
    return True


def point_in_polygon(p: Pt, poly: Sequence[Pt]) -> bool:
    """Even-odd rule; points on the boundary may go either way (use distances for tolerance)."""
    x, y = p
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y):
            xin = (xj - xi) * (y - yi) / ((yj - yi) or EPS) + xi
            if x < xin:
                inside = not inside
        j = i
    return inside


# ------------------------------------------------------------------------------------------------ distances
def point_segment_distance(p: Pt, a: Pt, b: Pt) -> Tuple[float, Pt]:
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 < EPS:
        return dist(p, a), a
    t = ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2
    t = max(0.0, min(1.0, t))
    q = (ax + t * dx, ay + t * dy)
    return dist(p, q), q


def segment_intersection(a: Pt, b: Pt, c: Pt, d: Pt) -> Optional[Tuple[float, float, Pt]]:
    """Proper or touching intersection of segments ab and cd -> (t on ab, u on cd, point) or None.
    Collinear overlaps return None (callers treat them via distances)."""
    rx, ry = b[0] - a[0], b[1] - a[1]
    sx, sy = d[0] - c[0], d[1] - c[1]
    den = rx * sy - ry * sx
    if abs(den) < EPS:
        return None
    qpx, qpy = c[0] - a[0], c[1] - a[1]
    t = (qpx * sy - qpy * sx) / den
    u = (qpx * ry - qpy * rx) / den
    if -1e-9 <= t <= 1 + 1e-9 and -1e-9 <= u <= 1 + 1e-9:
        return t, u, (a[0] + t * rx, a[1] + t * ry)
    return None


def segment_distance(a: Pt, b: Pt, c: Pt, d: Pt) -> float:
    if segment_intersection(a, b, c, d) is not None:
        return 0.0
    return min(point_segment_distance(a, c, d)[0], point_segment_distance(b, c, d)[0],
               point_segment_distance(c, a, b)[0], point_segment_distance(d, a, b)[0])


def _edges(pts: Sequence[Pt], closed: bool) -> List[Tuple[Pt, Pt]]:
    n = len(pts)
    if n < 2:
        return []
    m = n if closed else n - 1
    return [(pts[i], pts[(i + 1) % n]) for i in range(m)]


def polyline_distance(a: Sequence[Pt], b: Sequence[Pt], a_closed: bool = False, b_closed: bool = False) -> float:
    """Minimum distance between two polylines / rings (boundaries only)."""
    ea = _edges(a, a_closed) or [(a[0], a[0])]
    eb = _edges(b, b_closed) or [(b[0], b[0])]
    best = float("inf")
    for p, q in ea:
        for r, s in eb:
            d = segment_distance(p, q, r, s)
            if d < best:
                best = d
                if best == 0.0:
                    return 0.0
    return best


def point_polyline_distance(p: Pt, pts: Sequence[Pt], closed: bool = False) -> float:
    if len(pts) == 1:
        return dist(p, pts[0])
    return min(point_segment_distance(p, a, b)[0] for a, b in _edges(pts, closed))


def point_polygon_distance(p: Pt, poly: Sequence[Pt]) -> float:
    """0 inside, else the distance to the boundary."""
    if point_in_polygon(p, poly):
        return 0.0
    return point_polyline_distance(p, poly, True)


def polygon_distance(a: Sequence[Pt], b: Sequence[Pt]) -> float:
    """0 when the polygons overlap, touch or one contains the other; else the gap."""
    if not a or not b:
        return float("inf")
    if point_in_polygon(a[0], b) or point_in_polygon(b[0], a):
        return 0.0
    return polyline_distance(a, b, True, True)


def polygon_polyline_distance(poly: Sequence[Pt], line: Sequence[Pt]) -> float:
    if any(point_in_polygon(p, poly) for p in line[:1]):
        return 0.0
    return polyline_distance(poly, line, True, False)


# ------------------------------------------------------------------------------------------------ clipping
def _clip_convex(subject: Sequence[Pt], clip: Sequence[Pt]) -> Poly:
    """Sutherland–Hodgman: subject (any simple polygon) clipped by a CONVEX polygon."""
    out = list(subject)
    clip = ccw(clip)
    n = len(clip)
    for i in range(n):
        if not out:
            break
        a = clip[i]
        b = clip[(i + 1) % n]

        def inside(p: Pt) -> bool:
            return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) >= -1e-12

        def inter(p: Pt, q: Pt) -> Pt:
            x1, y1 = p
            x2, y2 = q
            x3, y3 = a
            x4, y4 = b
            den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
            if abs(den) < EPS:
                return q
            t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / den
            return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))

        inp = out
        out = []
        m = len(inp)
        for j in range(m):
            cur = inp[j]
            prev = inp[j - 1]
            if inside(cur):
                if not inside(prev):
                    out.append(inter(prev, cur))
                out.append(cur)
            elif inside(prev):
                out.append(inter(prev, cur))
    return out


def triangulate(poly: Sequence[Pt]) -> List[Tuple[Pt, Pt, Pt]]:
    """Ear-clipping triangulation of a simple polygon (any orientation)."""
    pts = clean_ring(poly)
    if len(pts) < 3:
        return []
    idx = list(range(len(pts))) if signed_area(pts) > 0 else list(range(len(pts)))[::-1]

    def cross(o: Pt, a: Pt, b: Pt) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    out: List[Tuple[Pt, Pt, Pt]] = []
    guard = 0
    while len(idx) > 3 and guard < 4 * len(pts) * len(pts):
        guard += 1
        m = len(idx)
        cut = False
        for k in range(m):
            i0, i1, i2 = idx[k - 1], idx[(k) % m], idx[(k + 1) % m]
            a, b, c = pts[i0], pts[i1], pts[i2]
            if cross(a, b, c) <= 1e-12:
                continue
            ok = True
            for j in idx:
                if j in (i0, i1, i2):
                    continue
                q = pts[j]
                if cross(a, b, q) >= 0 and cross(b, c, q) >= 0 and cross(c, a, q) >= 0:
                    ok = False
                    break
            if ok:
                out.append((a, b, c))
                idx.pop(k % m)
                cut = True
                break
        if not cut:        # degenerate input: fan the rest
            break
    if len(idx) >= 3:
        for k in range(1, len(idx) - 1):
            out.append((pts[idx[0]], pts[idx[k]], pts[idx[k + 1]]))
    return out


def clip_area(a: Sequence[Pt], b: Sequence[Pt], samples: int = 60) -> float:
    """Area of a ∩ b, exact for simple polygons: Sutherland–Hodgman against b when b is convex, else against
    each triangle of b (an ear-clipping of b). ``samples`` is kept for API compatibility."""
    if len(a) < 3 or len(b) < 3:
        return 0.0
    ba, bb = bounds(a), bounds(b)
    if not bounds_overlap(ba, bb):
        return 0.0
    if is_convex(b):
        return area(_clip_convex(a, b))
    if is_convex(a):
        return area(_clip_convex(b, a))
    if len(a) < len(b):            # triangulate the smaller one
        a, b = b, a
        ba, bb = bb, ba
    total = 0.0
    for t in triangulate(b):
        tb = (min(p[0] for p in t), min(p[1] for p in t), max(p[0] for p in t), max(p[1] for p in t))
        if not bounds_overlap(ba, tb):
            continue
        total += area(_clip_convex(a, list(t)))
    return total


def iou(a: Sequence[Pt], b: Sequence[Pt]) -> float:
    inter = clip_area(a, b)
    if inter <= 0:
        return 0.0
    u = area(a) + area(b) - inter
    return inter / u if u > EPS else 0.0


def contains(outer: Sequence[Pt], inner: Sequence[Pt], tol: float = 0.0) -> bool:
    """True when every vertex of ``inner`` is inside ``outer`` or within ``tol`` of its boundary."""
    for p in inner:
        if not point_in_polygon(p, outer) and point_polyline_distance(p, outer, True) > tol:
            return False
    return True


# ------------------------------------------------------------------------------------------------ width
def min_width(poly: Sequence[Pt], step: float = 2.0, corner_skip: float = 0.5) -> Tuple[float, Optional[Pt]]:
    """Narrowest inward crossing of a polygon.

    From sample points along every edge (skipping ``corner_skip`` × step near the corners) a ray is cast along the
    inward normal; the first hit on another edge gives the local width. The minimum over all samples is the
    polygon's minimum width (exact for strips with parallel sides; a pinch shows up where a side bends inwards).
    Returns (width, midpoint of the narrowest crossing). Short end edges of long strips are skipped automatically
    because their crossing equals the strip length, which is never the minimum."""
    ring = ccw(clean_ring(poly))
    n = len(ring)
    if n < 3:
        return 0.0, None
    best = float("inf")
    where: Optional[Pt] = None
    edges = _edges(ring, True)
    for i, (a, b) in enumerate(edges):
        L = dist(a, b)
        if L < EPS:
            continue
        ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
        nx, ny = -uy, ux  # inward for CCW
        k = max(1, int(L / step))
        for s in range(k + 1):
            t = s / float(k)
            off = t * L
            if off < corner_skip * min(step, L / 4) or L - off < corner_skip * min(step, L / 4):
                continue
            p = (a[0] + ux * off, a[1] + uy * off)
            far = (p[0] + nx * 1e7, p[1] + ny * 1e7)
            hit_d = float("inf")
            for j, (c, d) in enumerate(edges):
                if j == i:
                    continue
                r = segment_intersection(p, far, c, d)
                if r is None:
                    continue
                dd = r[0] * 1e7
                if 1e-6 < dd < hit_d:
                    hit_d = dd
            if hit_d < best:
                best = hit_d
                where = (p[0] + nx * hit_d / 2, p[1] + ny * hit_d / 2)
    if best == float("inf"):
        return 0.0, None
    return best, where


# ------------------------------------------------------------------------------------------------ hulls & boxes
def convex_hull(points: Iterable[Sequence[float]]) -> Poly:
    pts = sorted(set((round(float(p[0]), 6), round(float(p[1]), 6)) for p in points))
    if len(pts) <= 2:
        return list(pts)

    def cross(o: Pt, a: Pt, b: Pt) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: Poly = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: Poly = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def oriented_box(poly: Sequence[Pt]) -> Tuple[float, float, float]:
    """Minimum-area bounding rectangle via rotating edges of the hull -> (long side, short side, angle deg)."""
    hull = convex_hull(poly)
    if len(hull) < 3:
        if len(hull) == 2:
            return dist(hull[0], hull[1]), 0.0, math.degrees(math.atan2(hull[1][1] - hull[0][1],
                                                                       hull[1][0] - hull[0][0]))
        return 0.0, 0.0, 0.0
    best = None
    n = len(hull)
    for i in range(n):
        a, b = hull[i], hull[(i + 1) % n]
        ang = math.atan2(b[1] - a[1], b[0] - a[0])
        c, s = math.cos(-ang), math.sin(-ang)
        xs = [p[0] * c - p[1] * s for p in hull]
        ys = [p[0] * s + p[1] * c for p in hull]
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        ar = w * h
        if best is None or ar < best[0] - 1e-9:
            best = (ar, max(w, h), min(w, h), math.degrees(ang))
    assert best is not None
    return best[1], best[2], best[3]


# ------------------------------------------------------------------------------------------------ networks
def split_network(lines: Sequence[Sequence[Pt]], snap: float = 0.5
                  ) -> Tuple[List[Pt], List[Tuple[int, int, float, int]]]:
    """Planarise polylines: split at every crossing and shared endpoint.

    Returns (nodes, edges) where edges are (node_a, node_b, length, line_index). Nodes closer than ``snap``
    are merged, so T-junctions that stop a little short of (or past) a street still connect."""
    nodes: List[Pt] = []

    def node_of(p: Pt) -> int:
        for i, q in enumerate(nodes):
            if abs(q[0] - p[0]) <= snap and abs(q[1] - p[1]) <= snap:
                return i
        nodes.append(p)
        return len(nodes) - 1

    segs: List[Tuple[Pt, Pt, int]] = []
    for li, line in enumerate(lines):
        for a, b in _edges(list(line), False):
            if dist(a, b) > EPS:
                segs.append((a, b, li))
    cuts: List[List[Tuple[float, Pt]]] = [[(0.0, s[0]), (1.0, s[1])] for s in segs]
    for i in range(len(segs)):
        a, b, _ = segs[i]
        for j in range(i + 1, len(segs)):
            c, d, _ = segs[j]
            r = segment_intersection(a, b, c, d)
            if r is not None:
                cuts[i].append((r[0], r[2]))
                cuts[j].append((r[1], r[2]))
                continue
            # T-junction that stops short within snap distance: endpoint of one near the other segment
            for (p, which, tparam) in ((c, i, None), (d, i, None), (a, j, None), (b, j, None)):
                seg = segs[which]
                dd, q = point_segment_distance(p, seg[0], seg[1])
                if 0 < dd <= snap:
                    L = dist(seg[0], seg[1])
                    t = dist(seg[0], q) / L if L > EPS else 0.0
                    cuts[which].append((t, q))
    edges: List[Tuple[int, int, float, int]] = []
    seen = set()
    for (a, b, li), cs in zip(segs, cuts):
        cs.sort(key=lambda x: x[0])
        prev = node_of(cs[0][1])
        for t, p in cs[1:]:
            cur = node_of(p)
            if cur != prev:
                key = (min(prev, cur), max(prev, cur))
                if key not in seen:
                    seen.add(key)
                    edges.append((prev, cur, dist(nodes[prev], nodes[cur]), li))
                prev = cur
    return nodes, edges


def degrees(n_nodes: int, edges: Sequence[Tuple[int, int, float, int]]) -> List[int]:
    deg = [0] * n_nodes
    for a, b, _, _ in edges:
        deg[a] += 1
        deg[b] += 1
    return deg


def dijkstra(n_nodes: int, edges: Sequence[Tuple[int, int, float, int]], sources: Dict[int, float]) -> List[float]:
    """Multi-source shortest network distance (sources: node -> starting cost)."""
    import heapq
    adj: List[List[Tuple[int, float]]] = [[] for _ in range(n_nodes)]
    for a, b, L, _ in edges:
        adj[a].append((b, L))
        adj[b].append((a, L))
    best = [float("inf")] * n_nodes
    heap: List[Tuple[float, int]] = []
    for s, c in sources.items():
        if c < best[s]:
            best[s] = c
            heapq.heappush(heap, (c, s))
    while heap:
        d, u = heapq.heappop(heap)
        if d > best[u]:
            continue
        for v, L in adj[u]:
            nd = d + L
            if nd < best[v]:
                best[v] = nd
                heapq.heappush(heap, (nd, v))
    return best


def components(n_items: int, pairs: Iterable[Tuple[int, int]]) -> List[List[int]]:
    """Connected components of items 0..n-1 linked by pairs (union–find)."""
    parent = list(range(n_items))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b in pairs:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    groups: Dict[int, List[int]] = {}
    for i in range(n_items):
        groups.setdefault(find(i), []).append(i)
    return sorted(groups.values(), key=lambda g: g[0])


def spearman(xs: Sequence[float], ys: Sequence[float]) -> float:
    """Spearman rank correlation (average ranks for ties). 0 when undefined."""
    n = len(xs)
    if n < 3:
        return 0.0

    def ranks(v: Sequence[float]) -> List[float]:
        order = sorted(range(n), key=lambda i: v[i])
        r = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and v[order[j + 1]] == v[order[i]]:
                j += 1
            avg = (i + j) / 2.0 + 1
            for k in range(i, j + 1):
                r[order[k]] = avg
            i = j + 1
        return r

    rx, ry = ranks(xs), ranks(ys)
    mx, my = sum(rx) / n, sum(ry) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    sxx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    syy = math.sqrt(sum((b - my) ** 2 for b in ry))
    if sxx < EPS or syy < EPS:
        return 0.0
    return sxy / (sxx * syy)


def rect(x0: float, y0: float, x1: float, y1: float) -> Poly:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
