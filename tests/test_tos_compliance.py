"""Terms of Service guard (from SC DataLink 0.19.4). The app must not read log lines that name other players or ships
the game doesn't show you, and the group only gets what a member would say out loud - for SC MineLink, how much they
mined. Every removed line format is checked here (copied from real 4.x logs, names replaced), so a change that brings
one back fails. Plus what stays: rocks the log names near you."""
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from app.config import Settings
from app.parsers import LineParser
from app.state import MineState

HIDDEN_LINES = [
    # elevator riders anywhere in the station
    "<2026-06-04T01:00:00.000Z> [Notice] <Player entered carriage> [TRANSPORT] Player Someone_Else[204000000001] "
    "entered this carriage, which is NOT authoritative",
    # entity clean-up (passers-by, bodies)
    "<2026-06-04T01:00:01.000Z> [Notice] <CEntity::OnOwnerRemoved - unblock removal> Entity id = 204000000002 "
    "name = Someone_Else to unblock removal of parent id = 204000000003 name = Other_Person [Team_X]",
    # animation / desync warnings (players on foot next to you)
    "<2026-11-24T04:27:57.563Z> [Error] <Too many actions> Attempting to queue too many actions (11) on entity "
    "'Someone_Else'. Can't remove anything [Team_ActorTech][Mannequin]",
    "<2026-12-12T03:55:20.639Z> [Notice] <Actor Position Divergence> [Someone_Else] [AI 0] diverging 75.7m",
    # zone crossings
    "<2026-11-18T01:41:34.871Z> CPhysicalProxy::OnPhysicsPostStep is trying to set position in the grid (null) "
    "that's different from the grid of the current Zone (rs_entry_cru-leo1) the Entity is in: Someone_Else\t(manual)",
    # multi-tool / salvage beam users
    "<2026-12-12T03:26:07.352Z> [Notice] <SetSalvageRepairAmmoCount_NoTarget> Weapon [grin_multitool_01_976527562131]"
    "[976527562131] with user [Someone_Else][204733472200] received command to add [-51] ammo",
    # crewmate quantum error
    "<2026-06-06T15:38:19.590Z> [Error] <Trying to QT when not in Idle> Error: ... User: Someone_Else, Client: Me_Pilot, "
    "Current State: 10",
    # ships loading in around you
    "<2026-12-13T20:17:01.084Z> [Notice] <ATC_Reset_VehiclesBeingStoredCleared> ATC 'AEGS_Sabre_Raven_ShipATCDataManager_"
    "900000000002' [900000000002] clearing 0 entries from vehicles-being-stored list on Reset [Team_MissionFeatures][ATC]",
]
LOGIN = ("<2026-06-04T00:59:00.000Z> [Notice] <AccountLoginCharacterStatus_Character> Character: createdAt 1 - updatedAt 2 "
         "- geid 100000000001 - accountId 1 - name Me_Pilot - state STATE_CURRENT [Team_GameServices][LOGIN_T]")


class StateCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = MineState(Settings(Path(self.tmp.name) / "settings.json"))
        self.parser = LineParser()

    def tearDown(self):
        self.tmp.cleanup()

    def feed(self, *lines):
        items = []
        for l in lines:
            for ev in self.parser.feed(l):
                items.extend(self.state.apply(ev))
        return items


class HiddenLinesTests(StateCase):
    def test_hidden_lines_produce_nothing(self):
        for line in HIDDEN_LINES:
            self.assertEqual(LineParser().feed(line), [], line[:80])

    def test_nothing_about_others_is_shared(self):
        self.feed(LOGIN, *HIDDEN_LINES)
        self.assertEqual(self.state.take_outbox(), [])
        snap = self.state.snapshot()
        for k in ("ships_near", "chat", "esp", "combat"):
            self.assertNotIn(k, snap)

    def test_only_mining_records_are_taken_from_the_group(self):
        now = datetime.now(timezone.utc).isoformat()
        seen = []
        self.state.mining_remote = lambda peer, p: seen.append(p) or None
        for p in ({"k": "sight", "name": "Someone_Else", "ts": now, "shard": "x"},
                  {"k": "ship", "id": "900000000010", "ship": "Esperia Prowler", "ts": now},
                  {"k": "incident", "kind": "death", "how": "Died", "ts": now, "nearby": ["Someone_Else"]},
                  {"k": "intel", "e": "lost", "foe": "Someone_Else", "ts": now, "id": "i"}):
            self.state.apply_remote("Wingman_A", p)
        self.assertEqual(seen, [])
        self.assertEqual(self.state.take_pending_items(), [])

    def test_no_rsi_lookups(self):
        import importlib.util
        for mod in ("app.players", "app.intel", "app.servers"):
            self.assertIsNone(importlib.util.find_spec(mod), mod)


class RocksSeenTests(StateCase):
    def test_rocks_seen_named_by_the_log(self):
        self.state.place_now = lambda: "Daymar"
        line = ("<2026-06-04T23:20:{s}.984Z> Entity : 'MineableRock_{c}_3528446727{s} - Class(MineableRock_{c}) - "
                "Context(Streamable Runtime-spawned) - Socpak()' [Team_Production][Gamecode][VFX]")
        self.feed(LOGIN, line.format(s="44", c="GroundVehicle_Carinite_small"),
                  line.format(s="45", c="GroundVehicle_Carinite_large"), line.format(s="46", c="FPS_Saldynium"),
                  line.format(s="46", c="FPS_Saldynium"))                   # the same rock twice: counted once
        rows = {(r["rock"], r["kind"]): r for r in self.state.snapshot()["rocks_seen"]}
        self.assertEqual(set(rows), {("Carinite", "ROC"), ("Saldynium", "hand")})
        self.assertEqual(rows[("Carinite", "ROC")]["n"], 2)
        self.assertEqual(rows[("Saldynium", "hand")]["places"], [["Daymar", 1]])


class ScreenOnlyTests(unittest.TestCase):
    """read_game_log off: Game.log is never opened (no LogTailer), you are the handle from the settings or the
    mobiGlas, and switching it back on follows the log again."""

    def test_log_off_never_opens_the_log(self):
        import os
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "Game.log"
            log_file.write_text("<2026-01-01T00:00:00.000Z> nothing\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": tmp, "XDG_DATA_HOME": tmp}):
                from app import core
                c = core.Companion()
                c.settings.update({"read_game_log": False})
                with mock.patch.object(core, "LogTailer") as tailer, \
                        mock.patch.object(core, "find_installs", return_value=[{
                            "version": "LIVE", "path": tmp, "log": str(log_file), "log_exists": True,
                            "log_mtime": None, "backups": None, "build": {}}]):
                    c._start_tailer()
                    tailer.assert_not_called()
                    self.assertIsNone(c.tailer)
                    self.assertIsNone(c.state.me["name"])
                    self.assertFalse(c.health()["log_read"])
                    c._handle_seen("Some_Miner")            # read off the mobiGlas
                    self.assertEqual(c.state.me["name"], "Some_Miner")
                    c._handle_seen("Other_Name")            # a typed/earlier handle isn't replaced
                    self.assertEqual(c.state.me["name"], "Some_Miner")
                    c.update_settings({"handle": "bad name!"})   # not a handle: ignored
                    self.assertEqual(c.settings.get("handle"), "Some_Miner")
                    c.settings.update({"read_game_log": True})
                    c._start_tailer()
                    tailer.assert_called_once()


if __name__ == "__main__":
    unittest.main()
