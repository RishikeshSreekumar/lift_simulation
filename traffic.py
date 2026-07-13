"""
Traffic profiles = the real-life situations the building faces.

Each profile is an origin-destination sampler: given the RNG and Config it
returns one (origin, destination) pair. The mix of those pairs is what creates
unequal demand per floor -- and, in a junction building, what decides how hard
the sky-lobby gets hit.

Each Scenario also carries a `case` (the situation) and an `example` (a
concrete walk-through) so the runs are self-documenting.
"""

from dataclasses import dataclass
from typing import Callable

GROUND = 0


def _upper(rng, cfg):
    return rng.randint(1, cfg.num_floors - 1)


# ---- samplers --------------------------------------------------------------
def uppeak(rng, cfg):
    """Morning: ~85% start at the ground lobby going up; a little interfloor."""
    if rng.random() < 0.85:
        return GROUND, _upper(rng, cfg)
    return _upper(rng, cfg), _upper(rng, cfg)


def downpeak(rng, cfg):
    """Evening: ~85% leave upper floors for the ground."""
    if rng.random() < 0.85:
        return _upper(rng, cfg), GROUND
    return _upper(rng, cfg), _upper(rng, cfg)


def interfloor(rng, cfg):
    """Mid-day: arbitrary floor-to-floor movement, no dominant floor."""
    return rng.randint(0, cfg.num_floors - 1), rng.randint(0, cfg.num_floors - 1)


def lunch(rng, cfg):
    """Two-way ground<->upper plus cross-zone trips that must transfer."""
    r = rng.random()
    if r < 0.4:
        return GROUND, _upper(rng, cfg)        # down to lobby / out
    if r < 0.8:
        return _upper(rng, cfg), GROUND        # back up
    return _upper(rng, cfg), _upper(rng, cfg)  # desk to desk (may cross zone)


@dataclass
class Scenario:
    name: str
    case: str
    example: str
    sampler: Callable


ALL = [
    Scenario(
        "Up-peak (9am)",
        "Morning arrival surge: the whole workforce enters at the ground "
        "lobby and rides up.",
        "09:00. ~Everyone boards at floor 0. Low-zone riders take a local "
        "lift straight up; high-zone riders ride the express to the sky "
        "lobby, then transfer to a local. The sky lobby is batch-fed a "
        "carful at a time -- the burst the junction design is most stressed "
        "by.",
        uppeak,
    ),
    Scenario(
        "Down-peak (5pm)",
        "Evening exodus: upper floors empty toward the ground all at once.",
        "17:30. High-zone riders take a local down to the sky lobby, queue "
        "there for the express, and ride to floor 0. Two queues in series, "
        "and the sky-lobby queue is fed in lumps as each local unloads.",
        downpeak,
    ),
    Scenario(
        "Inter-floor (midday)",
        "Quiet point-to-point movement with no dominant floor.",
        "15:00. Meetings, print rooms, coffee. Many trips stay inside one "
        "zone (no transfer); the cross-zone ones route through the junction.",
        interfloor,
    ),
    Scenario(
        "Lunch (two-way + cross-zone)",
        "Heavy two-way ground<->upper flow with extra desk-to-desk trips "
        "that cross zones.",
        "12:30. Ground<->upper in both directions, plus a slice of "
        "low-zone<->high-zone trips that each need a transfer at the sky "
        "lobby -- the case that generates the most transfers per trip.",
        lunch,
    ),
]
