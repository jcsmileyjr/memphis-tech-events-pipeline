"""A stand-in for Discord on this computer: prints every message it receives (Ticket B3).

    .\\.venv\\Scripts\\python.exe orchestration/fake_webhook.py          # listens on 127.0.0.1:8099

Point Airflow at it for one session, without editing .env.airflow (a value set in the shell wins):

    $env:DISCORD_WEBHOOK_URL = "http://host.docker.internal:8099/fake"
    docker compose --env-file .env.airflow -f orchestration/compose.yml up -d

Afterwards: Remove-Item Env:DISCORD_WEBHOOK_URL, then run the "up -d" line again.
"""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        print("--- message received ---\n" + json.loads(body)["content"], flush=True)
        self.send_response(204)   # what Discord answers
        self.end_headers()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    print("fake webhook on 127.0.0.1:8099 (Ctrl+C to stop)", flush=True)
    HTTPServer(("127.0.0.1", 8099), Handler).serve_forever()
