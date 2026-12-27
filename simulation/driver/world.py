"""The simulated world: customers, cards, merchants and terminals.

The world is reference data. It is generated once, saved, and reloaded by every
later run, so repeated runs see the same cardholders and merchants and only the
transactions change. Regenerating it is always explicit.

Files, inside the world directory:

    customers.jsonl  cards.jsonl  merchants.jsonl  terminals.jsonl
    manifest.json    (the settings that built it, and the record counts)
"""
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from simulation.cards.generator import generate_cards
from simulation.customers.generator import generate_customers
from simulation.merchants.generator import generate_merchants
from simulation.merchants.terminals import generate_merchant_terminals

WORLD_FILES = ("customers", "cards", "merchants", "terminals")
MANIFEST = "manifest.json"


@dataclass(frozen=True)
class WorldConfig:
    world_seed: int = 1
    customers: int = 300
    cards: int = 450
    merchants: int = 100
    as_of: datetime = datetime(2026, 12, 1, tzinfo=timezone.utc)

    def __post_init__(self) -> None:
        for name in ("world_seed", "customers", "cards", "merchants"):
            value = getattr(self, name)

            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be an integer.")

        for name in ("customers", "cards", "merchants"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive.")

        if self.cards < self.customers:
            raise ValueError("cards cannot be fewer than customers.")

        if (
            not isinstance(self.as_of, datetime)
            or self.as_of.utcoffset() is None
        ):
            raise ValueError("as_of must be a timezone-aware datetime.")

    def to_dict(self) -> dict:
        data = asdict(self)
        data["as_of"] = self.as_of.astimezone(timezone.utc).isoformat()
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "WorldConfig":
        return cls(**{**data, "as_of": datetime.fromisoformat(data["as_of"])})


def generate_world(config: WorldConfig = WorldConfig()) -> dict[str, list]:
    """Generate the world in memory (nothing is written)."""
    customers = generate_customers(
        config.customers, seed=config.world_seed, as_of=config.as_of
    )
    cards = generate_cards(
        config.cards, customers, seed=config.world_seed + 1,
        as_of=config.as_of,
    )
    merchants = generate_merchants(
        config.merchants, seed=config.world_seed + 2, as_of=config.as_of
    )
    terminals = generate_merchant_terminals(
        merchants, seed=config.world_seed + 3
    )

    return {
        "customers": customers,
        "cards": cards,
        "merchants": merchants,
        "terminals": terminals,
    }


def _dump(path: Path, records: list[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(
                json.dumps(record, sort_keys=True, separators=(",", ":"))
            )
            handle.write("\n")


def save_world(
    world: dict[str, list], config: WorldConfig, directory
) -> None:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)

    for name in WORLD_FILES:
        _dump(directory / f"{name}.jsonl", world[name])

    manifest = {
        "config": config.to_dict(),
        "counts": {name: len(world[name]) for name in WORLD_FILES},
    }

    (directory / MANIFEST).write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def world_exists(directory) -> bool:
    return (Path(directory) / MANIFEST).is_file()


def saved_config(directory) -> WorldConfig:
    """The settings a saved world was built with."""
    text = (Path(directory) / MANIFEST).read_text(encoding="utf-8")

    try:
        return WorldConfig.from_dict(json.loads(text)["config"])
    except (KeyError, TypeError) as error:
        raise ValueError(f"The world manifest in {directory} is damaged.") from error


def load_world(directory) -> tuple[dict[str, list], dict]:
    """Load a saved world. Returns ``(world, manifest)``."""
    directory = Path(directory)

    if not world_exists(directory):
        raise ValueError(f"No world found in {directory}.")

    manifest = json.loads((directory / MANIFEST).read_text(encoding="utf-8"))
    world = {}

    for name in WORLD_FILES:
        path = directory / f"{name}.jsonl"

        if not path.is_file():
            raise ValueError(f"World file is missing: {path}")

        with open(path, encoding="utf-8") as handle:
            world[name] = [json.loads(line) for line in handle if line.strip()]

        if len(world[name]) != manifest["counts"][name]:
            raise ValueError(
                f"{name}.jsonl does not match the manifest "
                f"({len(world[name])} records, expected "
                f"{manifest['counts'][name]})."
            )

    return world, manifest


def load_or_create_world(
    directory,
    config: WorldConfig = WorldConfig(),
    regenerate: bool = False,
) -> tuple[dict[str, list], bool]:
    """
    Reuse the saved world, or create it.

    Returns ``(world, created)``. An existing world is reused as long as it was
    built with the same settings; asking for different settings without
    ``regenerate=True`` is an error, so a run never silently uses the wrong
    world.
    """
    if world_exists(directory) and not regenerate:
        world, manifest = load_world(directory)

        if manifest["config"] != config.to_dict():
            raise ValueError(
                "The saved world was built with different settings. "
                "Use the same settings, or regenerate the world "
                "(--regenerate-world) to replace it."
            )

        return world, False

    world = generate_world(config)
    save_world(world, config, directory)

    return world, True
