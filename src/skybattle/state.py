"""The types a bot sees and returns. This module is the API contract.

Within a major API version these types are ADDITIVE ONLY: append fields, never rename or
remove one, and give every new field a default meaning "no change".
"""

import random
from dataclasses import dataclass, field
from typing import NamedTuple

API_VERSION = 1


@dataclass(frozen=True, kw_only=True)
class Action:
    """One plane's controls for one tick.

    Composite because a real cockpit is: throttle in one hand, controls in the other hand and
    the feet, trigger under a finger, all at once.
    """

    throttle: float = 0.0
    """[0, 1] lever position. Sets thrust, NOT a target speed."""
    steer: float = 0.0
    """[-1, +1] control input. Positive steers left (counter-clockwise). Magnitude costs speed.

    Shares a sign with `Contact.bearing_deg`, so `steer = clamp(bearing_deg / k)` turns toward
    a contact with no negation.
    """
    fire: frozenset[int] = field(default_factory=frozenset)
    """Gun indices to fire this tick. Empty holds fire and costs nothing."""


class Gun(NamedTuple):
    name: str
    bearing_deg: float
    dispersion_deg: float
    """Precision, not a traverse: guns are fixed mounts, and each round scatters by a random
    amount inside this arc. Wider means less precise."""
    ammo: int
    cooldown_ticks_left: int
    muzzle_speed: float = 30.0
    """Appended, not inserted: the wire format is positional (see protocol.py), so a new field
    goes at the end. A bot needs this to compute a firing solution -- see samples/leader.py."""


class Contact(NamedTuple):
    """An enemy plane currently inside some squadron-mate's vision cone.

    Structurally distinct from OwnPlane, and the omissions are chosen. `hp` is exposed so a bot
    can prioritise a wounded target. `ammo` and `cooldown` are hidden: knowing an enemy is dry
    would make it free to approach.
    """

    id: int
    """Stable while continuously visible. A NEW id after re-acquisition, so keeping eyes on a
    target is worth more than glancing at it."""
    kind: str
    x: float
    y: float
    heading_deg: float
    speed: float
    hp: int
    bearing_deg: float
    range: float
    seen_by: tuple[int, ...]


class OwnPlane(NamedTuple):
    """A plane the bot commands. Never fogged.

    Speeds are the plane's CURRENT limits, with its hits applied -- see `tail_hits` below.
    """

    id: int
    kind: str
    x: float
    y: float
    heading_deg: float
    speed: float
    hp: int
    hp_max: int
    stall_speed: float
    corner_speed: float
    max_speed: float
    guns: tuple[Gun, ...]
    contacts: tuple[Contact, ...] = ()
    """Enemies known to the squadron, with bearing and range measured from THIS plane's nose.

    The squadron shares knowledge instantly and perfectly, so every living plane gets the same
    contact ids; only the geometry differs per reader. `Contact.seen_by` says which of my
    planes actually has eyes on it, which is what makes a scout a scout.
    """
    bubble_range: float = 0.0
    """Radius of this plane's own circular vision bubble, unioned with its cones.

    Heading-independent: anything this close is seen regardless of where the nose points.
    Appended last, after `contacts` -- see protocol.py, whose wire format treats it as its
    own key rather than assuming the tuple-valued tail stays contiguous.
    """
    tail_hits: int = 0
    engine_hits: int = 0
    wing_hits: int = 0
    """Hits this plane has taken to each system, sorted by the direction each round came from:
    from behind the tail, from ahead the engine, otherwise a wing. Their effect is already in
    `stall_speed`, `corner_speed` and `max_speed`, which report what the plane can do NOW;
    a tail hit also costs turn rate, which has no field here.
    """


class HitByBullet(NamedTuple):
    plane_id: int
    from_squadron: int
    damage: int


class BulletHit(NamedTuple):
    plane_id: int
    gun: int
    target_id: int
    damage: int


class PlaneDestroyed(NamedTuple):
    plane_id: int
    by: int | None


class ContactLost(NamedTuple):
    contact_id: int


class ActionRejected(NamedTuple):
    plane_id: int
    reason: str


class Cloud(NamedTuple):
    """A circle that blocks sight -- cones and bubbles alike -- but never bullets.

    Clouds are big and white, so every pilot sees every cloud: they are in every view in full.
    """

    x: float
    y: float
    radius: float


class View(NamedTuple):
    """Everything one squadron knows at the start of one tick."""

    tick: int
    arena: tuple[float, float]
    planes: tuple[OwnPlane, ...]
    events: tuple[object, ...]
    rng: random.Random | None = None
    clouds: tuple[Cloud, ...] = ()
    """Fixed for the whole round. See vision.blocked for exactly what a cloud hides."""
