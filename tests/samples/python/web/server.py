"""A web server that never ends by itself: whoever starts it has to stop it."""

import sys
from http.server import BaseHTTPRequestHandler
from socketserver import TCPServer  # HTTPServer asks for the name of this computer, and that can take half a minute on macOS
from threading import Thread


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"hello"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.send_error(405)


def serve(tell):
    server = TCPServer(("127.0.0.1", 0), Handler)
    tell(server.server_address[1])
    server.serve_forever()


def spin():
    while True:
        pass


def tell(port):
    print(port, flush=True)
    if "busy" in sys.argv:
        Thread(target=spin, daemon=True).start()


if __name__ == "__main__":
    serve(tell)
