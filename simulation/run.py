"""Run the whole simulation and write the dataset.

    python -m simulation.run --transactions 5000 --seed 42 --out data
    python -m simulation.run --transactions 100000 --batches 10 --out data
    python -m simulation.run --transactions 100000 --batches 20 --until now --out data

The world (customers, cards, merchants, terminals) is created on the first run
and reused afterwards, whatever its size; each batch adds new transactions. The
seed follows from the batch number, so no two batches hold the same purchases.
Several batches in one command run one after another, so memory stays at one batch.

With ``--until`` the batches are one history that ends at that moment: all of them cover the
90 days before it. What happens to a payment afterwards, such as its settlement, is not known
yet, so it goes to ``waiting/<date>/`` and is delivered on its day (producers.daily).
"""
import argparse
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from simulation.driver.config import RunConfig
from simulation.driver.pipeline import run_pipeline
from simulation.driver.world import (
    WorldConfig,
    load_or_create_world,
    saved_config,
    world_exists,
)
from simulation.driver.writer import write_run

# Share of events checked against the JSON schema with --schema-check sample.
SAMPLE_RATE = 0.02

# Each extra batch covers the 90 days that follow the previous batch.
BATCH_SPAN = timedelta(days=90)

WORLD_OPTIONS = ("world_seed", "customers", "cards", "merchants")


def _timestamp(text: str) -> datetime:
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))

    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)

    return value


def _moment(text: str) -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0) if text == "now" else _timestamp(text)


def build_parser() -> argparse.ArgumentParser:
    run = RunConfig()
    world = WorldConfig()

    parser = argparse.ArgumentParser(
        prog="python -m simulation.run",
        description="Simulate payments and write the dataset.",
    )
    parser.add_argument("--out", default="data", help="output folder")
    parser.add_argument("--transactions", type=int, default=run.transactions,
                        help="transactions per batch")
    parser.add_argument("--seed", type=int, default=None,
                        help="seed of the first batch (each next batch adds 1); "
                             f"default: {run.seed} for batch 1, "
                             f"{run.seed + 1} for batch 2, ...")
    parser.add_argument("--batch", type=int, default=run.batch,
                        help="number of the first batch")
    parser.add_argument("--batches", type=int, default=1,
                        help="how many batches to run, one after another")
    window = parser.add_mutually_exclusive_group()
    window.add_argument("--as-of", type=_timestamp, default=run.as_of,
                        help="end of the first batch's 90-day purchase window "
                             "(ISO time)")
    window.add_argument("--until", type=_moment, default=None,
                        help="make a history that ends at this moment (ISO time "
                             "or 'now'): the same 90 days for every batch")
    parser.add_argument("--fraud-rate", type=float, default=run.fraud_rate)
    parser.add_argument("--schema-check", choices=("full", "sample"),
                        default="full",
                        help="check every event against the schema (default), "
                             "or a 2%% sample plus the first 50 of each type "
                             "(much faster on large runs)")

    parser.add_argument("--world-dir", default=None,
                        help="world folder (default: <out>/world)")
    for name in WORLD_OPTIONS:
        parser.add_argument(
            f"--{name.replace('_', '-')}", type=int, default=None,
            help=f"default: as in the saved world, or {getattr(world, name)} "
                 "for a new one")
    parser.add_argument("--regenerate-world", action="store_true",
                        help="replace the saved world with a new one")
    return parser


def world_settings(args, world_dir: Path) -> WorldConfig:
    """The saved world's settings, or the defaults for a new one, plus what was asked."""
    asked = {
        name: getattr(args, name) for name in WORLD_OPTIONS
        if getattr(args, name) is not None
    }
    reuse = world_exists(world_dir) and not args.regenerate_world

    return replace(saved_config(world_dir) if reuse else WorldConfig(), **asked)


def batch_configs(base: RunConfig, batches: int, span: timedelta = BATCH_SPAN) -> list[RunConfig]:
    """The settings of each batch: next batch number, next seed, next 90 days.
    A span of zero gives every batch the same 90 days."""
    if isinstance(batches, bool) or not isinstance(batches, int) or batches < 1:
        raise ValueError("batches must be a positive integer.")

    return [
        replace(
            base,
            batch=base.batch + index,
            seed=base.seed + index,
            as_of=base.as_of + span * index,
        )
        for index in range(batches)
    ]


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    out = Path(args.out)
    world_dir = Path(args.world_dir) if args.world_dir else out / "world"
    rate = 1.0 if args.schema_check == "full" else SAMPLE_RATE

    try:
        world_config = world_settings(args, world_dir)
        base = RunConfig(
            transactions=args.transactions,
            seed=RunConfig().seed + args.batch - 1 if args.seed is None else args.seed,
            batch=args.batch, as_of=args.until or args.as_of, fraud_rate=args.fraud_rate,
        )
        configs = batch_configs(base, args.batches, timedelta(0) if args.until else BATCH_SPAN)

        # Refuse before doing any work if any batch already exists.
        for config in configs:
            if (out / "runs" / f"batch-{config.batch:03d}.json").exists():
                raise ValueError(
                    f"batch {config.batch} already exists in {out}. Use a "
                    "new --batch number (or delete it) so batches never "
                    "overwrite each other."
                )

        world, created = load_or_create_world(
            world_dir, world_config, args.regenerate_world
        )
        print(
            f"World {'created' if created else 'reused'}: {world_dir} "
            f"({len(world['customers'])} customers, "
            f"{len(world['cards'])} cards, "
            f"{len(world['merchants'])} merchants)"
        )

        if args.until:
            # To continue after a break: the same moment, and --batch for the next number.
            print(f"History until {args.until.isoformat()}")

        for config in configs:
            started = time.time()
            result = run_pipeline(world, config)
            generated = time.time()
            summary = write_run(result, config, out, rate, until=args.until)
            finished = time.time()
            del result  # before the next batch begins, or two would be in memory

            counts = summary["validation"]
            auth = summary["authentication"]

            print(
                f"batch {config.batch:03d}: {counts['events']} events, "
                f"{counts['purchases']} purchases, "
                f"{counts['linked_transactions']} linked "
                f"(generate {generated - started:.1f}s, "
                f"validate+write {finished - generated:.1f}s)"
            )
            print(f"  outcomes: {counts['purchase_outcomes']}")
            print(f"  challenge rate: {auth['challenge_rate']}  "
                  f"decline rate: {auth['decline_rate']}")
    except ValueError as error:
        print(f"error: {error}")
        return 1

    print(f"Wrote {out / 'historical'}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
