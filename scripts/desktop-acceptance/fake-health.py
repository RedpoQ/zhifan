"""Minimal /health stand-in for the desktop identity-probe acceptance.

usage: fake-health.py <port> <mode>
  mode=foreign -> a listener that is NOT zhifan-backend
  mode=zhifan  -> a listener that reports the zhifan-backend identity
"""
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

port = int(sys.argv[1])
mode = sys.argv[2]

if mode == "zhifan":
    BODY = b'{"status":"ok","service":"zhifan-backend","version":"0.1-alpha"}'
else:
    BODY = b'{"status":"ok","service":"unknown-service","version":"0.1-alpha"}'


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(BODY)))
            self.end_headers()
            self.wfile.write(BODY)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        pass


print("fake-health listening on 127.0.0.1:%d mode=%s" % (port, mode), flush=True)
HTTPServer(("127.0.0.1", port), Handler).serve_forever()
