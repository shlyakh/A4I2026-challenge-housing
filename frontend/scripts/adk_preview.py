"""Serve the built frontend and proxy the two ADK preview POST routes."""

from argparse import ArgumentParser
from functools import partial
from http.client import HTTPConnection, HTTPException
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
from urllib.parse import urlsplit

DIST = Path(__file__).resolve().parents[1] / "dist"
SESSION_PATH = re.compile(r"/apps/housing_navigator/users/preview-[0-9a-f-]+/sessions")


class PreviewHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, adk_port: int, **kwargs):
        self.adk_port = adk_port
        super().__init__(*args, directory=str(DIST), **kwargs)

    def do_POST(self):
        path = urlsplit(self.path).path
        if path != "/run" and not SESSION_PATH.fullmatch(path):
            self.send_error(404)
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error(400)
            return
        if not 0 < length <= 256 * 1024:
            self.send_error(400)
            return

        connection = HTTPConnection("127.0.0.1", self.adk_port, timeout=120)
        try:
            connection.request(
                "POST",
                path,
                body=self.rfile.read(length),
                headers={"Content-Type": "application/json", "Accept": "application/json"},
            )
            upstream = connection.getresponse()
            body = upstream.read()
        except (OSError, HTTPException):
            self.send_error(502, "The local ADK service is unavailable.")
            return
        finally:
            connection.close()

        self.send_response(upstream.status)
        self.send_header("Content-Type", upstream.getheader("Content-Type", "application/json"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=4175)
    parser.add_argument("--adk-port", type=int, default=8080)
    args = parser.parse_args()
    if not (DIST / "index.html").is_file():
        parser.error("Build the frontend with npm run build first.")
    handler = partial(PreviewHandler, adk_port=args.adk_port)
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
        print(f"ADK preview at http://127.0.0.1:{args.port}/?mode=adk", flush=True)
        server.serve_forever()
