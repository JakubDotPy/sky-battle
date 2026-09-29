"""Loading and validating a host's game file.

A host declares a match -- rounds, ticks, arena, players -- in a TOML file; each player
declares their own squadron composition in their own bot file, as a module-level `SQUADRON`
list. The engine never imports player code to read it: bots run as subprocesses behind the
runner shim, and that isolation is what makes a per-tick deadline enforceable at all. So
`SQUADRON` is read statically with `ast` -- which also means a host can inspect every
submission's choice without running anything.
"""

import ast
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .classes import PlaneClass, load_classes
from .state import API_VERSION
from .world import World

DEFAULT_ARENA = (2000.0, 2000.0)


@dataclass(frozen=True)
class Player:
    name: str
    bot: Path
    squadron: list[str]


@dataclass(frozen=True)
class Game:
    rounds: int
    ticks_per_round: int
    planes_per_player: int
    arena: tuple[float, float]
    seed: int
    deadline: float
    players: list[Player]
    clouds: int = World.CLOUDS
    cloud_radius: tuple[float, float] = World.CLOUD_RADIUS


def _module_assign(bot_path: Path, name: str) -> ast.expr | None:
    """The value node of a module-level `name = ...` in a bot file, None if it declares none.

    Module level only -- a nested assignment to the same name must not count -- and the FIRST
    such assignment wins, so a malformed declaration is never rescued by a later good one.
    Each caller validates the node it gets back; only the read, the parse and the scan are
    shared.
    """
    try:
        tree = ast.parse(bot_path.read_text(), filename=str(bot_path))
    except (OSError, SyntaxError) as exc:
        raise ValueError(f"{bot_path}: cannot read bot file: {exc}") from exc
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == name for t in node.targets
        ):
            return node.value
    return None


def read_squadron(bot_path: Path) -> list[str] | None:
    """Read a bot's `SQUADRON = [...]` declaration without importing it.

    Returns None if the file declares no module-level `SQUADRON` at all -- absence is a
    legitimate outcome for a caller that wants to fall back to a default (`duel`); a
    declaration that IS present but malformed is always an error, never silently ignored.
    """
    value = _module_assign(bot_path, "SQUADRON")
    if value is None:
        return None
    if isinstance(value, ast.List) and all(
        isinstance(e, ast.Constant) and isinstance(e.value, str) for e in value.elts
    ):
        return [e.value for e in value.elts]
    raise ValueError(
        f'{bot_path}: SQUADRON must be a list of string literals, e.g. SQUADRON = ["scout", "fighter"]'
    )


def read_api_version(bot_path: Path) -> int | None:
    """Read a bot's `API_VERSION = N` declaration without importing it.

    Returns None when the file declares none, which is treated as "the current version" rather
    than as an error: requiring the constant would break every bot written before it was
    checked, and Battlesnake's precedent is that a bot declares its version and old ones keep
    working until a published cut-off.
    """
    value = _module_assign(bot_path, "API_VERSION")
    if value is None:
        return None
    if isinstance(value, ast.Constant) and isinstance(value.value, int) and not isinstance(value.value, bool):
        return value.value
    raise ValueError(f"{bot_path}: API_VERSION must be an integer literal, e.g. API_VERSION = {API_VERSION}")


def check_api_version(bot_path: Path) -> None:
    """Refuse a bot written against an API version this engine does not speak.

    Declaring API_VERSION is optional: a bot that omits it is accepted, because within a
    major version the state and action types only ever gain fields.
    """
    declared = read_api_version(bot_path)
    if declared is not None and declared != API_VERSION:
        raise ValueError(
            f"{bot_path}: declares API_VERSION = {declared}, but this engine speaks "
            f"version {API_VERSION}. Within a major version the state and action types are "
            f"additive only, so a bot written for a different major needs updating."
        )


def load_game(path: str | Path) -> Game:
    """Parse and validate a game file. Every failure names the offending file."""
    path = Path(path)
    try:
        raw = tomllib.loads(path.read_text())
    except OSError as exc:
        raise ValueError(f"{path}: cannot read game file: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path}: not valid TOML: {exc}") from exc

    game = raw.get("game", {})
    rounds = game.get("rounds", 11)
    ticks_per_round = game.get("ticks_per_round", 3000)
    planes_per_player = game.get("planes_per_player", 2)
    arena_raw = game.get("arena", list(DEFAULT_ARENA))
    if len(arena_raw) != 2:
        raise ValueError(f"{path}: [game] arena must be [width, height], got {arena_raw!r}")
    arena = (float(arena_raw[0]), float(arena_raw[1]))
    seed = game.get("seed", 1)
    deadline = game.get("deadline", 0.05)
    clouds, cloud_radius = _clouds(path, game, arena)

    player_specs = raw.get("players", [])
    if not player_specs:
        raise ValueError(f"{path}: needs at least one [[players]] block")

    # Validates cone/bubble ranges against this arena, so an arena too small for the widest
    # cone is refused up front -- same check `duel` already gets via load_classes(arena=...).
    classes = load_classes(arena=arena)

    players = []
    for i, spec in enumerate(player_specs):
        name = spec.get("name")
        if not name:
            raise ValueError(f"{path}: [[players]] block {i} needs a name")
        bot_field = spec.get("bot")
        if not bot_field:
            raise ValueError(f"{path}: player {name!r} needs a bot path")
        # Relative to the GAME FILE's directory, not the process cwd, so a game file and its
        # bots move together.
        bot_path = (path.parent / bot_field).resolve()
        if not bot_path.is_file():
            raise ValueError(f"{path}: player {name!r} bot not found: {bot_path}")

        squadron = read_squadron(bot_path)
        if squadron is None:
            raise ValueError(
                f"{bot_path}: no module-level SQUADRON declaration found, e.g. "
                f'SQUADRON = ["scout", "fighter"]'
            )
        check_api_version(bot_path)
        check_squadron(bot_path, squadron, classes, planes_per_player)
        players.append(Player(name=name, bot=bot_path, squadron=squadron))

    return Game(
        rounds=rounds,
        ticks_per_round=ticks_per_round,
        planes_per_player=planes_per_player,
        arena=arena,
        seed=seed,
        deadline=deadline,
        players=players,
        clouds=clouds,
        cloud_radius=cloud_radius,
    )


def _clouds(path: Path, game: dict, arena: tuple[float, float]) -> tuple[int, tuple[float, float]]:
    """`clouds` and `cloud_radius` from [game], validated.

    The radius cap is a quarter of the shorter arena side. Every sight range is already held
    under half of it (see load_classes), so a cloud's radius plus half the longest sightline
    stays under half the arena, which is what vision.blocked needs to find the right copy of a
    cloud on the torus.
    """
    count = game.get("clouds", World.CLOUDS)
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        raise ValueError(f"{path}: [game] clouds must be a whole number >= 0, got {count!r}")
    radius_raw = game.get("cloud_radius", list(World.CLOUD_RADIUS))
    if len(radius_raw) != 2:
        raise ValueError(f"{path}: [game] cloud_radius must be [smallest, largest], got {radius_raw!r}")
    lo, hi = float(radius_raw[0]), float(radius_raw[1])
    cap = min(arena) / 4.0
    if not 0.0 < lo <= hi <= cap:
        raise ValueError(
            f"{path}: [game] cloud_radius needs 0 < smallest <= largest <= {cap:g} "
            f"(a quarter of the shorter arena side), got {radius_raw!r}"
        )
    return count, (lo, hi)


def check_squadron(
    bot_path: Path, squadron: list[str], classes: dict[str, PlaneClass], planes_per_player: int
) -> None:
    """Shared by `load_game` (hard requirement) and `duel` (only when SQUADRON is present)."""
    for kind in squadron:
        if kind not in classes:
            raise ValueError(
                f"{bot_path}: unknown plane kind {kind!r} in SQUADRON; valid kinds are {sorted(classes)}"
            )
    if len(squadron) != planes_per_player:
        raise ValueError(
            f"{bot_path}: SQUADRON has {len(squadron)} planes, expected planes_per_player={planes_per_player}"
        )
