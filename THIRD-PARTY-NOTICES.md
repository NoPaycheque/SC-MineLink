# Third-party notices

SC MineLink is licensed under the Apache License 2.0 (see `LICENSE` and `NOTICE`). The Windows executable bundles the components below, each under its own license.

| Component | Used for | License |
|---|---|---|
| [Python](https://www.python.org) runtime, © Python Software Foundation | Runs the app | PSF License Agreement |
| [psutil](https://github.com/giampaolo/psutil), © Giampaolo Rodola | Game process CPU and RAM | BSD-3-Clause |
| [cryptography](https://github.com/pyca/cryptography), © the cryptography developers | Encryption and signatures (groups, updates) | Apache-2.0 OR BSD-3-Clause |
| [cffi](https://github.com/python-cffi/cffi) and [pycparser](https://github.com/eliben/pycparser) | Used by cryptography | MIT-0; BSD-3-Clause |
| [websocket-client](https://github.com/websocket-client/websocket-client) | Relay connections | Apache-2.0 |
| [python-mss](https://github.com/BoboTiG/python-mss), © Mickaël Schoentgen | Screen capture | MIT |
| [PyWinRT](https://github.com/pywinrt/pywinrt) (`winrt-*` packages) | Windows OCR | MIT |
| [PyInstaller](https://pyinstaller.org) bootloader (compiled from source) | Packs the app into one exe | GPL-2.0-or-later with the PyInstaller bootloader exception, which allows distributing the built program under any license |

**Not bundled:**
- **Public Nostr relays** are third-party services the app connects to. No Nostr code is included; the protocol support is SC MineLink's own.

Star Citizen® is a trademark of Cloud Imperium Rights LLC. SC MineLink is a fan-made tool, not affiliated with or endorsed by Cloud Imperium Games. It reads the game's log file and the screen, and never modifies or injects into the game.
