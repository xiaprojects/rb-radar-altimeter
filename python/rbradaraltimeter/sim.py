"""Scripted flight profiles, for the sim source, the tests and bench audio.

A profile is a list of points (t, h, gs, roll, pitch): seconds, ft above the
ground (None for a dropout), kt, degrees. `sample_profile` turns the points into
samples at a rate, with optional noise. Pure: the noise comes from a seeded
random.Random.
"""

from __future__ import annotations

import random

__all__ = ["PROFILES", "profile", "sample_profile", "segment"]

FPM = 1 / 60.0   # ft/s per fpm


def segment(pts: list, duration: float, h_to: float | None, gs: float = 65,
            roll: float = 0, pitch: float = 0) -> list:
    """Append a straight segment to pts: from the last point to h_to in duration."""
    t0 = pts[-1][0] if pts else 0.0
    pts.append((t0 + duration, h_to, gs, roll, pitch))
    return pts


def _descent(pts, h_to, fpm, gs=65):
    h0 = pts[-1][1]
    return segment(pts, (h0 - h_to) / (fpm * FPM), h_to, gs)


def approach(fpm: float = 500, flare_s: float = 0) -> list:
    pts = [(0.0, 600.0, 70, 0, -3)]
    segment(pts, 5, 600, 70)
    _descent(pts, 8 if flare_s else 0, fpm)
    if flare_s:
        # Level at 8-12 ft, then touch down.
        for i in range(int(flare_s)):
            segment(pts, 1, 12 if i % 2 == 0 else 8, 60)
        segment(pts, 2, 0, 50)
    segment(pts, 5, 0, 25)    # roll-out
    segment(pts, 10, 0, 10)   # taxi
    return pts


def go_around() -> list:
    pts = [(0.0, 600.0, 70, 0, 0)]
    segment(pts, 5, 600)
    _descent(pts, 25, 500)                       # "thirty" called, then
    segment(pts, 30, 400, 70)                    # go around: climb to 400 ft
    segment(pts, 10, 400, 70)
    _descent(pts, 0, 500)
    segment(pts, 5, 0, 25)
    segment(pts, 10, 0, 10)
    return pts


def touch_and_go(circuits: int = 2) -> list:
    pts = [(0.0, 600.0, 70, 0, 0)]
    segment(pts, 5, 600)
    for _ in range(circuits):
        _descent(pts, 0, 500)
        segment(pts, 4, 0, 50)                   # on the runway, fast
        segment(pts, 60, 1000, 70)               # climb out
        segment(pts, 60, 1000, 90)               # downwind
        _descent(pts, 600, 500)
    _descent(pts, 0, 500)
    segment(pts, 5, 0, 25)
    segment(pts, 10, 0, 10)
    return pts


def low_pass() -> list:
    pts = [(0.0, 600.0, 70, 0, 0)]
    segment(pts, 5, 600)
    _descent(pts, 60, 500)
    segment(pts, 20, 60)                         # level at 60 ft
    segment(pts, 30, 600)                        # climb away
    return pts


def takeoff() -> list:
    pts = [(0.0, 0.0, 0, 0, 0)]
    segment(pts, 20, 0, 10)                      # taxi
    segment(pts, 10, 0, 55)                      # take-off run
    segment(pts, 120, 1500, 70, 0, 8)
    return pts


def jitter_at(level: float = 40, amp: float = 3) -> list:
    pts = [(0.0, 600.0, 70, 0, 0)]
    segment(pts, 5, 600)
    _descent(pts, level, 500)
    for i in range(20):
        segment(pts, 0.5, level + (amp if i % 2 == 0 else -amp))
    return pts


def dropout() -> list:
    pts = [(0.0, 600.0, 70, 0, 0)]
    segment(pts, 5, 600)
    _descent(pts, 25, 500)
    segment(pts, 1.2, None)                      # the gap, 25 -> 15 ft unseen
    pts.append((pts[-1][0] + 1e-6, 15.0, 65, 0, 0))
    _descent(pts, 0, 500)
    segment(pts, 5, 0, 25)
    return pts


def bank_on_base() -> list:
    pts = [(0.0, 600.0, 70, 0, 0)]
    segment(pts, 5, 600)
    _descent(pts, 300, 500)
    segment(pts, 8, 280, 70, 45)                 # 45 deg on base at 300 ft: invalid
    segment(pts, 4, 280, 70, 0)
    return pts


def taxi() -> list:
    pts = [(0.0, 2.0, 12, 0, 0)]
    segment(pts, 120, 2.0, 15)
    return pts


def circuits() -> list:
    """The sim source's default: one touch-and-go, then a full stop; the source loops it."""
    return touch_and_go(1)


PROFILES = {
    "approach": lambda: approach(500),
    "fast": lambda: approach(1200),
    "flare": lambda: approach(500, flare_s=4),
    "goaround": go_around,
    "touchandgo": touch_and_go,
    "lowpass": low_pass,
    "takeoff": takeoff,
    "jitter": jitter_at,
    "dropout": dropout,
    "bank": bank_on_base,
    "taxi": taxi,
    "circuits": circuits,
}


def profile(name: str) -> list:
    return PROFILES[name]()


def at(pts: list, t: float) -> tuple:
    """(h, gs, roll, pitch) at time t, linear between points; h None in a gap
    (between two points of which either has h None)."""
    if t <= pts[0][0]:
        return pts[0][1:]
    for (t0, h0, g0, r0, p0), (t1, h1, g1, r1, p1) in zip(pts, pts[1:]):
        if t0 <= t <= t1:
            if h0 is None or h1 is None:
                return (None, g1, r1, p1)
            f = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
            return (h0 + f * (h1 - h0), g0 + f * (g1 - g0), r0 + f * (r1 - r0), p0 + f * (p1 - p0))
    return pts[-1][1:]


def duration(pts: list) -> float:
    return pts[-1][0]


def sample_profile(pts: list, rate_hz: float = 20, noise_ft: float = 0.0, seed: int = 1):
    """[(t, h, gs, roll, pitch)] at rate_hz over the whole profile."""
    rnd = random.Random(seed)
    out = []
    n = int(duration(pts) * rate_hz) + 1
    for i in range(n):
        t = i / rate_hz
        h, gs, roll, pitch = at(pts, t)
        if h is not None and noise_ft:
            h += rnd.uniform(-noise_ft, noise_ft)
        out.append((t, h, gs, roll, pitch))
    return out
