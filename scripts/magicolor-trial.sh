#!/usr/bin/env bash
set -euo pipefail
legacy=$1
out="$PWD/inventory/magicolor-trial"
work=$(mktemp -d)
name="magicolor-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
trap 'docker rm -f "$name" >/dev/null 2>&1 || true; rm -rf "$work"' EXIT
mkdir -p "$out"
cp inventory/image-id inventory/revisions.txt "$out/"
git -C "$legacy" rev-parse HEAD > "$out/legacy-revision"
awk 'tolower($0) ~ /magicolor/ && $0 ~ /2[34]00/ {print}' inventory/drivers.txt > "$out/baseline-models.txt"
docker run --rm --network none --entrypoint sh "$(cat inventory/image-id)" -c '
    for cmd in m2300w m2400w m2300w-wrapper; do
        printf "%s: " "$cmd"
        command -v "$cmd" || echo "unseen on PATH"
    done' > "$out/baseline-commands.txt"

cp -R "$legacy/m2300w/m2300w-0.51" "$work/src"
(
    cd "$work/src"
    autoreconf --install
    ./configure --prefix=/usr LDFLAGS=-static
    for part in src psfiles ppd; do
        make -C "$part" -j2
        make -C "$part" INSTROOT="$work/stage" install
    done
) 2>&1 | tee "$out/build.log"

usr="$work/image/usr"
mkdir -p "$usr/bin" "$usr/libexec/magicolor" "$usr/share/ppd/magicolor"
cp -R "$work/stage/usr/share/m2300w" "$usr/share/"
cp "$work/stage/usr/bin/m2300w-wrapper" "$usr/bin/"
for n in 2300 2400; do
    model="m${n}w"
    cp "$work/stage/usr/bin/$model" "$usr/libexec/magicolor/"
    ppd="$work/stage/usr/share/cups/model/Minolta/magicolor_${n}W-$model.ppd"
    sed 's/KONICA MINOLTA/Minolta/g' "$ppd" > "$usr/share/ppd/magicolor/Minolta-$model.ppd"
    sed 's/Minolta/KONICA MINOLTA/g' "$ppd" > "$usr/share/ppd/magicolor/KONICA_MINOLTA-$model.ppd"
    # Preserve the real encoder's options and bytes for each isolated test.
    cat > "$usr/bin/$model" <<'ENCODER'
#!/bin/sh
set -eu
model=${0##*/}
trace=/tmp/encoder
mkdir "$trace"
printf '%s\n' "$model" "$@" > "$trace/args"
cat > /tmp/magicolor-input.pbm
/usr/libexec/magicolor/"$model" "$@" < /tmp/magicolor-input.pbm > "$trace/output.prn"
cat "$trace/output.prn"
ENCODER
    chmod 755 "$usr/bin/$model"
done

docker tag "$(cat inventory/image-id)" magicolor-base:local
docker build --network none -f - --iidfile "$out/trial-image-id" "$work/image" <<'DOCKER'
FROM magicolor-base:local
COPY usr/ /usr/
DOCKER
image=$(cat "$out/trial-image-id")
docker run --rm --network none "$image" drivers > "$out/drivers.txt"
python3 scripts/check-magicolor.py routes "$out/drivers.txt" > "$out/routes.tsv"

# Each run has fresh writable /tmp for wrapper diagnostics. Keep all outcomes
# so a failed color route does not hide the other model's result.
printf '%%!PS\n1 0 0 setrgbcolor 72 600 96 48 rectfill showpage\n' > "$out/page.ps"
failed=0
for n in 2300 2400; do
    for mode in Gray Color queue; do
        dir="$out/$n-$mode"
        mkdir "$dir"
        status=0
        if [[ $mode == queue ]]; then
            id=$(awk -v n="$n" '$1 == "minolta" && $2 == n {print $3}' "$out/routes.tsv")
            docker run --name "$name" --network none -i --entrypoint python3 "$image" \
                -u - --magicolor-driver "$id" < scripts/trace-fuji.py > "$dir/job.log" 2>&1 || status=$?
            docker cp "$name:/tmp/magicolor-trace" "$dir/trace" || status=1
        else
            docker run --name "$name" --network none -i --entrypoint m2300w-wrapper "$image" \
                -M "${n}W" -o "ColorMode=$mode" < "$out/page.ps" > "$dir/job.prn" 2> "$dir/job.log" || status=$?
        fi
        docker cp "$name:/tmp/m2300w.log" "$dir/wrapper.log" || status=1
        docker cp "$name:/tmp/encoder" "$dir/encoder" || status=1
        docker cp "$name:/tmp/magicolor-input.pbm" "$work/$n-$mode.pbm" || status=1
        docker rm "$name" >/dev/null
        if (( status != 0 )) || ! python3 scripts/check-magicolor.py job "$dir" "$n" "$mode" "$work/$n-$mode.pbm" | tee "$dir/result.txt"; then
            echo "Failed: $n $mode. Inspect $dir" >&2
            failed=1
        fi
    done
done
exit "$failed"
