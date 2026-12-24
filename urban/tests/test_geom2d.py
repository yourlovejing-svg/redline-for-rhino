import math

import pytest

from urban import geom2d as g


def test_area_centroid_orientation():
    sq = g.rect(0, 0, 10, 20)
    assert g.area(sq) == pytest.approx(200)
    assert g.centroid(sq) == pytest.approx((5, 10))
    assert g.signed_area(sq) > 0 and g.signed_area(sq[::-1]) < 0
    assert g.ccw(sq[::-1]) == sq


def test_point_in_polygon_and_distances():
    sq = g.rect(0, 0, 10, 10)
    assert g.point_in_polygon((5, 5), sq)
    assert not g.point_in_polygon((15, 5), sq)
    assert g.point_polygon_distance((15, 5), sq) == pytest.approx(5)
    assert g.point_polygon_distance((5, 5), sq) == 0
    assert g.polygon_distance(sq, g.rect(13, 0, 20, 10)) == pytest.approx(3)
    assert g.polygon_distance(sq, g.rect(5, 5, 20, 20)) == 0          # overlap
    assert g.polygon_distance(sq, g.rect(2, 2, 4, 4)) == 0            # containment
    assert g.polygon_polyline_distance(sq, [(12, -5), (12, 15)]) == pytest.approx(2)


def test_clip_area_convex_and_nonconvex():
    a = g.rect(0, 0, 10, 10)
    b = g.rect(5, 5, 15, 15)
    assert g.clip_area(a, b) == pytest.approx(25)
    assert g.iou(a, a) == pytest.approx(1)
    assert g.iou(a, b) == pytest.approx(25 / 175)
    # L-shape (non-convex) against a convex square: exact via the convex side
    L = [(0, 0), (10, 0), (10, 4), (4, 4), (4, 10), (0, 10)]
    assert g.area(L) == pytest.approx(64)
    assert g.clip_area(L, g.rect(2, 2, 8, 8)) == pytest.approx(36 - 16)
    # two non-convex shapes: sampled estimate within 5%
    L2 = [(x + 1, y + 1) for x, y in L]
    est = g.clip_area(L, L2, samples=120)
    fine = g.clip_area(L, L2, samples=400)
    assert abs(est - fine) / fine < 0.05


def test_min_width_strip_and_pinch():
    strip = g.rect(0, 0, 35, 460)
    w, at = g.min_width(strip)
    assert w == pytest.approx(35, abs=0.01)
    # pinch: one side bends in to leave 18 m over a short stretch
    pinched = [(0, 0), (35, 0), (35, 200), (17, 220), (35, 240), (35, 460), (0, 460)]
    w2, at2 = g.min_width(pinched, step=1.0)
    assert w2 == pytest.approx(17, abs=0.6)
    assert at2 is not None and 200 <= at2[1] <= 240


def test_hull_and_oriented_box():
    pts = [(0, 0), (10, 0), (10, 5), (0, 5), (5, 2)]
    hull = g.convex_hull(pts)
    assert len(hull) == 4
    c, s = math.cos(math.radians(30)), math.sin(math.radians(30))
    rot = [(x * c - y * s, x * s + y * c) for x, y in g.rect(0, 0, 40, 10)]
    L, W, ang = g.oriented_box(rot)
    assert L == pytest.approx(40, abs=1e-6) and W == pytest.approx(10, abs=1e-6)


def test_split_network_grid_and_t_junction():
    lines = [[(0, 0), (100, 0)], [(0, 50), (100, 50)], [(50, -10), (50, 60)], [(100, 0), (100, 49.6)],
             [(25, 50), (25, 0.3)]]       # stops 0.3 m short of the bottom street: still a T-junction
    nodes, edges = g.split_network(lines, snap=0.5)
    deg = g.degrees(len(nodes), edges)
    assert sum(1 for d in deg if d >= 3) == 4   # (50,0), (50,50), (25,0) and (25,50)
    assert len(nodes) == 10                     # (100,49.6) snapped onto (100,50)
    dist = g.dijkstra(len(nodes), edges, {0: 0.0})
    far = max(d for d in dist if d < float("inf"))
    assert far == pytest.approx(150)            # (0,0) -> (100,50) or the spur ends


def test_components_and_spearman():
    assert g.components(4, [(0, 1), (2, 3)]) == [[0, 1], [2, 3]]
    assert g.spearman([1, 2, 3, 4], [10, 8, 6, 4]) == pytest.approx(-1)
    assert g.spearman([1, 2, 3], [5, 5, 5]) == 0
