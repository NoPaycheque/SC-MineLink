# Mining (app/mining.py)

`Game.log` has **nothing** about mining: no pings, scans, fractures or ore (checked 2026-12-12 on 4.10.3, during a
Prospector session). So the Mining tab reads the screen (Windows OCR, like the wallet) and combines it with the
game's spawn data per location.

## For players
- **Ping your radar** near a mining area. The number over a cluster is **base signature x number of rocks**:
  3 titanium rocks (3,855 each) show **11,565**. SC MineLink reads that number off your screen and lists what it can
  be **where you are**, with the odds, before you fly over:
  - "3 x Titanium (Ore), 100%" at CRU-L1;
  - 8,000 at CRU-L1 is **4 pieces of salvage debris** (2,000 each), not ore.
- **Where you are** is taken from your last quantum jump (`LOC_RR_S2_L1` in the log = CRU-L1). Fly somewhere else
  without quantum and pick the location on the Mining tab yourself.
- **What spawns here:** the tab shows a signature chart for the location: each deposit, its odds, the cluster sizes
  it spawns in, and the signature for 1-8 rocks.
- **Scan a rock** in mining mode: its RESULTS panel (ore, mass, resistance, instability, difficulty, SCU, each
  material's share and quality) is read and kept, with where you were and the ping before it. "Rocks you scanned
  here" counts them per location.
- **Cargo:** the CARGO panel of a mining ship's HUD (used / capacity, the ore in it).
- Type any signature into the box on the tab to decode it without pinging.

## Group tally
"Who found a good rock, and how much did they actually get from it" - a running tally for the night, for the
group's records.
- **Only high-quality rocks are logged** (the owner's rule): a rock with an ore of at least the cutoff quality,
  **700** by default, recorded **after** it's mined, with the SCU actually got from it. The cutoff is setting
  `mining_hq_quality` (0-1000), with a slider and a box on the Mining tab's tally card. Records carry the quality
  (`q`, `hq_ore`), so the cutoff is applied when counting (`is_hq`): changing it re-sorts every record already in,
  and each member can use their own. Ordinary rocks still count
  towards each player's SCU mined, but aren't in the rock log. A scan alone is never shared.
- **Each haul record** carries the rock's best ore and its quality from the scan (`q`, `hq_ore`, `hq`), the SCU of
  that ore actually mined (`hq_scu`), the whole haul (`scu`, `ores`), the rock's mass and the place.
- **Mined:** `HaulTracker` watches your CARGO panel. Growth of its total after a scan is credited to that rock
  (per ore from the item rows). The haul is closed when you scan the next rock or the hold hasn't grown for 30 s,
  then it becomes one `haul` record (shared whether or not it's high quality: it counts in the SCU totals). A smaller total (unloaded, sold, jettisoned) only resets the baseline; a jump
  bigger than the hold is a misread and ignored. Cargo is only read while the panel is on screen, so mining with
  the HUD hidden is credited when it's next read.
- **Shared** as `mine` items in the group's encrypted batches ([sharing-and-relay.md](sharing-and-relay.md)), the same as SC DataLink's: a crew using both apps has one tally. Received ones are checked
  and trimmed by `clean_record`; the player is the verified sender, never a field of the message.
- **Re-sent** every 30 min and when someone comes online (your own records of the last 12 h), so everyone's tally
  converges. Duplicates are dropped by `id`.
- **The tally** (`MiningLedger.group_tally`): per player the quality rocks and the SCU got from them, all SCU mined
  per ore, the group's totals, and the newest 40 quality rocks, since "Start a new tally" (setting `mining_tally_since`) or the last 12 hours. "Download
  CSV" (`/api/mining_csv`) exports the quality rocks (time, player, place, rock, best ore, quality, SCU of it,
  SCU in all, what was mined); "Copy summary" copies a text summary for Discord.
- Without a group, the tally holds only your own mining.

## Where the data comes from
- **The Star Citizen Wiki's game data** (api.star-citizen.wiki, made from the game files, versioned per build) has a
  page per location with its resources: groups (Ship Mining, Vehicle Mining, FPS Mining, Salvage, Harvestables) with
  their spawn odds, and per deposit the signature, cluster size, share and composition.
- `tools/update_mining_data.py` reads every location's page (~240 pages, one at a time with a pause) and writes
  `app/data/mining.json`:
  `{game_version, built, source, locations: {slug: {name, type, parent, system, groups: [{group, p, deposits: [{name, sig, rarity, cls, cluster, cluster_p, p, comp: [{ore, pct, q, inst, res}]}]}]}}}`.
- **Per patch:** run the tool, check the diff, commit and push to `main`. Players get it without a new release:
  the app fetches `app/data/mining.json` from this repo on GitHub (`mining.DATA_URL`, raw.githubusercontent.com)
  **at most once a day** and uses it if its `game_version` is newer than the one it shipped with. SC DataLink has its
  own copy in its repo: update both each patch (or point `DATA_URL` at DataLink's file to maintain one). The copy is kept as `mining_data.json` in the data
  folder. Every player fetching one static file from GitHub costs the wiki nothing, which is why the app doesn't read
  the wiki itself.
- **Rocks the log names:** `Entity : 'MineableRock_FPS_Jaclium_small_<id> - Class(...)` lines name some rocks as their
  effects load in near you: not every rock, and not where. The Mining tab's "Rocks seen near you" card counts them
  per type and notes where you were (your last quantum arrival; `MineState._on_rock_nearby`). In the owner's
  logs this is how Jaclium (near mission beacons in Crusader / Hurston) and Saldynium (near Daymar) showed up at all.
- **Not in the data:** Carinite, Carinite (Pure), Jaclium, Saldynium and Sadaryx have no spawn table at all (the
  wiki's commodity pages say "no location data available", checked for 4.10.3). They come from event caves and station
  asteroids, not location spawns. `mining.SPECIAL_ORES` lists them by hand: where they're known to be (Hathor Align &
  Mine caves on Daymar / Aberdeen; QV Breaker Station asteroids in Nyx's Keeger Belt) or "not known yet". The ore
  finder shows them as a note row without odds. Once the data covers one, the data wins.
- Other community tools (Starvein, Prospector Index, Strata) show the same base values. Strata's data needs a site
  key; we don't use it.

## For developers
- `MiningData`: the data file. `place_for(dest)` maps a quantum destination to a location slug:
  - `LOC_RR_S<n>_L<k>` -> `hur|cru|arc|mic-l<k>`;
  - `rs_ext_pyro<n>_l<k>` -> `pyr<n>-l<k>`;
  - `OOC_<System>_<id>_<Name>` -> the location named Name;
  - anything else (mission beacons, party markers, stations) -> None.
- `decode(total, slug)`: at a location, every deposit whose signature divides the number (1-32 rocks), weighted by
  group odds x share within the group, and x0.1 when the count is outside the deposit's cluster size (`fits`).
  Salvage debris with the same signature is merged into one row.
- `chart(slug)`: the per-location chart the tab shows.
- **OCR** (`MiningReader`, a thread):
  - It reads the middle 70% x 82% of the game window (`REGION`) every 1.5 s, or every 4 s after a minute with nothing
    seen, and only while the game is in front. It reads in **any ship**: scouts ping and scan rocks for the miners.
    Cargo growth only counts as a mined haul in a mining ship (`state.ShipTracker`, `MINING_SHIP_RE`: Prospector, MOLE,
    ROC, Golem, Arrastra, Orion; or no ship known yet). In any other ship the haul baseline is dropped, so cargo loaded
    there is never shared as mined ore. Each read costs ~0.25 s of one CPU core at 4K. One pass takes ~0.1-0.2 s at 4K.
  - `parse_signature`: grouped numbers like "8,000" that some deposit can make, nearest the middle.
  - `parse_results` is anchored on the word RESULTS. Lines are grouped into screen rows (`rows_of`). It tolerates
    misreads: NASS/HASS for MASS, and ø/e/O for the HUD's slashed zero (`fix_digits`).
  - The RESULTS panel is read a second time from an enlarged, high-contrast crop (`_enlarged`). That read gets the
    small composition rows and their quality right; `merge_results` combines the two.
  - `parse_cargo` is anchored on "CARGO x / y SCU" (the "/" is often read as "1"), **from the word CARGO
    rightwards** (`cargo_anchor`): the mining laser's panel sits at the same height on the left, and joining the
    two rows broke every ore name but Inert Materials (fixed 2026-12-12). It follows the list down until a gap,
    up to 40 rows (a trip's hold can hold many ores). The amount before "SCU" is read as digits only
    (Ø/O/E -> 0, I/L/| -> 1, B -> 8). The normal and the enlarged read are combined per ore (`merge_cargo`).
  - `HaulTracker` remembers each ore's last known amount, so a row that one read missed isn't counted as mined
    again when it reappears. Quality in the cargo list's
    small red boxes reads badly and is only kept when it's a believable 100-1000.
  - A reading must repeat once before it counts.
- `MiningLedger`: `mining.json` in the data folder, `{scans: [{ts, place, sig, rock, mass, res, inst, difficulty,
  scu, comp}], group: [{id, player, e, ts, place, place_name, rock, scu, mass, sig, comp | scan, ores}]}`, the newest
  2000 scans and 5000 group records. The same rock still on screen is not added twice.
- Test data: `tests/test_mining.py` uses OCR lines really returned for 4K Prospector screenshots, misreads included.
