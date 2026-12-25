import clock
import argparse, base64, datetime, json, os, sys, threading, traceback, urllib.parse, uuid
from concurrent.futures import ThreadPoolExecutor
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import mp_update  # noqa: E402
mp_update.run(HERE)

import cloud  # noqa: E402
import handlers  # noqa: E402
from defaults import build_default, coerce  # noqa: E402

AES_KEY = b"Zerom2maMRCJpYGs"
ASSET_VERSION = "38a6c8c626f5f1f3ccfc6ba71da6f895"
_mod_version = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "asset_version.txt")
if os.path.exists(_mod_version):
    ASSET_VERSION = open(_mod_version).read().strip()
DATA0 = os.environ.get("VGZ_DATA0", r"E:\VGZeroDump\data0")
LOG_DIR = os.environ.get("VGZ_LOGS") or os.path.join(HERE, "logs")
STATIC = os.path.join(HERE, "static")
MASTER_CATALOG = os.path.join(DATA0, "LE+kz9+47Fl1ZMqj8G+UIY")
_catalog_names = None


def placeholder_png(opaque):
    import struct, zlib
    w = h = 16
    px = b"\x20\x20\x28\xff" if opaque else b"\x00\x00\x00\x00"
    raw = b"".join(b"\x00" + px * w for _ in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def record_missing(name):
    os.makedirs(LOG_DIR, exist_ok=True)
    path = os.path.join(LOG_DIR, "missing_assets.txt")
    seen = set(open(path, encoding="utf-8").read().split("\n")) if os.path.exists(path) else set()
    if name not in seen:
        with open(path, "a", encoding="utf-8") as f:
            f.write(name + "\n")


def catalog_names():
    global _catalog_names
    names_json = os.path.join(HERE, "catalog_names.json")
    if _catalog_names is None and os.path.exists(names_json):
        _catalog_names = json.load(open(names_json, encoding="utf-8"))
    if _catalog_names is None:
        sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
        from catalog import load
        path = MASTER_CATALOG
        if os.path.exists(_mod_version):
            from asset_mods import encrypted_name
            modded = os.path.join(STATIC, encrypted_name(bytes.fromhex(ASSET_VERSION)))
            path = modded if os.path.exists(modded) else path
        _, _, items = load(path)
        _catalog_names = {n: h for n, h, *_ in items}
    return _catalog_names
SCHEMAS = json.load(open(os.path.join(HERE, "schemas.json"), encoding="utf-8"))
LOCK = threading.Lock()


def _cipher():
    try:
        from Crypto.Cipher import AES
        return AES.new(AES_KEY, AES.MODE_ECB)
    except ImportError:
        from aes_pure import AES128ECB
        return AES128ECB(AES_KEY)


def aes_decrypt(b64):
    raw = _cipher().decrypt(base64.b64decode(b64))
    return raw[: -raw[-1]].decode("utf-8")


def aes_encrypt(text):
    data = text.encode("utf-8")
    pad = 16 - len(data) % 16
    return base64.b64encode(_cipher().encrypt(data + bytes([pad]) * pad)).decode()


def decode_request(body):
    form = urllib.parse.parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True)
    param = form.get("param", [""])[0]
    if not param:
        return {}
    for attempt in (lambda p: json.loads(aes_decrypt(p)), json.loads):
        try:
            return attempt(param)
        except Exception:
            pass
    return {"_undecodable": param}


def now_iso():
    return clock.now().strftime("%Y-%m-%dT%H:%M:%S")


def log(api, req, resp):
    os.makedirs(LOG_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%H:%M:%S")
    with open(os.path.join(LOG_DIR, "requests.log"), "a", encoding="utf-8") as f:
        f.write(f"\n===== {stamp} {api}\n>>> {json.dumps(req, ensure_ascii=False)}\n<<< {json.dumps(resp, ensure_ascii=False)[:4000]}\n")


class Handler(BaseHTTPRequestHandler):
    server_version = "VGZOffline/1.0"

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        # asset cdn: /<pad>/android/<name-or-hash>
        url_path = urllib.parse.unquote(self.path.split("?")[0])
        if url_path == "/cloudsave" or url_path.startswith("/cloudsave/"):
            import cloud
            with LOCK:
                status, page = cloud.handle_get(url_path, urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query))
            self._send(status, page.encode("utf-8"), "text/html; charset=utf-8")
            return
        if url_path == "/archive" or url_path.startswith("/archive/"):
            import events
            with LOCK:
                status, page = events.handle_get(url_path, urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query))
            self._send(status, page.encode("utf-8"), "text/html; charset=utf-8")
            print(f"[archive] {self.path}")
            return
        path = self._resolve_asset(url_path)
        if path:
            self._send(200, open(path, "rb").read(), "application/octet-stream")
            print(f"[asset] {url_path} -> {os.path.relpath(path, os.path.dirname(HERE))}")
        elif "/utage_res/" in url_path and url_path.lower().endswith(".mp4"):
            # missing story movies -> 1s black clip
            rel = url_path.split("/utage_res/", 1)[1]
            from utage_bundles import make_video_bundle
            mp4 = open(os.path.join(STATIC, "placeholder.mp4"), "rb").read()
            self._send(200, make_video_bundle(rel, DATA0, catalog_names(), mp4), "application/octet-stream")
            record_missing("utage_res/" + rel)
            print(f"[asset] PLACEHOLDER {rel}")
        elif "/utage_res/" in url_path and url_path.lower().endswith(".png"):
            # missing story art -> placeholder, logged to missing_assets.txt
            rel = url_path.split("/utage_res/", 1)[1]
            from utage_bundles import make_texture_bundle, bg_substitute
            self._send(200, make_texture_bundle(rel, DATA0, catalog_names()), "application/octet-stream")
            record_missing("utage_res/" + rel)
            home = bg_substitute(rel)
            print(f"[asset] {'HOME BG ' + str(home) + ' for' if home else 'PLACEHOLDER'} {rel}")
        else:
            self._send(404, b"not found", "text/plain")
            print(f"[asset] MISSING {self.path}")
            record_missing("asset " + url_path)

    @staticmethod
    def _resolve_asset(url_path):
        segs = [s for s in url_path.split("/") if s]
        rel = "/".join(segs[segs.index("android") + 1:]) if "android" in segs else "/".join(segs[1:])
        candidates = [
            os.path.join(DATA0, segs[-1]) if segs else None,
            os.path.join(STATIC, *rel.split("/")) if rel else None,
        ]
        if "utage_res" in segs:
            candidates.append(os.path.join(STATIC, *segs[segs.index("utage_res"):]))
        h = catalog_names().get(rel)
        if h:
            candidates.append(os.path.join(DATA0, h))
        return next((c for c in candidates if c and os.path.isfile(c)), None)

    def do_POST(self):
        _t0 = time.perf_counter()
        url = urllib.parse.urlparse(self.path)
        api = url.path.rstrip("/").split("/")[-1]
        app_version = urllib.parse.parse_qs(url.query).get("AppVersion", ["2.83.0"])[0]
        length = int(self.headers.get("Content-Length", 0))
        req = decode_request(self.rfile.read(length))
        data = req.get("Data") or {}
        session = req.get("SessionId") or ""
        code = 0
        try:
            with LOCK:
                result = build_default(SCHEMAS.get(api, {}))
                cloud.before_api(api)
                ctx = handlers.Context(api=api, data=data, session=session, host=self.headers.get("Host", ""))
                handlers.on_api(ctx)
                fn = handlers.HANDLERS.get(api)
                if fn:
                    override = fn(ctx)
                    if override:
                        result.update(override)
                elif api not in SCHEMAS:
                    print(f"[warn] unknown api {api}")
                handlers.emblem_trades(result, SCHEMAS.get(api, {}), ctx.save)
                handlers.fill_state(result, SCHEMAS.get(api, {}), ctx.save)
                ctx.commit()  # fill_state can advance quests, always save
                result = coerce(result, SCHEMAS.get(api, {})) if api in SCHEMAS else result
                session = ctx.session or session or uuid.uuid4().hex
                code = ctx.result_code
        except cloud.BackToTitle:
            result, code = {}, cloud.BACK_TO_TITLE
        except Exception:
            traceback.print_exc()
            result, code = {}, 2
        param = {
            "Version": app_version,
            "Supported": app_version,
            "ResultCode": code,
            "ServerTime": now_iso(),
            "AssetVersion": ASSET_VERSION,
            "NextAssetUpdateDate": "2099-12-31T00:00:00",
            "SessionId": session,
            "MaintenanceInfos": {},
            "Result": result,
        }
        _t1 = time.perf_counter()
        log(api, req, param)
        print(f"[api] {api} {'(handled)' if api in handlers.HANDLERS else '(default)'} rc={code} "
              f"work={(_t1 - _t0) * 1000:.0f}ms total={(time.perf_counter() - _t0) * 1000:.0f}ms", flush=True)
        self._send(200, json.dumps({"Param": param}, ensure_ascii=False).encode("utf-8"))

    def log_message(self, fmt, *args):
        pass


class PooledHTTPServer(HTTPServer):
    """A few long-lived worker threads instead of one new thread per request. The game fetches ~40 banners at
    once when it re-enters the Shop; on BlueStacks (ARM code run through x86 translation) starting that many
    Python threads at a time crashed the embedded interpreter (SIGSEGV in _Py_Dealloc)."""
    daemon_threads = True

    def __init__(self, addr, handler, workers=4):
        super().__init__(addr, handler)
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="vgz")

    def process_request(self, request, client_address):
        self.pool.submit(self._work, request, client_address)

    def _work(self, request, client_address):
        try:
            self.finish_request(request, client_address)
        except Exception:
            self.handle_error(request, client_address)
        finally:
            self.shutdown_request(request)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8080)
    a = ap.parse_args()
    print(f"Vanguard ZERO offline server on http://{a.host}:{a.port}  (data0={DATA0})")
    import shoptournament
    sched = shoptournament._schedule()
    if sched:
        end = max(e["EndDate"] for e in sched)
        if end <= (datetime.datetime.now() + datetime.timedelta(days=14)).strftime("%Y/%m/%d %H:%M:%S"):
            print(f"!! Shop Tournament schedule ends {end}: run  python tools\asset_mods.py  and restart")
    import cloud
    cloud.start()
    PooledHTTPServer((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
