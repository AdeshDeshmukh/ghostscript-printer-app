"""Submit one PDF through the CM305 df queue to a loopback-only printer."""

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
OUT = Path("/tmp/fuji-trace")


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


def print_job(server, port):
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
        "fuji",
        "-m",
        DRIVER,
        "-v",
        # CUPS requires a resource path before query options on an explicit port.
        f"cups:socket://127.0.0.1:{port}/?waiteof=false",
    )
    run(
        APP,
        "submit",
        "-u",
        URL + "/print/fuji",
        "-o",
        "document-format=application/pdf",
        str(OUT / "input.pdf"),
    )
    for _ in range(120):
        log = Path("server.log").read_text(errors="replace")
        rejection = re.search(r"cfFilterExternal \(socket\): Bad device-uri[^\n]*", log)
        if rejection:
            raise RuntimeError(rejection.group(0))
        if re.search(r"(Aborted|Canceled), job-impressions-completed=", log):
            raise RuntimeError("Print job failed. Inspect server.log")
        if "Completed, job-impressions-completed=" in log and Path("job.prn").exists():
            if not any(
                "Using PPD " in line and PPD.name in line for line in log.splitlines()
            ):
                raise RuntimeError("Cannot confirm the selected PPD from server.log")
            routes = re.findall(r"Converting input file to format: (\S+)", log)
            if routes != ["application/vnd.cups-pdf"]:
                raise RuntimeError(f"Unexpected or unobserved PDF route: {routes}")
            return
        time.sleep(1)
    raise TimeoutError("No completed job with captured output. Inspect server.log")


def check_output():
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
    OUT.mkdir()
    os.chdir(OUT)
    if os.geteuid() != 1001:
        raise RuntimeError("Expected the image's default application user")
    data = PPD.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    rules = re.findall(rb'^\*cupsFilter2?:\s*"([^"]+)"', data, re.I | re.M)
    Path("ppd.txt").write_text(f"{PPD}\nSHA-256 {digest}\nFilter rules {rules!r}\n")
    print(Path("ppd.txt").read_text())
    if [rule.split() for rule in rules] != [[b"application/vnd.cups-pdf", b"0", b"-"]]:
        raise ValueError("PPD rules differ from the Fedora baseline. Review ppd.txt")

    run(
        "gs",
        "-q",
        "-dSAFER",
        "-dBATCH",
        "-dNOPAUSE",
        "-sDEVICE=pdfwrite",
        "-sOutputFile=input.pdf",
        "-",
        data=b"%!PS\n/Helvetica findfont 20 scalefont setfont 72 700 moveto (CM305TRACE) show showpage\n",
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
            print_job(server, listener.getsockname()[1])
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
    check_output()


if __name__ == "__main__":
    main()
