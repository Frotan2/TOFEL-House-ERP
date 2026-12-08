"""Local-only HTTP fixture for disposable Windows online-installer tests.

Never serves, reads, or writes any TOEFL House database. Deliberately plain
HTTP: the production online bootstrap rejects HTTP, while TEST_BUILD accepts
loopback solely to exercise ranged-download mechanics without real releases.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import sys


def main() -> None:
    payload = Path(sys.argv[1]).read_bytes()
    port_file = Path(sys.argv[2])
    log_file = Path(sys.argv[3])

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/setup")
                self.end_headers()
                return
            if self.path not in ("/setup", "/interrupt", "/ignore-range"):
                self.send_error(404)
                return
            header = self.headers.get("Range", "")
            if self.path == "/ignore-range":
                header = ""
            with log_file.open("a", encoding="ascii") as log:
                log.write(header or "FULL")
                log.write("\n")
            start = 0
            match = re.fullmatch(r"bytes=(\d+)-", header)
            if header:
                if match is None:
                    self.send_error(400)
                    return
                start = int(match.group(1))
                if start >= len(payload):
                    self.send_response(416)
                    self.end_headers()
                    return
            data = payload[start:]
            self.send_response(206 if header else 200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            if header:
                self.send_header("Content-Range", f"bytes {start}-{len(payload)-1}/{len(payload)}")
            self.end_headers()
            if self.path == "/interrupt":
                self.wfile.write(data[: len(data) // 2])
                self.wfile.flush()
                self.close_connection = True
                return
            self.wfile.write(data)

        def log_message(self, fmt, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    try:
        # Publish only a closed, complete port file. On Windows readers can
        # otherwise race the writer's handle or observe an empty port.
        pending = port_file.with_suffix(".pending")
        with pending.open("x", encoding="ascii") as stream:
            stream.write(str(server.server_port))
        pending.replace(port_file)
        server.serve_forever(poll_interval=0.1)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
