# Groups, relays and updates

## Compatible with SC DataLink, on purpose
SC MineLink uses SC DataLink's group protocol **unchanged**: the same group codes, key derivation, envelope, Nostr
event kind and relay rooms. A DataLink player and a MineLink player with the same code are in the same group and
their mining hauls end up in one tally.

**Keep it that way.** Don't change any of these without changing SC DataLink and SC-DataLink-RelayServer too:
- `party.PROTO = "verseledger-group-v1"` (room ids on a group's own relay) and `PROTO2 = "verseledger-group-v2"`
  (keys, tag, envelope). The `verseledger-` names are the original app's; changing them splits groups.
- Nostr kind 25917, `#t` = the group tag.
- Code format `DL-` + 5 × 4 characters (`CODE_RE` also accepts older `VL-` codes). New codes are `DL-` too:
  SC DataLink only accepts `DL`/`VL`, so an `ML-` code couldn't be joined from DataLink.

What differs:
- **SC MineLink only sends `mine` items** (and `hello`). It ignores everything else a DataLink member sends
  (`incident`, `intel`), in `MineState.apply_remote`.
- **`hello` carries `"an": "SC MineLink"`** (the app's name) next to `"app": <version>`. DataLink ignores the field;
  MineLink shows "SC DataLink" for members whose hello has none. (DataLink's Group tab shows a MineLink member's
  version, e.g. "v0.1.0 · outdated", because it compares it with its own version. That's cosmetic, and needs a
  DataLink change to fix.)
- **Invites** say "Join my SC MineLink group - code: … (works in SC MineLink and SC DataLink)". `parse_invite` finds
  the code in either app's invite.
- **User-Agent** on a group's own relay is `SCMineLink/<version>`. The relay server's optional `min_app_version`
  check only recognises `SCDataLink/<version>`, so **a relay with `min_app_version` set refuses SC MineLink** (HTTP 426).
  The app then says so ("refused by the relay … ask its host to allow SC MineLink"). By default `min_app_version` is
  empty and everything works. To fix it properly, the relay server's regex (in `datalink_relay.py` and the
  Cloudflare Worker) needs to accept `SCMineLink/<version>` with its own minimum.

## Joining
Two fields, **Group code** and **Relay address**:
- **Public Nostr relays** (the default): only the code, with the relay address empty.
- **A group's own relay server:** the code plus the server's address (e.g. `ws://203.0.113.7:8787`), from
  [SC-DataLink-RelayServer](https://github.com/NoPaycheque/SC-DataLink-RelayServer).
- `party.parse_invite(text, relay)` takes the code as typed, a whole invite message, or the older `code@address`.
  An address typed into the address field wins.
- Saved as `group_code` and `relay_url`; the app reconnects to the last group on every start.

**When to stop trying** (`party.RelayTransport`, `nostr._RelayConn`): HTTP 403 (group not hosted there) and close
code 4000 (host closed the group) stop at once; 8 failed connects in a row stop until **Retry**; HTTP 426 waits 30 min.

## What's derived from the code (`party.GroupKeys`)
- **master key:** `scrypt(code, salt="verseledger-group-v2", n=2^15, r=8, p=1)` (slow on purpose).
- **`tag`** = HKDF(master, "tag"): all relays route on.
- **`key`** = HKDF(master, "content"): the ChaCha20-Poly1305 key.
- **`room_v1`** = `sha256("verseledger-group-v1|room|<code>")`: only for a group's own relay.

## Envelope v2: what relays see
```
outer (visible): {"v": 2, "n": <12-byte nonce>, "c": <ciphertext>}      AAD = "vl2|<tag>"
inner (encrypted): {"f": handle, "p": ed25519 pubkey, "t": unix time, "b": payload JSON, "s": signature}
```
Relays see only the tag, sizes, timing and IP addresses. On receipt: it must decrypt, the signature must verify, it
must be under 10 min old, the nonce must be new, and the handle's key is pinned on first use (`party_peers.json`; a
different key later shows **KEY CHANGED** until "Trust new key").

## The `mine` payload
A `batch` carries `items`; each `mine` item is one haul: how much you mined from one rock (SCU per ore), with the
rock's best ore and its quality from the scan (`q`, `hq_ore`, `hq_scu`). Each has a stable `id`; receivers keep it
once (`MiningLedger.add_group`). Received records are checked and trimmed by `mining.clean_record`; the player is the
verified sender, never a field of the message. Details in [mining.md](mining.md#group-tally).

**Traffic (`ShareQueue`, `Companion._party_loop`):**
- at most one bundled message per ~5 s, 40 items per message;
- records wait while disconnected, up to 300;
- your own records of the last 12 h are re-sent every 30 min and when a member comes online, so everyone's tally
  converges.

**Presence:** a `hello` 3 s after connecting, then every 10 min, and a reply (random 0.5-4 s delay, at most once a
minute) when a member comes online. Members count as online for 15 min after their last message.

## Transports
- **Public Nostr relays (default, `app/nostr.py`):** connects out to every relay in `nostr_relays` or
  `nostr.DEFAULT_RELAYS`, subscribes to `{"kinds": [25917], "#t": [tag]}`, publishes ephemeral events (relays forward,
  don't store). Events are de-duplicated across relays. The Nostr signing key is random per session; trust comes from
  the Ed25519 signature inside. Re-probe the defaults before a release with `tools/probe_nostr_relays.py`.
- **A group's own relay:** `party.RelayTransport` connects to `<relay_url>/ws/<room_v1>`.

## Updates (`app/update.py`)
- **Source:** `GET https://api.github.com/repos/NoPaycheque/SC-MineLink/releases/latest`, assets `manifest.json` and
  `SCMineLink.exe`. No login; one request an hour.
- **Checks:** the manifest's Ed25519 signature against `RELEASE_PUBLIC_KEY` (SC MineLink's own key, not DataLink's);
  its `app` must be `SCMineLink` (a DataLink manifest is refused even if signed); the exe's SHA-256 and size must match.
  A `min_version` newer than the running app makes the update required; it then installs once Star Citizen isn't
  running.
- **Install:** rename the running exe to `.old.exe`, put the new one in place, start it with `--wait-pid`, close.
