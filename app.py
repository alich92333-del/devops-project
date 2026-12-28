"""Single-file Flask app for AWS EKS.

Install: pip install flask prometheus-flask-exporter
Run:     python app.py
"""
import logging
import os
import signal
import socket
import sys
import time

from flask import Flask, jsonify, render_template_string
from prometheus_flask_exporter import PrometheusMetrics

APP_NAME = os.getenv("APP_NAME", "DevOps Project")
VERSION = os.getenv("APP_VERSION", "dev")
ENVIRONMENT = os.getenv("APP_ENV", "local")
PORT = int(os.getenv("PORT", "8080"))
STARTED = time.monotonic()

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(message)s")

app = Flask(__name__)
PrometheusMetrics(app)  # adds /metrics

PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{{ name }}</title>
  <style>
    :root { color-scheme: light dark; }
    body { font-family: system-ui, sans-serif; max-width: 36rem; margin: 3rem auto; padding: 0 1rem; }
    td { padding: .4rem 1rem .4rem 0; overflow-wrap: anywhere; }
  </style>
</head>
<body>
  <h1>{{ name }} Running on AWS EKS</h1>
  <table>
    {% for key, value in info.items() %}
    <tr><td><b>{{ key }}</b></td><td>{{ value }}</td></tr>
    {% endfor %}
  </table>
  <p><a href="/health">Health</a> · <a href="/ready">Ready</a> ·
     <a href="/info">Info</a> · <a href="/metrics">Metrics</a></p>
</body>
</html>"""


def get_info():
    return {
        "version": VERSION,
        "environment": ENVIRONMENT,
        "pod": socket.gethostname(),
        "uptime_seconds": int(time.monotonic() - STARTED),
    }


@app.after_request
def secure_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response


@app.get("/")
def home():
    return render_template_string(PAGE, name=APP_NAME, info=get_info())


@app.get("/health")
def health():
    return jsonify(status="ok")


@app.get("/ready")
def ready():
    # Add database or dependency checks here; return 503 if one fails.
    return jsonify(status="ready")


@app.get("/info")
def info():
    return jsonify(get_info())


@app.errorhandler(404)
def not_found(_error):
    return jsonify(error="not found"), 404


@app.errorhandler(500)
def server_error(_error):
    return jsonify(error="internal server error"), 500


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # clean pod shutdown
    app.run(host="0.0.0.0", port=PORT)