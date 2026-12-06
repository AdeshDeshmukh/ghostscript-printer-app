"""Verify the 1350W option, binary PBM input and delivery of the converter stream."""

import hashlib
import re
import sys
from pathlib import Path


def check(trace):
    converter = trace / "converter"
    args = (converter / "args.txt").read_text().splitlines()
    if ("-m", "1350W") not in zip(args, args[1:]):
        raise ValueError(f"Expected the 1350W model option, got {args}")
    raster = (converter / "input.pbm").read_bytes()
    # Ghostscript may add a creator comment between the P4 magic and dimensions.
    header = re.match(rb"P4\s+(?:#[^\n]*\n\s*)*(\d+)\s+(\d+)(?:\r\n|\s)", raster)
    if not header:
        raise ValueError("Expected Ghostscript binary PBM input")
    width, height = map(int, header.groups())
    pixels = raster[header.end():]
    if not width or not height or len(pixels) != ((width + 7) // 8) * height or not any(pixels):
        raise ValueError("Expected one complete, nonblank raster page")
    stream = (converter / "output.prn").read_bytes()
    # Model 1350W starts with command 0x40, two data bytes, model code 0x83.
    if not stream.startswith(bytes.fromhex("1b 40 00 02 00 bf 83 00")):
        raise ValueError("Missing PagePro model initialization")
    if len(stream) < 17 or stream[-8:-6] != b"\x1b\x41":
        raise ValueError("Missing final PagePro stop command")
    if (trace / "job.prn").read_bytes() != stream:
        raise ValueError("Delivered job differs from the converter output")
    print(f"1350W: {len(raster)} PBM bytes, {len(stream)} printer bytes delivered, "
          f"SHA-256 {hashlib.sha256(stream).hexdigest()}")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
