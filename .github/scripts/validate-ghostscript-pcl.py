"""Exercise a Generic PCL 5e queue and validate its captured printer data."""

import os
from pathlib import Path
import re
import runpy
import socket
import subprocess
import threading


DRIVER = "generic--pcl-5-e-printer--ljet-4-en"
OUTPUT = Path("/tmp/pcl-trace")
RASTER_START = re.compile(rb"\x1b\*r[013]?A")
RASTER_ROW = re.compile(rb"\x1b\*b([0-9]+)W")
FOOMATIC_FILTER = re.compile(r"Using CUPS filter .*\bfoomatic-rip\b")


def check_pcl(payload):
    """Require a PCL raster start and a complete raster transfer command."""
    raster = RASTER_START.search(payload)
    if raster is None:
        raise ValueError("Captured data lacks a PCL raster start command")
    for row in RASTER_ROW.finditer(payload, raster.end()):
        size = int(row.group(1))
        if size > 0 and row.end() + size <= len(payload):
            return
    raise ValueError("Captured data lacks a complete, non-empty PCL raster transfer")


def main():
    # Use the same IPP client, completion checks and socket receiver as CM305 df.
    trace = runpy.run_path("/tmp/trace-fuji.py")
    app = trace["APP"]
    OUTPUT.mkdir()
    os.chdir(OUTPUT)
    if os.geteuid() != 1001:
        raise RuntimeError("Expected the image's default application user")

    drivers = subprocess.check_output([app, "drivers"], text=True, timeout=120)
    Path("drivers.txt").write_text(drivers)
    if not any(line.split()[:1] == [DRIVER] for line in drivers.splitlines()):
        raise RuntimeError(f"Required driver is not advertised: {DRIVER}")
    print(f"Found {DRIVER}")

    trace["run"](
        "gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE",
        "-sDEVICE=pdfwrite", "-sOutputFile=input.pdf", "-",
        data=b"%!PS\n/Helvetica findfont 20 scalefont setfont\n"
        b"72 700 moveto (GENERIC PCL 5E TEST) show\n"
        b"72 600 96 48 rectfill showpage\n",
    )
    with socket.create_server(("127.0.0.1", 0)) as listener, open("server.log", "wb") as log:
        threading.Thread(target=trace["receive"], args=(listener,), daemon=True).start()
        server = subprocess.Popen(
            [app, "-o", "server-port=8000", "-o", "log-level=debug", "-o",
             "listen-hostname=127.0.0.1", "server"],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            job_log = trace["print_job"](server, listener.getsockname()[1], "generic-pcl", DRIVER)
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()

    if not FOOMATIC_FILTER.search(job_log):
        raise RuntimeError("Server log lacks evidence that the queue used foomatic-rip")
    payload = Path("job.prn").read_bytes()
    check_pcl(payload)
    print(f"Generic PCL 5e delivered {len(payload)} bytes with a PCL raster transfer")


if __name__ == "__main__":
    main()
