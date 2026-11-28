"""Run after refreshing the firmware: ``python -m drift``.

Exit code 0: no drift. 1: drift found. 2: the check could not run.
"""

import argparse
import json
import sys
from pathlib import Path

import yaml

from drift.report import compare, describe
from drift.scan import load_exclusions, scan

REPO = Path(__file__).resolve().parent.parent
DEFAULT_FIRMWARE = REPO.parent / "MorseFlow"


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="python -m drift",
        description="Report firmware changes the virtual room may not support.",
    )
    parser.add_argument("--firmware", type=Path, default=DEFAULT_FIRMWARE,
                        help="MorseFlow repo (default: %(default)s)")
    parser.add_argument("--exclusions", type=Path, default=REPO / "exclusions.yaml")
    parser.add_argument("--supported", type=Path,
                        default=REPO / "drift" / "supported.json")
    parser.add_argument("--accept", action="store_true",
                        help="record the current firmware as supported")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    firmware = args.firmware.resolve()
    try:
        # The record must never be written into the read-only firmware repo.
        if args.supported.resolve().is_relative_to(firmware):
            raise ValueError("the record cannot be kept in the firmware repo")
        found, uncovered, problems = scan(firmware, load_exclusions(args.exclusions))
        if args.accept:
            return accept(args.supported, found, uncovered, problems)
        supported = json.loads(args.supported.read_text())
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as exc:
        print("drift check could not run: {}".format(exc), file=sys.stderr)
        return 2
    sections = compare(supported, found, uncovered, problems)
    print(describe(supported, found, sections))
    return 1 if sections else 0


def accept(path, found, uncovered, problems):
    if problems:
        print("not recorded: {}".format("; ".join(problems)), file=sys.stderr)
        return 2
    path.write_text(json.dumps(found, indent=1, sort_keys=True) + "\n")
    print("Recorded firmware {} as supported.".format((found["commit"] or "?")[:7]))
    if uncovered:
        print("Still not covered by the fakes: {}".format(", ".join(uncovered)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
