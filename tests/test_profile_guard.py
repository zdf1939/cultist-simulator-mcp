import hashlib
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import profile_guard as guard
import service


class ProfileFixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.game = self.base / "Cultist Simulator"
        self.steam = self.base / "Steam"
        self.vault = self.base / "Cultist MCP Profiles"
        self.achievements = self.game / "achievements.json"
        self.backup = self.game / "Backups/save1.json"
        self.backup.parent.mkdir(parents=True)
        (self.steam / "userdata").mkdir(parents=True)

    def save(self, data):
        self.achievements.write_bytes(data + b"\x00achievements")
        self.backup.write_bytes(data + b"backup")

    def stamp(self, user):
        (self.game / "steam_autocloud.vdf").write_text(
            f'"steam_autocloud.vdf"\n{{\n\t"accountid"\t\t"{user}"\n}}\n', encoding="utf-8")

    def cache(self, user):
        path = self.steam / "userdata" / str(user) / "718670/remotecache.vdf"
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = []
        for key, source in [("achievements.json", self.achievements),
                            ("Weather Factory/Cultist Simulator/Backups/save1.json", self.backup)]:
            sha = hashlib.sha1(source.read_bytes()).hexdigest()
            rows.append(f'"{key}"\n{{\n"sha" "{sha}"\n"syncstate" "1"\n"persiststate" "0"\n}}')
        path.write_text('"718670"\n{\n' + "\n".join(rows) + "\n}", encoding="utf-8")

    def prepare(self, user):
        guard.prepare_profile(self.game, self.steam, user)

    def assert_user(self, data):
        if data is None:
            self.assertFalse(self.achievements.exists())
            self.assertFalse(self.backup.exists())
        else:
            self.assertEqual(self.achievements.read_bytes(), data + b"\x00achievements")
            self.assertEqual(self.backup.read_bytes(), data + b"backup")


class Profiles(ProfileFixture):
    def test_switch_first_launch_and_back_preserves_other_game_files(self):
        self.save(b"A")
        self.stamp(1)
        self.cache(1)
        keep = ["save.json", "save.txt", "restart.json", "config.ini", "Backups/notes.txt",
                "mods.txt", "mods/CultistMCP/bridge.key", "Player.log"]
        for name in keep:
            path = self.game / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"untouched")
        self.prepare(2)
        self.assert_user(None)
        self.stamp(2)
        self.save(b"B")
        self.prepare(2)
        self.assert_user(b"B")
        self.prepare(1)
        self.assert_user(b"A")
        self.stamp(1)
        self.prepare(2)
        self.assert_user(b"B")
        for name in keep:
            self.assertEqual((self.game / name).read_bytes(), b"untouched")

    def test_two_accounts_already_synced_then_new_third_account(self):
        self.save(b"old")
        self.cache(1)
        self.cache(2)
        self.stamp(2)
        self.prepare(2)
        self.assert_user(b"old")
        self.save(b"new")
        self.prepare(3)
        self.assert_user(None)
        self.stamp(3)
        self.prepare(1)
        self.assert_user(b"old")
        self.stamp(1)
        self.prepare(2)
        self.assert_user(b"new")

    def test_wrong_marker_does_not_claim_unverified_files(self):
        self.save(b"old")
        self.cache(1)
        self.stamp(2)
        self.backup.write_bytes(b"local only")
        self.prepare(2)
        self.assert_user(None)
        self.assertEqual((self.vault / "unassigned/Backups/save1.json").read_bytes(), b"local only")
        self.prepare(1)
        self.assertEqual(self.achievements.read_bytes(), b"old\x00achievements")
        self.assertFalse(self.backup.exists())

    def test_new_profile_without_initial_cloud_files(self):
        self.prepare(1)
        self.save(b"A")
        self.prepare(2)
        self.assert_user(None)
        self.save(b"B")
        self.prepare(1)
        self.assert_user(b"A")

    def test_external_change_does_not_get_assigned_to_last_user(self):
        self.prepare(1)
        self.stamp(1)
        self.save(b"A")
        self.prepare(2)
        self.save(b"external")
        with self.assertRaises(guard.ProfileError):
            self.prepare(1)
        self.assert_user(b"external")
        self.stamp(3)
        with self.assertRaises(guard.ProfileError):
            self.prepare(3)
        self.assert_user(b"external")

    def test_recover_after_partial_park_or_restore_and_failed_launch(self):
        self.prepare(1)
        self.stamp(1)
        self.save(b"A")
        move = guard._move

        def interrupt(files, destination):
            if files:
                move({"achievements.json": files["achievements.json"]}, destination)
                raise PermissionError("file busy")

        with patch.object(guard, "_move", interrupt), self.assertRaises(PermissionError):
            self.prepare(2)
        self.prepare(2)
        self.assert_user(None)
        self.stamp(2)
        with patch.object(guard, "_move", interrupt), self.assertRaises(PermissionError):
            self.prepare(1)
        self.prepare(1)
        self.assert_user(b"A")
        # Steam never launched and therefore never updated the old marker.
        self.prepare(2)
        self.assert_user(None)
        self.prepare(1)
        self.assert_user(b"A")

    def test_refuse_conflicting_or_linked_files(self):
        self.prepare(1)
        self.stamp(1)
        self.save(b"A")
        slot = self.vault / guard.account_key(1)
        slot.mkdir()
        (slot / "achievements.json").write_bytes(b"conflict")
        with self.assertRaises(guard.ProfileError):
            self.prepare(2)
        self.assert_user(b"A")
        (slot / "achievements.json").rename(self.base / "conflict")
        (self.base / "other.json").hardlink_to(self.backup)
        with self.assertRaises(guard.ProfileError):
            self.prepare(2)
        self.assert_user(b"A")

    def test_invalid_identity_does_not_move_files(self):
        self.save(b"A")
        self.stamp(0)
        for user in (0, 1, 0xffffffff):
            with self.assertRaises(guard.ProfileError):
                self.prepare(user)
        self.assert_user(b"A")
        self.assertFalse(self.vault.exists())

    def test_failed_initial_copy_preserves_live_files_and_allows_retry(self):
        self.save(b"A")
        self.stamp(2)
        self.cache(1)
        with patch.object(guard.shutil, "copy2", side_effect=PermissionError), self.assertRaises(PermissionError):
            self.prepare(2)
        self.assert_user(b"A")
        self.assertFalse(self.vault.exists())
        self.assertFalse(list(self.base.glob(".cultist-init-*")))
        self.prepare(2)
        self.assert_user(None)
        self.prepare(1)
        self.assert_user(b"A")

    def test_file_created_during_switch_prevents_launch(self):
        self.prepare(1)
        self.stamp(1)
        self.save(b"A")
        move = guard._move

        def sync(files, destination):
            move(files, destination)
            self.backup.write_bytes(b"concurrent")

        with patch.object(guard, "_move", sync), self.assertRaises(guard.ProfileError):
            self.prepare(2)
        self.assertEqual(self.backup.read_bytes(), b"concurrent")
        self.assertEqual((self.vault / guard.account_key(1) / "Backups/save1.json").read_bytes(), b"Abackup")
        with self.assertRaises(guard.ProfileError):
            self.prepare(2)


class SyncedProfiles(ProfileFixture):
    def synced(self, account, main, achievement, backups):
        app = self.steam / f"userdata/{account}/718670"
        (app / "remote").mkdir(parents=True, exist_ok=True)
        (app / "remote/achievements.json").write_bytes(achievement)
        items = {"achievements.json": achievement, "Weather Factory/Cultist Simulator/save.json": main}
        for name, value in backups.items():
            items["Weather Factory/Cultist Simulator/Backups/" + name] = value
        rows = [f'"{key}"\n{{"syncstate" "1" "persiststate" "0" "sha" "{hashlib.sha1(value).hexdigest()}"}}'
                for key, value in items.items()]
        (app / "remotecache.vdf").write_text('"718670"\n{\n' + "\n".join(rows) + "\n}")

    def steam_swap(self, account):
        self.stamp(account)
        (self.game / "Backups/steam_autocloud.vdf").write_bytes((self.game / "steam_autocloud.vdf").read_bytes())
        (self.game / "save.json").write_bytes(f"save{account}".encode())
        (self.game / f"Backups/save{account}.json").write_bytes(f"backup{account}".encode())

    def setUp(self):
        super().setUp()
        for account in (1, 2):
            self.synced(account, f"save{account}".encode(), f"earned{account}".encode(),
                        {f"save{account}.json": f"backup{account}".encode()})
        self.steam_swap(1)
        self.achievements.write_bytes(b"earned1")
        self.prepare(1)

    def test_steam_restores_main_but_mixes_backups_and_leaves_previous_achievements(self):
        for account in (2, 1, 2):
            self.steam_swap(account)
            self.prepare(account)
            self.assertEqual(self.achievements.read_bytes(), f"earned{account}".encode())
            self.assertEqual((self.game / "save.json").read_bytes(), f"save{account}".encode())
            self.assertEqual(set(guard._files(self.game)), {"achievements.json", f"Backups/save{account}.json"})
            self.assertEqual(guard._steam_owner(self.game / "Backups"), guard.account_key(account))
            self.prepare(account)
        self.assertEqual((self.vault / guard.account_key(1) / "achievements.json").read_bytes(), b"earned1")

    def test_unverified_or_incomplete_sync_blocks_without_moving_data(self):
        self.steam_swap(2)
        backup = self.game / "Backups/save2.json"
        backup.write_bytes(b"local only")
        with self.assertRaises(guard.ProfileError):
            self.prepare(2)
        self.assertEqual(backup.read_bytes(), b"local only")
        self.assertEqual(self.achievements.read_bytes(), b"earned1")
        self.steam_swap(2)
        (self.steam / "userdata/2/718670/remote/achievements.json").write_bytes(b"wrong")
        with self.assertRaises(guard.ProfileError):
            self.prepare(2)
        self.assertEqual(self.achievements.read_bytes(), b"earned1")

    def test_stale_main_or_backup_marker_and_pending_upload_block(self):
        self.stamp(2)
        with self.assertRaises(guard.ProfileError):
            guard.verify_cloud(self.game, self.steam, 2)
        self.steam_swap(2)
        (self.game / "save.json").write_bytes(b"save1")
        with self.assertRaises(guard.ProfileError):
            self.prepare(2)
        self.steam_swap(2)
        cache = self.steam / "userdata/2/718670/remotecache.vdf"
        cache.write_text(cache.read_text().replace('"syncstate" "1"', '"syncstate" "2"'))
        with self.assertRaises(guard.ProfileError):
            self.prepare(2)
        self.assertEqual(self.achievements.read_bytes(), b"earned1")

    def test_no_overwrite_of_same_name_different_parked_backup(self):
        self.steam_swap(2)
        dest = self.vault / guard.account_key(2) / "Backups/save2.json"
        dest.parent.mkdir(parents=True)
        dest.write_bytes(b"old")
        with self.assertRaises(guard.ProfileError):
            self.prepare(2)
        self.assertEqual(dest.read_bytes(), b"old")
        self.assertEqual(self.achievements.read_bytes(), b"earned1")

    def test_recovery_after_cut_between_park_and_restore(self):
        self.steam_swap(2)
        move = guard._move

        def interrupt(files, destination):
            if destination == self.game and files:
                raise PermissionError()
            move(files, destination)

        with patch.object(guard, "_move", interrupt), self.assertRaises(PermissionError):
            self.prepare(2)
        self.prepare(2)
        self.assertEqual(self.achievements.read_bytes(), b"earned2")
        self.assertEqual((self.vault / guard.account_key(1) / "achievements.json").read_bytes(), b"earned1")


class Launcher(ProfileFixture):
    # Exercise the real launch path with an isolated Windows profile and fake Steam.
    def setUp(self):
        super().setUp()
        (self.base / "game-dir").write_text(str(self.game), encoding="utf-8")
        (self.game / "cultistsimulator.exe").touch()
        for name, value in (("PRIVATE", self.base), ("PROFILE", self.game)):
            self.enterContext(patch.object(service, name, value))
        self.enterContext(patch.dict(service.os.environ, {"CULTIST_MCP_PROFILE": str(self.game)}))
        self.open_key = self.enterContext(patch.object(service.winreg, "OpenKey"))
        query = self.enterContext(patch.object(service.winreg, "QueryValueEx"))
        self.registry = {"SteamPath": str(self.steam), "Running": 0, "Updating": 0}
        query.side_effect = lambda key, name: (self.registry[name], 0)
        self.processes = self.enterContext(patch.object(service.psutil, "process_iter", return_value=[]))
        self.login = self.enterContext(patch.object(service, "steam_session", return_value=(7, 2)))
        self.popen = self.enterContext(patch.object(service.subprocess, "Popen"))
        self.enterContext(patch.object(service.time, "sleep"))
        self.enterContext(patch.object(service, "game_status",
                                       return_value={"game_ready": True, "game_scene": "S3Menu"}))

    def test_cold_launch_starts_steam_only_until_files_are_isolated(self):
        self.stamp(1)
        self.save(b"A")
        self.cache(1)
        self.login.side_effect = [None, (7, 1), (7, 2), (7, 2), (7, 2), (7, 2)]

        def launch(command, **kwargs):
            if len(command) == 1:
                self.assert_user(b"A")
            else:
                self.assert_user(None)
        self.popen.side_effect = launch
        service.launch_game()
        steam = str(self.steam / "steam.exe")
        self.assertEqual([c.args[0] for c in self.popen.call_args_list], [[steam], [steam, "-applaunch", "718670"]])

    def test_account_changed_during_preparation_prevents_game_start(self):
        self.processes.return_value = [SimpleNamespace(info={"name": "steam.exe"})]
        self.login.side_effect = [(7, 2)] * 3 + [(7, 3)]
        with self.assertRaises(guard.ProfileError):
            service.launch_game()
        self.popen.assert_not_called()

    def test_steam_already_running_still_uses_guard_and_hides_private_paths(self):
        self.processes.return_value = [SimpleNamespace(info={"name": "steam.exe"})]
        with patch.object(service, "prepare_profile", side_effect=PermissionError("private-path")) as prepare:
            with self.assertRaises(guard.ProfileError) as error:
                service.launch_game()
        prepare.assert_called_once_with(self.game, self.steam, 2)
        self.assertNotIn("private-path", str(error.exception))
        self.popen.assert_not_called()

    def test_login_not_ready_or_steam_busy_does_not_touch_profile(self):
        self.processes.return_value = [SimpleNamespace(info={"name": "steam.exe"})]
        self.login.return_value = None
        with self.assertRaises(guard.ProfileError):
            service.launch_game()
        self.login.return_value = (7, 2)
        self.registry["Running"] = 1
        with self.assertRaises(guard.ProfileError):
            service.launch_game()
        self.popen.assert_not_called()
        self.assertFalse(self.vault.exists())

    def test_already_running_only_attaches(self):
        exe = self.game / "cultistsimulator.exe"
        self.processes.return_value = [SimpleNamespace(info={"name": exe.name, "exe": str(exe)})]
        service.launch_game()
        self.open_key.assert_not_called()
        self.popen.assert_not_called()
        self.assertFalse(self.vault.exists())

    def test_trial_bridge_cannot_launch_or_rearrange_the_official_profile(self):
        service.os.environ["CULTIST_MCP_PROFILE"] = str(self.base / "Trial")
        with self.assertRaises(guard.ProfileError):
            service.launch_game()
        self.open_key.assert_not_called()
        self.popen.assert_not_called()
        self.assertFalse(self.vault.exists())

    def test_stale_main_never_reaches_applaunch(self):
        self.processes.return_value = [SimpleNamespace(info={"name": "steam.exe"})]
        self.stamp(1)
        self.save(b"old")
        (self.game / "save.json").write_bytes(b"other")
        with self.assertRaises(guard.ProfileError):
            service.launch_game()
        self.assertEqual(self.popen.call_count, 1)
        self.assertEqual(self.popen.call_args.args[0][1:], ["steam://nav/games/details/718670"])
        self.assert_user(b"old")
        self.assertFalse(self.vault.exists())
