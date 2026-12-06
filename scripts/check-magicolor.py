"""Check registered magicolor queues and the output of each isolated trial."""
import hashlib
import re
from pathlib import Path
import sys


def routes(path):
    expected = {(make, n) for make in ("minolta", "konicaminolta") for n in ("2300", "2400")}
    found = {}
    for line in path.read_text().splitlines():
        driver = line.split(maxsplit=1)[0]
        fields = [s.replace("-", "").replace("_", "") for s in driver.lower().split("--")]
        if len(fields) < 3:
            continue
        for make, n in expected:
            if fields[:2] == [make, f"magicolor{n}w"] and fields[2].startswith(f"m{n}w"):
                found.setdefault((make, n), set()).add(driver)
    for make, n in sorted(expected):
        ids = found.get((make, n), set())
        if len(ids) != 1:
            raise ValueError(f"Expected one {make} magicolor {n}W route, found {sorted(ids)}")
        print(make, n, ids.pop(), sep="\t")


def check_raster(path, count):
    data = path.read_bytes()
    header = re.compile(rb"P4\s+(?:#[^\n]*\n\s*)*(\d+)\s+(\d+)(?:\r\n|\s)")
    offset = 0
    marked = False
    for _ in range(count):
        match = header.match(data, offset)
        if not match:
            raise ValueError("Missing PBM plane")
        width, height = map(int, match.groups())
        end = match.end() + ((width + 7) // 8) * height
        if not width or not height or end > len(data):
            raise ValueError("Incomplete PBM plane")
        marked |= any(memoryview(data)[match.end():end])
        offset = end
    if offset != len(data) or not marked:
        raise ValueError("Unexpected or blank raster")


def job(directory, n, mode, raster):
    args = (directory / "encoder/args").read_text().splitlines()
    if args[0] != f"m{n}w":
        raise ValueError(f"Unexpected encoder {args[0]}")
    plane_count = {"1": 1, "2": 4}[args[args.index("-c") + 1]]
    check_raster(Path(raster), plane_count)
    log = (directory / "wrapper.log").read_text()
    if "/usr/share/m2300w/0.51/psfiles/" not in log:
        raise ValueError("No staged profile path in wrapper log")
    if mode == "queue":
        server = (directory / "trace/server.log").read_text()
        ppd = f"Using PPD /usr/share/ppd/magicolor/Minolta-m{n}w.ppd"
        if ppd not in server:
            raise ValueError("Selected queue PPD missing from server log")
        capture = directory / "trace/job.prn"
    else:
        code, device = {"Gray": ("1", "pbmraw"), "Color": ("2", "pksmraw")}[mode]
        if ("-c", code) not in zip(args, args[1:]) or f"-sDEVICE={device}" not in log:
            raise ValueError(f"Wrong encoder or Ghostscript mode for {mode}")
        capture = directory / "job.prn"
    stream = (directory / "encoder/output.prn").read_bytes()
    prefix = bytes.fromhex({"2300": "1b40000200bf8210", "2400": "1b40000200bf8510"}[n])
    if not stream.startswith(prefix) or len(stream) < 32 or stream[-8:-6] != b"\x1bA":
        raise ValueError("Missing model-specific job envelope")
    if stream != capture.read_bytes():
        raise ValueError("Captured bytes differ from encoder output")
    print(f"{n}W {mode}: {len(stream)} verified bytes, SHA-256 {hashlib.sha256(stream).hexdigest()}")


if __name__ == "__main__":
    if sys.argv[1] == "routes":
        routes(Path(sys.argv[2]))
    elif sys.argv[1] == "job":
        job(Path(sys.argv[2]), *sys.argv[3:])
    else:
        raise SystemExit("Expected routes or job")
