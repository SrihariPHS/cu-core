"""Serves form.html and writes what the page reports to the given log file: python3 serve.py PORT LOG"""
import http.server, json, os, sys, threading
page = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "form.html"), "rb").read()
last, lock = 0, threading.Lock()
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers(); self.wfile.write(page)
    def do_POST(self):
        global last
        body = self.rfile.read(int(self.headers["Content-Length"])); n = json.loads(body).get("n", 0)
        with lock: # reports may arrive out of order
            if n == 1 or n > last: last = n; open(sys.argv[2], "wb").write(body)
        self.send_response(204); self.end_headers()
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
