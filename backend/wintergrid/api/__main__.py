"""Export the OpenAPI contract for frontend development."""

import argparse
import json
from pathlib import Path

from .http import app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_bytes((json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n").encode())


if __name__ == "__main__":
    main()
