"""Capture a one-page job on loopback. The default checks the CM305 df PDF route."""

import argparse
import hashlib
import http.client
import os
from pathlib import Path
import re
import socket
import subprocess
import threading
import time

APP = "ghostscript-printer-app"
DRIVER = "fuji-xerox--docuprint-cm-305-df--pdf-en"
URL = "ipp://localhost:8000/ipp"
PPD = Path("/usr/share/ppd/cupsfilters/Fuji_Xerox-DocuPrint_CM305_df-PDF.ppd")


def run(*args, data=None):
    subprocess.run(args, input=data, check=True, timeout=60)


def receive(listener):
    # Ignore empty connections made while checking device status.
    while True:
        conn, _ = listener.accept()
        with conn, conn.makefile("rb") as stream:
            conn.settimeout(90)
            payload = stream.read()
        if payload:
            Path("capture.tmp").write_bytes(payload)
            Path("capture.tmp").rename("job.prn")
            return


def print_job(server, port, queue, driver):
    for _ in range(60):
        if server.poll() is not None:
            raise RuntimeError("Printer application exited during startup")
        client = http.client.HTTPConnection("localhost", 8000, timeout=2)
        try:
            client.request("HEAD", "/")
            if 200 <= client.getresponse().status < 400:
                break
        except (OSError, http.client.HTTPException):
            pass
        finally:
            client.close()
        time.sleep(1)
    else:
        raise TimeoutError("Printer application did not listen on port 8000")

    run(
        APP,
        "add",
        "-u",
        URL + "/system",
        "-d",
        queue,
        "-m",
        driver,
        "-v",
        # CUPS requires a resource path before query options on an explicit port.
        f"cups:socket://127.0.0.1:{port}/?waiteof=false",
    )
    run(
        APP,
        "submit",
        "-u",
        URL + "/print/" + queue,
        "-o",
        "document-format=application/pdf",
        str(Path("input.pdf").resolve()),
    )
    for _ in range(120):
        log = Path("server.log").read_text(errors="replace")
        rejection = re.search(r"cfFilterExternal \(socket\): Bad device-uri[^\n]*", log)
        if rejection:
            raise RuntimeError(rejection.group(0))
        if re.search(r"(Aborted|Canceled), job-impressions-completed=", log):
            raise RuntimeError("Print job failed. Inspect server.log")
        if "Completed, job-impressions-completed=" in log and Path("job.prn").exists():
            return log
        time.sleep(1)
    raise TimeoutError("No completed job with captured output. Inspect server.log")


def check_fuji_output(log):
    if not any(
        "Using PPD " in line and PPD.name in line for line in log.splitlines()
    ):
        raise RuntimeError("Cannot confirm the selected PPD from server.log")
    routes = re.findall(r"Converting input file to format: (\S+)", log)
    if routes != ["application/vnd.cups-pdf"]:
        raise RuntimeError(f"Unexpected or unobserved PDF route: {routes}")

    # The PPD can wrap the PDF in printer job language (PJL).
    raw = Path("job.prn").read_bytes()
    start, end = raw.find(b"%PDF-"), raw.rfind(b"%%EOF")
    if start < 0 or end <= start:
        raise ValueError("Captured stream lacks a complete PDF envelope")
    Path("output.pdf").write_bytes(raw[start : end + 5] + b"\n")
    run(
        "gs",
        "-q",
        "-dSAFER",
        "-dBATCH",
        "-dNOPAUSE",
        "-dPDFSTOPONERROR",
        "-sDEVICE=txtwrite",
        "-sOutputFile=output.txt",
        "output.pdf",
    )
    if "CM305TRACE" not in Path("output.txt").read_text(errors="replace"):
        raise ValueError("Captured PDF lacks the submitted marker")
    print(f"Standard PDF route completed. Captured {len(raw)} bytes with marker.")


def main():
    parser = argparse.ArgumentParser()
    models = parser.add_mutually_exclusive_group()
    models.add_argument("--magicolor-driver", help="Advertised magicolor driver ID")
    models.add_argument("--pagepro-driver", help="Advertised PagePro 1350W driver ID")
    models.add_argument("--canon-driver", help="Advertised LBP-8A1 driver ID to exercise")
    args = parser.parse_args()
    if args.magicolor_driver:
        queue, marker = "magicolor", "MAGICOLOR"
    elif args.pagepro_driver:
        queue, marker = "pagepro", "PAGEPRO1350W"
    elif args.canon_driver:
        queue, marker = "canon", "CANON8A1"
    else:
        queue, marker = "fuji", "CM305TRACE"
    driver = args.magicolor_driver or args.pagepro_driver or args.canon_driver or DRIVER
    out = Path(f"/tmp/{queue}-trace")
    out.mkdir()
    os.chdir(out)
    if os.geteuid() != 1001:
        raise RuntimeError("Expected the image's default application user")
    if queue != "fuji":
        print(f"Testing {queue} queue with advertised ID {driver}")
    else:
        data = PPD.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        rules = re.findall(rb'^\*cupsFilter2?:\s*"([^"]+)"', data, re.I | re.M)
        Path("ppd.txt").write_text(f"{PPD}\nSHA-256 {digest}\nFilter rules {rules!r}\n")
        print(Path("ppd.txt").read_text())
        if [rule.split() for rule in rules] != [[b"application/vnd.cups-pdf", b"0", b"-"]]:
            raise ValueError("PPD rules differ from the Fedora baseline. Review ppd.txt")

    page = f"%!PS\n/Helvetica findfont 20 scalefont setfont 72 700 moveto ({marker}) show showpage\n"
    if args.magicolor_driver:
        page = page.replace("showpage", "1 0 0 setrgbcolor 72 600 96 48 rectfill showpage")
    run(
        "gs",
        "-q",
        "-dSAFER",
        "-dBATCH",
        "-dNOPAUSE",
        "-sDEVICE=pdfwrite",
        "-sOutputFile=input.pdf",
        "-",
        data=page.encode("ascii"),
    )
    with (
        socket.create_server(("127.0.0.1", 0)) as listener,
        open("server.log", "wb") as log,
    ):
        threading.Thread(target=receive, args=(listener,), daemon=True).start()
        server = subprocess.Popen(
            [
                APP,
                "-o",
                "server-port=8000",
                "-o",
                "log-level=debug",
                "-o",
                "listen-hostname=127.0.0.1",
                "server",
            ],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            job_log = print_job(server, listener.getsockname()[1], queue, driver)
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
    if queue != "fuji":
        payload = Path("job.prn").read_bytes()
        print(f"Driver {driver}: {len(payload)} bytes to loopback, SHA-256 {hashlib.sha256(payload).hexdigest()}")
    else:
        check_fuji_output(job_log)


if __name__ == "__main__":
    main()
