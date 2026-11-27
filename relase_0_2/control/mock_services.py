"""Local HTTP fixtures for wiring checks without external ML or ТОиР."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread


class FixtureHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            vehicle_id = body["vehicle_id"]
            session_id = body["session_id"]
        except (KeyError, ValueError, TypeError):
            self.send_error(400)
            return

        if self.server.server_port == 8001 and self.path == "/diagnose":
            failed = session_id == "S-0113"
            anomaly = (vehicle_id, session_id) == ("B418HK98", "S-0008")
            result = {
                "vehicle_id": vehicle_id,
                "session_id": session_id,
                "status": "anomaly" if anomaly else "normal",
                "signal_quality": "bad" if failed else "good",
                "description": "Fixture recording",
                "model_version": "release-fixture",
                "anomaly_type": "F01" if anomaly else None,
                "anomaly_title": "Valve gear noise" if anomaly else None,
                "anomaly_score": 0.95 if anomaly else None,
                "confidence": 0.95 if anomaly else None,
            }
            if failed:
                result["status"] = "check_failed"
        elif self.server.server_port == 8002 and self.path == "/tickets":
            result = {"ticket_id": "TKT-FIXTURE", "status": "created"}
        else:
            self.send_error(404)
            return

        payload = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


if __name__ == "__main__":
    with ThreadingHTTPServer(("0.0.0.0", 8001), FixtureHandler) as ml:
        with ThreadingHTTPServer(("0.0.0.0", 8002), FixtureHandler) as toir:
            Thread(target=ml.serve_forever, daemon=True).start()
            toir.serve_forever()
