#!/usr/bin/env bash
# Run after building the unchanged PR image on the fork Linux runner.
set -euo pipefail
legacy=$1
database=$2
out="$PWD/inventory/pagepro-trial"
mkdir -p "$out"
image=$(cat inventory/image-id)
name="pagepro-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
work=$(mktemp -d)
trap 'docker rm -f "$name" >/dev/null 2>&1 || true; rm -rf "$work"' EXIT
cp inventory/image-id inventory/revisions.txt "$out/"
git -C "$legacy" rev-parse HEAD > "$out/legacy-revision"
git -C "$database" rev-parse HEAD > "$out/database-revision"

model_ids() {
    awk '{
        split(tolower($1), part, "--")
        gsub(/[-_]/, "", part[1])
        gsub(/[-_]/, "", part[2])
        # The KONICA MINOLTA PPD uses PP1350W in its IEEE 1284 model field.
        if ((part[1] ~ /^(konicaminolta|minolta)$/ && part[2] == "pagepro1350w") ||
            (part[1] == "konicaminolta" && part[2] == "pp1350w")) print $1
    }' "$1" | sort -u
}
model_ids inventory/drivers.txt > "$out/baseline-ids.txt"
awk -F '\t' '$1 == "min12xxw" && $2 == "min12xxw"' inventory/probes.tsv > "$out/baseline-probe.tsv"
test -s "$out/baseline-probe.tsv"
wc -l "$out/baseline-ids.txt"

# Remove only the duplicate declaration in a temporary source copy. Regenerate
# before installing, as Rockcraft does, so the check exercises Makefile.am.
cp -R "$legacy/min12xxw" "$work/src"
(
    cd "$work/src"
    grep -Fx 'dist_man_MANS = min12xxw.1' Makefile.am
    test "$(grep -Fxc 'man_MANS = min12xxw.1' Makefile.am)" = 1
    sed -i '/^man_MANS = min12xxw\.1$/d' Makefile.am
    autoreconf --install
    ./configure --prefix=/usr LDFLAGS=-static
    make -j2
    make install DESTDIR="$work/stage"
    cmp min12xxw.1 "$work/stage/usr/share/man/man1/min12xxw.1"
) 2>&1 | tee "$out/build.log"
real="$work/stage/usr/bin/min12xxw"
test -x "$real"
# Reuse the 512x512 patterned-page reference from the Debian/preserved comparison.
python3 -c 'import sys; sys.stdout.buffer.write(b"P4\n512 512\n" + bytes(range(64)) * 512)' |
    "$real" -m 1350W -r 600 -n -f a4 > "$out/reference.prn"
echo "72b2ecd56e850bc04ca867522b06e879f7e5444ad90a49bbb78e6be225866e0b  $out/reference.prn" | sha256sum -c -

cat > "$work/min12xxw" <<'WRAPPER'
#!/bin/sh
set -eu
trace=/tmp/pagepro-trace/converter
mkdir "$trace"
printf '%s\n' "$@" > "$trace/args.txt"
cat > "$trace/input.pbm"
/usr/bin/min12xxw.real "$@" < "$trace/input.pbm" > "$trace/output.prn"
cat "$trace/output.prn"
WRAPPER
chmod 755 "$work/min12xxw"
converter=(-v "$work/min12xxw:/usr/bin/min12xxw:ro" -v "$real:/usr/bin/min12xxw.real:ro")

# Each alias gets its own PPD and fresh container to avoid ambiguity when
# PAPPL normalizes model IDs. Both use the original image and application user.
for model in Minolta-PagePro_1350W KONICA_MINOLTA-PagePro_1350W; do
    dir="$out/$model"
    mkdir "$dir"
    ppd="$model-min12xxw.ppd"
    FOOMATICDB="$database" foomatic-ppdfile -p "$model" -d min12xxw > "$dir/$ppd"
    chmod 444 "$dir/$ppd"
    mount_ppd=(-v "$dir/$ppd:/usr/share/ppd/$ppd:ro")
    docker run --rm --network none -e LC_ALL=C "${mount_ppd[@]}" "${converter[@]}" "$image" drivers > "$dir/drivers.txt"
    model_ids "$dir/drivers.txt" | awk 'tolower($0) ~ /min-*12-*xxw/' > "$dir/ids.txt"
    mapfile -t ids < "$dir/ids.txt"
    if (( ${#ids[@]} != 1 )); then
        echo "Expected one min12xxw route for $model, found ${#ids[@]}." >&2
        exit 1
    fi
    status=0
    docker run --name "$name" --network none -i -e LC_ALL=C "${mount_ppd[@]}" "${converter[@]}" \
        --entrypoint python3 "$image" -u - --pagepro-driver "${ids[0]}" \
        < scripts/trace-fuji.py 2>&1 | tee "$dir/job.log" || status=$?
    docker cp "$name:/tmp/pagepro-trace" "$dir/trace"
    docker rm "$name"
    if (( status != 0 )); then exit "$status"; fi
    grep -F "Using PPD /usr/share/ppd/$ppd:" "$dir/trace/server.log"
    python3 scripts/check-pagepro-output.py "$dir/trace" | tee "$dir/result.txt"
done

# With just the same PPD mounted, the converter should be unavailable. Run
# the generated filter chain on the successful job's PDF as a negative control.
docker run --rm --network none "${mount_ppd[@]}" \
    -v "$dir/trace/input.pdf:/tmp/pagepro-input.pdf:ro" \
    -e "PPD=/usr/share/ppd/$ppd" -e LC_ALL=C --entrypoint /bin/sh "$image" \
    -c 'if command -v min12xxw; then exit 42; fi
        exec /usr/lib/cups/filter/foomatic-rip 1 tester PagePro 1 "" /tmp/pagepro-input.pdf' \
    > "$out/control-output.prn" 2> "$out/control.log" && status=0 || status=$?
if (( status == 0 || status == 42 )) || [[ -s "$out/control-output.prn" ]]; then
    echo "Unexpected PPD-only control result (status $status). Inspect control.log." >&2
    exit 1
fi
grep -Ei 'min12xxw.*(not found|no such file|command not found)|command not found.*min12xxw' "$out/control.log"
