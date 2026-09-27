"""The flight model.

Kinematic, not force-driven: heading is commanded. Two mechanics carry the whole game.

Speed-coupled turn rate peaking at CORNER SPEED, so there is an optimum to discover rather
than a floor to sit on. And ENERGY BLEED: turning costs speed, so a bot that hauls its nose
around to get guns on target arrives slow, and slow cannot disengage. That trade replaced the
original assignment's turn-or-shoot constraint.
"""

from . import geom
from .classes import ENGINE_FLOOR, TAIL_FLOOR, WING_CAP, PlaneClass


def damaged(cls: PlaneClass, tail_hits: int, engine_hits: int, wing_hits: int) -> PlaneClass:
    """The class as this airframe actually flies it, after hits to each system.

    Each hit costs a fixed per-class fraction, stacking linearly to a floor so a shot-up plane
    still flies. Wings go first because engine damage shrinks the band ABOVE stall speed rather
    than top speed itself: that way no combination of hits can push top speed below stall.
    """
    tail = max(TAIL_FLOOR, 1.0 - cls.tail_hit * tail_hits)
    engine = max(ENGINE_FLOOR, 1.0 - cls.engine_hit * engine_hits)
    wing = min(WING_CAP, 1.0 + cls.wing_hit * wing_hits)
    stall = cls.stall_speed * wing
    return cls._replace(
        turn_at_stall=cls.turn_at_stall * tail,
        turn_at_corner=cls.turn_at_corner * tail,
        turn_at_max=cls.turn_at_max * tail,
        max_speed=stall + (cls.max_speed - stall) * engine,
        accel=cls.accel * engine,
        stall_speed=stall,
        corner_speed=cls.corner_speed * wing,
    )


def turn_rate_deg(cls: PlaneClass, speed: float) -> float:
    """Degrees per tick available at this speed. Piecewise linear through three points."""
    if speed <= cls.corner_speed:
        lo, hi = cls.stall_speed, cls.corner_speed
        a, b = cls.turn_at_stall, cls.turn_at_corner
    else:
        lo, hi = cls.corner_speed, cls.max_speed
        a, b = cls.turn_at_corner, cls.turn_at_max
    span = hi - lo
    t = 0.0 if span <= 0.0 else min(max((speed - lo) / span, 0.0), 1.0)
    return a + (b - a) * t


def step(
    cls: PlaneClass,
    x: float,
    y: float,
    heading_deg: float,
    speed: float,
    throttle: float,
    steer: float,
    arena: tuple[float, float],
) -> tuple[float, float, float, float]:
    """Advance one plane one tick. Returns (x, y, heading_deg, speed).

    `cls` is the class as damaged -- see `damaged` -- so hits reach the flight model here.
    """
    w, h = arena

    # Step 1 - turn. Rate depends on the speed we came in with.
    rate = turn_rate_deg(cls, speed)
    turned = rate * max(min(steer, 1.0), -1.0)
    heading_deg = geom.normalize_deg(heading_deg + turned)

    # Step 2 - thrust toward the commanded setting. Throttle is a lever position, so the
    # target it implies is a ceiling the plane approaches, not a speed it is granted.
    ceiling = cls.stall_speed + max(min(throttle, 1.0), 0.0) * (cls.max_speed - cls.stall_speed)
    if speed < ceiling:
        speed = min(speed + cls.accel, ceiling)
    elif speed > ceiling:
        speed = max(speed - cls.decel, ceiling)

    # Step 3 - energy bleed. Proportional to how hard we actually turned, which is why a
    # gentle turn is cheaper than a hard one and why continuous steer matters.
    speed -= cls.turn_bleed * abs(turned)

    # Step 4 - stall floor. The plane does not fall; it simply cannot go slower.
    speed = max(speed, cls.stall_speed)

    # Step 5 - translate, wrapping the torus.
    x = (x + geom.cos_deg(heading_deg) * speed) % w
    y = (y + geom.sin_deg(heading_deg) * speed) % h
    return x, y, heading_deg, speed
