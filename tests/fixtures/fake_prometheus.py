"""Tiny fake Prometheus HTTP API for tests (query, rules, alerts, targets)."""
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# query substring -> value. Matching is "first key contained in query".
VALUES = {
    'code!~"5.."}[30d]': 99.80, 'service="payments-api"}[30d]': 100.0,     # availability 99.8% vs 99.9 → breached
    'code!~"5.."}[1h]': 98.0, 'service="payments-api"}[1h]': 100.0,        # burn 20 (1h)
    'code!~"5.."}[6h]': 99.5, 'service="payments-api"}[6h]': 100.0,
    'code!~"5.."}[3d]': 99.7, 'service="payments-api"}[3d]': 100.0,
    "payments_total": 96.0,                                                 # KPI below min 97
    "orders_created_total": 120.0,
    "vector(1)": 1.0,
}
PREV = {"orders_created_total": 200.0, "payments_total": 98.5}             # values 1w ago


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, data):
        body = json.dumps({"status": "success", "data": data}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path == "/api/v1/query":
            query = q["query"][0]
            table = PREV if "time" in q else {}
            val = next((v for k, v in table.items() if k in query), None)
            if val is None:
                val = next((v for k, v in VALUES.items() if k in query), None)
            res = [] if val is None else [{"metric": {}, "value": [0, str(val)]}]
            return self._send({"resultType": "vector", "result": res})
        if u.path == "/api/v1/rules":
            return self._send({"groups": [{"name": "payments", "rules": [
                {"type": "alerting", "name": "PaymentsApiHighErrorRate", "labels": {"severity": "page"}, "health": "ok", "state": "firing"},
                {"type": "alerting", "name": "KubePodCrashLooping", "labels": {"severity": "warning"}, "health": "ok"},
                {"type": "recording", "name": "job:rate5m"}]}]})
        if u.path == "/api/v1/alerts":
            return self._send({"alerts": [
                {"state": "firing", "activeAt": "2026-12-08T08:50:00Z",
                 "labels": {"alertname": "PaymentsApiHighErrorRate", "namespace": "payments", "service": "payments-api", "severity": "page"},
                 "annotations": {"summary": "5xx > 2% for 10m"}}]})
        if u.path == "/api/v1/targets":
            return self._send({"activeTargets": [{"labels": {"job": "payments", "instance": "a"}, "health": "up"},
                                                 {"labels": {"job": "node", "instance": "b"}, "health": "down", "lastError": "timeout"}]})
        self.send_response(404)
        self.end_headers()


def start(port: int) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
