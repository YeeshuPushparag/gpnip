"""Run the whole simulation and write the dataset.

    python -m simulation.run --transactions 5000 --seed 42 --out data

The world (customers, cards, merchants, terminals) is created on the first run
and reused afterwards; each run adds one batch of new transactions.
"""
import argparse
from datetime import datetime, timezone
from pathlib import Path

from simulation.driver.config import RunConfig
from simulation.driver.pipeline import run_pipeline
from simulation.driver.world import WorldConfig, load_or_create_world
from simulation.driver.writer import write_run


def _timestamp(text: str) -> datetime:
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))

    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)

    return value


def build_parser() -> argparse.ArgumentParser:
    run = RunConfig()
    world = WorldConfig()

    parser = argparse.ArgumentParser(
        prog="python -m simulation.run",
        description="Simulate one batch of payments and write the dataset.",
    )
    parser.add_argument("--out", default="data", help="output folder")
    parser.add_argument("--transactions", type=int, default=run.transactions)
    parser.add_argument("--seed", type=int, default=run.seed,
                        help="seed for this batch's transactions")
    parser.add_argument("--batch", type=int, default=run.batch,
                        help="batch number (use a new one for each run)")
    parser.add_argument("--as-of", type=_timestamp, default=run.as_of,
                        help="end of the 90-day transaction window (ISO time)")
    parser.add_argument("--fraud-rate", type=float, default=run.fraud_rate)

    parser.add_argument("--world-dir", default=None,
                        help="world folder (default: <out>/world)")
    parser.add_argument("--world-seed", type=int, default=world.world_seed)
    parser.add_argument("--customers", type=int, default=world.customers)
    parser.add_argument("--cards", type=int, default=world.cards)
    parser.add_argument("--merchants", type=int, default=world.merchants)
    parser.add_argument("--regenerate-world", action="store_true",
                        help="replace the saved world with a new one")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    out = Path(args.out)
    world_dir = Path(args.world_dir) if args.world_dir else out / "world"

    try:
        world_config = WorldConfig(
            world_seed=args.world_seed, customers=args.customers,
            cards=args.cards, merchants=args.merchants,
        )
        config = RunConfig(
            transactions=args.transactions, seed=args.seed,
            batch=args.batch, as_of=args.as_of, fraud_rate=args.fraud_rate,
        )

        batch_dir = out / f"batch-{config.batch:03d}"

        if batch_dir.exists():
            raise ValueError(
                f"{batch_dir} already exists. Use a new --batch number "
                "(or delete it) so batches never overwrite each other."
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

        result = run_pipeline(world, config)
        summary = write_run(result, config, out)
    except ValueError as error:
        print(f"error: {error}")
        return 1

    counts = summary["validation"]
    auth = summary["authentication"]

    print(f"Wrote {batch_dir}")
    print(f"  events: {counts['events']}  purchases: {counts['purchases']}  "
          f"linked: {counts['linked_transactions']}")
    print(f"  outcomes: {counts['purchase_outcomes']}")
    print(f"  challenge rate: {auth['challenge_rate']}  "
          f"decline rate: {auth['decline_rate']}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
