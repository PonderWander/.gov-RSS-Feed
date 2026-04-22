#!/usr/bin/env python3
"""
RSS CORS Proxy + Static Server + Feed Store
Routes:
  GET  /              → serve index.html
  GET  /feeds         → return feeds.json
  POST /feeds         → append feed, persist feeds.json
  DELETE /feeds/<id>  → remove feed, persist feeds.json
  GET  /fetch?url=... → CORS proxy for RSS URLs

Run: python3 proxy.py [port]   (default: 8765)
"""

import sys
import os
import json
import urllib.request
import urllib.parse
import urllib.error
from http.server import HTTPServer, BaseHTTPRequestHandler
from datetime import datetime, timezone

PORT     = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FEEDS_FILE = os.path.join(BASE_DIR, "feeds.json")

DEFAULT_FEEDS = [
    {"id": "fda",      "name": "FDA Recalls & Safety",  "url": "https://www.fda.gov/feeds/emergency-preparedness-and-response/rss.xml", "cat": "health"},
    {"id": "cdc",      "name": "CDC Health News",        "url": "https://tools.cdc.gov/podcasts/feed.asp?feedid=183",                    "cat": "health"},
    {"id": "fedreg",   "name": "Federal Register",       "url": "https://www.federalregister.gov/documents/feed/current",                "cat": "law"},
    {"id": "usgs",     "name": "USGS News",              "url": "https://www.usgs.gov/rss/news.xml",                                     "cat": "science"},
    {"id": "nasa",     "name": "NASA Breaking News",     "url": "https://www.nasa.gov/rss/dyn/breaking_news.rss",                        "cat": "science"},
    {"id": "noaa",     "name": "NOAA News",              "url": "https://www.noaa.gov/media-release/feed.xml",                           "cat": "environment"},
    {"id": "epa",      "name": "EPA News Releases",      "url": "https://www.epa.gov/newsreleases/search/rss",                           "cat": "environment"},
    {"id": "nih",      "name": "NIH News in Health",     "url": "https://newsinhealth.nih.gov/rss/news.xml",                             "cat": "health"},
    {"id": "congress", "name": "Congress.gov Updates",   "url": "https://www.congress.gov/rss/most-viewed-bills.xml",                    "cat": "law"},
]


# ── Feed store ────────────────────────────────────────────────────────────────

def load_feeds():
    """Load feeds.json from disk, creating it from defaults if absent."""
    if not os.path.exists(FEEDS_FILE):
        save_feeds(DEFAULT_FEEDS)
        return DEFAULT_FEEDS
    try:
        with open(FEEDS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        print(f"[warn] could not read feeds.json: {e} — using defaults")
        return list(DEFAULT_FEEDS)


def save_feeds(feeds):
    """Atomically write feeds list to feeds.json."""
    tmp = FEEDS_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(feeds, f, indent=2, ensure_ascii=False)
        os.replace(tmp, FEEDS_FILE)
    except OSError as e:
        print(f"[error] could not write feeds.json: {e}")
        raise


# ── HTTP handler ──────────────────────────────────────────────────────────────

class Handler(BaseHTTPRequestHandler):

    def log_message(self, fmt, *args):
        ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
        print(f"[{ts}] {fmt % args}")

    # ── CORS helpers ──

    def send_cors(self):
        self.send_header("Access-Control-Allow-Origin",  "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_cors()
        self.end_headers()

    # ── Routing ──

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path   = parsed.path.rstrip("/") or "/"

        if path in ("/", "/index.html"):
            self._serve_file("index.html", "text/html; charset=utf-8")

        elif path == "/feeds":
            feeds = load_feeds()
            self._json(200, feeds)

        elif path == "/fetch":
            params = urllib.parse.parse_qs(parsed.query)
            url    = params.get("url", [None])[0]
            self._proxy_rss(url)

        elif path == "/favicon.ico":
            self._favicon()

        else:
            self._error(404, "Not found")

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path   = parsed.path.rstrip("/")

        if path == "/feeds":
            length = int(self.headers.get("Content-Length", 0))
            try:
                body = json.loads(self.rfile.read(length))
            except (json.JSONDecodeError, ValueError):
                self._error(400, "Invalid JSON body"); return

            # Validate required fields
            for field in ("id", "name", "url", "cat"):
                if not body.get(field):
                    self._error(400, f"Missing field: {field}"); return

            scheme = urllib.parse.urlparse(body["url"]).scheme
            if scheme not in ("http", "https"):
                self._error(400, "URL must be http or https"); return

            feeds = load_feeds()

            # Reject duplicate id or url
            if any(f["id"] == body["id"] or f["url"] == body["url"] for f in feeds):
                self._error(409, "Feed with that id or url already exists"); return

            feed = {
                "id":      body["id"],
                "name":    body["name"],
                "url":     body["url"],
                "cat":     body["cat"],
                "added":   datetime.now(timezone.utc).isoformat(),
            }
            feeds.append(feed)
            try:
                save_feeds(feeds)
            except OSError:
                self._error(500, "Failed to persist feeds.json"); return

            self._json(201, feed)

        else:
            self._error(404, "Not found")

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        parts  = parsed.path.strip("/").split("/")   # ["feeds", "<id>"]

        if len(parts) == 2 and parts[0] == "feeds":
            feed_id = urllib.parse.unquote(parts[1])
            feeds   = load_feeds()
            before  = len(feeds)
            feeds   = [f for f in feeds if f["id"] != feed_id]

            if len(feeds) == before:
                self._error(404, f"Feed '{feed_id}' not found"); return

            try:
                save_feeds(feeds)
            except OSError:
                self._error(500, "Failed to persist feeds.json"); return

            self._json(200, {"deleted": feed_id})

        else:
            self._error(404, "Not found")

    # ── RSS proxy ──

    def _proxy_rss(self, url):
        if not url:
            self._error(400, "Missing ?url= parameter"); return

        scheme = urllib.parse.urlparse(url).scheme
        if scheme not in ("http", "https"):
            self._error(400, "Only http/https URLs allowed"); return

        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "Mozilla/5.0 (compatible; GovFeedProxy/2.0)",
                    "Accept":     "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
                }
            )
            with urllib.request.urlopen(req, timeout=12) as resp:
                data         = resp.read()
                content_type = resp.headers.get("Content-Type", "application/xml")

            self.send_response(200)
            self.send_header("Content-Type",   content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_cors()
            self.end_headers()
            self.wfile.write(data)

        except urllib.error.HTTPError as e:
            self._error(e.code, f"Upstream error: {e.reason}")
        except urllib.error.URLError as e:
            self._error(502, f"Could not reach feed: {e.reason}")
        except TimeoutError:
            self._error(504, "Feed request timed out")
        except Exception as e:
            self._error(500, str(e))

    # ── Static helpers ──

    def _serve_file(self, filename, content_type):
        filepath = os.path.join(BASE_DIR, filename)
        try:
            with open(filepath, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type",   content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except FileNotFoundError:
            self._error(404, f"{filename} not found")

    def _favicon(self):
        ico = bytes([
            0,0,1,0,1,0,1,1,0,0,1,0,24,0,48,0,0,0,22,0,0,0,
            40,0,0,0,1,0,0,0,2,0,0,0,1,0,24,0,0,0,0,0,4,0,0,0,
            0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,
        ])
        self.send_response(200)
        self.send_header("Content-Type",   "image/x-icon")
        self.send_header("Content-Length", str(len(ico)))
        self.end_headers()
        self.wfile.write(ico)

    def _json(self, code, data):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type",   "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_cors()
        self.end_headers()
        self.wfile.write(body)

    def _error(self, code, msg):
        body = msg.encode()
        self.send_response(code)
        self.send_header("Content-Type",   "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.send_cors()
        self.end_headers()
        self.wfile.write(body)


# ── Entrypoint ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    # Ensure feeds.json exists on first run
    load_feeds()

    server = HTTPServer(("127.0.0.1", PORT), Handler)
    print(f"[rssproxy] listening on http://127.0.0.1:{PORT}")
    print(f"[rssproxy] feed store:  {FEEDS_FILE}")
    print(f"[rssproxy] static root: {BASE_DIR}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[rssproxy] stopped")
