"""Inspect an existing image without installing tools or changing its user."""

from pathlib import Path
import re
import subprocess
import sys

image, destination = sys.argv[1:]
out = Path(destination)
out.mkdir(parents=True, exist_ok=True)
errors = []
(out / "status.tsv").write_text("probe\tstatus\n")


def collect(name, args, script=None):
    """Keep partial stdout and warnings even when a probe fails."""
    command = ["docker", "run", "--rm", "--network=none", "-i", "-e", "LC_ALL=C"]
    with (
        (out / name).open("wb") as stdout,
        (out / (name + ".stderr")).open("wb") as stderr,
    ):
        try:
            result = subprocess.run(
                command + args,
                input=script or b"",
                stdout=stdout,
                stderr=stderr,
                timeout=180,
                check=False,
            )
            status = result.returncode
        except subprocess.TimeoutExpired:
            status = "timeout"
    with (out / "status.tsv").open("a") as log:
        print(name, status, sep="\t", file=log)
    data = (out / name).read_text(errors="replace")
    if status or not data.strip():
        errors.append(f"{name} failed or was empty (status {status})")
    return data


drivers = collect("drivers.txt", [image, "drivers"])
devices = collect("ghostscript.txt", ["--entrypoint", "gs", image, "-h"])
collect("packages.txt", ["--entrypoint", "rpm", image, "-qa"])
shell = ["--entrypoint", "/bin/bash", image, "-s"]
table = collect(
    "probes.tsv", shell, Path(__file__).with_name("ghostscript-probes.sh").read_bytes()
)
collect(
    "paths.txt",
    shell,
    b"""
set -eu
id
[[ $EUID == 1001 ]] || exit 1
echo "PATH=$PATH"

for dir in /usr/{lib,lib64}/{cups,ghostscript-printer-app} /usr/share/{cups/model,ppd,foomatic,cups/drv,foo2*,m2300w} /var/lib/ghostscript-printer-app/ppd; do
    echo "=== $dir"
    if [[ -d $dir ]]; then
        ls -ld "$dir"
        ls -laR "$dir/"
    else
        echo absent
    fi
done
""",
)

# PAPPL v1.4.x prints an identifier followed by quoted description and device ID.
ids = set()
unexpected = []
for line in drivers.splitlines():
    match = re.fullmatch(r'(\S+) ".*" ".*"', line)
    if match:
        ids.add(match[1])
    elif line.strip():
        unexpected.append(line)
(out / "driver-ids.txt").write_text("".join(x + "\n" for x in sorted(ids)))
if unexpected:
    errors.append("Unparsed driver output. Inspect drivers.txt")
if not ids.difference({"auto", "generic"}):
    errors.append("No driver IDs beyond auto/generic. Inspect drivers.txt.stderr")
if not re.search(r"Available devices:\s+\w+", devices):
    errors.append("Ghostscript did not report its device list")
if not table.startswith("part\tprobe\tstate\tpath\n") or len(table.splitlines()) < 2:
    errors.append("Missing executable inventory")

linkage = (out / "probes.tsv.stderr").read_text(errors="replace")
missing = "=> not found" in linkage
notes = []
if missing:
    notes.append(
        "Unresolved library references in probes.tsv.stderr. Investigate before use."
    )
if "ldd unavailable" in linkage:
    notes.append("No ldd in image. Library resolution remains unknown.")

summary = [
    "## Ghostscript inventory",
    f"Observed {len(ids)} distinct application driver IDs, including any fallback IDs.",
    "A successful collection establishes visibility only. Review stderr, paths and "
    "dependencies before testing output. An unseen command may have another name or location.",
    *notes,
    *errors,
    f"```text\n{table.rstrip()}\n```",
]
(out / "summary.md").write_text("\n\n".join(summary) + "\n")
for error in errors:
    print(error, file=sys.stderr)
sys.exit(int(bool(errors)))
