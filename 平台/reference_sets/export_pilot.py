"""Export blank review packets. Does not create or import any human label."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import benchmark


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reviewer", default="")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    packet = benchmark.packet("agent-reference-v1", args.reviewer, "pilot")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as out:
        json.dump(packet, out, ensure_ascii=False, indent=2)
    print("Exported %d blank samples to %s" % (len(packet["samples"]), args.output))


if __name__ == "__main__":
    main()
