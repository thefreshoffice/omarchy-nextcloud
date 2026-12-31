import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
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


class OnlineOnlyTest(HomeTest):
  def test_placeholders_do_not_count_as_local(self):
    (self.sync / "Team").mkdir()
    (self.sync / "here.txt").write_bytes(b"x" * 100)
    (self.sync / "one").write_bytes(b"x")
    (self.sync / "Team" / "away.bin").write_bytes(b"\0")
    with mock.patch.object(status, "is_placeholder", side_effect=lambda path: path.endswith("away.bin")):
      totals, files, _ = status.scan_files(str(self.sync), 10, {"Team": "group"})
    self.assertEqual((totals["personal"], totals["team"], totals["all"], totals["onlineOnly"]), (101, 0, 101, 1))
    self.assertEqual(len(files), 3)

  def test_server_sizes(self):
    mounts = {"Team": "group", "Given": "shared", "Disk": "external"}
    self.assertIsNone(status.read_server_sizes(str(self.sync), mounts))
    for name in ("Mine", "Team", "Given"):
      (self.sync / name).mkdir()
    status.write_state("sizes.json", {"Mine": 5, "Team": 7, "Given": 11, "Disk": 13, "Broken": "x"})
    self.assertEqual(status.read_server_sizes(str(self.sync), mounts), {"personal": 5, "team": 7, "shared": 11, "external": 0})


class ConnectionTest(unittest.TestCase):
  def count(self, greeting):
    with tempfile.TemporaryDirectory() as runtime, mock.patch.dict(os.environ, XDG_RUNTIME_DIR=runtime):
      os.mkdir(f"{runtime}/Nextcloud")
      with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(f"{runtime}/Nextcloud/socket")
        listener.listen()
        listener.settimeout(5)

        def serve():
          connection, _ = listener.accept()
          with connection:
            connection.sendall(greeting)
            connection.recv(100)
            connection.sendall(b"VERSION:35:1.1\n")

        thread = threading.Thread(target=serve)
        thread.start()
        result = status.connected_folder_count()
        thread.join()
    return result

  def test_counts_connected_folders(self):
    self.assertEqual(self.count(b"REGISTER_PATH:/a\nREGISTER_PATH:/VERSION:b\n"), 2)
    self.assertEqual(self.count(b""), 0)

  def test_unknown_without_client(self):
    with tempfile.TemporaryDirectory() as runtime, mock.patch.dict(os.environ, XDG_RUNTIME_DIR=runtime):
      self.assertIsNone(status.connected_folder_count())


class DismissTest(unittest.TestCase):
  ACCOUNT = {"serverUrl": "https://c/", "credentialUser": "me"}

  def test_dismiss_all_deletes_the_list(self):
    with mock.patch.object(status, "ocs_json", return_value=({}, "")) as request:
      self.assertEqual(status.dismiss_all_server_notifications(self.ACCOUNT, [("key", "secret")]), "")
    self.assertEqual(request.call_args.args[1], "https://c/ocs/v2.php/apps/notifications/api/v2/notifications?format=json")
    self.assertEqual(request.call_args.kwargs, {"method": "DELETE"})

  def test_single_dismiss_never_widens_to_all(self):
    with mock.patch.object(status, "ocs_json", return_value=({}, "")) as request:
      for value in ("", "/", "1/..", None):
        self.assertNotEqual(status.dismiss_server_notification(self.ACCOUNT, value, []), "")
    request.assert_not_called()


class CredentialTest(HomeTest):
  def test_only_https_or_this_device(self):
    for url, allowed in (("https://c", True), ("https://c:8443/nc", True), ("http://127.0.0.1:8080", True), ("http://[::1]/", True),
                         ("http://c", False), ("http://192.168.1.2", False), ("http://127.0.0.1.evil.example", False),
                         ("http://localhost.evil.example", False), ("https://me:pw@c", False), ("ftp://c", False), ("https://", False), ("", False)):
      with self.subTest(url=url):
        self.assertEqual(status.secure_server(url), allowed)

  def test_nothing_is_sent_or_unlocked_for_plain_http(self):
    account = {"serverUrl": "http://c", "credentialUser": "me"}
    passwords = [("key", "secret")]
    with mock.patch.object(status.urllib.request, "build_opener") as opener, mock.patch.object(status, "command_output") as command:
      self.assertEqual(status.keyring_passwords(account), [])
      self.assertEqual(status.fetch_server_notifications(account, 5, passwords), ([], status.INSECURE_MESSAGE))
      self.assertEqual(status.fetch_server_activity(account, 5, []), ([], status.INSECURE_MESSAGE))
      self.assertEqual(status.dismiss_all_server_notifications(account, passwords), status.INSECURE_MESSAGE)
      self.assertEqual(status.fetch_mount_types(account, passwords), {})
      self.assertIsNone(status.fetch_server_quota(account, passwords))
    opener.assert_not_called()
    command.assert_not_called()


class FolioTest(HomeTest):
  def setUp(self):
    super().setUp()
    for patcher in (mock.patch.dict(os.environ, XDG_DATA_HOME=""), mock.patch.object(status.shutil, "which", return_value="/usr/bin/folio")):
      patcher.start()
      self.addCleanup(patcher.stop)
    self.write(f'0\\url=https://c\n0\\Folders\\1\\localPath="{self.sync}/"')
    self.plugin = self.home / ".local/share/folio/plugins/nextcloud"

  def test_install_update_and_remove(self):
    self.assertEqual(status.set_folio_menu(True), (True, ""))
    manifest = json.loads((self.plugin / "manifest.json").read_text())
    self.assertEqual(manifest["details"]["under"], [f"{self.sync}/"])
    self.assertEqual([action["label"] for action in manifest["actions"]], ["Nextcloud", "Nextcloud"])
    self.assertEqual((self.plugin / "menu").stat().st_mode & 0o777, 0o755)
    (self.plugin / "menu").write_text("old")
    self.assertEqual(status.set_folio_menu(True), (True, ""))
    self.assertNotEqual((self.plugin / "menu").read_text(), "old")
    self.assertEqual(status.set_folio_menu(False), (True, ""))
    self.assertFalse(self.plugin.exists())

  def test_other_plugin_is_left_alone(self):
    self.plugin.mkdir(parents=True)
    (self.plugin / "manifest.json").write_text('{"folio": 1}')
    self.assertFalse(status.set_folio_menu(True)[0])
    self.assertTrue(status.set_folio_menu(False)[0])
    self.assertEqual((self.plugin / "manifest.json").read_text(), '{"folio": 1}')

  def test_nothing_without_folio(self):
    with mock.patch.object(status.shutil, "which", return_value=None):
      self.assertEqual(status.set_folio_menu(True), (True, ""))
    self.assertFalse(self.plugin.exists())


class FolioMenuTest(unittest.TestCase):
  """Runs the Folio command against a stand-in for the client's socket."""

  def run_menu(self, target, paths, offered, on_command=None, **extra):
    received = []
    with tempfile.TemporaryDirectory() as runtime:
      os.mkdir(f"{runtime}/Nextcloud")
      with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(f"{runtime}/Nextcloud/socket")
        listener.listen()
        listener.settimeout(5)

        def serve():
          try:
            connection, _ = listener.accept()
          except OSError:
            return
          with connection, connection.makefile() as stream:
            for line in stream:
              received.append(line.rstrip("\n"))
              if line.startswith("GET_MENU_ITEMS"):
                rows = "".join(f"MENU_ITEM:{name}:{flag}:x\n" for name, flag in offered.items())
                connection.sendall(f"GET_MENU_ITEMS:BEGIN\n{rows}GET_MENU_ITEMS:END\n".encode())
              elif line.startswith("VERSION"):
                connection.sendall(b"VERSION:1:1.1\n")
              elif line.startswith("RETRIEVE_FILE_STATUS"):
                connection.sendall(f"STATUS:OK:{line.rstrip().split(':', 1)[1]}\n".encode())
              elif on_command:
                on_command(line.rstrip("\n"))

        thread = threading.Thread(target=serve)
        thread.start()
        menu = Path(status.__file__).resolve().parent / "folio" / "menu"
        done = subprocess.run([str(menu), "run", *paths], capture_output=True, text=True,
                              env={"XDG_RUNTIME_DIR": runtime, "FOLIO_TARGET": target, "PATH": "/usr/bin", **extra})
        if not received:
          # Refused before connecting: release the waiting accept().
          with socket.socket(socket.AF_UNIX) as waker:
            waker.connect(f"{runtime}/Nextcloud/socket")
        thread.join()
    return done.returncode, json.loads(done.stdout), [line for line in received if not line.startswith(("GET_", "VERSION"))]

  def test_sends_what_is_offered(self):
    self.assertEqual(self.run_menu("free", ["/a b", "/c"], {"MAKE_ONLINE_ONLY": ""})[2], ["MAKE_ONLINE_ONLY:/a b\x1e/c"])
    self.assertEqual(self.run_menu("open", ["/a"], {"OPEN_PRIVATE_LINK": ""})[2], ["OPEN_PRIVATE_LINK:/a"])
    self.assertEqual(self.run_menu("lock", ["/a"], {"UNLOCK_FILE": ""})[2], ["UNLOCK_FILE:/a"])

  def download(self, on_command=None, online_only=True, count=1):
    """Run Download and Open on a file, with a stand-in for xdg-open. Returns the reply and what was opened."""
    with tempfile.TemporaryDirectory(dir=Path.home() if os.access(Path.home(), os.W_OK) else None) as folder:
      path, opened = Path(folder, "a b.txt"), Path(folder, "opened")
      path.write_text(" " if online_only else "local")
      if online_only:
        try:
          os.setxattr(path, status.PLACEHOLDER_ATTRIBUTE, b"x")
        except OSError:
          self.skipTest("no extended attributes here")
      Path(folder, "xdg-open").write_text(f'#!/bin/sh\ncat "$1" > "{opened}.part"; mv "{opened}.part" "{opened}"\n')
      Path(folder, "xdg-open").chmod(0o755)
      for tool in ("python3", "cat", "mv"):
        os.symlink(f"/usr/bin/{tool}", Path(folder, tool))
      result = self.run_menu("download", [str(path)] * count, {"MAKE_AVAILABLE_LOCALLY": ""},
                             on_command and (lambda line: on_command(path)), PATH=folder, NEXTCLOUD_MENU_IDLE_LIMIT="0.5")
      deadline = time.monotonic() + (3 if result[0] == 0 else 0)
      while not opened.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
      return (*result, opened.read_text() if opened.exists() else None)

  def test_download_then_open(self):
    def fetch(path):
      time.sleep(0.3)
      path.with_suffix(".new").write_text("contents")
      path.with_suffix(".new").replace(path)

    code, reply, sent, opened = self.download(fetch)
    self.assertEqual((code, opened), (0, "contents"))
    self.assertIn("notice", reply)
    self.assertEqual([line.split(":")[0] for line in sent if not line.startswith("RETRIEVE")], ["MAKE_AVAILABLE_LOCALLY"])

  def test_download_opens_a_local_file_right_away(self):
    self.assertEqual(self.download(online_only=False), (0, {}, [], "local"))

  def test_placeholder_is_never_opened(self):
    code, reply, _, opened = self.download()
    self.assertEqual((code, opened), (1, None))
    self.assertIn("connected", reply["error"])
    self.assertEqual(self.download(count=2)[::3], (1, None))

  def test_refuses_the_rest(self):
    for target, paths, offered in (("free", ["/a"], {"MAKE_ONLINE_ONLY": "d"}), ("share", ["/a"], {}),
                                   ("share", ["/a", "/b"], {"SHARE": ""}), ("free", ["/a\nSHARE:/b"], {"MAKE_ONLINE_ONLY": ""})):
      with self.subTest(target=target, paths=paths):
        code, reply, sent = self.run_menu(target, paths, offered)
        self.assertEqual((code, sent), (1, []))
        self.assertIn("error", reply)


class TrayIconTest(unittest.TestCase):
  """The list handed to Omarchy's tray must keep every icon that is not ours."""

  def model(self, expression):
    node = shutil.which("node")
    if not node:
      self.skipTest("node is not installed")
    model = Path(__file__).resolve().parent.parent / "Model.js"
    script = f"const m = require(process.argv[1]); console.log(JSON.stringify({expression}))"
    result = subprocess.run([node, "-e", script, str(model)], capture_output=True, text=True, timeout=20, check=True)
    return json.loads(result.stdout)

  def test_hiding_and_showing_keeps_the_other_icons(self):
    self.assertEqual(self.model('m.withItem(["a", "b"], "Nextcloud", true)'), ["a", "b", "Nextcloud"])
    self.assertEqual(self.model('m.withItem(["a", "Nextcloud", "b"], "Nextcloud", false)'), ["a", "b"])

  def test_hiding_twice_adds_one_entry(self):
    self.assertEqual(self.model('m.withItem(["Nextcloud"], "Nextcloud", true)'), ["Nextcloud"])

  def test_a_missing_list_counts_as_empty(self):
    self.assertEqual(self.model('m.withItem(m.stringList(undefined), "Nextcloud", true)'), ["Nextcloud"])

  def test_finds_the_tray_in_any_section(self):
    layout = '{left: ["x"], right: [{id: "omarchy.tray", hidden: ["a"]}]}'
    self.assertEqual(self.model(f'm.barEntry({layout}, "omarchy.tray")'), {"id": "omarchy.tray", "hidden": ["a"]})
    self.assertEqual(self.model('m.barEntry({tray: ["omarchy.tray"]}, "omarchy.tray")'), {"id": "omarchy.tray"})
    self.assertIsNone(self.model('m.barEntry({left: ["x"], right: null}, "omarchy.tray")'))
    self.assertIsNone(self.model('m.barEntry(null, "omarchy.tray")'))


if __name__ == "__main__":
  unittest.main()
