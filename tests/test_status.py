import fcntl
import importlib.machinery
import importlib.util
import json
import os
import shutil
import signal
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


class ConfigChangeTest(HomeTest):
  """The client and the helper both rewrite nextcloud.cfg. Neither may lose the other's change."""

  def setUp(self):
    super().setUp()
    self.write("0\\url=https://c", "moveToTrash=false")
    self.lock = self.config.parent / "nextcloud.cfg.lock"

  def leftovers(self):
    return sorted(set(os.listdir(self.config.parent)) - {"nextcloud.cfg"})

  def test_a_change_made_meanwhile_is_kept(self):
    def in_place(text):
      self.config.write_text(text)

    def as_new_file(text):
      fresh = self.config.with_suffix(".new")
      fresh.write_text(text)
      fresh.replace(self.config)

    for save in (in_place, as_new_file):
      with self.subTest(save=save.__name__):
        self.write("0\\url=https://c", "moveToTrash=false")
        seen = []

        def change(text):
          seen.append(text)
          if len(seen) == 1:
            # Someone else saves an account after the helper has read the file.
            save(text.replace("0\\url=https://c", "0\\url=https://c\n1\\url=https://d"))
          return text.replace("moveToTrash=false", "moveToTrash=true")

        status.update_config(change)
        self.assertEqual(self.config.read_text(), "[General]\nmoveToTrash=true\n[Accounts]\n0\\url=https://c\n1\\url=https://d\nversion=13\n")
        self.assertEqual(len(seen), 2)
        self.assertEqual(self.leftovers(), [])

  def test_the_same_text_in_another_file_is_not_the_file_that_was_read(self):
    seen = []

    def change(text):
      seen.append(text)
      if len(seen) == 1:
        fresh = self.config.with_suffix(".new")
        fresh.write_text(text)
        fresh.replace(self.config)
      return text + "x=1\n"

    status.update_config(change)
    self.assertEqual(len(seen), 2)
    self.assertTrue(self.config.read_text().endswith("x=1\n"))

  def test_gives_up_on_a_file_that_keeps_changing(self):
    seen = []

    def change(text):
      seen.append(text)
      self.config.write_text(text + f"other={len(seen)}\n")
      return text.replace("moveToTrash=false", "moveToTrash=true")

    with self.assertRaises(status.ConfigError):
      status.update_config(change)
    self.assertEqual(len(seen), status.CONFIG_ATTEMPTS)
    # What the other one wrote last is what stays.
    self.assertIn(f"other={status.CONFIG_ATTEMPTS}\n", self.config.read_text())
    self.assertIn("moveToTrash=false", self.config.read_text())
    self.assertEqual(self.leftovers(), [])

  def test_nothing_is_written_when_nothing_changes(self):
    before = self.config.stat()
    self.assertEqual(status.set_client_setting("moveToTrash", "false"), (True, ""))
    self.assertEqual((self.config.stat().st_ino, self.config.stat().st_mtime_ns), (before.st_ino, before.st_mtime_ns))

  def test_holds_the_lock_where_the_client_looks_for_it(self):
    real = self.home / "dotfiles.cfg"
    self.config.rename(real)
    self.config.symlink_to(real)
    seen = []

    def change(text):
      seen.append(self.lock.read_text().split("\n"))
      return text + "x=1\n"

    status.update_config(change)
    self.assertEqual(seen[0][0], str(os.getpid()))
    self.assertEqual(seen[0][2], os.uname().nodename)
    self.assertTrue(real.read_text().endswith("x=1\n"))
    self.assertEqual(self.leftovers(), [])
    self.assertEqual(sorted(os.listdir(self.home)), [".config", "Cloud, files", "dotfiles.cfg"])

  def hold_lock(self):
    """Take the lock the way Qt does for the client: create it, then flock it."""
    descriptor = os.open(self.lock, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o644)
    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    os.write(descriptor, b"1\nnextcloud\nhost\n\n\n")
    return descriptor

  def test_waits_while_the_client_saves(self):
    descriptor = self.hold_lock()
    result = []
    thread = threading.Thread(target=lambda: result.append(status.set_client_setting("moveToTrash", "true")))
    with mock.patch.object(status, "try_config_lock", wraps=status.try_config_lock) as attempt:
      thread.start()
      deadline = time.monotonic() + 2.5
      while attempt.call_count < 3 and time.monotonic() < deadline:
        time.sleep(0.01)
      self.assertIn("moveToTrash=false", self.config.read_text())
      self.assertTrue(thread.is_alive())
      os.unlink(self.lock)
      os.close(descriptor)
      thread.join(5)
    self.assertEqual(result, [(True, "")])
    self.assertIn("moveToTrash=true", self.config.read_text())
    self.assertEqual(self.leftovers(), [])
    # Waiting is all it does meanwhile: nothing of its own appears next to a lock that is in use.
    self.assertGreaterEqual(attempt.call_count, 3)
    self.assertEqual({call.args[0] for call in attempt.call_args_list}, {"nextcloud.cfg.lock"})

  def test_never_removes_a_lock_it_did_not_get(self):
    descriptor = self.hold_lock()
    self.addCleanup(os.close, descriptor)
    with mock.patch.object(status, "CONFIG_LOCK_SECONDS", 0.2):
      ok, message = status.set_client_setting("moveToTrash", "true")
    self.assertFalse(ok)
    self.assertIn("locked right now", message)
    self.assertIn("moveToTrash=false", self.config.read_text())
    self.assertEqual(os.fstat(descriptor).st_ino, self.lock.stat().st_ino)
    # Nor one that is only a planted link.
    self.lock.unlink()
    victim = self.home / "victim"
    victim.write_text("keep")
    self.lock.symlink_to(victim)
    with mock.patch.object(status, "CONFIG_LOCK_SECONDS", 0.2):
      self.assertFalse(status.set_client_setting("moveToTrash", "true")[0])
    self.assertTrue(self.lock.is_symlink())
    self.assertEqual(victim.read_text(), "keep")

  def test_a_lock_qt_cleared_away_is_not_ours(self):
    # Qt may remove a lock it takes for a leftover right after it was created.
    real_flock = fcntl.flock

    def flock(descriptor, operation):
      os.unlink(self.lock)
      return real_flock(descriptor, operation)

    with status.open_directory(self.config.parent) as directory:
      with mock.patch.object(status.fcntl, "flock", flock):
        self.assertIsNone(status.try_config_lock(self.lock.name, directory, b"x"))
      self.assertEqual(self.leftovers(), [])
      descriptor = status.try_config_lock(self.lock.name, directory, b"x")
      self.assertIsNotNone(descriptor)
      self.assertIsNone(status.try_config_lock(self.lock.name, directory, b"x"))
      status.release_config_lock(descriptor, self.lock.name, directory)
    self.assertEqual(self.leftovers(), [])

  def test_a_lock_qt_is_clearing_away_is_left_to_it(self):
    with status.open_directory(self.config.parent) as directory, \
         mock.patch.object(status.fcntl, "flock", side_effect=BlockingIOError):
      self.assertIsNone(status.try_config_lock(self.lock.name, directory, b"x"))
    self.assertTrue(self.lock.exists())

  def test_release_leaves_a_lock_that_is_not_ours(self):
    with status.open_directory(self.config.parent) as directory:
      descriptor = status.try_config_lock(self.lock.name, directory, b"x")
      self.lock.unlink()
      other = self.hold_lock()
      self.addCleanup(os.close, other)
      status.release_config_lock(descriptor, self.lock.name, directory)
    self.assertEqual(os.fstat(other).st_ino, self.lock.stat().st_ino)

  def gone_process(self):
    process = subprocess.Popen(["true"])
    process.wait()
    return process.pid

  def test_clears_a_lock_whose_owner_is_gone(self):
    host, boot, gone = os.uname().nodename, status.boot_id(), self.gone_process()
    for label, text, age in (("process ended", f"{gone}\nnextcloud\n{host}\n\n{boot}\n", 0),
                             ("process ended, as Qt records it", f"{gone}\nnextcloud\n{host}\n{status.machine_id()}\n{boot}\n", 0),
                             ("from before a reboot", f"{os.getpid()}\nnextcloud\n{host}\n\n00000000-0000-0000-0000-000000000000\n", 0),
                             ("older than Qt allows", "", 31)):
      with self.subTest(label):
        self.write("0\\url=https://c", "moveToTrash=false")
        self.lock.write_text(text)
        os.utime(self.lock, (time.time() - age,) * 2)
        self.assertEqual(status.set_client_setting("moveToTrash", "true"), (True, ""))
        self.assertIn("moveToTrash=true", self.config.read_text())
        self.assertEqual(self.leftovers(), [])

  def test_leaves_a_lock_that_may_still_be_held(self):
    host, boot, gone = os.uname().nodename, status.boot_id(), self.gone_process()
    for label, text in (("its process lives", f"{os.getpid()}\nnextcloud\n{host}\n\n{boot}\n"),
                        ("another host", f"{gone}\nnextcloud\nelsewhere\n\n{boot}\n"),
                        ("another machine of this name", f"{gone}\nnextcloud\n{host}\n{'f' * 32}\n{boot}\n"),
                        ("no owner recorded yet", ""),
                        ("not a process", f"-{gone}\nnextcloud\n{host}\n\n{boot}\n"),
                        ("nonsense", "9" * 40 + "\n\n" + host + "\n")):
      with self.subTest(label):
        self.lock.write_text(text)
        with mock.patch.object(status, "CONFIG_LOCK_SECONDS", 0.2):
          self.assertFalse(status.set_client_setting("moveToTrash", "true")[0])
        self.assertEqual(self.lock.read_text(), text)
        self.assertIn("moveToTrash=false", self.config.read_text())
    # Whatever it records and however old it is: a lock someone holds stays.
    self.lock.unlink()
    descriptor = self.hold_lock()
    self.addCleanup(os.close, descriptor)
    os.ftruncate(descriptor, 0)
    os.pwrite(descriptor, f"{gone}\nnextcloud\n{host}\n\n{boot}\n".encode(), 0)
    os.utime(self.lock, (time.time() - 3600,) * 2)
    with mock.patch.object(status, "CONFIG_LOCK_SECONDS", 0.2):
      self.assertFalse(status.set_client_setting("moveToTrash", "true")[0])
    self.assertEqual(os.fstat(descriptor).st_ino, self.lock.stat().st_ino)
    self.assertIn("moveToTrash=false", self.config.read_text())

  def test_leaves_a_lock_that_someone_else_is_clearing(self):
    # Qt takes nextcloud.cfg.lock.rmlock for the moment in which it clears a lock away.
    self.lock.write_text(f"{self.gone_process()}\nnextcloud\n{os.uname().nodename}\n\n{status.boot_id()}\n")
    guard = self.lock.with_name("nextcloud.cfg.lock.rmlock")
    guard.write_text("")
    with mock.patch.object(status, "CONFIG_LOCK_SECONDS", 0.2):
      self.assertEqual(status.set_client_setting("moveToTrash", "true"),
                       (False, "The Nextcloud settings are locked right now. Try again in a moment."))
    self.assertEqual(self.leftovers(), ["nextcloud.cfg.lock", "nextcloud.cfg.lock.rmlock"])
    guard.unlink()
    self.assertEqual(status.set_client_setting("moveToTrash", "true"), (True, ""))
    self.assertEqual(self.leftovers(), [])

  def test_clears_a_leftover_lock_on_the_clearing_too(self):
    leftover = f"{self.gone_process()}\nnextcloud\n{os.uname().nodename}\n\n{status.boot_id()}\n"
    for extra in (".rmlock", ".rmlock.rmlock"):
      with self.subTest(extra):
        self.write("0\\url=https://c", "moveToTrash=false")
        self.lock.write_text(leftover)
        for end in range(len(".rmlock"), len(extra) + 1, len(".rmlock")):
          self.lock.with_name(self.lock.name + extra[:end]).write_text(leftover)
        self.assertEqual(status.set_client_setting("moveToTrash", "true"), (True, ""))
        self.assertEqual(self.leftovers(), [])

  def test_a_lock_taken_while_a_leftover_one_is_cleared_stays(self):
    self.lock.write_text(f"{self.gone_process()}\nnextcloud\n{os.uname().nodename}\n\n{status.boot_id()}\n")
    real_flock = fcntl.flock

    def flock(descriptor, operation):
      # Someone else cleared the leftover lock away and took a new one, just now.
      os.unlink(self.lock)
      self.lock.write_text("new")
      return real_flock(descriptor, operation)

    with status.open_directory(self.config.parent) as directory, mock.patch.object(status.fcntl, "flock", flock):
      self.assertFalse(status.leftover_lock(self.lock.name, directory, remove=True))
    self.assertEqual(self.lock.read_text(), "new")

  def test_ending_is_held_back_only_while_the_lock_is_held(self):
    def held():
      return set(status.LOCK_SIGNALS) & signal.pthread_sigmask(signal.SIG_BLOCK, ())

    seen = []
    status.update_config(lambda text: seen.append(held()) or text.replace("moveToTrash=false", "moveToTrash=true"))
    self.assertEqual(seen, [set(status.LOCK_SIGNALS)])
    self.assertEqual(held(), set())
    # Not while it waits for a lock, and not after it gave up on one.
    descriptor = self.hold_lock()
    self.addCleanup(os.close, descriptor)
    waiting, sleep = [], time.sleep
    with mock.patch.object(status, "CONFIG_LOCK_SECONDS", 0.2), \
         mock.patch.object(status.time, "sleep", lambda seconds: (waiting.append(held()), sleep(seconds))):
      self.assertFalse(status.set_client_setting("moveToTrash", "false")[0])
    self.assertTrue(waiting)
    self.assertEqual(set().union(*waiting), set())
    self.assertEqual(held(), set())

  def test_follows_the_link_to_where_it_leads_now(self):
    first, second = self.home / "first.cfg", self.home / "second.cfg"
    self.config.rename(first)
    second.write_text(first.read_text())
    self.config.symlink_to(first)
    original = first.read_text()
    seen = []

    def change(text):
      seen.append(text)
      if len(seen) == 1:
        # The link is pointed elsewhere after the helper has read the file.
        self.config.unlink()
        self.config.symlink_to(second)
      return text.replace("moveToTrash=false", "moveToTrash=true")

    status.update_config(change)
    self.assertEqual(len(seen), 2)
    self.assertEqual(first.read_text(), original)
    self.assertIn("moveToTrash=true", second.read_text())
    # And when it moves while the helper waits for the lock.
    descriptor = self.hold_lock()
    result = []
    thread = threading.Thread(target=lambda: result.append(status.set_client_setting("moveToTrash", "false")))
    thread.start()
    time.sleep(0.3)
    self.config.unlink()
    self.config.symlink_to(first)
    first.write_text(original.replace("moveToTrash=false", "moveToTrash=true"))
    os.unlink(self.lock)
    os.close(descriptor)
    thread.join(5)
    self.assertEqual(result, [(True, "")])
    self.assertIn("moveToTrash=false", first.read_text())
    self.assertIn("moveToTrash=true", second.read_text())

  def test_keeps_clear_of_the_moment_of_the_last_save(self):
    # Qt only sees a same-length edit if the file's time differs from the one it knows.
    self.write("0\\url=https://c", "newBigFolderSizeLimit=500")
    os.utime(self.config)
    before = self.config.stat()
    self.assertEqual(status.set_client_setting("newBigFolderSizeLimit", "501"), (True, ""))
    after = self.config.stat()
    self.assertEqual(after.st_size, before.st_size)
    self.assertGreaterEqual(after.st_mtime - before.st_mtime, 0.009)

  def test_virtual_files_switch_keeps_a_change_made_meanwhile(self):
    key = "0\\Folders\\1\\"
    self.write(f'0\\url=https://c\n{key}localPath="{self.sync}/"\n{key}virtualFilesMode=off')
    real_read, real_isdir = status.read_file, os.path.isdir
    saved, looked = [], []

    def read(path, limit, dir_fd=None):
      result = real_read(path, limit, dir_fd)
      if not saved and self.lock.exists():
        # Someone else saves after the helper has read the file under the lock.
        saved.append(True)
        self.config.write_text(result[0].decode().replace("version=13", f"{key}paused=true\nversion=13"))
      return result

    def isdir(path):
      looked.append(self.lock.exists())
      return real_isdir(path)

    with mock.patch.object(status, "client_running", return_value=False), \
         mock.patch.object(status, "xattr_vfs_available", return_value=True), \
         mock.patch.object(status, "read_file", read), mock.patch.object(status.os.path, "isdir", isdir):
      self.assertEqual(status.set_virtual_files(True), (True, ""))
    self.assertEqual(saved, [True])
    self.assertIn(f"{key}virtualFilesMode=xattr", self.config.read_text())
    self.assertIn(f"{key}paused=true", self.config.read_text())
    # The sync folders, which may be on a network mount, are not looked at while the client is kept waiting.
    self.assertTrue(looked)
    self.assertFalse(any(looked))

  def test_ending_the_helper_waits_until_the_lock_is_released(self):
    code = ("import sys, time; sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1]); import status\n"
            "def change(text):\n  print('locked', flush=True); time.sleep(1); return text.replace('moveToTrash=false', 'moveToTrash=true')\n"
            "status.update_config(change); print('released', flush=True); time.sleep(30)\n")
    helper = subprocess.Popen([sys.executable, "-c", code, str(Path(status.__file__).parent)], stdout=subprocess.PIPE, text=True,
                              env={**os.environ, "HOME": str(self.home)})
    self.addCleanup(helper.kill)
    self.assertEqual(helper.stdout.readline(), "locked\n")
    self.assertTrue(self.lock.exists())
    helper.terminate()
    self.assertEqual(helper.wait(10), -signal.SIGTERM)
    # It ended on leaving the lock: after the file was replaced, before anything else.
    self.assertEqual(helper.stdout.read(), "")
    helper.stdout.close()
    self.assertIn("moveToTrash=true", self.config.read_text())
    self.assertEqual(self.leftovers(), [])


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

  MENU = Path(status.__file__).resolve().parent / "folio" / "menu"

  def run_menu(self, target, paths, offered, on_command=None, state="OK", delay=0, **extra):
    received = []
    finished = threading.Event()
    with tempfile.TemporaryDirectory() as runtime:
      os.mkdir(f"{runtime}/Nextcloud")
      with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(f"{runtime}/Nextcloud/socket")
        listener.listen()
        listener.settimeout(0.1)

        def answer(connection):
          with connection, connection.makefile() as stream:
            for line in stream:
              received.append(line.rstrip("\n"))
              if line.startswith("GET_MENU_ITEMS"):
                rows = "".join(f"MENU_ITEM:{name}:{flag}:x\n" for name, flag in offered.items())
                connection.sendall(f"GET_MENU_ITEMS:BEGIN\n{rows}GET_MENU_ITEMS:END\n".encode())
              elif line.startswith("VERSION"):
                connection.sendall(b"VERSION:1:1.1\n")
              elif line.startswith("RETRIEVE_FILE_STATUS"):
                time.sleep(delay)
                try:
                  connection.sendall(f"STATUS:{state}:{line.rstrip().split(':', 1)[1]}\n".encode())
                except OSError:
                  pass  # The menu stopped waiting for this answer.
              elif on_command:
                on_command(line.rstrip("\n"))

        def serve():
          # The menu asks for a file's state on a connection of its own each time.
          answering = []
          while not finished.is_set():
            try:
              connection, _ = listener.accept()
            except OSError:
              continue
            answering.append(threading.Thread(target=answer, args=(connection,)))
            answering[-1].start()
          for thread in answering:
            thread.join()

        thread = threading.Thread(target=serve)
        thread.start()
        try:
          # A menu that never ends fails here instead of hanging the tests.
          done = subprocess.run([str(self.MENU), "run", *paths], capture_output=True, text=True, timeout=30,
                                env={"XDG_RUNTIME_DIR": runtime, "FOLIO_TARGET": target, "PATH": "/usr/bin", **extra})
        finally:
          finished.set()
          thread.join()
    return done.returncode, json.loads(done.stdout), [line for line in received if not line.startswith(("GET_", "VERSION"))]

  def test_sends_what_is_offered(self):
    self.assertEqual(self.run_menu("free", ["/a b", "/c"], {"MAKE_ONLINE_ONLY": ""})[2], ["MAKE_ONLINE_ONLY:/a b\x1e/c"])
    self.assertEqual(self.run_menu("open", ["/a"], {"OPEN_PRIVATE_LINK": ""})[2], ["OPEN_PRIVATE_LINK:/a"])
    self.assertEqual(self.run_menu("lock", ["/a"], {"UNLOCK_FILE": ""})[2], ["UNLOCK_FILE:/a"])

  def download(self, on_command=None, online_only=True, count=1, state="OK", delay=0, **limits):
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
                             on_command and (lambda line: on_command(path)), state, delay, PATH=folder,
                             **{"NEXTCLOUD_MENU_IDLE_LIMIT": "0.5", **limits})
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

  def asked_for_state(self, sent):
    return len([line for line in sent if line.startswith("RETRIEVE_FILE_STATUS")])

  def test_a_download_that_stays_busy_ends_too(self):
    # The client keeps calling the file in progress, so only the limit on the whole wait can end this.
    started = time.monotonic()
    code, reply, sent, opened = self.download(state="SYNC", NEXTCLOUD_MENU_IDLE_LIMIT="2.5", NEXTCLOUD_MENU_TOTAL_LIMIT="3")
    self.assertEqual((code, opened), (1, None))
    self.assertIn("still downloading", reply["error"])
    self.assertGreaterEqual(self.asked_for_state(sent), 1)
    self.assertLess(time.monotonic() - started, 10)

  def test_an_answer_that_comes_too_late_for_the_limit_is_not_a_stopped_client(self):
    # The second question goes out with half a second left, and the answer takes longer.
    code, reply, sent, opened = self.download(state="SYNC", delay=0.8, NEXTCLOUD_MENU_IDLE_LIMIT="2.5", NEXTCLOUD_MENU_TOTAL_LIMIT="2.5")
    self.assertEqual((code, opened), (1, None))
    self.assertIn("still downloading", reply["error"])
    self.assertGreaterEqual(self.asked_for_state(sent), 1)

  def test_a_busy_download_outlasts_the_idle_limit(self):
    def arrive(path):
      time.sleep(3.5)
      path.with_suffix(".new").write_text("contents")
      path.with_suffix(".new").replace(path)

    def fetch(path):
      # In the background, so the stand-in keeps answering meanwhile.
      threading.Thread(target=arrive, args=(path,)).start()

    code, _, sent, opened = self.download(fetch, state="SYNC", NEXTCLOUD_MENU_IDLE_LIMIT="2.5")
    self.assertEqual((code, opened), (0, "contents"))
    self.assertGreaterEqual(self.asked_for_state(sent), 1)

  def load_menu(self, **environment):
    with mock.patch.dict(os.environ, environment):
      loader = importlib.machinery.SourceFileLoader("folio_menu", str(self.MENU))
      menu = importlib.util.module_from_spec(importlib.util.spec_from_loader("folio_menu", loader))
      loader.exec_module(menu)
    return menu

  def test_a_client_too_busy_to_take_the_question_is_not_a_stopped_client(self):
    menu = self.load_menu()
    with mock.patch.object(menu, "Client", side_effect=TimeoutError):
      self.assertRaises(menu.Slow, menu.file_status, "/a", 1)
    with tempfile.TemporaryDirectory() as runtime, mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": runtime}):
      os.mkdir(os.path.join(runtime, "Nextcloud"))
      server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
      self.addCleanup(server.close)
      server.bind(os.path.join(runtime, "Nextcloud", "socket"))
      server.listen(0)
      # It takes no connection. The first question waits in its queue, which then is full.
      for _ in range(3):
        self.assertRaises(menu.Slow, menu.file_status, "/a", 0.2)
      # One that is gone still is gone.
      server.close()
      self.assertRaises(ConnectionRefusedError, menu.file_status, "/a", 0.2)
    # One that took the question and does not answer in time is slow whatever was asked.
    client = menu.Client.__new__(menu.Client)
    client.socket, other = socket.socketpair()
    self.addCleanup(other.close)
    self.addCleanup(client.close)
    client.deadline, client.buffer = time.monotonic() + 0.2, b""
    self.assertRaises(menu.Slow, next, client.lines())

  def test_no_question_waits_longer_than_the_time_left(self):
    menu = self.load_menu()
    asked = []

    class Offers:
      def __init__(self, timeout):
        pass

      def menu(self, path):
        return {"MAKE_AVAILABLE_LOCALLY": (True, "")}

      def send(self, *arguments):
        pass

      settle = close = lambda self: None

    def state(path, timeout):
      asked.append(timeout)
      return "SYNC"

    started = time.monotonic()
    # The file arrives after six seconds, so this ends even when the limit does not work.
    with mock.patch.multiple(menu, Client=Offers, file_status=state, online_only=lambda path: time.monotonic() - started < 6,
                             TOTAL_LIMIT=3, IDLE_LIMIT=30):
      with self.assertRaises(menu.Failure) as failure:
        menu.download("/a")
    self.assertIn("still downloading", str(failure.exception))
    self.assertTrue(asked)
    self.assertLessEqual(max(asked), 2.1)

  def test_the_environment_can_only_shorten_the_limits(self):
    def limits(**environment):
      menu = self.load_menu(**environment)
      return menu.IDLE_LIMIT, menu.TOTAL_LIMIT

    self.assertEqual(limits(), (30, 600))
    for value in ("inf", "nan", "1e9", "600.5", "0", "-1", "soon", ""):
      with self.subTest(value=value):
        self.assertEqual(limits(NEXTCLOUD_MENU_IDLE_LIMIT=value, NEXTCLOUD_MENU_TOTAL_LIMIT=value), (30, 600))
    self.assertEqual(limits(NEXTCLOUD_MENU_IDLE_LIMIT="2", NEXTCLOUD_MENU_TOTAL_LIMIT="45"), (2, 45))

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
