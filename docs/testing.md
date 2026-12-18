# Testing

## Unit tests
```
.venv\Scripts\python.exe -m unittest discover -s tests -t . -q
```
`build.bat` runs them and stops the build if any fail.

| File | Covers |
|---|---|
| `tests/test_mining.py` | Spawn data, signature decoding, the OCR parsers (with OCR lines really returned for 4K Prospector screenshots, misreads included), `HaulTracker`, `MiningLedger`, remote records |
| `tests/test_parsers.py` | The log rules (real lines), `MineState` (place, ship, remote records), groups (codes, invites, envelope, Nostr), the updater against a local stand-in for GitHub, wallet OCR parsing |
| `tests/test_tos_compliance.py` | Lines naming other players produce nothing; only `mine` records are taken from the group |
| `tests/test_update_safety.py`, `tests/test_autoclose.py` | A required update waits for the game to close; auto-close |

**Real lines:** parser tests use lines copied from real logs (names replaced). When you add a rule, paste a real line
into a test.

## Smoke-testing the backend (no window, no real data)
Run `Companion` in-process with a temporary `LOCALAPPDATA` and a sample log, then call the API:
```python
import os; os.environ["LOCALAPPDATA"] = r"C:\path\to\temp"   # before importing app
from app.core import Companion
c = Companion(log_override=r"C:\path\to\Game.log")
c.updater.maybe_check = lambda: None      # no GitHub request
c.start()            # ... urllib against c.server.url + "api/bootstrap" ...
c.stop()
```
Put a `settings.json` with `{"mining_ocr": false, "wallet_ocr": false}` in the temp `SCMineLink` folder first, so
the readers don't OCR the screen if the game happens to be in front.

## Running the app itself
- **From source:** `.venv\Scripts\python.exe run.py --no-browser --log <file>` follows any file.
- SC MineLink has no PresentMon / ETW session, so a copy beside SC DataLink doesn't disturb it (different port and
  data folder). Two copies of SC MineLink would share the data folder, so give a test copy its own `LOCALAPPDATA`.

## Testing screen reading (OCR) without the game
Feed screenshots through the same functions the readers use: crop the region (`mining.REGION`, `wallet.BAR`) with
`screen.region_of` / `screen.crop`, then call the parsers with an `OcrReader`. Loading a PNG needs Pillow, which the
app doesn't ship: install it into a scratch folder (`pip install --target <folder> pillow`). Screenshots show the
player's handle and balance, so they stay out of the repo; tests use the OCR text instead.

## Dashboard JS
No JS tests. Run `node --check app/static/app.js`, and check that every `$("#id")` in app.js exists in index.html.
