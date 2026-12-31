"""Small live dashboard: cash, scout, paper fills, settlements."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

STATIC = Path(__file__).with_name('static') / 'index.html'


def serve(directory, port):
    directory = Path(directory)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _send(self, code, body, content_type):
            data = body if isinstance(body, bytes) else body.encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', content_type)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = urlparse(self.path).path
            if path in ('/', '/index.html'):
                self._send(200, STATIC.read_text(encoding='utf-8'), 'text/html; charset=utf-8')
                return
            if path == '/api/status':
                status = directory / 'status.json'
                payload = status.read_text(encoding='utf-8') if status.exists() else '{}'
                self._send(200, payload, 'application/json')
                return
            if path == '/api/events':
                events = directory / 'events.jsonl'
                rows = []
                if events.exists():
                    lines = events.read_text(encoding='utf-8').splitlines()[-80:]
                    rows = [json.loads(line) for line in lines if line.strip()]
                self._send(200, json.dumps(rows), 'application/json')
                return
            self._send(404, '{"error":"not found"}', 'application/json')

    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    return server
