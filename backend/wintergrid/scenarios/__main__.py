"""Generate or validate a versioned synthetic WinterGrid JSON dataset."""

import argparse
import sys
from pathlib import Path

from .generator import generate
from .schema import Preset, Scenario, ScenarioConfig


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    generate_parser = commands.add_parser("generate", help="generate a synthetic dataset")
    generate_parser.add_argument(
        "--preset", type=Preset, choices=list(Preset), default=Preset.SMALL
    )
    generate_parser.add_argument("--seed", type=int, required=True)
    generate_parser.add_argument("--config", type=Path, help="JSON configuration overrides")
    generate_parser.add_argument("--output", type=Path, help="destination file (default: stdout)")
    validate_parser = commands.add_parser("validate", help="validate an existing JSON dataset")
    validate_parser.add_argument("path", type=Path)
    args = parser.parse_args()

    try:
        if args.command == "generate":
            config = (
                ScenarioConfig.model_validate_json(args.config.read_bytes())
                if args.config
                else None
            )
            scenario = generate(args.preset, args.seed, config)
            payload = (scenario.model_dump_json(indent=2) + "\n").encode("utf-8")
            if args.output:
                args.output.write_bytes(payload)
            else:
                sys.stdout.buffer.write(payload)
        else:
            scenario = Scenario.model_validate_json(args.path.read_bytes())
            metadata = scenario.metadata
            print(
                f"Valid {metadata.classification} scenario {metadata.preset}, "
                f"seed {metadata.seed}, "
                f"{len(scenario.shelters)} shelters, {len(scenario.events)} events."
            )
    except (OSError, ValueError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
