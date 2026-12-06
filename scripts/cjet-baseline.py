"""Summarize the LBP-8A1 registration and cjet probe in a collected #32 inventory."""

import csv
from pathlib import Path
import re
import sys

MODEL = re.compile(r"(?<![a-z0-9])lbp[ _-]*8[ _-]*a[ _-]*1(?![a-z0-9])", re.I)
CANON = re.compile(r"(?<![a-z0-9])canon(?![a-z0-9])", re.I)


def table(path):
    with path.open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def main(inventory, destination):
    statuses = {row["probe"]: row["status"] for row in table(inventory / "status.tsv")}
    for name in ("drivers.txt", "probes.tsv"):
        if statuses.get(name) != "0":
            raise ValueError(f"Missing or failed collection for {name}")
    image = (inventory / "image-id").read_text().strip()
    revisions = dict(line.split("=", 1) for line in (inventory / "revisions.txt").read_text().splitlines())
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("Invalid image ID")

    drivers = {}
    for line in (inventory / "drivers.txt").read_text().splitlines():
        row = re.fullmatch(r'(\S+) ".*" ".*"', line)
        if not row:
            raise ValueError(f"Unexpected driver listing: {line!r}")
        drivers[row[1]] = line
    if not drivers.keys() - {"auto", "generic"}:
        raise ValueError("No model inventory available")
    matches = sorted(key for key, row in drivers.items() if CANON.search(row) and MODEL.search(row))
    probes = [row for row in table(inventory / "probes.tsv")
              if row["part"] == "cjet" and row["probe"] == "cjet"]
    if not probes:
        raise ValueError("No cjet executable probe in inventory")

    destination.mkdir(parents=True, exist_ok=True)
    (destination / "driver-ids.txt").write_text("".join(key + "\n" for key in matches))
    print("## Canon LBP-8A1 baseline\n")
    print(f"PR source `{revisions['source']}` · test `{revisions['test']}` · image `{image}`\n")
    print(f"Exact model matches among {len(drivers)} distinct application IDs: {len(matches)}")
    for key in matches:
        print(f"- `{drivers[key]}`")
    for row in probes:
        print(f"- cjet executable probe: {row['state']} ({row['path']})")
    if not matches:
        print("\nNo named LBP-8A1 queue is available for the one-page baseline job.")
    else:
        print("\nUse the recorded IDs for loopback jobs. Review the filter chain for each route.")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
