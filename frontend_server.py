from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


WORKSPACE_ROOT = Path(__file__).resolve().parent
FRONTEND_ADDRESS = "127.0.0.1"
FRONTEND_PORT = 5500


class BearXRequestHandler(SimpleHTTPRequestHandler):
    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()


def main() -> None:
    handler = partial(BearXRequestHandler, directory=str(WORKSPACE_ROOT))
    with ThreadingHTTPServer((FRONTEND_ADDRESS, FRONTEND_PORT), handler) as server:
        print(f"Serving BearX frontend on http://{FRONTEND_ADDRESS}:{FRONTEND_PORT}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
