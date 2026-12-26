import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import status


class HomeTest(unittest.TestCase):
  def setUp(self):
    temporary = tempfile.TemporaryDirectory()
    self.addCleanup(temporary.cleanup)
    self.home = Path(temporary.name)
    self.sync = self.home / "Cloud, files"
    self.sync.mkdir()
    self.config = self.home / ".config" / "Nextcloud" / "nextcloud.cfg"
    self.config.parent.mkdir(parents=True)
    for patcher in (mock.patch.dict(os.environ, HOME=str(self.home)), mock.patch.object(status, "CONFIG_PATH", self.config)):
      patcher.start()
      self.addCleanup(patcher.stop)

  def write(self, accounts, general=""):
    self.config.write_text(f"[General]\n{general}\n[Accounts]\n{accounts}\nversion=13\n")


class AccountTest(HomeTest):
  def test_folder_groups_and_account_numbers(self):
    for number, group, folder in ((0, "Folders", "1"), (3, "Folders", "1"), (0, "FoldersWithPlaceholders", "2"), (1, "Multifolders", "4")):
      with self.subTest(number=number, group=group):
        key = rf"{number}\{group}\{folder}" + "\\"
        self.write(f'{number}\\url=https://cloud.example\n{key}localPath="{self.sync}/"\n{key}virtualFilesMode=xattr\n{key}paused=true')
        account = status.read_account()
        self.assertEqual(account["accountPath"], str(self.sync))
        self.assertEqual(account["vfsKey"], key + "virtualFilesMode")
        self.assertTrue(account["paused"])
        self.assertTrue(status.folder_ready(account))

  def test_whole_account_folder_wins(self):
    (self.home / "sub").mkdir()
    self.write(f'0\\url=https://c\n0\\Multifolders\\1\\localPath={self.home}/sub/\n0\\Multifolders\\1\\targetPath=/sub\n'
               f'0\\Multifolders\\2\\localPath="{self.sync}/"\n0\\Multifolders\\2\\targetPath=/')
    self.assertEqual(status.read_account()["accountPath"], str(self.sync))

  def test_account_without_folder_is_not_ready(self):
    self.write("0\\url=https://c")
    self.assertFalse(status.folder_ready(status.read_account()))

  def test_missing_config(self):
    self.assertEqual(status.read_account(), {})
    self.assertFalse(status.folder_ready({}))

  def test_setting_keeps_everything_else_and_symlink(self):
    self.write("0\\url=https://c", "moveToTrash=false\nother=1")
    real = self.home / "dotfiles.cfg"
    self.config.rename(real)
    real.chmod(0o640)
    self.config.symlink_to(real)
    before = real.read_text()
    self.assertEqual(status.set_client_setting("moveToTrash", "true"), (True, ""))
    self.assertTrue(self.config.is_symlink())
    self.assertEqual(real.read_text(), before.replace("moveToTrash=false", "moveToTrash=true"))
    self.assertEqual(real.stat().st_mode & 0o777, 0o640)
    self.assertFalse(status.set_client_setting("serverUrl", "x")[0])

  def test_virtual_files_uses_the_real_folder_key(self):
    self.write(f'2\\url=https://c\n2\\FoldersWithPlaceholders\\1\\localPath="{self.sync}/"\n2\\FoldersWithPlaceholders\\1\\virtualFilesMode=xattr')
    with mock.patch.object(status, "client_running", return_value=False):
      self.assertEqual(status.set_virtual_files(False), (True, ""))
    self.assertIn("2\\FoldersWithPlaceholders\\1\\virtualFilesMode=off", self.config.read_text())


class StateTest(HomeTest):
  def test_round_trip_is_private(self):
    self.assertTrue(status.write_state("auth.json", {"a": 1}))
    path = self.home / ".local/state/omarchy" / status.PLUGIN_ID / "auth.json"
    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
    self.assertEqual(status.read_state("auth.json"), {"a": 1})

  def test_legacy_state_until_overwritten(self):
    legacy = self.home / ".local/state/omarchy" / status.LEGACY_PLUGIN_ID
    legacy.mkdir(parents=True)
    (legacy / "auth.json").write_text('{"credentialKey": "k"}')
    self.assertEqual(status.read_auth_state(), {"credentialKey": "k"})
    status.write_auth_state({"credentialKey": "new"})
    self.assertEqual(status.read_auth_state(), {"credentialKey": "new"})

  def test_planted_links_and_pipes(self):
    directory = self.home / ".local/state/omarchy" / status.PLUGIN_ID
    directory.mkdir(parents=True)
    victim = self.home / "victim"
    victim.write_text("[1]")
    (directory / "a.json").symlink_to(victim)
    os.mkfifo(directory / "b.json")
    self.assertIsNone(status.read_state("a.json"))
    self.assertIsNone(status.read_state("b.json"))
    self.assertTrue(status.write_state("a.json", [2]))
    self.assertEqual(victim.read_text(), "[1]")


class CommandTest(unittest.TestCase):
  def test_bounds(self):
    self.assertEqual(status.command_output(["echo", "hi"]), (0, "hi"))
    self.assertEqual(status.command_output(["sleep", "5"], timeout=0.2), (1, ""))
    self.assertEqual(status.command_output(["yes"]), (1, ""))
    self.assertEqual(status.command_output(["no-such-command"]), (1, ""))


class CloudFolderTest(unittest.TestCase):
  def test_every_folder_is_paused(self):
    def account(state):
      return {"org.freedesktop.CloudProviders.Account": {"Status": {"type": "i", "data": state}, "StatusDetails": {"type": "s", "data": "<b>x"}}}
    root = status.CLOUD_PROVIDER_ROOT
    reply = json.dumps({"type": "a", "data": [{root + "/Provider": {}, root + "/Folder/2": account(1), root + "/Folder/5": account(3)}]})
    calls = []

    def run(command, timeout=4):
      calls.append(command)
      return 0, reply if "GetManagedObjects" in command else ""
    with mock.patch.object(status, "command_output", run):
      folders = status.cloud_folders()
      self.assertEqual([(f["object"][-1], f["status"]) for f in folders], [("2", 1), ("5", 3)])
      self.assertNotIn("<", folders[0]["details"])
      self.assertTrue(status.set_sync_paused(True))
    self.assertEqual([c[5] for c in calls if "SetState" in c], [root + "/Folder/2", root + "/Folder/5"])
    with mock.patch.object(status, "command_output", return_value=(1, "")):
      self.assertFalse(status.set_sync_paused(True))


class RevealTest(HomeTest):
  def reveal(self, path, manager, code=0):
    launched, called = [], []

    def run(command, timeout=4):
      called.append(command)
      return (0, manager) if command[0] == "xdg-mime" else (code, "")
    with mock.patch.object(status, "command_output", run), \
         mock.patch.object(status, "launch_detached", lambda c: launched.append(c[2:]) or True), \
         mock.patch.object(status.shutil, "which", return_value="/usr/bin/x"):
      result = status.reveal_file(str(path))
    return result, launched, [c for c in called if "ShowItems" in c]

  def test_file_managers(self):
    self.write(f'0\\url=https://c\n0\\Folders\\1\\localPath="{self.sync}/"')
    target = self.sync / "a ü.txt"
    target.touch()
    path, folder = str(target), str(self.sync)
    self.assertEqual(self.reveal(path, "com.thisisgm.flea.desktop"), (True, [["flea", "--gui", "--select", path]], []))
    self.assertEqual(self.reveal(path, "org.kde.dolphin.desktop")[1], [["dolphin", "--select", path]])
    self.assertEqual(self.reveal(path, "org.gnome.Nautilus.desktop")[1], [["nautilus", "--select", path]])
    self.assertEqual(self.reveal(path, "thunar.desktop"), (True, [["xdg-open", folder]], []))
    self.assertEqual(self.reveal(path, "")[1], [["xdg-open", folder]])
    result, launched, service = self.reveal(path, "folio.desktop")
    self.assertEqual((result, launched, service[0][-2]), (True, [], target.as_uri()))
    self.assertEqual(self.reveal(path, "folio.desktop", code=1)[1], [["xdg-open", folder]])
    self.assertEqual(self.reveal(self.sync / "gone" / "x", "com.thisisgm.flea.desktop")[1], [["xdg-open", folder]])
    self.assertEqual(self.reveal(self.sync / ".." / "x", "")[0], False)


if __name__ == "__main__":
  unittest.main()
