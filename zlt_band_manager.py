import base64
import ctypes
import hashlib
import os
import re
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
from collections import deque
from tkinter import messagebox
import requests

# --- Neon Dark Color Palette ---
BG_MAIN = "#080C14"
BG_CARD = "#0F1624"
BG_INNER = "#141E30"
BG_CONSOLE = "#05080F"

BORDER_DIM = "#1E2D45"
NEON_CYAN = "#00F5D4"
NEON_BLUE = "#00BBF9"
NEON_GREEN = "#00FF9D"
NEON_PINK = "#FF2E63"
NEON_AMBER = "#FFB703"
NEON_PURPLE = "#A855F7"

TEXT_PRIMARY = "#F1F5F9"
TEXT_MUTED = "#7B8CA8"

COMMON_ZLT_GATEWAYS = {
    "192.168.0.1",
    "192.168.1.1",
    "192.168.8.1",
    "192.168.100.1",
    "192.168.254.254",
}

ALL_BANDS = [
    (1, "2100 MHz", "FDD"),
    (3, "1800 MHz", "FDD"),
    (5, "850 MHz", "FDD"),
    (8, "900 MHz", "FDD"),
    (38, "2600 MHz", "TDD"),
    (40, "2300 MHz", "TDD"),
    (41, "2500 MHz", "TDD"),
]


def resource_path(filename):
    """Returns absolute path to bundled resources for both script and PyInstaller .exe."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, filename)


def detect_router_ip():
    """Auto-detects Windows default gateway if it matches a common ZLT subnet."""
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.check_output(
            ["ipconfig"], text=True, stderr=subprocess.DEVNULL,
            timeout=1.5, creationflags=flags
        )
        for m in re.finditer(r"Default Gateway[.\s]*:\s*(\d+\.\d+\.\d+\.\d+)", out):
            gw = m.group(1).strip()
            if gw in COMMON_ZLT_GATEWAYS:
                return gw
    except Exception:
        pass
    return "192.168.0.1"


def normalize_host(raw_ip):
    ip = (raw_ip or "").strip()
    ip = re.sub(r"^https?://", "", ip, flags=re.I).rstrip("/")
    return ip or "192.168.0.1"


def build_band_list(bands, band_width=8):
    mask = 0
    for b in bands:
        mask |= (1 << (b - 1))
    return ",".join(str((mask >> (8 * i)) & 0xFF) for i in range(band_width))


def get_zeact(bands):
    has_tdd = any(33 <= b <= 43 for b in bands)
    has_fdd = any(1 <= b <= 25 for b in bands)
    if has_tdd:
        return "2"
    if has_fdd:
        return "1"
    return "0"


def parse_band_num(raw):
    m = re.search(r"\d+", str(raw or ""))
    return int(m.group(0)) if m else None


def parse_rsrp(raw):
    try:
        val = float(str(raw).strip())
        if val == 0:
            return None
        val = -abs(val) if val > 0 else val
        if val <= -140 or val > -30:
            return None
        return val
    except (ValueError, TypeError):
        return None


def parse_sinr(raw):
    try:
        return float(str(raw).strip())
    except (ValueError, TypeError):
        return None


def measure_tcp_ping(timeout=1.2):
    """Lightweight internet connectivity + latency check (ms)."""
    for host in ("1.1.1.1", "8.8.8.8"):
        t0 = time.perf_counter()
        try:
            with socket.create_connection((host, 53), timeout=timeout):
                return (time.perf_counter() - t0) * 1000.0
        except OSError:
            continue
    return None


def score_band(band_num, rsrp, sinr, ping_ms):
    """Composite LTE quality score balancing SINR, RSRP stability, and latency."""
    sinr_val = sinr if sinr is not None else 0.0
    sinr_clamped = max(-10.0, min(30.0, sinr_val))
    rsrp_clamped = max(-125.0, min(-70.0, rsrp))

    score = (sinr_clamped * 3.0) + ((rsrp_clamped + 125.0) * 1.15)
    if ping_ms is not None:
        score += max(2.0, 18.0 - (ping_ms / 25.0))
    else:
        score -= 22.0

    if band_num in (3, 1, 40, 38, 41):
        score += 3.0

    return round(score, 2)


def enable_windows_dark_titlebar(root):
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        val = ctypes.c_int(1)
        res = ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 20, ctypes.byref(val), ctypes.sizeof(val)
        )
        if res != 0:
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 19, ctypes.byref(val), ctypes.sizeof(val)
            )
    except Exception:
        pass


class UniversalZLTRouter:
    """Universal API client for Tozed ZLT S10 / S10G / S12 routers."""

    def __init__(self, host="192.168.0.1", username="admin", password="admin"):
        self.host = normalize_host(host)
        self.base_url = f"http://{self.host}"
        self.get_url = f"{self.base_url}/goform/goform_get_cmd_process"
        self.set_url = f"{self.base_url}/goform/goform_set_cmd_process"

        self.session = requests.Session()
        self.session.headers.update({
            "Referer": f"{self.base_url}/main.html",
            "Origin": self.base_url,
            "X-Requested-With": "XMLHttpRequest",
            "User-Agent": "Mozilla/5.0"
        })
        self.username = username
        self.password = password

        # Auto-discovered firmware profile (safe defaults for ZLT S10)
        self.profile = {
            "model": "ZLT LTE CPE",
            "firmware": "Unknown",
            "band_width": 8,
            "state_on": "yes",
            "state_off": "no",
            "zeact_key": "zeact",
            "set_cmd": "TZ_SET_LOCK_BAND",
            "get_cmd": "TZ_GET_LOCK_BAND",
            "uses_sha256": False,
        }

    def is_logged_in(self):
        try:
            r = self.session.get(
                self.get_url,
                params={"isTest": "false", "cmd": "loginfo"},
                timeout=4
            )
            val = str(r.json().get("loginfo", "")).strip().lower()
            return val in ("ok", "1", "2", "true")
        except Exception:
            return False

    def _discover_firmware_profile(self):
        """Safely reads router JS & info endpoints (GET only) to adapt to any ZLT firmware."""
        # 1) Inspect service.js for exact goformId and zeact/react parameter
        try:
            r = self.session.get(f"{self.base_url}/js/service.js", timeout=4)
            if r.ok:
                txt = r.text
                k = txt.find("TZ_SET_LOCK_BAND")
                if k != -1:
                    seg = txt[k:k + 550]
                    if "requestParams.react" in seg and "requestParams.zeact" not in seg:
                        self.profile["zeact_key"] = "react"
                    else:
                        self.profile["zeact_key"] = "zeact"
        except Exception:
            pass

        # 2) Inspect frequency.js for band_width and band_state ("yes"/"no" vs "1"/"0")
        freq_paths = (
            "/js/system/frequency.js",
            "/js/adm/frequency.js",
            "/js/network/frequency.js",
            "/js/system/band_lock.js",
        )
        for path in freq_paths:
            try:
                r = self.session.get(f"{self.base_url}{path}", timeout=4)
                if not r.ok or "setLockBandInfo" not in r.text:
                    continue
                ftxt = r.text

                bw_m = re.search(r"band_width\s*=\s*(\d+)", ftxt)
                if bw_m:
                    bw = int(bw_m.group(1))
                    if 4 <= bw <= 16:
                        self.profile["band_width"] = bw

                st_m = re.search(r"band_state\s*:\s*([^\n,]+)", ftxt)
                if st_m:
                    expr = st_m.group(1)
                    if '"yes"' in expr or "'yes'" in expr:
                        self.profile["state_on"], self.profile["state_off"] = "yes", "no"
                    elif '"1"' in expr or "'1'" in expr:
                        self.profile["state_on"], self.profile["state_off"] = "1", "0"
                    elif '"enable"' in expr or "'enable'" in expr:
                        self.profile["state_on"], self.profile["state_off"] = "enable", "disable"
                break
            except Exception:
                continue

        # 3) Inspect login.js to check if SHA-256 auth is preferred
        for path in ("/js/login.js", "/js/adm/login.js", "/js/status/login.js"):
            try:
                r = self.session.get(f"{self.base_url}{path}", timeout=3)
                if r.ok and "login" in r.text.lower():
                    if "sha256" in r.text.lower():
                        self.profile["uses_sha256"] = True
                    break
            except Exception:
                continue

    def fetch_device_info(self):
        """Reads router model & firmware version for display."""
        try:
            r = self.session.get(
                self.get_url,
                params={
                    "isTest": "false",
                    "cmd": (
                        "device_model,real_model,tz_device_model,model_name,"
                        "hardware_version,software_version,tz_software_version,"
                        "tz_firmware_version,cr_version,wa_inner_version"
                    ),
                    "multi_data": "1"
                },
                timeout=4
            )
            data = r.json()

            raw_model = (
                data.get("device_model")
                or data.get("real_model")
                or data.get("tz_device_model")
                or data.get("model_name")
                or data.get("hardware_version")
                or "ZLT LTE CPE"
            ).strip()

            # Map Tozed internal chipset codenames to commercial router names
            if raw_model.upper().startswith("ML100"):
                model = f"ZLT S10 ({raw_model})"
            else:
                model = raw_model

            fw = (
                data.get("software_version")
                or data.get("tz_software_version")
                or data.get("tz_firmware_version")
                or data.get("cr_version")
                or data.get("wa_inner_version")
                or "Standard"
            ).strip()

            if len(fw) > 22:
                fw = fw[:22] + "…"

            if model:
                self.profile["model"] = model
            if fw:
                self.profile["firmware"] = fw
        except Exception:
            pass

    def _get_ld_salt(self):
        try:
            r = self.session.get(
                self.get_url,
                params={"isTest": "false", "cmd": "LD"},
                timeout=3
            )
            return str(r.json().get("LD", "") or "").strip()
        except Exception:
            return ""

    def login(self):
        # Always discover firmware profile via safe GET first
        self._discover_firmware_profile()

        if self.is_logged_in():
            self.fetch_device_info()
            return True, "Active session"

        u_plain = self.username
        p_plain = self.password
        u_b64 = base64.b64encode(u_plain.encode()).decode()
        p_b64 = base64.b64encode(p_plain.encode()).decode()

        attempts = [
            ("base64_pw", u_plain, p_b64),
            ("base64_both", u_b64, p_b64),
        ]

        # Add SHA-256 support for newer ZLT S10G / S12 firmwares
        ld = self._get_ld_salt() if self.profile["uses_sha256"] else ""
        h1_up = hashlib.sha256(p_plain.encode()).hexdigest().upper()
        sha_attempts = []
        if ld:
            h2_up = hashlib.sha256((h1_up + ld).encode()).hexdigest().upper()
            sha_attempts.append(("sha256_ld", u_plain, h2_up))
        sha_attempts.append(("sha256", u_plain, h1_up))

        if self.profile["uses_sha256"]:
            attempts = sha_attempts + attempts + [("plain", u_plain, p_plain)]
        else:
            attempts = attempts + [("plain", u_plain, p_plain)] + sha_attempts

        last_resp = {}
        for mode, user_val, pw_val in attempts:
            payload = {
                "isTest": "false",
                "goformId": "LOGIN",
                "username": user_val,
                "password": pw_val,
            }
            r = self.session.post(self.set_url, data=payload, timeout=6)
            data = r.json()
            last_resp = data
            res = str(data.get("result", "")).strip().lower()

            if res in ("0", "success", "true") or self.is_logged_in():
                self.fetch_device_info()
                return True, f"Auth: {mode}"

            if res == "2":
                return False, "Browser session active — Chrome එකෙන් Logout වෙලා ආයෙ Connect ඔබන්න."

        return False, f"Invalid credentials (Router: {last_resp})"

    def get_signal(self):
        params = {
            "isTest": "false",
            "cmd": "lte_band,lte_rsrp,lte_rsrq,lte_snr,lte_sinr,cell_id,network_type",
            "multi_data": "1"
        }
        r = self.session.get(self.get_url, params=params, timeout=5)
        return r.json()

    def get_lock_status(self):
        r = self.session.post(
            self.set_url,
            data={"isTest": "false", "goformId": self.profile["get_cmd"]},
            timeout=5
        )
        return r.json()

    def set_lock_bands(self, bands, enable=True):
        bw = self.profile["band_width"]
        band_list = (
            build_band_list(bands, band_width=bw)
            if enable else ",".join(["0"] * bw)
        )
        zeact = get_zeact(bands) if enable else "0"
        state_val = self.profile["state_on"] if enable else self.profile["state_off"]

        payload = {
            "isTest": "false",
            "goformId": self.profile["set_cmd"],
            "band_state": state_val,
            "band_list": band_list,
            "wcdma_list": "0,0,0",
            "tds_list": "0,0,0",
            self.profile["zeact_key"]: zeact
        }
        r = self.session.post(self.set_url, data=payload, timeout=10)
        return r.json()


class NeonBandCard(tk.Frame):
    """Compact 2-line clickable neon-outlined toggle tile for LTE bands."""

    def __init__(self, parent, band_num, freq_label, mode_label, on_toggle=None):
        super().__init__(
            parent,
            bg=BG_INNER,
            highlightthickness=1,
            highlightbackground=BORDER_DIM,
            cursor="hand2"
        )
        self.band_num = band_num
        self.default_freq = freq_label
        self.default_mode = mode_label
        self.mode_col = NEON_BLUE if mode_label == "FDD" else NEON_PURPLE
        self.selected = False
        self.scan_state = "normal"  # normal | scanning | ok | nosig | best
        self.on_toggle = on_toggle

        self.inner = tk.Frame(self, bg=BG_INNER, padx=8, pady=5, cursor="hand2")
        self.inner.pack(fill="both", expand=True)

        self.top_row = tk.Frame(self.inner, bg=BG_INNER, cursor="hand2")
        self.top_row.pack(fill="x")

        self.lbl_dot = tk.Label(
            self.top_row, text="○", bg=BG_INNER, fg=TEXT_MUTED,
            font=("Segoe UI", 9, "bold"), cursor="hand2"
        )
        self.lbl_dot.pack(side="left", padx=(0, 4))

        self.lbl_band = tk.Label(
            self.top_row, text=f"B{band_num}", bg=BG_INNER, fg=TEXT_PRIMARY,
            font=("Segoe UI", 10, "bold"), cursor="hand2"
        )
        self.lbl_band.pack(side="left")

        self.lbl_mode = tk.Label(
            self.top_row, text=mode_label, bg=BG_INNER, fg=self.mode_col,
            font=("Consolas", 7, "bold"), cursor="hand2"
        )
        self.lbl_mode.pack(side="right")

        self.lbl_freq = tk.Label(
            self.inner, text=freq_label, bg=BG_INNER, fg=TEXT_MUTED,
            font=("Consolas", 8), cursor="hand2", anchor="w"
        )
        self.lbl_freq.pack(fill="x", pady=(1, 0))

        widgets = (
            self, self.inner, self.top_row,
            self.lbl_dot, self.lbl_band, self.lbl_mode, self.lbl_freq
        )
        for w in widgets:
            w.bind("<Button-1>", self._toggle)
            w.bind("<Enter>", self._on_enter)
            w.bind("<Leave>", self._on_leave)

    def _toggle(self, _event=None):
        if self.scan_state == "scanning":
            return
        self.selected = not self.selected
        if self.scan_state == "best" and not self.selected:
            self.scan_state = "ok"
        self._refresh_style()
        if self.on_toggle:
            self.on_toggle()

    def set_selected(self, state):
        self.selected = bool(state)
        self._refresh_style()

    def reset_scan_info(self):
        self.scan_state = "normal"
        self.lbl_mode.config(text=self.default_mode)
        self.lbl_freq.config(text=self.default_freq)
        self._refresh_style()

    def set_scan_state(self, state, sub_text=None, badge_text=None):
        self.scan_state = state
        if sub_text is not None:
            self.lbl_freq.config(text=sub_text)
        if badge_text is not None:
            self.lbl_mode.config(text=badge_text)
        else:
            self.lbl_mode.config(text=self.default_mode)
        self._refresh_style()

    def _on_enter(self, _event=None):
        if not self.selected and self.scan_state != "scanning":
            self.config(highlightbackground=NEON_BLUE)

    def _on_leave(self, _event=None):
        if not self.selected and self.scan_state != "scanning":
            self._refresh_style()

    def _refresh_style(self):
        if self.scan_state == "scanning":
            bg, border = "#2A200B", NEON_AMBER
            dot_t, dot_c = "◉", NEON_AMBER
            band_c, mode_c, freq_c = NEON_AMBER, NEON_AMBER, "#FDE68A"
        elif self.selected or self.scan_state == "best":
            bg, border = "#0A2A32", NEON_CYAN
            dot_t, dot_c = "●", NEON_CYAN
            band_c, mode_c, freq_c = NEON_CYAN, NEON_GREEN, "#9BECE0"
        elif self.scan_state == "nosig":
            bg, border = "#121622", "#262D40"
            dot_t, dot_c = "✕", NEON_PINK
            band_c, mode_c, freq_c = "#5C6880", "#5C6880", "#7A4658"
        elif self.scan_state == "ok":
            bg, border = BG_INNER, "#264653"
            dot_t, dot_c = "○", NEON_GREEN
            band_c, mode_c, freq_c = TEXT_PRIMARY, self.mode_col, "#9ADBC4"
        else:
            bg, border = BG_INNER, BORDER_DIM
            dot_t, dot_c = "○", TEXT_MUTED
            band_c, mode_c, freq_c = TEXT_PRIMARY, self.mode_col, TEXT_MUTED

        self.config(bg=bg, highlightbackground=border)
        self.inner.config(bg=bg)
        self.top_row.config(bg=bg)
        self.lbl_dot.config(text=dot_t, bg=bg, fg=dot_c)
        self.lbl_band.config(bg=bg, fg=band_c)
        self.lbl_mode.config(bg=bg, fg=mode_c)
        self.lbl_freq.config(bg=bg, fg=freq_c)


class BandLockerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("ZLT Universal Band Manager v2.0")
        try:
            ico = resource_path("app.ico")
            if os.path.exists(ico):
                self.root.iconbitmap(ico)
        except Exception:
            pass

        self.root.configure(bg=BG_MAIN)
        self.root.resizable(False, False)

        self.alive = True
        self.router = None
        self.running = False
        self.scanning = False
        self.scan_cancel = False
        self.rsrp_history = deque(maxlen=36)

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._build_ui()
        self._fit_and_center()
        enable_windows_dark_titlebar(self.root)

    def _safe_after(self, func):
        if self.alive:
            try:
                self.root.after(0, func)
            except tk.TclError:
                pass

    def _fit_and_center(self):
        self.root.update_idletasks()
        w = max(610, self.root.winfo_reqwidth())
        h = self.root.winfo_reqheight()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - 20)
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _make_card(self, parent, accent_color=None, pad_y=8):
        wrapper = tk.Frame(
            parent,
            bg=BG_CARD,
            highlightthickness=1,
            highlightbackground=BORDER_DIM
        )
        wrapper.pack(fill="x", padx=14, pady=(0, 8))
        if accent_color:
            tk.Frame(wrapper, bg=accent_color, height=2).pack(fill="x")
        body = tk.Frame(wrapper, bg=BG_CARD, padx=12, pady=pad_y)
        body.pack(fill="both", expand=True)
        return body

    def _build_ui(self):
        # --- Top Neon Accent Line ---
        tk.Frame(self.root, bg=NEON_CYAN, height=2).pack(fill="x")

        # --- Header ---
        hdr = tk.Frame(self.root, bg=BG_MAIN, padx=14, pady=8)
        hdr.pack(fill="x")

        title_col = tk.Frame(hdr, bg=BG_MAIN)
        title_col.pack(side="left")

        title_line = tk.Frame(title_col, bg=BG_MAIN)
        title_line.pack(anchor="w")

        tk.Label(
            title_line, text="⚡ ZLT BAND MANAGER",
            bg=BG_MAIN, fg=TEXT_PRIMARY, font=("Segoe UI", 12, "bold")
        ).pack(side="left")

        tk.Label(
            title_line, text=" v2.0 UNIVERSAL ",
            bg="#151030", fg=NEON_PURPLE, font=("Consolas", 8, "bold"),
            padx=4, pady=1
        ).pack(side="left", padx=(8, 0))

        self.lbl_subtitle = tk.Label(
            title_col, text="ZLT S10 / S10G / S12  ·  AUTO-ADAPTIVE LTE CONTROLLER",
            bg=BG_MAIN, fg=TEXT_MUTED, font=("Consolas", 8)
        )
        self.lbl_subtitle.pack(anchor="w", pady=(1, 0))

        self.pill_frame = tk.Frame(
            hdr, bg="#26111B", highlightthickness=1, highlightbackground=NEON_PINK
        )
        self.pill_frame.pack(side="right", pady=2)
        self.lbl_conn = tk.Label(
            self.pill_frame, text="● OFFLINE", bg="#26111B", fg=NEON_PINK,
            font=("Consolas", 9, "bold"), padx=10, pady=3
        )
        self.lbl_conn.pack()

        # --- Universal Login Card (IP + User + Pass + Connect) ---
        login_body = self._make_card(self.root, accent_color=NEON_BLUE, pad_y=7)

        tk.Label(
            login_body, text="IP", bg=BG_CARD, fg=TEXT_MUTED,
            font=("Consolas", 8, "bold")
        ).pack(side="left", padx=(0, 5))

        self.ip_var = tk.StringVar(value=detect_router_ip())
        ip_wrap, ip_entry = self._make_entry(login_body, self.ip_var, width=14, return_entry=True)
        ip_wrap.pack(side="left", padx=(0, 10))
        ip_entry.bind("<Return>", lambda _e: self.connect_router())

        tk.Label(
            login_body, text="USER", bg=BG_CARD, fg=TEXT_MUTED,
            font=("Consolas", 8, "bold")
        ).pack(side="left", padx=(0, 5))

        self.user_var = tk.StringVar(value="admin")
        self._make_entry(login_body, self.user_var, width=8).pack(side="left", padx=(0, 10))

        tk.Label(
            login_body, text="PASS", bg=BG_CARD, fg=TEXT_MUTED,
            font=("Consolas", 8, "bold")
        ).pack(side="left", padx=(0, 5))

        self.pw_var = tk.StringVar(value="admin")
        pw_wrap, pw_entry = self._make_entry(
            login_body, self.pw_var, width=10, show="●", return_entry=True
        )
        pw_wrap.pack(side="left", padx=(0, 10))
        pw_entry.bind("<Return>", lambda _e: self.connect_router())

        self.btn_login = tk.Button(
            login_body, text="CONNECT", command=self.connect_router,
            bg=NEON_BLUE, fg="#04101A", activebackground="#48D1FF",
            activeforeground="#04101A", bd=0, relief="flat",
            font=("Segoe UI", 9, "bold"), padx=12, pady=4, cursor="hand2"
        )
        self.btn_login.pack(side="right")

        # --- Live Telemetry Card ---
        sig_body = self._make_card(self.root, accent_color=NEON_CYAN, pad_y=8)

        top_sig = tk.Frame(sig_body, bg=BG_CARD)
        top_sig.pack(fill="x", pady=(0, 7))

        band_box = tk.Frame(top_sig, bg=BG_CARD)
        band_box.pack(side="left")

        band_hdr = tk.Frame(band_box, bg=BG_CARD)
        band_hdr.pack(anchor="w")

        tk.Label(
            band_hdr, text="ACTIVE LTE BAND", bg=BG_CARD, fg=TEXT_MUTED,
            font=("Consolas", 8, "bold")
        ).pack(side="left")

        self.lbl_lock_mode = tk.Label(
            band_hdr, text=" · MODE: --", bg=BG_CARD, fg=TEXT_MUTED,
            font=("Consolas", 8, "bold")
        )
        self.lbl_lock_mode.pack(side="left")

        self.lbl_band = tk.Label(
            band_box, text="BAND --", bg=BG_CARD, fg=NEON_CYAN,
            font=("Segoe UI", 18, "bold")
        )
        self.lbl_band.pack(anchor="w")

        qual_box = tk.Frame(top_sig, bg=BG_CARD)
        qual_box.pack(side="right", anchor="s")

        self.lbl_quality = tk.Label(
            qual_box, text="WAITING SIGNAL", bg=BG_CARD, fg=TEXT_MUTED,
            font=("Consolas", 9, "bold")
        )
        self.lbl_quality.pack(anchor="e")

        self.bar_canvas = tk.Canvas(
            qual_box, width=165, height=9, bg=BG_INNER,
            highlightthickness=1, highlightbackground=BORDER_DIM
        )
        self.bar_canvas.pack(pady=(3, 0))

        # 3 Mini Telemetry Tiles
        tiles = tk.Frame(sig_body, bg=BG_CARD)
        tiles.pack(fill="x", pady=(0, 7))
        tiles.columnconfigure((0, 1, 2), weight=1, uniform="t")

        self.lbl_rsrp = self._make_metric_tile(tiles, 0, "RSRP", "-- dBm", NEON_CYAN)
        self.lbl_sinr = self._make_metric_tile(tiles, 1, "SINR", "-- dB", NEON_GREEN)
        self.lbl_cell = self._make_metric_tile(tiles, 2, "CELL ID", "--", NEON_PURPLE)

        # Live Neon Sparkline Graph
        self.spark_canvas = tk.Canvas(
            sig_body, height=34, bg=BG_CONSOLE,
            highlightthickness=1, highlightbackground=BORDER_DIM
        )
        self.spark_canvas.pack(fill="x")
        self.spark_canvas.bind("<Configure>", lambda _e: self._draw_sparkline())

        # --- Band Selector Card (4x2 Compact Grid) ---
        band_body = self._make_card(self.root, accent_color=NEON_PURPLE, pad_y=8)

        hdr_band = tk.Frame(band_body, bg=BG_CARD)
        hdr_band.pack(fill="x", pady=(0, 5))
        tk.Label(
            hdr_band, text="SELECT LTE FREQUENCY BANDS", bg=BG_CARD, fg=TEXT_MUTED,
            font=("Consolas", 8, "bold")
        ).pack(side="left")
        self.lbl_sel_count = tk.Label(
            hdr_band, text="0 selected", bg=BG_CARD, fg=NEON_CYAN,
            font=("Consolas", 8, "bold")
        )
        self.lbl_sel_count.pack(side="right")

        grid = tk.Frame(band_body, bg=BG_CARD)
        grid.pack(fill="x")
        grid.columnconfigure((0, 1, 2, 3), weight=1, uniform="b")

        self.band_cards = {}
        for idx, (b_num, freq, mode) in enumerate(ALL_BANDS):
            r, c = divmod(idx, 4)
            card = NeonBandCard(grid, b_num, freq, mode, on_toggle=self._update_selected_count)
            card.grid(
                row=r, column=c, sticky="ew",
                padx=(0 if c == 0 else 4, 0 if c == 3 else 4),
                pady=3
            )
            self.band_cards[b_num] = card

        # 8th slot: Quick Clear selection button
        clear_wrap = tk.Frame(
            grid, bg="#151824", highlightthickness=1, highlightbackground=BORDER_DIM
        )
        clear_wrap.grid(row=1, column=3, sticky="nsew", padx=(4, 0), pady=3)
        self.btn_clear = tk.Button(
            clear_wrap, text="✕ CLEAR\nSELECTION", command=self.clear_selection,
            bg="#151824", fg=TEXT_MUTED, activebackground="#22283B",
            activeforeground=TEXT_PRIMARY, bd=0, relief="flat",
            font=("Consolas", 8, "bold"), cursor="hand2"
        )
        self.btn_clear.pack(fill="both", expand=True)

        # --- Primary Action Buttons ---
        act = tk.Frame(self.root, bg=BG_MAIN, padx=14)
        act.pack(fill="x", pady=(1, 7))
        act.columnconfigure((0, 1), weight=1, uniform="act")

        self.btn_lock = tk.Button(
            act, text="⚡  LOCK SELECTED BANDS", command=self.lock_selected,
            bg=NEON_CYAN, fg="#041216", activebackground="#5CFFE8",
            activeforeground="#041216", bd=0, relief="flat",
            font=("Segoe UI", 9, "bold"), pady=8, cursor="hand2"
        )
        self.btn_lock.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        unlock_wrap = tk.Frame(
            act, bg="#1C0E18", highlightthickness=1, highlightbackground=NEON_PINK
        )
        unlock_wrap.grid(row=0, column=1, sticky="ew", padx=(6, 0))
        self.btn_unlock = tk.Button(
            unlock_wrap, text="↺  UNLOCK / AUTO", command=self.unlock_all,
            bg="#1C0E18", fg=NEON_PINK, activebackground="#331526",
            activeforeground="#FF6B93", bd=0, relief="flat",
            font=("Segoe UI", 9, "bold"), pady=7, cursor="hand2"
        )
        self.btn_unlock.pack(fill="both", expand=True)

        # --- Auto Scan & Lock Best Band Button ---
        scan_row = tk.Frame(self.root, bg=BG_MAIN, padx=14)
        scan_row.pack(fill="x", pady=(0, 8))

        self.scan_wrap = tk.Frame(
            scan_row, bg="#17102E", highlightthickness=1, highlightbackground=NEON_PURPLE
        )
        self.scan_wrap.pack(fill="x")

        self.btn_scan = tk.Button(
            self.scan_wrap, text="★  AUTO SCAN ALL BANDS & LOCK BEST",
            command=self.toggle_auto_scan,
            bg="#17102E", fg="#D8B4FE", activebackground="#271A4D",
            activeforeground="#FFFFFF", bd=0, relief="flat",
            font=("Segoe UI", 9, "bold"), pady=8, cursor="hand2"
        )
        self.btn_scan.pack(fill="x")

        self.scan_prog = tk.Canvas(
            scan_row, height=4, bg=BG_INNER, highlightthickness=0
        )
        self.scan_prog.pack(fill="x", pady=(4, 0))

        # --- Console Status Bar ---
        console = tk.Frame(
            self.root, bg=BG_CONSOLE, highlightthickness=1, highlightbackground=BORDER_DIM
        )
        console.pack(fill="x", padx=14, pady=(0, 10))

        self.lbl_status = tk.Label(
            console,
            text=f"> Ready. Target router: {self.ip_var.get()} — click CONNECT to auto-detect firmware.",
            bg=BG_CONSOLE, fg=NEON_CYAN, font=("Consolas", 8),
            anchor="w", justify="left", wraplength=565, padx=10, pady=6
        )
        self.lbl_status.pack(fill="x")

    def _make_entry(self, parent, var, width=12, show="", return_entry=False):
        wrap = tk.Frame(
            parent, bg=BG_INNER, highlightthickness=1, highlightbackground=BORDER_DIM
        )
        entry = tk.Entry(
            wrap, textvariable=var, width=width, show=show,
            bg=BG_INNER, fg=TEXT_PRIMARY, insertbackground=NEON_CYAN,
            bd=0, relief="flat", font=("Consolas", 9)
        )
        entry.pack(padx=6, pady=4)
        entry.bind("<FocusIn>", lambda _e: wrap.config(highlightbackground=NEON_CYAN))
        entry.bind("<FocusOut>", lambda _e: wrap.config(highlightbackground=BORDER_DIM))
        if return_entry:
            return wrap, entry
        return wrap

    def _make_metric_tile(self, parent, col, label, init_val, color):
        tile = tk.Frame(
            parent, bg=BG_INNER, highlightthickness=1, highlightbackground=BORDER_DIM,
            padx=10, pady=4
        )
        pad_l = 0 if col == 0 else 4
        pad_r = 0 if col == 2 else 4
        tile.grid(row=0, column=col, sticky="ew", padx=(pad_l, pad_r))

        tk.Label(
            tile, text=label, bg=BG_INNER, fg=TEXT_MUTED, font=("Consolas", 8, "bold")
        ).pack(anchor="w")
        val_lbl = tk.Label(
            tile, text=init_val, bg=BG_INNER, fg=color, font=("Segoe UI", 11, "bold")
        )
        val_lbl.pack(anchor="w", pady=(1, 0))
        return val_lbl

    def clear_selection(self):
        if self.scanning:
            return
        for card in self.band_cards.values():
            card.set_selected(False)
            card.reset_scan_info()
        self._update_selected_count()

    def _update_selected_count(self):
        cnt = sum(1 for c in self.band_cards.values() if c.selected)
        self.lbl_sel_count.config(text=f"{cnt} selected")

    def _set_status(self, msg, color=NEON_CYAN):
        self.lbl_status.config(text=f"> {msg}", fg=color)

    def _set_lock_mode_badge(self, state_raw):
        val = str(state_raw or "").strip().lower()
        if val in ("yes", "1", "enable", "true"):
            self.lbl_lock_mode.config(text=" · LOCKED", fg=NEON_CYAN)
        elif val in ("no", "0", "disable", "false"):
            self.lbl_lock_mode.config(text=" · AUTO", fg=NEON_GREEN)
        else:
            self.lbl_lock_mode.config(text=" · MODE: --", fg=TEXT_MUTED)

    def _set_scan_progress(self, fraction, color=NEON_PURPLE):
        c = self.scan_prog
        c.delete("all")
        if fraction <= 0:
            return
        w = c.winfo_width() or 570
        c.create_rectangle(0, 0, int(w * min(1.0, fraction)), 4, fill=color, outline="")

    def _set_conn_pill(self, connected):
        if connected:
            self.pill_frame.config(bg="#09291E", highlightbackground=NEON_GREEN)
            self.lbl_conn.config(text="● ONLINE", bg="#09291E", fg=NEON_GREEN)
        else:
            self.pill_frame.config(bg="#26111B", highlightbackground=NEON_PINK)
            self.lbl_conn.config(text="● OFFLINE", bg="#26111B", fg=NEON_PINK)

    def _update_signal_bar(self, rsrp_val):
        self.bar_canvas.delete("all")
        if rsrp_val is None:
            self.lbl_quality.config(text="NO SIGNAL", fg=TEXT_MUTED)
            return

        pct = max(0.05, min(1.0, (rsrp_val + 120) / 45.0))
        if rsrp_val >= -90:
            col, label = NEON_GREEN, "EXCELLENT"
        elif rsrp_val >= -100:
            col, label = NEON_CYAN, "GOOD"
        elif rsrp_val >= -110:
            col, label = NEON_AMBER, "FAIR"
        else:
            col, label = NEON_PINK, "WEAK"

        self.lbl_quality.config(text=f"SIGNAL · {label}", fg=col)
        fill_w = int(163 * pct)
        self.bar_canvas.create_rectangle(1, 1, fill_w, 8, fill=col, outline="")

    def _draw_sparkline(self):
        c = self.spark_canvas
        c.delete("all")
        w = c.winfo_width()
        if w < 50:
            w = 540
        h = 34

        for y in (9, 17, 25):
            c.create_line(0, y, w, y, fill="#111B2E", dash=(2, 4))

        if len(self.rsrp_history) < 2:
            c.create_text(
                w // 2, h // 2, text="LIVE RSRP SIGNAL GRAPH",
                fill="#293A57", font=("Consolas", 8)
            )
            return

        vals = list(self.rsrp_history)
        lo, hi = -120.0, -75.0
        step = (w - 16) / max(1, (self.rsrp_history.maxlen - 1))
        start_x = w - 8 - step * (len(vals) - 1)

        pts = []
        for i, v in enumerate(vals):
            clamped = max(lo, min(hi, v))
            norm = (clamped - lo) / (hi - lo)
            x = start_x + i * step
            y = (h - 5) - norm * (h - 10)
            pts.extend((x, y))

        c.create_line(*pts, fill=NEON_CYAN, width=2, smooth=True)
        lx, ly = pts[-2], pts[-1]
        c.create_oval(lx - 3, ly - 3, lx + 3, ly + 3, fill=NEON_GREEN, outline=NEON_CYAN)

    def _apply_signal_ui(self, data):
        band = str(data.get("lte_band") or "--")
        rsrp_raw = str(data.get("lte_rsrp") or "--")
        sinr = str(data.get("lte_snr") or data.get("lte_sinr") or "--")
        cell = str(data.get("cell_id") or "--")
        rsrp_num = parse_rsrp(rsrp_raw)

        self.lbl_band.config(text=f"BAND {band}")
        self.lbl_rsrp.config(text=f"{rsrp_raw} dBm" if rsrp_raw != "--" else "-- dBm")
        self.lbl_sinr.config(text=f"{sinr} dB" if sinr != "--" else "-- dB")
        self.lbl_cell.config(text=cell)
        self._update_signal_bar(rsrp_num)
        if rsrp_num is not None:
            self.rsrp_history.append(rsrp_num)
            self._draw_sparkline()

    def connect_router(self):
        if self.scanning:
            return
        host = normalize_host(self.ip_var.get())
        self.ip_var.set(host)
        self.btn_login.config(state="disabled", text="...")
        self._set_status(f"Connecting to {host} & detecting firmware profile...", NEON_BLUE)
        self.router = UniversalZLTRouter(host, self.user_var.get().strip(), self.pw_var.get())
        threading.Thread(target=self._do_connect, daemon=True).start()

    def _do_connect(self):
        try:
            ok, msg = self.router.login()
            if ok:
                lock_state = None
                try:
                    lock_state = self.router.get_lock_status().get("band_state")
                except Exception:
                    pass

                p = self.router.profile
                sub = (
                    f"{p['model']}  ·  FW: {p['firmware']}  ·  "
                    f"{p['band_width']}B/{p['state_on'].upper()}  ·  {self.router.host}"
                )

                def on_ok():
                    self._set_conn_pill(True)
                    self.lbl_subtitle.config(text=sub, fg="#8FA6C9")
                    self._set_lock_mode_badge(lock_state)
                    self._set_status(
                        f"Connected ({msg}) | Profile: {p['band_width']}-byte, "
                        f"state={p['state_on']}/{p['state_off']}, key={p['zeact_key']}",
                        NEON_GREEN
                    )
                    self.btn_login.config(state="normal", text="RECONNECT")
                    if not self.running:
                        self.running = True
                        threading.Thread(target=self.poll_signal, daemon=True).start()

                self._safe_after(on_ok)
            else:
                def on_fail():
                    self._set_conn_pill(False)
                    self._set_status(msg, NEON_PINK)
                    self.btn_login.config(state="normal", text="CONNECT")
                    messagebox.showerror("Login Failed", msg)

                self._safe_after(on_fail)
        except Exception as e:
            err = str(e)

            def on_err():
                self._set_conn_pill(False)
                self._set_status(f"Connection Error ({self.router.host}): {err}", NEON_PINK)
                self.btn_login.config(state="normal", text="CONNECT")
                messagebox.showerror("Connection Error", err)

            self._safe_after(on_err)

    def poll_signal(self):
        while self.running and self.alive:
            if not self.scanning and self.router:
                try:
                    data = self.router.get_signal()
                    self._safe_after(lambda d=data: self._apply_signal_ui(d))
                except Exception:
                    pass
            time.sleep(2)

    def lock_selected(self):
        if not self.router:
            messagebox.showwarning("Not Connected", "මුලින්ම Router එකට Connect වෙන්න.")
            return
        if self.scanning:
            return
        selected = [b for b, card in self.band_cards.items() if card.selected]
        if not selected:
            messagebox.showwarning("No Band Selected", "අඩුම තරමේ එක Band එකක්වත් තෝරන්න.")
            return
        self._set_status(f"Locking Bands {selected}...", NEON_AMBER)
        threading.Thread(target=self._do_lock, args=(selected, True), daemon=True).start()

    def unlock_all(self):
        if not self.router:
            messagebox.showwarning("Not Connected", "මුලින්ම Router එකට Connect වෙන්න.")
            return
        if self.scanning:
            return
        self.clear_selection()
        self._set_status("Unlocking all bands (Auto mode)...", NEON_AMBER)
        threading.Thread(target=self._do_lock, args=([], False), daemon=True).start()

    def _do_lock(self, selected, enable):
        try:
            res = self.router.set_lock_bands(selected, enable=enable)
            status = self.router.get_lock_status()
            state = status.get("band_state", "?")
            if enable:
                msg = f"Locked Bands {selected} | SET: {res.get('result')} | state: {state}"
                col = NEON_GREEN
            else:
                msg = f"Unlocked (Auto) | SET: {res.get('result')} | state: {state}"
                col = NEON_CYAN
            self._safe_after(lambda: (
                self._set_lock_mode_badge(state),
                self._set_status(msg, col)
            ))
        except Exception as e:
            err = str(e)
            self._safe_after(lambda: (
                self._set_status(f"Error: {err}", NEON_PINK),
                messagebox.showerror("Error", err)
            ))

    # --- AUTO SCAN & LOCK BEST BAND ---
    def toggle_auto_scan(self):
        if not self.router:
            messagebox.showwarning("Not Connected", "මුලින්ම Router එකට Connect වෙන්න.")
            return

        if self.scanning:
            self.scan_cancel = True
            self._set_status("Stopping auto scan...", NEON_AMBER)
            return

        self.scanning = True
        self.scan_cancel = False
        self._set_scan_ui_mode(True)
        threading.Thread(target=self._run_auto_scan, daemon=True).start()

    def _set_scan_ui_mode(self, active):
        if active:
            self.btn_lock.config(state="disabled")
            self.btn_unlock.config(state="disabled")
            self.btn_clear.config(state="disabled")
            self.btn_login.config(state="disabled")
            self.scan_wrap.config(bg="#2A1D0A", highlightbackground=NEON_AMBER)
            self.btn_scan.config(
                text="■  STOP AUTO SCAN", bg="#2A1D0A", fg=NEON_AMBER,
                activebackground="#3D2B10", activeforeground="#FDE68A"
            )
            for card in self.band_cards.values():
                card.set_selected(False)
                card.reset_scan_info()
            self._update_selected_count()
            self._set_scan_progress(0.03, NEON_AMBER)
        else:
            self.btn_lock.config(state="normal")
            self.btn_unlock.config(state="normal")
            self.btn_clear.config(state="normal")
            self.btn_login.config(state="normal")
            self.scan_wrap.config(bg="#17102E", highlightbackground=NEON_PURPLE)
            self.btn_scan.config(
                text="★  AUTO SCAN ALL BANDS & LOCK BEST",
                bg="#17102E", fg="#D8B4FE",
                activebackground="#271A4D", activeforeground="#FFFFFF"
            )

    def _sleep_cancelable(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            if self.scan_cancel or not self.running or not self.alive:
                return False
            time.sleep(0.2)
        return True

    def _run_auto_scan(self):
        band_list = [b for b, _, _ in ALL_BANDS]
        total = len(band_list)
        results = []

        try:
            for idx, b_num in enumerate(band_list):
                if self.scan_cancel or not self.running or not self.alive:
                    break

                card = self.band_cards[b_num]
                self._safe_after(lambda c=card, i=idx, b=b_num: (
                    c.set_scan_state("scanning", sub_text="SCANNING...", badge_text="TEST"),
                    self._set_scan_progress((i + 0.25) / total, NEON_AMBER),
                    self._set_status(
                        f"Scanning Band {b} ({i + 1}/{total}) — switching modem...", NEON_AMBER
                    )
                ))

                try:
                    self.router.set_lock_bands([b_num], enable=True)
                except Exception:
                    self._safe_after(lambda c=card: c.set_scan_state(
                        "nosig", sub_text="CMD ERR", badge_text="ERR"
                    ))
                    continue

                if not self._sleep_cancelable(2.2):
                    break

                latched_samples = []
                for _attempt in range(6):
                    if self.scan_cancel or not self.running or not self.alive:
                        break
                    try:
                        data = self.router.get_signal()
                        self._safe_after(lambda d=data: self._apply_signal_ui(d))
                        cur_b = parse_band_num(data.get("lte_band"))
                        rsrp = parse_rsrp(data.get("lte_rsrp"))
                        sinr = parse_sinr(data.get("lte_snr") or data.get("lte_sinr"))

                        if cur_b == b_num and rsrp is not None:
                            latched_samples.append((rsrp, sinr))
                            if len(latched_samples) >= 2:
                                break
                    except Exception:
                        pass

                    if not self._sleep_cancelable(1.0):
                        break

                if self.scan_cancel or not self.running or not self.alive:
                    break

                if latched_samples:
                    avg_rsrp = sum(s[0] for s in latched_samples) / len(latched_samples)
                    valid_sinr = [s[1] for s in latched_samples if s[1] is not None]
                    avg_sinr = sum(valid_sinr) / len(valid_sinr) if valid_sinr else 0.0

                    ping_ms = measure_tcp_ping(timeout=1.2)
                    sc = score_band(b_num, avg_rsrp, avg_sinr, ping_ms)
                    results.append({
                        "band": b_num,
                        "rsrp": avg_rsrp,
                        "sinr": avg_sinr,
                        "ping": ping_ms,
                        "score": sc
                    })

                    ping_lbl = f"{int(ping_ms)}ms" if ping_ms is not None else "NO NET"
                    sub_txt = f"{int(round(avg_rsrp))}dBm · {avg_sinr:.1f}dB"
                    self._safe_after(lambda c=card, st=sub_txt, pl=ping_lbl, i=idx, b=b_num: (
                        c.set_scan_state("ok", sub_text=st, badge_text=pl),
                        self._set_scan_progress((i + 1) / total, NEON_CYAN),
                        self._set_status(f"Band {b} OK -> {st} | Ping: {pl}", NEON_CYAN)
                    ))
                else:
                    self._safe_after(lambda c=card, i=idx, b=b_num: (
                        c.set_scan_state("nosig", sub_text="NO SIGNAL", badge_text="NONE"),
                        self._set_scan_progress((i + 1) / total, NEON_AMBER),
                        self._set_status(f"Band {b} -> No signal / unavailable", TEXT_MUTED)
                    ))

            if self.scan_cancel:
                self._safe_after(lambda: (
                    self._set_scan_progress(0),
                    self._set_status("Auto scan stopped by user.", NEON_AMBER)
                ))
            elif results:
                results.sort(key=lambda r: r["score"], reverse=True)
                best = results[0]
                best_b = best["band"]

                self._safe_after(lambda b=best_b: self._set_status(
                    f"Best band found: Band {b}! Locking now...", NEON_GREEN
                ))
                self.router.set_lock_bands([best_b], enable=True)

                ping_str = f"{int(best['ping'])}ms" if best["ping"] is not None else "N/A"
                summary = (
                    f"★ AUTO-LOCKED BAND {best_b} | "
                    f"RSRP: {int(round(best['rsrp']))} dBm | "
                    f"SINR: {best['sinr']:.1f} dB | Ping: {ping_str} "
                    f"({len(results)}/{total} bands active)"
                )

                def on_best_done():
                    for b_id, c in self.band_cards.items():
                        c.set_selected(b_id == best_b)
                    self.band_cards[best_b].set_scan_state(
                        "best",
                        sub_text=f"{int(round(best['rsrp']))}dBm · {best['sinr']:.1f}dB",
                        badge_text="★ BEST"
                    )
                    self._update_selected_count()
                    self._set_lock_mode_badge("yes")
                    self._set_scan_progress(1.0, NEON_GREEN)
                    self._set_status(summary, NEON_GREEN)

                self._safe_after(on_best_done)
            else:
                try:
                    self.router.set_lock_bands([], enable=False)
                except Exception:
                    pass
                self._safe_after(lambda: (
                    self._set_lock_mode_badge("no"),
                    self._set_scan_progress(0),
                    self._set_status(
                        "No usable LTE bands responded — reverted to Auto/Unlock mode.", NEON_PINK
                    )
                ))
        except Exception as e:
            err = str(e)
            self._safe_after(lambda: (
                self._set_scan_progress(0),
                self._set_status(f"Scan error: {err}", NEON_PINK)
            ))
        finally:
            self.scanning = False
            self.scan_cancel = False
            self._safe_after(lambda: self._set_scan_ui_mode(False))

    def on_close(self):
        self.alive = False
        self.scan_cancel = True
        self.running = False
        self.root.destroy()


if __name__ == "__main__":
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("zlt.bandmanager.v2")
    except Exception:
        pass
    root = tk.Tk()
    app = BandLockerApp(root)
    root.mainloop()