import base64
import contextlib
import datetime
import fcntl
import heapq
import json
import math
import os
import re
import secrets
import select
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


PLUGIN_ID = "io.github.thefreshoffice.nextcloud"
# Marketplace IDs cannot be reused, so 1.6.0 moved to a new one. State written
# under the old ID is still read, or the helper would forget which keyring
# entry works and risk failed logins on the first run.
LEGACY_PLUGIN_ID = "thefreshoffice.nextcloud"

MAX_COMMAND_BYTES = 1024 * 1024
MAX_STATE_BYTES = 256 * 1024
MAX_CONFIG_BYTES = 1024 * 1024


def command_output(command, timeout=4):
  """Run a command and return (exit code, stdout), bounded in time and size."""
  # System tools only: one of these commands prints the account credential.
  environment = dict(os.environ, PATH="/usr/bin:/bin")
  try:
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, start_new_session=True, env=environment)
  except OSError:
    return 1, ""
  deadline = time.monotonic() + timeout
  output = b""
  complete = False
  with process.stdout as stream:
    while len(output) <= MAX_COMMAND_BYTES:
      remaining = deadline - time.monotonic()
      if remaining <= 0 or not select.select([stream], [], [], remaining)[0]:
        break
      chunk = os.read(stream.fileno(), 65536)
      if not chunk:
        complete = True
        break
      output += chunk
  try:
    if not complete:
      raise subprocess.TimeoutExpired(command, timeout)
    code = process.wait(timeout=max(0.1, deadline - time.monotonic()))
  except subprocess.TimeoutExpired:
    try:
      os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
      pass
    process.wait()
    return 1, ""
  return code, output.decode("utf-8", "replace").strip()


def plain(value, limit=300):
  """One line of text without markup or control characters."""
  text = re.sub(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", " ", str(value or ""))
  return text.translate({ord("<"): "\u2039", ord(">"): "\u203a", ord("&"): "\uff06"})[:limit]


def read_file(path, limit, dir_fd=None):
  """Read a regular file owned by this user through a single descriptor: (bytes, stat)."""
  descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dir_fd)
  with os.fdopen(descriptor, "rb") as stream:
    info = os.fstat(descriptor)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
      raise PermissionError("not a regular file owned by this user")
    data = stream.read(limit + 1)
  if len(data) > limit:
    raise OSError("file is too large")
  return data, info


def read_bounded(path, limit, dir_fd=None):
  return read_file(path, limit, dir_fd)[0]


def same_file(one, other):
  return (one.st_dev, one.st_ino) == (other.st_dev, other.st_ino)


def write_atomic(name, data, dir_fd, mode=0o600, unchanged=None):
  """Replace a file in an open directory without following or truncating anything.

  unchanged, when given, is asked once the new file is complete, right before
  it takes the old one's place. On False the old file stays and this returns
  False.
  """
  temporary = f".{name}.{secrets.token_hex(8)}.tmp"
  descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=dir_fd)
  try:
    with os.fdopen(descriptor, "wb") as stream:
      os.fchmod(descriptor, mode)
      stream.write(data)
      stream.flush()
      os.fsync(descriptor)
    if unchanged is not None and not unchanged():
      os.unlink(temporary, dir_fd=dir_fd)
      return False
    os.rename(temporary, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    os.fsync(dir_fd)
    return True
  except BaseException:
    try:
      os.unlink(temporary, dir_fd=dir_fd)
    except OSError:
      pass
    raise


def open_state_dir(plugin_id, create):
  """Open ~/.local/state/omarchy/<plugin_id>, refusing symlinks below the home."""
  flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
  descriptor = os.open(Path.home(), flags)
  for name in (".local", "state", "omarchy", plugin_id):
    try:
      if create:
        try:
          os.mkdir(name, 0o700, dir_fd=descriptor)
        except FileExistsError:
          pass
      child = os.open(name, flags | os.O_NOFOLLOW, dir_fd=descriptor)
    finally:
      os.close(descriptor)
    descriptor = child
  try:
    if os.fstat(descriptor).st_uid != os.geteuid():
      raise PermissionError("state directory belongs to someone else")
    if create:
      os.fchmod(descriptor, 0o700)
  except BaseException:
    os.close(descriptor)
    raise
  return descriptor


def read_state(name):
  """Parsed JSON from the state directory, or None."""
  for plugin_id in (PLUGIN_ID, LEGACY_PLUGIN_ID):
    try:
      directory = open_state_dir(plugin_id, create=False)
      try:
        return json.loads(read_bounded(name, MAX_STATE_BYTES, dir_fd=directory))
      finally:
        os.close(directory)
    except FileNotFoundError:
      continue
    except (OSError, ValueError, RecursionError):
      return None
  return None


def write_state(name, value):
  try:
    directory = open_state_dir(PLUGIN_ID, create=True)
    try:
      write_atomic(name, (json.dumps(value) + "\n").encode("utf-8"), directory)
    finally:
      os.close(directory)
    return True
  except OSError:
    return False


CONFIG_PATH = Path.home() / ".config" / "Nextcloud" / "nextcloud.cfg"
# The client holds its lock for the few milliseconds a save takes.
CONFIG_LOCK_SECONDS = 3
# How often a change is made again because the file changed meanwhile.
CONFIG_ATTEMPTS = 3
# Qt's own figure: a lock file older than this counts as left over.
LOCK_STALE_SECONDS = 30
# What ending the helper is held back from while it has the lock.
LOCK_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


class ConfigError(Exception):
  """Why the client configuration was left as it was, in words for the panel."""


def read_config_text():
  # The file itself may be a symlink into someone's dotfiles, so resolve it
  # once and refuse links from there on.
  return read_bounded(os.path.realpath(CONFIG_PATH), MAX_CONFIG_BYTES).decode("utf-8")


@contextlib.contextmanager
def open_directory(path):
  descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
  try:
    yield descriptor
  finally:
    os.close(descriptor)


def boot_id():
  try:
    with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as stream:
      return stream.read(36)
  except (OSError, ValueError):
    return ""


def machine_id():
  try:
    with open("/etc/machine-id", encoding="ascii") as stream:
      return stream.read(32)
  except (OSError, ValueError):
    return ""


def lock_owner():
  """What Qt records in a lock file: process, program, host, host id and boot id.

  The host id stays empty, which makes Qt go by the host name. With these, Qt
  sees at once that a lock is left over when this process is gone.
  """
  try:
    program = os.path.basename(os.readlink("/proc/self/exe"))
  except OSError:
    program = ""
  return f"{os.getpid()}\n{program}\n{os.uname().nodename}\n\n{boot_id()}\n".encode("utf-8")


def still_named(descriptor, name, directory):
  """True while the name leads to the very file behind the descriptor."""
  try:
    return same_file(os.fstat(descriptor), os.stat(name, dir_fd=directory, follow_symlinks=False))
  except OSError:
    return False


def release_config_lock(descriptor, name, directory):
  """Remove the lock file, if it still is the one created here, and let go of it."""
  try:
    if still_named(descriptor, name, directory):
      os.unlink(name, dir_fd=directory)
  except OSError:
    pass
  finally:
    os.close(descriptor)


def try_config_lock(name, directory, owner):
  """One attempt at the lock: its descriptor, or None while someone else has it."""
  try:
    descriptor = os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644, dir_fd=directory)
  except FileExistsError:
    return None
  try:
    try:
      fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
      # Qt is clearing away what it took for a leftover lock. The file is theirs now.
      os.close(descriptor)
      return None
    except OSError:
      pass  # No flock on this file system. Qt then takes the file alone for the lock, and so does this.
    os.write(descriptor, owner)
    # As Qt does: the lock only counts if the name still leads to this file.
    if still_named(descriptor, name, directory):
      return descriptor
    os.close(descriptor)
    return None
  except BaseException:
    release_config_lock(descriptor, name, directory)
    raise


def lock_is_leftover(descriptor):
  """Qt's test for a lock whose owner is gone, a little stricter.

  Left over is a lock older than 30 seconds, or one recorded by a process on
  this host that a reboot or its own end has taken away. A lock that is still
  held never gets past the flock that follows, whatever it records.
  """
  if abs(time.time() - os.fstat(descriptor).st_mtime) > LOCK_STALE_SECONDS:
    return True
  fields = os.pread(descriptor, 1024, 0).decode("utf-8", "replace").split("\n") + [""] * 5
  process, _, host, host_id, boot = fields[:5]
  if not (process.isascii() and process.isdigit() and len(process) < 8 and int(process) > 0):
    return False
  if host != os.uname().nodename or (host_id and host_id != machine_id()):
    return False
  if boot and boot_id() and boot != boot_id():
    return True
  try:
    os.kill(int(process), 0)
  except ProcessLookupError:
    return True
  except OSError:
    pass
  return False


def leftover_lock(name, directory, remove=False):
  """True if the lock's owner is gone. With remove: True once it is cleared away."""
  descriptor = os.open(name, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=directory)
  try:
    info = os.fstat(descriptor)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or not lock_is_leftover(descriptor):
      return False
    if remove:
      # Whoever holds the lock holds this too. Getting it proves nobody does.
      # Where the file system has no flock there is no such proof, and the
      # lock stays: stricter than Qt, which clears it then.
      fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
      if not still_named(descriptor, name, directory):
        return False
      os.unlink(name, dir_fd=directory)
    return True
  finally:
    os.close(descriptor)


def clear_leftover_lock(name, directory, owner, further=2):
  """Remove a lock whose owner is gone, the way Qt does. True when the way is free."""
  try:
    if not leftover_lock(name, directory):
      return False
    # Qt lets one process at a time clear a lock away, by a lock of its own on
    # the clearing, and looks again once it has that. Without it, whoever
    # comes second removes the lock that has been taken in the meantime. That
    # lock can be left over too, and is then cleared in the same way.
    guard_name = name + ".rmlock"
    guard = try_config_lock(guard_name, directory, owner)
    if guard is None and further and clear_leftover_lock(guard_name, directory, owner, further - 1):
      guard = try_config_lock(guard_name, directory, owner)
    if guard is None:
      return False
    try:
      return leftover_lock(name, directory, remove=True)
    finally:
      release_config_lock(guard, guard_name, directory)
  except FileNotFoundError:
    return True
  except OSError:
    return False


@contextlib.contextmanager
def config_lock(directory):
  """Hold the lock the client takes before it saves its configuration.

  The client saves through Qt's QSettings: it creates nextcloud.cfg.lock,
  locks it, reads the file again if it changed and only then replaces it.
  Taking that lock the same way (QLockFile: create it exclusively, flock it,
  record the owner) makes the client wait here instead of saving in between.
  A lock that someone holds is waited for and never taken away. One whose
  owner is gone by Qt's rule is cleared the way Qt clears it, with the flock
  as the proof that nobody holds it.
  """
  name = CONFIG_PATH.name + ".lock"
  owner = lock_owner()
  deadline = time.monotonic() + CONFIG_LOCK_SECONDS
  while True:
    # Being ended has to wait for the few milliseconds from here to the
    # release, so neither a lock nor a temporary file is left behind. Nothing
    # in between looks further than the configuration's own folder.
    mask = signal.pthread_sigmask(signal.SIG_BLOCK, LOCK_SIGNALS)
    descriptor, cleared = None, False
    try:
      descriptor = try_config_lock(name, directory, owner)
      if descriptor is None:
        cleared = clear_leftover_lock(name, directory, owner)
    finally:
      if descriptor is None:
        signal.pthread_sigmask(signal.SIG_SETMASK, mask)
    if descriptor is not None:
      break
    if time.monotonic() >= deadline:
      raise ConfigError("The Nextcloud settings are locked right now. Try again in a moment.")
    if not cleared:
      time.sleep(0.05)
  try:
    yield
  finally:
    release_config_lock(descriptor, name, directory)
    signal.pthread_sigmask(signal.SIG_SETMASK, mask)


def update_config(change):
  """Rewrite the client configuration as change(text) without undoing the client's saves.

  The client's own lock is held meanwhile, so the client cannot save in
  between. For anyone who writes the file without that lock, it is read once
  more right before it is replaced: it has to be the very file, with the very
  bytes, that change() was given, and still the one the client's path leads
  to. Otherwise the change is made again on what is there now. change()
  raises ConfigError when it does not apply.
  """
  with open_directory(CONFIG_PATH.parent) as lock_directory, config_lock(lock_directory):
    for _ in range(CONFIG_ATTEMPTS):
      # The file itself may be a symlink into someone's dotfiles. It is
      # resolved here, under the lock, and then read, compared and replaced
      # through one open directory.
      target = Path(os.path.realpath(CONFIG_PATH))
      with open_directory(target.parent) as directory:
        before, info = read_file(target.name, MAX_CONFIG_BYTES, dir_fd=directory)
        data = change(before.decode("utf-8")).encode("utf-8")
        if data == before:
          return
        # Qt tells a changed file by its size and its time of writing, which
        # the kernel keeps in steps of a few milliseconds. Keep clear of the
        # step of the last save, or an edit of the same length goes unseen.
        time.sleep(max(0.0, min(0.02, 0.02 - (time.time() - info.st_mtime))))

        def unchanged():
          try:
            now, now_info = read_file(target.name, MAX_CONFIG_BYTES, dir_fd=directory)
            return now == before and same_file(now_info, info) and same_file(os.stat(CONFIG_PATH), now_info)
          except OSError:
            return False

        if write_atomic(target.name, data, directory, stat.S_IMODE(info.st_mode) & 0o666, unchanged):
          return
  raise ConfigError("The Nextcloud configuration keeps changing. Try again in a moment.")


def change_config(change):
  """update_config() for the panel: (ok, message)."""
  try:
    update_config(change)
  except ConfigError as error:
    return False, str(error)
  except (OSError, UnicodeDecodeError):
    return False, "Could not update the Nextcloud configuration"
  return True, ""


def config_value(raw):
  """Undo QSettings quoting: names with a comma or semicolon are stored quoted."""
  text = raw.strip()
  if len(text) >= 2 and text[0] == text[-1] == '"':
    text = text[1:-1]
  if "\\" not in text:
    return text
  simple = {"n": "\n", "t": "\t", "r": "\r"}

  def unescape(match):
    token = match.group(1)
    return chr(int(token[1:], 16)) if len(token) > 1 else simple.get(token, token)

  return re.sub(r"\\(x[0-9a-fA-F]{1,4}|.)", unescape, text)


def parse_config(text):
  """Client configuration text as {section: {key: value}}, keys in original case."""
  sections = {}
  current = None
  for line in text.splitlines():
    stripped = line.strip()
    if stripped.startswith("[") and stripped.endswith("]"):
      current = sections.setdefault(stripped[1:-1], {})
    elif current is not None and "=" in stripped and not stripped.startswith((";", "#")):
      key, value = stripped.split("=", 1)
      current[key.strip()] = config_value(value)
  return sections


def read_config():
  try:
    return parse_config(read_config_text())
  except (OSError, UnicodeDecodeError):
    return {}


def find_menu_item(service, menu_path, label):
  code, output = command_output([
    "busctl", "--user", "call", service, menu_path,
    "com.canonical.dbusmenu", "GetLayout", "iias", "--", "0", "-1", "0",
  ])
  if code != 0:
    return None
  try:
    tokens = shlex.split(output)
  except ValueError:
    return None
  wanted = label.casefold()
  item_id = None
  for index, token in enumerate(tokens):
    if token == "(ia{sv}av)" and index + 1 < len(tokens):
      item_id = tokens[index + 1]
    elif token == "label" and item_id is not None and index + 2 < len(tokens) and tokens[index + 1] == "s":
      text = tokens[index + 2].replace("&", "").replace("_", "").strip().casefold()
      if text == wanted:
        return item_id
  return None


def open_settings():
  # The CloudProviders account exposes an "opensettings" gtk action, which
  # avoids matching localized dbusmenu labels. Fall back to the tray menu.
  for folder in cloud_folders()[:1]:
    action_code, _ = command_output([
      "busctl", "--user", "--auto-start=no", "call",
      CLOUD_PROVIDER_SERVICE, folder["object"],
      "org.gtk.Actions", "Activate", "sava{sv}", "opensettings", "0", "0",
    ])
    if action_code == 0:
      return True
  code, output = command_output([
    "busctl", "--user", "get-property", "org.kde.StatusNotifierWatcher",
    "/StatusNotifierWatcher", "org.kde.StatusNotifierWatcher", "RegisteredStatusNotifierItems",
  ])
  if code != 0:
    return False
  tokens = shlex.split(output)
  for item in tokens[2:]:
    slash = item.find("/")
    if slash <= 0:
      continue
    service, item_path = item[:slash], item[slash:]
    title_code, title_output = command_output([
      "busctl", "--user", "get-property", service, item_path,
      "org.kde.StatusNotifierItem", "Title",
    ])
    if title_code != 0 or "Nextcloud" not in title_output:
      continue
    menu_code, menu_output = command_output([
      "busctl", "--user", "get-property", service, item_path,
      "org.kde.StatusNotifierItem", "Menu",
    ])
    menu_tokens = shlex.split(menu_output)
    if menu_code != 0 or len(menu_tokens) < 2:
      continue
    menu_path = menu_tokens[1]
    settings_id = find_menu_item(service, menu_path, "Settings")
    if settings_id is None:
      return False
    event_code, _ = command_output([
      "gdbus", "call", "--session", "--dest", service,
      "--object-path", menu_path, "--method", "com.canonical.dbusmenu.Event",
      settings_id, "clicked", "<0>", "0",
    ])
    return event_code == 0
  return False


# Settings the panel is allowed to change, mapped to their [General] keys.
# Anything outside this table is rejected, so a malformed request cannot
# reach arbitrary parts of the client configuration.
CLIENT_SETTINGS = {
  "confirmExternalStorage": "bool",
  "useNewBigFolderSizeLimit": "bool",
  "newBigFolderSizeLimit": "int",
  "moveToTrash": "bool",
  "optionalServerNotifications": "bool",
  "promptDeleteAllFiles": "bool",
}


def read_client_settings():
  general = read_config().get("General", {})
  values = {}
  for key, kind in CLIENT_SETTINGS.items():
    raw = general.get(key, "").strip()
    if kind == "bool":
      values[key] = raw.lower() in ("true", "1", "yes") if raw else key != "moveToTrash"
    else:
      try:
        values[key] = int(raw) if raw else 500
      except ValueError:
        values[key] = 500
  return values


def set_client_setting(key, value):
  """Write one whitelisted key into [General].

  The client reads the file again before every save and keeps what it finds,
  so the setting survives while it runs; settings it reads only at start-up
  need a restart to apply.
  """
  kind = CLIENT_SETTINGS.get(key)
  if kind is None:
    return False, "Unknown setting"
  if kind == "bool":
    if value not in ("true", "false"):
      return False, "Invalid value"
    text = value
  else:
    try:
      number = int(value)
    except (TypeError, ValueError):
      return False, "Invalid value"
    if not 0 <= number <= 1000000:
      return False, "Value out of range"
    text = str(number)

  def change(content):
    section = ""
    replaced = False
    output = []
    for line in content.splitlines():
      stripped = line.strip()
      if stripped.startswith("[") and stripped.endswith("]"):
        if section == "General" and not replaced:
          output.append(key + "=" + text)
          replaced = True
        section = stripped[1:-1]
      elif section == "General" and stripped.split("=", 1)[0].strip() == key:
        if replaced:
          continue
        output.append(key + "=" + text)
        replaced = True
        continue
      output.append(line)
    if not replaced:
      if section != "General":
        raise ConfigError("Could not find the General section")
      output.append(key + "=" + text)
    return "\n".join(output) + "\n"

  return change_config(change)


def launch_detached(command):
  """Start a program that outlives this helper (uwsm-app stays attached otherwise)."""
  try:
    subprocess.Popen(command, start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True
  except OSError:
    return False


def xattr_vfs_available():
  """The xattr plugin keeps real filenames; the suffix plugin renames every file."""
  roots = ("/usr/lib/qt6/plugins", "/usr/lib64/qt6/plugins", "/usr/lib/qt/plugins", "/usr/lib/nextcloud")
  return any(os.path.exists(os.path.join(root, "nextcloudsync_vfs_xattr.so")) for root in roots)


def set_virtual_files(enabled):
  """Switch the sync folder between full copies and on-demand placeholders.

  The client reads this at start-up, so it has to be stopped while the
  configuration changes.
  """
  if enabled and not xattr_vfs_available():
    return False, "This Nextcloud Desktop build has no on-demand file support"
  if not read_account().get("vfsKey"):
    return False, "Could not find the sync folder in the Nextcloud configuration"
  was_running = client_running()
  if was_running:
    command_output([shutil.which("nextcloud") or "nextcloud", "--quit"], timeout=15)
    for _ in range(30):
      if not client_running():
        break
      time.sleep(0.5)
    else:
      return False, "Nextcloud Desktop did not stop"
  mode = "xattr" if enabled else "off"
  # Looked up only now: the client writes its own changes while it quits. And
  # before the lock is taken: finding the folder looks at the sync folders,
  # which on a network mount can take its time.
  vfs_key = read_account().get("vfsKey", "")

  def change(content):
    lines = []
    seen_vfs = False
    for line in content.splitlines():
      if vfs_key and line.split("=", 1)[0].strip() == vfs_key:
        lines.append(vfs_key + "=" + mode)
        seen_vfs = True
      elif line.startswith("isVfsEnabled="):
        lines.append("isVfsEnabled=" + ("true" if enabled else "false"))
      else:
        lines.append(line)
    if not seen_vfs:
      raise ConfigError("Could not find the sync folder in the Nextcloud configuration")
    return "\n".join(lines) + "\n"

  result = change_config(change)
  # Bring the client back even when the switch failed; it was running before.
  if was_running:
    launch_detached(["uwsm-app", "--", "nextcloud", "--background"])
  return result


def client_running():
  code, output = command_output(["pgrep", "-u", str(os.getuid()), "-x", "nextcloud"])
  return code == 0 and bool(output)


FOLDER_KEY = re.compile(r"(\d+)\\(Folders|FoldersWithPlaceholders|Multifolders)\\([^\\]+)\\localPath")


def read_account(config=None):
  """The configured account and its main sync folder, from the client configuration.

  Account numbers are not reused, so an account that was removed and added
  again is not number 0. The client also files folders under different groups:
  "Multifolders" with several folders, "FoldersWithPlaceholders" once virtual
  files have been used.
  """
  config = read_config() if config is None else config
  section = config.get("Accounts", {})
  general = config.get("General", {})
  account_ids = sorted(int(match.group(1)) for match in (re.fullmatch(r"(\d{1,9})\\url", key) for key in section)
                       if match and section[match.group(0)])
  if not account_ids:
    return {}

  def folders_of(account_id):
    found = []
    for key, path in section.items():
      match = FOLDER_KEY.fullmatch(key)
      if match and int(match.group(1)) == account_id and path:
        prefix = key[:-len("localPath")]
        found.append({"prefix": prefix, "path": path.rstrip("/") or "/", "target": section.get(prefix + "targetPath", "/")})
    # The folder that syncs the whole account first, then in stable order.
    found.sort(key=lambda folder: (not os.path.isdir(folder["path"]), folder["target"] != "/", folder["prefix"]))
    return found

  candidates = [(account_id, folders_of(account_id)) for account_id in account_ids]
  account_id, folders = next((item for item in candidates if item[1] and os.path.isdir(item[1][0]["path"])), candidates[0])
  account = str(account_id) + "\\"
  folder = folders[0] if folders else {"prefix": "", "path": ""}
  vfs_key = folder["prefix"] + "virtualFilesMode"

  def general_bool(name, fallback):
    value = general.get(name, "").strip().lower()
    return fallback if value == "" else value in ("true", "1", "yes")

  try:
    big_folder_limit = int(general.get("newBigFolderSizeLimit", "").strip() or 500)
  except ValueError:
    big_folder_limit = 500
  return {
    "accountPath": folder["path"],
    "serverUrl": section.get(account + "url", ""),
    "displayName": section.get(account + "displayName", ""),
    "paused": bool(folders) and all(section.get(item["prefix"] + "paused", "").lower() == "true" for item in folders),
    "credentialUser": section.get(account + "webflow_user", "") or section.get(account + "dav_user", ""),
    "vfsMode": section.get(vfs_key, "off").strip().lower(),
    "vfsKey": vfs_key if vfs_key in section else "",
    # confirmExternalStorage=false means new team folders and external mounts
    # start downloading without asking.
    "autoSyncNewMounts": not general_bool("confirmExternalStorage", True),
    "bigFolderLimitMb": big_folder_limit if general_bool("useNewBigFolderSizeLimit", True) else 0,
  }


def folder_ready(account):
  """True when an account is configured and its sync folder is on disk."""
  path = account.get("accountPath", "")
  return bool(account.get("serverUrl")) and bool(path) and os.path.isdir(path)


# A server that answers 429 is rate limiting this device. Back off for a
# while instead of retrying, or the widget keeps feeding the same counter.
RATE_LIMIT_COOLDOWN_SEC = 600
RATE_LIMIT_MESSAGE = ("Nextcloud is temporarily blocking requests from this device after repeated "
                      "failed logins. Sign in on the server once, or wait a few minutes.")
REJECTED_MESSAGE = ("Nextcloud rejected the stored credential. Re-add the account in Nextcloud "
                    "Desktop, then remove the obsolete passwords from your keyring.")
# Never try more than a couple of credentials per run: stale app passwords in
# the keyring would otherwise trip the server's brute-force protection.
MAX_AUTH_ATTEMPTS = 2


def read_auth_state():
  state = read_state("auth.json")
  return state if isinstance(state, dict) else {}


def write_auth_state(state):
  write_state("auth.json", state)


def remember_credential(key):
  """Record which keyring entry worked. Stores the entry's identity, never the secret."""
  state = read_auth_state()
  if state.get("credentialKey") != key or state.get("rateLimitedUntil"):
    state["credentialKey"] = key
    state.pop("rateLimitedUntil", None)
    write_auth_state(state)


def rate_limited_seconds_left():
  try:
    return max(0, int(read_auth_state().get("rateLimitedUntil", 0)) - int(time.time()))
  except (TypeError, ValueError):
    return 0


def start_rate_limit_cooldown():
  state = read_auth_state()
  state["rateLimitedUntil"] = int(time.time()) + RATE_LIMIT_COOLDOWN_SEC
  write_auth_state(state)


def keyring_passwords(account):
  """Credentials for the configured account as [(key, password)], best guess first."""
  if not shutil.which("secret-tool") or not shutil.which("busctl"):
    return []
  server_url = str(account.get("serverUrl", "")).rstrip("/")
  credential_user = str(account.get("credentialUser", ""))
  # Leave the keyring alone when the credential could not be used anyway.
  if not credential_user or not secure_server(server_url):
    return []
  code, tree = command_output(["busctl", "--user", "tree", "org.freedesktop.secrets", "--list"])
  if code != 0:
    return []
  passwords = []
  paths = re.findall(r"^(/org/freedesktop/secrets/collection/\S+/\d+)$", tree, re.MULTILINE)
  for path in paths:
    _, label = command_output([
      "busctl", "--user", "get-property", "org.freedesktop.secrets", path,
      "org.freedesktop.Secret.Item", "Label",
    ])
    if "nextcloud" not in label.lower():
      continue
    attr_code, raw_attributes = command_output([
      "busctl", "--user", "get-property", "org.freedesktop.secrets", path,
      "org.freedesktop.Secret.Item", "Attributes",
    ])
    if attr_code != 0:
      continue
    tokens = shlex.split(raw_attributes)
    attributes = dict(zip(tokens[2::2], tokens[3::2]))
    server_key = attributes.get("server", "")
    user_key = attributes.get("user", "")
    if not server_key or not user_key:
      continue
    expected_prefixes = (
      credential_user + ":" + server_url + "/:",
      credential_user + "_app-password:" + server_url + "/:",
    )
    if server_key != "Nextcloud" or not user_key.startswith(expected_prefixes):
      continue
    secret_code, password = command_output([
      "secret-tool", "lookup", "server", server_key, "user", user_key,
    ])
    if secret_code == 0 and password and not any(password == item[1] for item in passwords):
      passwords.append((user_key, password))
  remembered = read_auth_state().get("credentialKey")
  if remembered:
    passwords.sort(key=lambda item: item[0] != remembered)
  return passwords


def activity_timestamp(value):
  try:
    parsed = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return int(parsed.timestamp())
  except (TypeError, ValueError):
    return 0


def safe_activity_link(value, server_url):
  try:
    server = urllib.parse.urlsplit(str(server_url))
    link = urllib.parse.urlsplit(urllib.parse.urljoin(str(server_url).rstrip("/") + "/", str(value)))
  except (TypeError, ValueError):
    return ""
  if server.scheme not in ("http", "https") or link.scheme not in ("http", "https"):
    return ""
  if server.username or server.password or link.username or link.password:
    return ""
  try:
    server_port = server.port or (443 if server.scheme == "https" else 80)
    link_port = link.port or (443 if link.scheme == "https" else 80)
  except ValueError:
    return ""
  if link.scheme != server.scheme or link.hostname != server.hostname or link_port != server_port:
    return ""
  result = link.geturl()
  return result if len(result) <= 2048 else ""


INSECURE_MESSAGE = "Nextcloud server data needs an https:// address, so the password isn't sent unencrypted"


def secure_server(url):
  """True when a credential may be sent there: HTTPS, or a server on this device."""
  try:
    server = urllib.parse.urlsplit(str(url))
    if server.username or server.password or not server.hostname:
      return False
    return server.scheme == "https" or (server.scheme == "http" and server.hostname in ("127.0.0.1", "::1"))
  except ValueError:
    return False


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
  def redirect_request(self, request, fp, code, message, headers, new_url):
    return None


def ocs_json(account, endpoint, passwords, label, method="GET"):
  user = str(account.get("credentialUser", ""))
  if not secure_server(endpoint):
    return None, INSECURE_MESSAGE
  if not passwords:
    return None, "Could not unlock the Nextcloud account credential"
  cooldown = rate_limited_seconds_left()
  if cooldown > 0:
    return None, RATE_LIMIT_MESSAGE
  opener = urllib.request.build_opener(NoRedirectHandler())
  attempts = 0
  for key, password in passwords:
    if attempts >= MAX_AUTH_ATTEMPTS:
      break
    attempts += 1
    token = base64.b64encode((user + ":" + password).encode("utf-8")).decode("ascii")
    request = urllib.request.Request(endpoint, method=method, headers={
      "Accept": "application/json",
      "Authorization": "Basic " + token,
      "OCS-APIRequest": "true",
      "User-Agent": "Omarchy-Nextcloud-Plugin/1.0",
    })
    try:
      with opener.open(request, timeout=8) as response:
        raw_payload = response.read(1024 * 1024 + 1)
        if len(raw_payload) > 1024 * 1024:
          return None, f"Nextcloud {label} response was too large"
        remember_credential(key)
        if not raw_payload:
          return {}, ""
        if response.headers.get_content_type() != "application/json":
          return None, f"Nextcloud returned an unexpected {label} response"
        payload = json.loads(raw_payload)
        return (payload, "") if isinstance(payload, dict) else (None, f"Nextcloud returned an unexpected {label} response")
    except urllib.error.HTTPError as error:
      if error.code == 429:
        # Stop immediately; further attempts only deepen the block.
        start_rate_limit_cooldown()
        return None, RATE_LIMIT_MESSAGE
      if error.code in (401, 403):
        continue
      return None, f"Nextcloud {label} request failed ({error.code})"
    except (OSError, ValueError, RecursionError):
      return None, f"Could not reach the Nextcloud {label} service"
  return None, REJECTED_MESSAGE


def ocs_data(payload):
  body = payload.get("ocs")
  return body.get("data") if isinstance(body, dict) else None


def row_id(value):
  try:
    return int(value or 0)
  except (TypeError, ValueError):
    return 0


def text(value, limit=2000):
  """A server string for display: capped, and only ever a string."""
  return value[:limit] if isinstance(value, str) else ""


def fetch_server_activity(account, limit, passwords):
  server_url = str(account.get("serverUrl", "")).rstrip("/")
  if not server_url or not account.get("credentialUser"):
    return [], "Nextcloud account details are unavailable"
  endpoint = server_url + "/ocs/v2.php/apps/activity/api/v2/activity?" + urllib.parse.urlencode({
    "format": "json", "limit": limit, "sort": "desc",
  })
  payload, error = ocs_json(account, endpoint, passwords, "activity")
  if error:
    return [], error
  rows = ocs_data(payload)
  if not isinstance(rows, list):
    return [], "Nextcloud returned an unexpected activity response"
  activities = []
  for row in rows[:limit]:
    if not isinstance(row, dict):
      continue
    activities.append({
      "id": row_id(row.get("activity_id")),
      "title": text(row.get("subject")) or "Nextcloud activity",
      "detail": text(row.get("message")),
      "link": safe_activity_link(row.get("link", ""), server_url),
      "ts": activity_timestamp(row.get("datetime", "")),
    })
  return activities, ""


def fetch_server_notifications(account, limit, passwords):
  server_url = str(account.get("serverUrl", "")).rstrip("/")
  if not server_url or not account.get("credentialUser"):
    return [], "Nextcloud account details are unavailable"
  endpoint = server_url + "/ocs/v2.php/apps/notifications/api/v2/notifications?format=json"
  payload, error = ocs_json(account, endpoint, passwords, "notification")
  if error:
    return [], error
  rows = ocs_data(payload)
  if not isinstance(rows, list):
    return [], "Nextcloud returned an unexpected notification response"
  notifications = []
  for row in rows[:limit]:
    if not isinstance(row, dict):
      continue
    notifications.append({
      "id": row_id(row.get("notification_id")),
      "app": text(row.get("app"), 60),
      "title": text(row.get("subject")) or "Nextcloud notification",
      "detail": text(row.get("message")),
      "link": safe_activity_link(row.get("link", ""), server_url),
      "ts": activity_timestamp(row.get("datetime", "")),
    })
  return notifications, ""


def dismiss_server_notification(account, notification_id, passwords):
  server_url = str(account.get("serverUrl", "")).rstrip("/")
  if not server_url or not account.get("credentialUser"):
    return "Nextcloud account details are unavailable"
  if not re.fullmatch(r"\d{1,12}", str(notification_id)):
    return "Invalid notification id"
  endpoint = server_url + "/ocs/v2.php/apps/notifications/api/v2/notifications/" + str(notification_id) + "?format=json"
  _, error = ocs_json(account, endpoint, passwords, "notification", method="DELETE")
  return error


def dismiss_all_server_notifications(account, passwords):
  server_url = str(account.get("serverUrl", "")).rstrip("/")
  if not server_url or not account.get("credentialUser"):
    return "Nextcloud account details are unavailable"
  endpoint = server_url + "/ocs/v2.php/apps/notifications/api/v2/notifications?format=json"
  _, error = ocs_json(account, endpoint, passwords, "notification", method="DELETE")
  return error


def read_dismissed_notices():
  keys = read_state("notices.json")
  return sorted({str(key) for key in keys}) if isinstance(keys, list) else []


def dismiss_notice(key):
  key = str(key).strip()
  if not re.fullmatch(r"[a-z0-9-]{1,40}", key):
    return False
  return write_state("notices.json", sorted({*read_dismissed_notices(), key}))


def read_cached_mounts():
  mounts = read_state("mounts.json")
  return {str(name): str(kind) for name, kind in mounts.items()} if isinstance(mounts, dict) else {}


def read_server_sizes(root_path, mounts):
  """What the synced top-level items hold on the server, by kind, or None when unknown."""
  sizes = read_state("sizes.json")
  if not isinstance(sizes, dict):
    return None
  totals = {"personal": 0, "team": 0, "shared": 0, "external": 0}
  for name, size in sizes.items():
    # An item that is not here was left out of the sync.
    if os.path.lexists(os.path.join(root_path, name)):
      totals[mount_bucket(mounts.get(name, ""))] += row_id(size)
  return totals


def mount_bucket(kind):
  """Which total a top-level item belongs to. Only personal ones count toward the quota."""
  return {"group": "team", "shared": "shared", "external": "external"}.get(kind.split("-")[0], "personal")


def fetch_mount_types(account, passwords):
  """Map top-level folder name -> Nextcloud mount type ("group", "external", "").

  Team folders and external storages are served inside the user's root but do
  not count against the personal quota, so the panel reports them separately.
  """
  server_url = str(account.get("serverUrl", "")).rstrip("/")
  user = str(account.get("credentialUser", ""))
  if not server_url or not user or not passwords or not secure_server(server_url):
    return {}
  if rate_limited_seconds_left() > 0:
    return {}
  endpoint = server_url + "/remote.php/dav/files/" + urllib.parse.quote(user) + "/"
  body = ('<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:nc="http://nextcloud.org/ns" xmlns:oc="http://owncloud.org/ns">'
          '<d:prop><nc:mount-type/><oc:size/></d:prop></d:propfind>').encode("utf-8")
  opener = urllib.request.build_opener(NoRedirectHandler())
  attempts = 0
  for key, password in passwords:
    if attempts >= MAX_AUTH_ATTEMPTS:
      break
    attempts += 1
    token = base64.b64encode((user + ":" + password).encode("utf-8")).decode("ascii")
    request = urllib.request.Request(endpoint, method="PROPFIND", data=body, headers={
      "Authorization": "Basic " + token,
      "Depth": "1",
      "Content-Type": "application/xml",
      "User-Agent": "Omarchy-Nextcloud-Plugin/1.0",
    })
    try:
      with opener.open(request, timeout=8) as response:
        payload = response.read(1024 * 1024 + 1)
        if len(payload) > 1024 * 1024:
          return {}
        remember_credential(key)
        break
    except urllib.error.HTTPError as error:
      if error.code == 429:
        start_rate_limit_cooldown()
        return read_cached_mounts()
      if error.code in (401, 403):
        continue
      return read_cached_mounts()
    except (OSError, ValueError, urllib.error.URLError):
      return read_cached_mounts()
  else:
    return read_cached_mounts()
  mounts = {}
  sizes = {}
  base = urllib.parse.urlsplit(endpoint).path.rstrip("/")
  for block in re.findall(r"<d:response>(.*?)</d:response>", payload.decode("utf-8", "replace"), re.S):
    href = re.search(r"<d:href>([^<]*)</d:href>", block)
    if not href:
      continue
    path = urllib.parse.unquote(href.group(1)).rstrip("/")
    if not path.startswith(base) or path == base:
      continue
    name = path[len(base):].lstrip("/")
    if "/" in name:
      continue
    kind = re.search(r"<nc:mount-type>([^<]*)</nc:mount-type>", block)
    mounts[name] = kind.group(1).strip() if kind else ""
    size = re.search(r"<oc:size>(\d{1,18})</oc:size>", block)
    sizes[name] = int(size.group(1)) if size else 0
  if mounts:
    write_state("sizes.json", sizes)
    write_state("mounts.json", mounts)
  return mounts


def fetch_server_quota(account, passwords):
  server_url = str(account.get("serverUrl", "")).rstrip("/")
  if not server_url or not account.get("credentialUser"):
    return None
  payload, error = ocs_json(account, server_url + "/ocs/v2.php/cloud/user?format=json", passwords, "quota")
  if error or not isinstance(payload, dict):
    return None
  data = ocs_data(payload)
  quota = data.get("quota") if isinstance(data, dict) else None
  if not isinstance(quota, dict):
    return None

  def number(value):
    try:
      result = float(value)
    except (TypeError, ValueError):
      return 0.0
    return result if math.isfinite(result) else 0.0

  return {
    "usedBytes": max(0.0, number(quota.get("used"))),
    "totalBytes": number(quota.get("total")),
    "freeBytes": number(quota.get("free")),
    "relative": max(0.0, min(100.0, number(quota.get("relative")))),
  }


CLOUD_PROVIDER_SERVICE = "com.nextcloudgmbh.Nextcloud"
CLOUD_PROVIDER_ROOT = "/com/nextcloudgmbh/Nextcloud"
CLOUD_STATUS_SYNCING = 2
CLOUD_STATUS_ERROR = 3


def cloud_folders():
  """The sync folders the client exposes over D-Bus: [{object, status, details}].

  The client numbers these itself and offers one per folder, so they are
  looked up instead of assumed. status follows the CloudProviders enum:
  0 invalid, 1 idle, 2 syncing, 3 error.
  """
  # --auto-start=no is load-bearing: com.nextcloudgmbh.Nextcloud is a
  # D-Bus activatable name, so a plain call would relaunch a client that
  # is quitting or stopped.
  code, output = command_output([
    "busctl", "--user", "--json=short", "--auto-start=no", "call",
    CLOUD_PROVIDER_SERVICE, CLOUD_PROVIDER_ROOT,
    "org.freedesktop.DBus.ObjectManager", "GetManagedObjects",
  ])
  if code != 0:
    return []
  folders = []
  try:
    for path, interfaces in sorted(json.loads(output)["data"][0].items()):
      properties = interfaces.get("org.freedesktop.CloudProviders.Account")
      if properties is None or not re.fullmatch(re.escape(CLOUD_PROVIDER_ROOT) + r"/Folder/\w+", path):
        continue
      folders.append({
        "object": path,
        "status": int(properties.get("Status", {}).get("data", 0)),
        "details": plain(properties.get("StatusDetails", {}).get("data", "")),
      })
  except (AttributeError, IndexError, KeyError, TypeError, ValueError):
    return []
  return folders


def folder_paused(folder):
  """The state of a folder's pause action, or None when it has none."""
  code, output = command_output([
    "busctl", "--user", "--auto-start=no", "call",
    CLOUD_PROVIDER_SERVICE, folder["object"],
    "org.gtk.Actions", "Describe", "s", "pause",
  ])
  tokens = output.split()
  if code != 0 or len(tokens) < 2 or tokens[-2] != "b":
    return None
  return tokens[-1] == "true"


def set_sync_paused(paused):
  """Pause or resume every sync folder. False when any of them refused."""
  results = [command_output([
    "busctl", "--user", "--auto-start=no", "call",
    CLOUD_PROVIDER_SERVICE, folder["object"],
    "org.gtk.Actions", "SetState", "sva{sv}",
    "pause", "b", "true" if paused else "false", "0",
  ])[0] for folder in cloud_folders()]
  return bool(results) and not any(results)


# File managers that can open a folder with one file selected, by desktop entry.
# org.freedesktop.FileManager1 is not enough on its own: with several file
# managers installed, D-Bus may start another one than the user's default.
SELECT_COMMANDS = {
  "caja.desktop": ["caja", "--select"],
  "com.thisisgm.flea.desktop": ["flea", "--gui", "--select"],
  "nemo.desktop": ["nemo"],
  "org.gnome.Nautilus.desktop": ["nautilus", "--select"],
  "org.kde.dolphin.desktop": ["dolphin", "--select"],
}
# These select files through the D-Bus service only.
SELECT_SERVICES = ("folio.desktop",)


def reveal_file(path):
  """Show a synced file in the default file manager, selected where supported."""
  base = read_account().get("accountPath", "")
  target = os.path.normpath(str(path))
  if not base or not target.startswith(base.rstrip("/") + "/"):
    return False
  if os.path.lexists(target):
    _, manager = command_output(["xdg-mime", "query", "default", "inode/directory"])
    select_command = SELECT_COMMANDS.get(manager)
    if select_command and shutil.which(select_command[0]):
      return launch_detached(["uwsm-app", "--", *select_command, target])
    if manager in SELECT_SERVICES:
      code, _ = command_output([
        "busctl", "--user", "call", "org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
        "org.freedesktop.FileManager1", "ShowItems", "ass", "1", Path(target).as_uri(), "",
      ], timeout=10)
      if code == 0:
        return True
  # Any other file manager, or the file has moved since the last scan.
  folder = os.path.dirname(target)
  while not os.path.isdir(folder) and folder != base:
    folder = os.path.dirname(folder)
  return launch_detached(["uwsm-app", "--", "xdg-open", folder])


def notify(title, body, urgency):
  command_output([
    "notify-send", "--app-name=Nextcloud", "--icon=Nextcloud", "--urgency=" + urgency, "--",
    title, plain(body),
  ], timeout=2)


def notify_sync_error(error, details):
  state = read_state("sync-error.json")
  previous = isinstance(state, dict) and state.get("error") is True
  if error == previous:
    return
  write_state("sync-error.json", {"error": error, "changedTs": int(time.time())})
  if error:
    notify("Nextcloud sync error", details or "Synchronization is failing", "critical")


def socket_file_statuses(paths):
  """Ask the client's local socket for per-file sync states (OK/SYNC/NEW/...)."""
  statuses = {}
  runtime_dir = os.environ.get("XDG_RUNTIME_DIR", "/run/user/" + str(os.getuid()))
  socket_path = os.path.join(runtime_dir, "Nextcloud", "socket")
  if not paths or not os.path.exists(socket_path):
    return statuses
  clean_paths = [path for path in paths if "\n" not in path]
  try:
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    connection.settimeout(2)
    connection.connect(socket_path)
    for path in clean_paths:
      connection.sendall(b"RETRIEVE_FILE_STATUS:" + path.encode("utf-8") + b"\n")
    expected = set(clean_paths)
    buffer = b""
    deadline = time.time() + 2
    while expected and time.time() < deadline:
      try:
        chunk = connection.recv(65536)
      except socket.timeout:
        break
      if not chunk:
        break
      buffer += chunk
      if len(buffer) > MAX_STATE_BYTES:
        break
      while b"\n" in buffer:
        line, buffer = buffer.split(b"\n", 1)
        parts = line.decode("utf-8", "replace").split(":", 2)
        if len(parts) == 3 and parts[0] == "STATUS" and parts[2] in expected:
          statuses[parts[2]] = parts[1]
          expected.discard(parts[2])
    connection.close()
  except OSError:
    pass
  return statuses


def connected_folder_count():
  """How many sync folders the client can sync right now, or None when it doesn't say.

  The client greets every connection with a REGISTER_PATH line for each folder
  that is neither paused nor offline. Its D-Bus status text also names the
  connection state, but is only updated by a sync and is translated.
  """
  runtime_dir = os.environ.get("XDG_RUNTIME_DIR", "/run/user/" + str(os.getuid()))
  deadline = time.monotonic() + 2
  received = b""
  try:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
      connection.settimeout(2)
      connection.connect(os.path.join(runtime_dir, "Nextcloud", "socket"))
      # The answer to this comes after the greeting, which marks its end.
      connection.sendall(b"VERSION:\n")
      while not re.search(rb"^VERSION:.*\n", received, re.MULTILINE):
        remaining = deadline - time.monotonic()
        if remaining <= 0 or len(received) > MAX_STATE_BYTES:
          return None
        connection.settimeout(remaining)
        chunk = connection.recv(65536)
        if not chunk:
          return None
        received += chunk
  except OSError:
    return None
  return sum(line.startswith(b"REGISTER_PATH:") for line in received.splitlines())


CONFLICT_PATTERN = re.compile(r"\(conflicted copy [^)]*\)|_conflict-")


# Marks an online-only file, whose size on disk says nothing about its contents.
PLACEHOLDER_ATTRIBUTE = "user.nextcloud.hydrate_exec"


def is_placeholder(path):
  try:
    return PLACEHOLDER_ATTRIBUTE in os.listxattr(path)
  except OSError:
    return False


def scan_files(root_path, limit, mounts=None):
  """Walk the sync folder. Returns (totals, recent, conflicts).

  Sizes are split by mount type: only files the user owns count toward the
  personal quota, while team folders and external storages are reported
  separately so the panel does not compare them against the wrong budget.
  """
  mounts = mounts or {}
  totals = {"personal": 0, "team": 0, "shared": 0, "external": 0, "teamFolders": 0, "onlineOnly": 0}
  total = 0
  counter = 0
  recent = []
  conflicts = []
  if not root_path or not Path(root_path).is_dir():
    return totals, recent, conflicts
  totals["teamFolders"] = sum(1 for name, kind in mounts.items()
                              if kind == "group" and os.path.isdir(os.path.join(root_path, name)))
  try:
    for root, dirs, files in os.walk(root_path):
      dirs[:] = [name for name in dirs if not os.path.islink(os.path.join(root, name)) and name != ".sync_journal.db"]
      for name in files:
        if name.startswith(".sync_") or name in (".owncloudsync.log", ".nextcloudsync.log", ".csync_journal.db"):
          continue
        file_path = os.path.join(root, name)
        if os.path.islink(file_path):
          continue
        try:
          stat = os.stat(file_path)
        except OSError:
          continue
        # Reading attributes of every file is only needed for the tiny ones.
        online_only = stat.st_size <= 1 and is_placeholder(file_path)
        size = 0 if online_only else stat.st_size
        totals["onlineOnly"] += online_only
        total += size
        rel = os.path.relpath(file_path, root_path)
        top = rel.split(os.sep, 1)[0] if os.sep in rel else ""
        kind = mounts.get(top, "") if top else ""
        totals[mount_bucket(kind)] += size
        folder = os.path.dirname(rel)
        row = {"name": name, "path": file_path, "folder": "/" if folder in ("", ".") else folder, "modifiedTs": int(stat.st_mtime), "sizeBytes": stat.st_size}
        if CONFLICT_PATTERN.search(name) and len(conflicts) < 20:
          conflicts.append(row)
        counter += 1
        entry = (row["modifiedTs"], counter, row)
        if len(recent) < limit:
          heapq.heappush(recent, entry)
        else:
          heapq.heappushpop(recent, entry)
  except OSError:
    pass
  conflicts.sort(key=lambda row: row["modifiedTs"], reverse=True)
  totals["all"] = total
  return totals, [entry[2] for entry in sorted(recent, reverse=True)], conflicts


def notify_new_activity(files, conflicts):
  newest = max((row["modifiedTs"] for row in files), default=0)
  state = read_state("activity.json")
  previous = 0
  known_conflicts = None
  if isinstance(state, dict):
    previous = row_id(state.get("lastModifiedTs"))
    known = state.get("knownConflicts")
    known_conflicts = known if isinstance(known, list) else []
  write_state("activity.json", {
    "lastModifiedTs": newest, "checkedTs": int(time.time()),
    "knownConflicts": [row["path"] for row in conflicts],
  })
  # Only alert about conflicts that appeared since a previously recorded scan;
  # the first scan just records the baseline.
  if known_conflicts is not None:
    fresh = [row for row in conflicts if row["path"] not in known_conflicts]
    if fresh:
      notify("Nextcloud sync conflict",
             fresh[0]["name"] if len(fresh) == 1 else f"{len(fresh)} files have sync conflicts", "critical")
  if previous <= 0 or newest <= previous:
    return
  changed = [row for row in files if row["modifiedTs"] > previous]
  if changed:
    notify("Nextcloud activity",
           changed[0]["name"] if len(changed) == 1 else f"{len(changed)} files changed; latest: {changed[0]['name']}", "normal")


FOLIO_FILES = {"menu": 0o755, "nextcloud.svg": 0o644}
FOLIO_ID = "nextcloud"


def sync_folder_paths():
  """Every sync folder of every account, main one first."""
  section = read_config().get("Accounts", {})
  paths = [read_account().get("accountPath", "")]
  paths += [path.rstrip("/") for key, path in sorted(section.items()) if FOLDER_KEY.fullmatch(key)]
  return [path for path in dict.fromkeys(paths) if path and os.path.isdir(path)]


def folio_manifest(folders):
  """Folio's menus are one level deep and fixed, so files and folders each get their own."""
  under = [folder + "/" for folder in folders]
  targets = [("download", "Download and Open"), ("open", "Open in Browser"), ("share", "Share Options…"), ("link", "Copy Internal Link"),
             ("actions", "File Actions…"), ("activity", "Activity"), ("lock", "Lock or Unlock File"),
             ("keep", "Always Keep on This Device"), ("free", "Free Up Local Space")]
  files_only = ("download", "activity", "lock")

  def action(name, chosen, **limits):
    return {"id": name, "label": "Nextcloud", "command": ["./menu", "run"], "under": under,
            "targets": [{"id": key, "name": label} for key, label in chosen], "busy": "Nextcloud: %1", **limits}

  return {
    "folio": 1,
    # Folio ignores unknown keys. This one marks the folder as ours to replace.
    "generatedBy": PLUGIN_ID,
    "requires": ["nextcloud"],
    "poll": {"command": ["./menu", "poll"], "every": 15},
    "actions": [
      action("files", targets, files=True),
      action("folders", [row for row in targets if row[0] not in files_only], types=["inode/directory"]),
    ],
    "details": {"command": ["./menu", "details"], "under": under},
  }


def set_folio_menu(enabled):
  """Add, update or remove the Folio plugin. Returns (ok, message)."""
  data_home = os.environ.get("XDG_DATA_HOME", "")
  plugins = Path(data_home if os.path.isabs(data_home) else Path.home() / ".local" / "share") / "folio" / "plugins"
  target = plugins / FOLIO_ID
  try:
    exists = os.path.lexists(target)
    if exists:
      try:
        manifest = json.loads(read_bounded(target / "manifest.json", MAX_STATE_BYTES))
      except (OSError, ValueError, RecursionError):
        manifest = None
      if target.is_symlink() or not isinstance(manifest, dict) or manifest.get("generatedBy") != PLUGIN_ID:
        # Someone else's plugin of the same name is left alone.
        return (True, "") if not enabled else (False, f"Another Folio plugin is already at {target}")
    folders = sync_folder_paths()
    if not enabled:
      if exists:
        shutil.rmtree(target)
      return True, ""
    if shutil.which("folio") is None or not folders:
      return True, ""
    source = Path(__file__).resolve().parent / "folio"
    wanted = {name: ((source / name).read_bytes(), mode) for name, mode in FOLIO_FILES.items()}
    text = json.dumps(folio_manifest(folders), indent=2, ensure_ascii=False) + "\n"
    # The manifest goes last: Folio only sees a plugin once it has one.
    wanted["manifest.json"] = (text.encode("utf-8"), 0o644)
    if not exists:
      # Folio skips a plugin that a group could write to.
      target.mkdir(mode=0o755, parents=True)
      target.chmod(0o755)
    directory = os.open(target, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
      for name, (data, mode) in wanted.items():
        try:
          current = read_bounded(name, MAX_STATE_BYTES, dir_fd=directory)
          if current == data and stat.S_IMODE(os.stat(name, dir_fd=directory).st_mode) == mode:
            continue
        except OSError:
          pass
        write_atomic(name, data, directory, mode)
    finally:
      os.close(directory)
    return True, ""
  except OSError as error:
    return False, f"Could not update the Folio menu: {error.strerror or error}"


def main():
  if len(sys.argv) > 1 and sys.argv[1] == "--settings":
    if open_settings():
      return
    print("Could not find the Nextcloud Settings tray action", file=sys.stderr)
    raise SystemExit(1)
  if len(sys.argv) > 1 and sys.argv[1] in ("--pause", "--resume"):
    if set_sync_paused(sys.argv[1] == "--pause"):
      return
    print("Could not change the Nextcloud sync state", file=sys.stderr)
    raise SystemExit(1)
  if len(sys.argv) > 2 and sys.argv[1] == "--reveal":
    if reveal_file(sys.argv[2]):
      return
    print("Could not show the file", file=sys.stderr)
    raise SystemExit(1)
  if len(sys.argv) > 3 and sys.argv[1] == "--set":
    ok, message = set_client_setting(sys.argv[2], sys.argv[3])
    if ok:
      return
    print(message or "Could not change the setting", file=sys.stderr)
    raise SystemExit(1)
  if len(sys.argv) > 2 and sys.argv[1] == "--vfs":
    ok, message = set_virtual_files(sys.argv[2] == "on")
    if ok:
      return
    print(message or "Could not change on-demand file mode", file=sys.stderr)
    raise SystemExit(1)
  if len(sys.argv) > 2 and sys.argv[1] == "--folio":
    ok, message = set_folio_menu(sys.argv[2] == "on")
    if ok:
      return
    print(message, file=sys.stderr)
    raise SystemExit(1)
  if len(sys.argv) > 2 and sys.argv[1] == "--dismiss-notice":
    if dismiss_notice(sys.argv[2]):
      return
    print("Could not dismiss the notice", file=sys.stderr)
    raise SystemExit(1)
  if len(sys.argv) > 1 and sys.argv[1] == "--quota":
    account = read_account()
    quota = fetch_server_quota(account, keyring_passwords(account)) if client_running() else None
    payload = {"ok": True}
    if quota is not None:
      payload["quota"] = quota
    print(json.dumps(payload))
    return
  if len(sys.argv) > 1 and sys.argv[1] == "--mounts":
    account = read_account()
    print(json.dumps({"ok": True, "mounts": fetch_mount_types(account, keyring_passwords(account))}))
    return
  if len(sys.argv) > 1 and sys.argv[1] == "--file-status":
    print(json.dumps({"ok": True, "statuses": socket_file_statuses(sys.argv[2:])}))
    return
  if len(sys.argv) > 1 and sys.argv[1] == "--dismiss-all-notifications":
    account = read_account()
    error = dismiss_all_server_notifications(account, keyring_passwords(account))
    if not error:
      return
    print(error, file=sys.stderr)
    raise SystemExit(1)
  if len(sys.argv) > 2 and sys.argv[1] == "--dismiss-notification":
    account = read_account()
    error = dismiss_server_notification(account, sys.argv[2], keyring_passwords(account))
    if not error:
      return
    print(error, file=sys.stderr)
    raise SystemExit(1)
  try:
    arguments = [value for value in sys.argv[1:] if value not in ("--notify", "--activities", "--files", "--notifications")]
    limit = max(1, min(100, int(arguments[0]))) if arguments else 20
  except ValueError:
    limit = 20
  if "--activities" in sys.argv:
    account = read_account()
    quota = None
    if client_running():
      passwords = keyring_passwords(account)
      activities, activity_error = fetch_server_activity(account, limit, passwords)
      if not activity_error:
        quota = fetch_server_quota(account, passwords)
        fetch_mount_types(account, passwords)
    else:
      activities, activity_error = [], "Nextcloud Desktop is stopped"
    payload = {"ok": True, "activities": activities, "activityError": activity_error}
    if quota is not None:
      payload["quota"] = quota
    print(json.dumps(payload))
    return
  if "--notifications" in sys.argv:
    account = read_account()
    quota = None
    if client_running():
      passwords = keyring_passwords(account)
      notifications, notification_error = fetch_server_notifications(account, limit, passwords)
      if not notification_error:
        quota = fetch_server_quota(account, passwords)
        fetch_mount_types(account, passwords)
    else:
      notifications, notification_error = [], "Nextcloud Desktop is stopped"
    payload = {"ok": True, "notifications": notifications, "notificationError": notification_error}
    if quota is not None:
      payload["quota"] = quota
    print(json.dumps(payload))
    return
  if "--files" in sys.argv:
    account = read_account()
    account_path = account.get("accountPath", "")
    authenticated = folder_ready(account)
    empty = {"personal": 0, "team": 0, "external": 0, "teamFolders": 0, "all": 0}
    totals, files, conflicts = scan_files(account_path, limit, read_cached_mounts()) if authenticated else (empty, [], [])
    statuses = socket_file_statuses([row["path"] for row in files]) if files else {}
    for row in files:
      row["syncStatus"] = statuses.get(row["path"], "")
    # Online-only files have no size here, so take the server's figures instead.
    sizes_known = True
    if totals.get("onlineOnly"):
      server_sizes = read_server_sizes(account_path, read_cached_mounts())
      sizes_known = server_sizes is not None
      totals.update(server_sizes or {})
    if "--notify" in sys.argv and authenticated:
      notify_new_activity(files, conflicts)
    print(json.dumps({"ok": True, "usedBytes": totals.get("personal", 0), "localBytes": totals.get("all", 0),
                      "onlineOnlyFiles": totals.get("onlineOnly", 0), "sizesKnown": sizes_known,
                      "teamBytes": totals.get("team", 0), "externalBytes": totals.get("external", 0), "sharedBytes": totals.get("shared", 0),
                      "teamFolders": totals.get("teamFolders", 0), "files": files, "conflicts": conflicts}))
    return
  installed = shutil.which("nextcloud") is not None
  running = client_running()
  account = read_account()
  account_path = account.get("accountPath", "")
  authenticated = folder_ready(account)
  folders = cloud_folders() if running else []
  for folder in folders:
    folder["paused"] = folder_paused(folder)
  pause_states = [folder["paused"] for folder in folders if folder["paused"] is not None]
  # With several folders, only call it paused when nothing syncs any more.
  paused = all(pause_states) if pause_states else bool(account.get("paused"))
  # A paused folder counts as offline too, so only look when one should sync.
  connection_lost = authenticated and False in pause_states and connected_folder_count() == 0
  # The client reports a paused folder as an error over D-Bus.
  sync_error = any(folder["status"] == CLOUD_STATUS_ERROR and not folder["paused"] for folder in folders)
  syncing = any(folder["status"] == CLOUD_STATUS_SYNCING for folder in folders)
  # The client's own verdict on the whole folder, which also counts files that
  # failed or wait although the last sync itself finished.
  synced = (bool(folders) and authenticated and True not in pause_states and not (sync_error or syncing or connection_lost)
            and socket_file_statuses([account_path]).get(account_path, "").startswith("OK"))
  # Describe the folder that needs attention most.
  relevant = CLOUD_STATUS_ERROR if sync_error else CLOUD_STATUS_SYNCING
  details = next((folder["details"] for folder in folders if folder["status"] == relevant),
                 folders[0]["details"] if folders else "")
  notify_sync_error(running and sync_error, details)
  if not installed:
    status_text = "Nextcloud Desktop is not installed"
  elif not running:
    status_text = "Nextcloud Desktop is stopped"
  elif not authenticated:
    status_text = "Sync folder not found" if account.get("accountPath") else "No sync folder set up"
  elif connection_lost:
    status_text = "Not connected to the server"
  elif sync_error:
    status_text = details or "Synchronization error"
  elif paused:
    status_text = "Syncing paused"
  elif synced:
    status_text = "Everything is synced"
  else:
    status_text = details or "Nextcloud Desktop is running"
  blocked_for = rate_limited_seconds_left()
  try:
    disk_free = shutil.disk_usage(account_path).free if account_path and Path(account_path).is_dir() else 0
  except OSError:
    disk_free = 0
  print(json.dumps({"ok": True, "installed": installed, "running": running, "authenticated": authenticated, "syncing": syncing, "syncError": sync_error, "connectionLost": connection_lost, "synced": synced, "paused": paused, "pausable": bool(pause_states), "accountConfigured": bool(account.get("serverUrl")), "statusText": status_text, "accountPath": account_path, "serverUrl": account.get("serverUrl", ""), "displayName": account.get("displayName", ""), "authBlocked": blocked_for > 0, "authMessage": RATE_LIMIT_MESSAGE if blocked_for > 0 else "",
                    "vfsMode": account.get("vfsMode", "off"), "autoSyncNewMounts": account.get("autoSyncNewMounts", False),
                    "bigFolderLimitMb": account.get("bigFolderLimitMb", 0), "diskFreeBytes": disk_free,
                    "vfsAvailable": xattr_vfs_available(), "dismissedNotices": read_dismissed_notices(),
                    "clientSettings": read_client_settings()}))


if __name__ == "__main__":
  main()
