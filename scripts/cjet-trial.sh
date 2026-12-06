#!/usr/bin/env bash
# Run on the Linux fork runner after the unchanged inventory and Fuji control.
set -euo pipefail

legacy=$1
database=$2
out=inventory/cjet-trial
mkdir -p "$out"
work=$(mktemp -d)
name="cjet-trial-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
trap 'docker rm -f "$name" >/dev/null 2>&1 || true; rm -rf "$work"' EXIT

git -C "$legacy" rev-parse HEAD > "$out/legacy-revision"
git -C "$database" rev-parse HEAD > "$out/database-revision"
dpkg-query -W foomatic-db-engine > "$out/generator-version"
cp inventory/image-id "$out/base-image-id"

# Supply the declaration added by Debian's implicit.patch to the preserved source.
# Static linking lets the trial run the host-built converter on the Fedora image.
cp -R "$legacy/cjet" "$work/src"
make -C "$work/src" -j2 'CFLAGS=-O2 -Wall -include string.h' LDFLAGS=-static
mkdir "$work/image"
install -m755 "$work/src/cjet" "$work/image/cjet.real"
FOOMATICDB="$database" foomatic-ppdfile -p Canon-LBP-8A1 -d cjet > "$work/image/Canon-LBP-8A1-cjet.ppd"
grep -Eq '^\*NickName:.*LBP-8A1.*[Cc][Jj][Ee][Tt]' "$work/image/Canon-LBP-8A1-cjet.ppd"
cp "$work/image/Canon-LBP-8A1-cjet.ppd" "$out/"

# Capture the exact output of the converter selected by Foomatic on this single job.
cat > "$work/image/cjet" <<'WRAPPER'
#!/bin/sh
set -eu
trace=/tmp/canon-trace/converter
mkdir "$trace"
printf '%s\n' "$@" > "$trace/args.txt"
cat > "$trace/input.pcl"
/usr/libexec/cjet-trial/cjet.real "$@" < "$trace/input.pcl" > "$trace/output.capsl"
cat "$trace/output.capsl"
WRAPPER
chmod 755 "$work/image/cjet"
base=$(cat "$out/base-image-id")
docker tag "$base" cjet-trial-base:local
docker build --network none --iidfile "$out/trial-image-id" -f - "$work/image" <<'DOCKER'
FROM cjet-trial-base:local
COPY cjet.real /usr/libexec/cjet-trial/cjet.real
COPY cjet /usr/bin/cjet
COPY Canon-LBP-8A1-cjet.ppd /usr/share/ppd/cjet-trial/
DOCKER
image=$(cat "$out/trial-image-id")
docker run --rm --network none --entrypoint /usr/libexec/cjet-trial/cjet.real -i "$image" \
    < "$work/src/samples/roman8s.pcl" > "$out/roman8s.capsl"
# Reference from the Debian source build on the same bundled PCL sample.
echo "9090036777f85d0ed19f869a938f148125fa58622ffc42d22ccebd3f60ee1b4d  $out/roman8s.capsl" | sha256sum -c -

docker run --rm --network none "$image" drivers > "$out/drivers.txt"
# Use the advertised ID. A similarly named model or the alternative lbp8 route
# cannot establish that this specific converter ran.
awk 'tolower($1) ~ /^canon--lbp-*8-*a-*1--/ && tolower($1) ~ /(^|[^[:alnum:]])cjet([^[:alnum:]]|$)/ {print $1}' \
    "$out/drivers.txt" > "$out/ids.txt"
mapfile -t drivers < "$out/ids.txt"
if (( ${#drivers[@]} != 1 )); then
    echo "Expected one Canon LBP-8A1 cjet route, found ${#drivers[@]}. Inspect drivers.txt." >&2
    exit 1
fi
status=0
docker run --name "$name" --network none -i -e LC_ALL=C --entrypoint python3 "$image" \
    -u - --canon-driver "${drivers[0]}" < scripts/trace-fuji.py 2>&1 | tee "$out/job.log" || status=$?
docker cp "$name:/tmp/canon-trace" "$out/trace"
if (( status != 0 )); then exit "$status"; fi
grep -F 'Using PPD /usr/share/ppd/cjet-trial/Canon-LBP-8A1-cjet.ppd' "$out/trace/server.log"
python3 - "$out/trace" <<'PY'
from pathlib import Path
import hashlib
import sys

trace = Path(sys.argv[1])
converted = (trace / "converter/output.capsl").read_bytes()
received = (trace / "job.prn").read_bytes()
if not (trace / "converter/input.pcl").stat().st_size:
    raise SystemExit("cjet received empty input from the Foomatic pipeline")
if not converted.startswith(b"\x1b;\x1b<") or len(converted) <= 4:
    raise SystemExit("Missing or truncated cjet CaPSL stream")
if converted not in received:
    raise SystemExit("Loopback capture does not contain the converter output")
print(f"Confirmed {len(converted)} bytes from cjet in the {len(received)}-byte loopback job.")
print(f"Converter SHA-256: {hashlib.sha256(converted).hexdigest()}")
PY
