# ⚡ ZLT Universal Band Manager v2.0

A standalone Windows desktop utility for locking LTE frequency bands, monitoring real-time signal telemetry, and auto-scanning for the best performing band on **Tozed ZLT** 4G LTE routers.

[![Download Windows Installer](https://img.shields.io/badge/Download-Windows%20Installer%20v2.0-00BBF9?style=for-the-badge&logo=windows)](https://github.com/kethakachalakshana/ZLT-Universal-Band-Manager/releases/latest/download/ZLT_Band_Manager_v2_Setup.exe)
[![Python](https://img.shields.io/badge/Python-3.10+-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-00F5D4?style=for-the-badge)](#installation-windows)

<p align="center">
  <img src="screenshots/demo.png" alt="ZLT Band Manager UI" width="520">
</p>

---

## ✨ Key Features

- **Auto-Adaptive Firmware Discovery:** Automatically detects the local gateway IP, bitmask width (6-byte / 8-byte), lock state format (`yes/no` vs `1/0`), `zeact/react` parameter keys, and authentication method (Base64 / SHA-256).
- **One-Click Auto Scan & Lock Best:** Sequentially tests LTE bands (B1, B3, B5, B8, B38, B40, B41), measures **RSRP**, **SINR**, and **TCP latency**, calculates a composite quality score, and automatically locks the strongest band.
- **Live Signal Telemetry:** Real-time monitoring of Active Band, Lock Mode, RSRP, SINR, Cell ID, and a live RSRP sparkline graph.
- **Multi-Band Locking & Instant Reset:** Lock a single band, combine multiple FDD/TDD bands, or switch back to Auto mode in one click.

---

## 📥 Installation (Windows)

No Python installation is required for the standalone installer:

1. Download **`ZLT_Band_Manager_v2_Setup.exe`** from the **[Latest Release](https://github.com/kethakachalakshana/ZLT-Universal-Band-Manager/releases/latest)**.
2. Run the installer and follow the setup wizard (supports both *Install for me only* and *All users* with custom installation paths).
3. Launch **ZLT Band Manager** from your Desktop or Start Menu.

> **Note on Windows SmartScreen:** Because this is an unsigned open-source project, Windows Defender SmartScreen may display *"Windows protected your PC"* on first launch. Click **More info → Run anyway** to proceed, or inspect and run the source code directly below.

---

## 📡 Router Compatibility

| Router / Firmware | Status | Notes |
|---|---|---|
| **ZLT S10 (`ML100+` / Tozed V3)** | ✅ Hardware Verified | Tested on real hardware (SLT-Mobitel / Unlocked Tozed) |
| **ZLT S10G / S12 (`/goform/` API)** | 🧪 Adaptive / Experimental | Validated against 3 simulated firmware profiles via `mock_zlt_router.py` |

> **Note:** Some ISP-locked firmware variants restrict band locking to superadmin credentials or use custom token headers. If you test this tool on another ZLT model or ISP firmware, feel free to open an Issue or Pull Request!

---

## 🛠️ Running from Source & Testing

```bash
git clone [https://github.com/kethakachalakshana/ZLT-Universal-Band-Manager.git](https://github.com/kethakachalakshana/ZLT-Universal-Band-Manager.git)
cd ZLT-Universal-Band-Manager
pip install -r requirements.txt
python zlt_band_manager.py
```

To test UI and protocol profiles without a physical router:

```bash
python mock_zlt_router.py
```

---

## 🧰 Built With

- **Python & Tkinter** — Lightweight native dark-neon desktop UI
- **Requests** — Session handling and Tozed `/goform/` HTTP API communication
- **PyInstaller** — Standalone executable packaging
- **Inno Setup** — Standard Windows installer (`Setup.exe`)

---

## ⚠️ Disclaimer

This tool is developed for educational and personal network optimization purposes. Ensure you have authorization to configure your router and avoid disconnecting power while applying modem settings.