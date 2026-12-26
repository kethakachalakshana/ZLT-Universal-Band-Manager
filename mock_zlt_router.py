import base64
import hashlib
import json
import random
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

PROFILES = {
    "1": {
        "name": "ZLT S10 (SLT-Mobitel V3)",
        "model": "ZLT S10",
        "firmware": "S10_1.05.3",
        "auth": "base64_pw",     # username plain, password base64
        "band_width": 8,
        "state_on": "yes",
        "state_off": "no",
        "zeact_key": "zeact",
        "available_bands": {
            3: (-92, 14.5, "306101"),
            8: (-104, 2.5, "306122"),
            40: (-98, 9.0, "306140"),
        },
    },
    "2": {
        "name": "ZLT S10G (Legacy 6-Byte / 1-0 / react)",
        "model": "ZLT S10G",
        "firmware": "S10G_2.03.1",
        "auth": "base64_both",   # username & password both base64
        "band_width": 6,
        "state_on": "1",
        "state_off": "0",
        "zeact_key": "react",
        "available_bands": {
            1: (-95, 11.2, "410201"),
            3: (-89, 17.8, "410203"),
            41: (-101, 6.4, "410241"),
        },
    },
    "3": {
        "name": "ZLT S12 Pro (Modern SHA-256 + LD Salt)",
        "model": "ZLT S12 Pro",
        "firmware": "S12_3.11.0",
        "auth": "sha256_ld",     # SHA256(SHA256(pw).upper() + LD).upper()
        "band_width": 8,
        "state_on": "yes",
        "state_off": "no",
        "zeact_key": "zeact",
        "available_bands": {
            1: (-99, 8.5, "550101"),
            3: (-94, 12.0, "550103"),
            8: (-88, 7.2, "550108"),
            40: (-91, 18.4, "550140"),
        },
    },
}

VALID_USER = "admin"
VALID_PASS = "admin"
LD_SALT = "A1B2C3D4E5F6"


class RouterState:
    def __init__(self, profile):
        self.profile = profile
        self.logged_in = False
        self.locked = False
        self.locked_bands = []
        self.active_band = next(iter(profile["available_bands"].keys()))


def decode_band_list(raw, expected_width):
    parts = [p.strip() for p in raw.split(",") if p.strip() != ""]
    if len(parts) != expected_width:
        return None, f"Expected {expected_width} bytes, got {len(parts)} ({raw})"
    mask = 0
    for i, p in enumerate(parts):
        val = int(p)
        if not (0 <= val <= 255):
            return None, f"Byte out of range: {val}"
        mask |= (val << (8 * i))
    bands = [b for b in range(1, expected_width * 8 + 1) if mask & (1 << (b - 1))]
    return bands, None


def make_handler(state: RouterState):
    p = state.profile

    class MockZLTHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass  # keep console clean for our validation logs

        def _send_json(self, obj, code=200):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_js(self, text):
            body = text.encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            # 1) Mock JS files for auto-discovery
            if path == "/js/service.js":
                js = (
                    "function setLockBandInfo(params){\n"
                    "  requestParams.goformId = 'TZ_SET_LOCK_BAND';\n"
                    f"  requestParams.{p['zeact_key']} = params.{p['zeact_key']};\n"
                    "}"
                )
                print(f"[GET] /js/service.js -> advertised key='{p['zeact_key']}'")
                return self._send_js(js)

            if path == "/js/system/frequency.js":
                js = (
                    f"var band_width = {p['band_width']};\n"
                    "service.setLockBandInfo({\n"
                    f"  band_state: en ? \"{p['state_on']}\" : \"{p['state_off']}\",\n"
                    "  band_list: getBandList()\n"
                    "});"
                )
                print(
                    f"[GET] /js/system/frequency.js -> advertised "
                    f"band_width={p['band_width']}, state={p['state_on']}/{p['state_off']}"
                )
                return self._send_js(js)

            if path == "/js/login.js":
                js = (
                    "function login() { var pw = sha256(p); }"
                    if p["auth"] == "sha256_ld"
                    else "function login() { var pw = Base64.encode(p); }"
                )
                return self._send_js(js)

            # 2) Mock GET API commands
            if path == "/goform/goform_get_cmd_process":
                cmds = [c.strip() for c in qs.get("cmd", [""])[0].split(",") if c.strip()]
                resp = {}
                for c in cmds:
                    if c == "loginfo":
                        resp[c] = "ok" if state.logged_in else ""
                    elif c == "LD":
                        resp[c] = LD_SALT
                    elif c == "model_name":
                        resp[c] = p["model"]
                    elif c == "tz_firmware_version":
                        resp[c] = p["firmware"]
                    elif c == "lte_band":
                        resp[c] = str(state.active_band) if state.active_band else ""
                    elif c == "lte_rsrp":
                        if state.active_band in p["available_bands"]:
                            base_rsrp = p["available_bands"][state.active_band][0]
                            resp[c] = str(base_rsrp + random.randint(-1, 1))
                        else:
                            resp[c] = ""
                    elif c in ("lte_snr", "lte_sinr"):
                        if state.active_band in p["available_bands"]:
                            base_sinr = p["available_bands"][state.active_band][1]
                            resp[c] = f"{base_sinr + random.uniform(-0.3, 0.3):.2f}"
                        else:
                            resp[c] = ""
                    elif c == "cell_id":
                        if state.active_band in p["available_bands"]:
                            resp[c] = p["available_bands"][state.active_band][2]
                        else:
                            resp[c] = ""
                    else:
                        resp[c] = ""
                return self._send_json(resp)

            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length).decode("utf-8", errors="ignore")
            form = {k: v[0] for k, v in parse_qs(raw_body, keep_blank_values=True).items()}
            cmd = form.get("goformId", "")

            if cmd == "LOGIN":
                u = form.get("username")
                pw = form.get("password")
                if u is None:
                    print("[FAIL] LOGIN missing 'username' — real ZLT S10 would REBOOT!")
                    return self._send_json({"result": "1"})

                u_b64 = base64.b64encode(VALID_USER.encode()).decode()
                p_b64 = base64.b64encode(VALID_PASS.encode()).decode()
                h1 = hashlib.sha256(VALID_PASS.encode()).hexdigest().upper()
                h2 = hashlib.sha256((h1 + LD_SALT).encode()).hexdigest().upper()

                ok = (
                    (p["auth"] == "base64_pw" and u == VALID_USER and pw == p_b64)
                    or (p["auth"] == "base64_both" and u == u_b64 and pw == p_b64)
                    or (p["auth"] == "sha256_ld" and u == VALID_USER and pw == h2)
                )
                if ok:
                    state.logged_in = True
                    print(f"[PASS] LOGIN accepted using '{p['auth']}'!")
                    return self._send_json({"result": "0"})
                else:
                    print(f"[INFO] LOGIN attempt rejected (got user='{u}', expected mode='{p['auth']}')")
                    return self._send_json({"result": "1"})

            if cmd == "TZ_GET_LOCK_BAND":
                return self._send_json({
                    "band_state": p["state_on"] if state.locked else p["state_off"]
                })

            if cmd == "TZ_SET_LOCK_BAND":
                if not state.logged_in:
                    print("[FAIL] TZ_SET_LOCK_BAND called before login!")
                    return self._send_json({"result": "failure"})

                st = form.get("band_state", "")
                bl = form.get("band_list", "")
                zk = p["zeact_key"]

                # Strict validation against router profile
                if st not in (p["state_on"], p["state_off"]):
                    print(f"[FAIL] Wrong band_state='{st}' (expected '{p['state_on']}' or '{p['state_off']}')")
                    return self._send_json({"result": "failure"})

                if zk not in form:
                    print(f"[FAIL] Missing required key '{zk}' (got keys: {list(form.keys())})")
                    return self._send_json({"result": "failure"})

                bands, err = decode_band_list(bl, p["band_width"])
                if err:
                    print(f"[FAIL] Invalid band_list: {err}")
                    return self._send_json({"result": "failure"})

                if st == p["state_on"]:
                    state.locked = True
                    state.locked_bands = bands
                    matched = [b for b in bands if b in p["available_bands"]]
                    state.active_band = matched[0] if matched else None
                    print(
                        f"[PASS] LOCK bands={bands} | {p['band_width']}B='{bl}' | "
                        f"state='{st}' | {zk}='{form[zk]}' -> active={state.active_band}"
                    )
                else:
                    state.locked = False
                    state.locked_bands = []
                    state.active_band = next(iter(p["available_bands"].keys()))
                    print(f"[PASS] UNLOCK / AUTO | state='{st}' -> active={state.active_band}")

                return self._send_json({"result": "0"})

            self._send_json({"result": "unknown"})

    return MockZLTHandler


if __name__ == "__main__":
    print("=== Mock ZLT Router Simulator ===")
    for k, v in PROFILES.items():
        print(f"  [{k}] {v['name']}")
    choice = sys.argv[1] if len(sys.argv) > 1 else input("\nSelect router profile (1/2/3): ").strip()
    profile = PROFILES.get(choice, PROFILES["1"])

    port = 8080
    state = RouterState(profile)
    server = HTTPServer(("127.0.0.1", port), make_handler(state))
    print(f"\nSimulating: {profile['name']}")
    print(f"Running on: 127.0.0.1:{port}  (User: {VALID_USER} | Pass: {VALID_PASS})")
    print("App එකේ IP box එකේ '127.0.0.1:8080' ගහලා CONNECT ඔබන්න. (Stop: Ctrl+C)\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nSimulator stopped.")