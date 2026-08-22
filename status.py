import configparser
import base64
import datetime
import heapq
import html
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


def command_output(command, timeout=4):
  try:
    completed = subprocess.run(command, check=False, capture_output=True, text=True, timeout=timeout)
  except (OSError, subprocess.TimeoutExpired):
    return 1, ""
  return completed.returncode, (completed.stdout + completed.stderr).strip()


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
  action_code, _ = command_output([
    "busctl", "--user", "--auto-start=no", "call",
    CLOUD_PROVIDER_SERVICE, CLOUD_PROVIDER_ACCOUNT,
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
  path = Path.home() / ".config" / "Nextcloud" / "nextcloud.cfg"
  parser = configparser.RawConfigParser(strict=False)
  try:
    parser.read(path, encoding="utf-8")
  except (OSError, configparser.Error):
    return {}
  general = parser["General"] if parser.has_section("General") else {}
  values = {}
  for key, kind in CLIENT_SETTINGS.items():
    raw = str(general.get(key, "")).strip()
    if kind == "bool":
      values[key] = raw.lower() in ("true", "1", "yes") if raw else key in ("confirmExternalStorage", "useNewBigFolderSizeLimit", "promptDeleteAllFiles", "optionalServerNotifications")
    else:
      try:
        values[key] = int(raw) if raw else 500
      except ValueError:
        values[key] = 500
  return values


def set_client_setting(key, value):
  """Write one whitelisted key into [General].

  The client merges external changes instead of overwriting them, so this is
  safe while it runs; settings read only at start-up need a restart to apply.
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
  path = Path.home() / ".config" / "Nextcloud" / "nextcloud.cfg"
  try:
    lines = path.read_text(encoding="utf-8").splitlines()
  except OSError:
    return False, "Could not read the Nextcloud configuration"
  section = ""
  replaced = False
  output = []
  for line in lines:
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
    if section == "General":
      output.append(key + "=" + text)
    else:
      return False, "Could not find the General section"
  try:
    path.write_text("\n".join(output) + "\n", encoding="utf-8")
  except OSError:
    return False, "Could not update the Nextcloud configuration"
  return True, ""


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
  config = Path.home() / ".config" / "Nextcloud" / "nextcloud.cfg"
  try:
    original = config.read_text(encoding="utf-8")
  except OSError:
    return False, "Could not read the Nextcloud configuration"
  was_running = client_running()
  if was_running:
    command_output(["nextcloud", "--quit"], timeout=15)
    for _ in range(30):
      if not client_running():
        break
      time.sleep(0.5)
    else:
      return False, "Nextcloud Desktop did not stop"
  mode = "xattr" if enabled else "off"
  lines = []
  seen_vfs = False
  for line in original.splitlines():
    if line.startswith("0\\Folders\\1\\virtualFilesMode="):
      lines.append("0\\Folders\\1\\virtualFilesMode=" + mode)
      seen_vfs = True
    elif line.startswith("isVfsEnabled="):
      lines.append("isVfsEnabled=" + ("true" if enabled else "false"))
    else:
      lines.append(line)
  if not seen_vfs:
    return False, "Could not find the sync folder in the Nextcloud configuration"
  try:
    config.write_text("\n".join(lines) + "\n", encoding="utf-8")
  except OSError:
    return False, "Could not update the Nextcloud configuration"
  if was_running:
    launch_detached(["uwsm-app", "--", "nextcloud", "--background"])
  return True, ""


def client_running():
  code, output = command_output(["pgrep", "-x", "nextcloud"])
  return code == 0 and bool(output)


def read_account():
  path = Path.home() / ".config" / "Nextcloud" / "nextcloud.cfg"
  parser = configparser.RawConfigParser(strict=False)
  try:
    parser.read(path, encoding="utf-8")
  except (OSError, configparser.Error):
    return {}
  if not parser.has_section("Accounts"):
    return {}
  section = parser["Accounts"]
  general = parser["General"] if parser.has_section("General") else {}

  def general_bool(name, fallback):
    value = str(general.get(name, "")).strip().lower()
    return fallback if value == "" else value in ("true", "1", "yes")

  try:
    big_folder_limit = int(str(general.get("newBigFolderSizeLimit", "500")).strip() or 500)
  except ValueError:
    big_folder_limit = 500
  return {
    "accountPath": section.get("0\\Folders\\1\\localPath", "").rstrip("/"),
    "serverUrl": section.get("0\\url", ""),
    "displayName": section.get("0\\displayName", ""),
    "paused": section.getboolean("0\\Folders\\1\\paused", fallback=False),
    "credentialUser": section.get("0\\webflow_user", "") or section.get("0\\dav_user", ""),
    "vfsMode": section.get("0\\Folders\\1\\virtualFilesMode", "off").strip().lower(),
    # confirmExternalStorage=false means new team folders and external mounts
    # start downloading without asking.
    "autoSyncNewMounts": not general_bool("confirmExternalStorage", True),
    "bigFolderLimitMb": big_folder_limit if general_bool("useNewBigFolderSizeLimit", True) else 0,
  }


STATE_DIR = Path.home() / ".local" / "state" / "omarchy" / "thefreshoffice.nextcloud"
AUTH_STATE_PATH = STATE_DIR / "auth.json"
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
  try:
    state = json.loads(AUTH_STATE_PATH.read_text(encoding="utf-8"))
    return state if isinstance(state, dict) else {}
  except (OSError, ValueError, TypeError, json.JSONDecodeError):
    return {}


def write_auth_state(state):
  try:
    STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    AUTH_STATE_PATH.write_text(json.dumps(state) + "\n", encoding="utf-8")
  except OSError:
    pass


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
  if not server_url or not credential_user:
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
  return link.geturl()


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
  def redirect_request(self, request, fp, code, message, headers, new_url):
    return None


def ocs_json(account, endpoint, passwords, label, method="GET"):
  user = str(account.get("credentialUser", ""))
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
        return json.loads(raw_payload), ""
    except urllib.error.HTTPError as error:
      if error.code == 429:
        # Stop immediately; further attempts only deepen the block.
        start_rate_limit_cooldown()
        return None, RATE_LIMIT_MESSAGE
      if error.code in (401, 403):
        continue
      return None, f"Nextcloud {label} request failed ({error.code})"
    except (OSError, ValueError, urllib.error.URLError):
      return None, f"Could not reach the Nextcloud {label} service"
  return None, REJECTED_MESSAGE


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
  rows = payload.get("ocs", {}).get("data", [])
  if not isinstance(rows, list):
    return [], "Nextcloud returned an unexpected activity response"
  activities = []
  for row in rows:
    if not isinstance(row, dict):
      continue
    activities.append({
      "id": int(row.get("activity_id", 0) or 0),
      "kind": str(row.get("app", "") or row.get("type", "") or "activity"),
      "title": str(row.get("subject", "") or "Nextcloud activity"),
      "detail": str(row.get("message", "") or ""),
      "link": safe_activity_link(row.get("link", ""), server_url),
      "icon": str(row.get("icon", "") or ""),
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
  rows = payload.get("ocs", {}).get("data", [])
  if not isinstance(rows, list):
    return [], "Nextcloud returned an unexpected notification response"
  notifications = []
  for row in rows[:limit]:
    if not isinstance(row, dict):
      continue
    notifications.append({
      "id": int(row.get("notification_id", 0) or 0),
      "app": str(row.get("app", "") or ""),
      "title": str(row.get("subject", "") or "Nextcloud notification"),
      "detail": str(row.get("message", "") or ""),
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


NOTICES_PATH = STATE_DIR / "notices.json"


def read_dismissed_notices():
  try:
    keys = json.loads(NOTICES_PATH.read_text(encoding="utf-8"))
    return sorted({str(k) for k in keys}) if isinstance(keys, list) else []
  except (OSError, ValueError, TypeError, json.JSONDecodeError):
    return []


def dismiss_notice(key):
  key = str(key).strip()
  if not re.fullmatch(r"[a-z0-9-]{1,40}", key):
    return False
  keys = set(read_dismissed_notices())
  keys.add(key)
  try:
    STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    NOTICES_PATH.write_text(json.dumps(sorted(keys)) + "\n", encoding="utf-8")
  except OSError:
    return False
  return True


MOUNTS_PATH = STATE_DIR / "mounts.json"


def read_cached_mounts():
  try:
    mounts = json.loads(MOUNTS_PATH.read_text(encoding="utf-8"))
    return {str(k): str(v) for k, v in mounts.items()} if isinstance(mounts, dict) else {}
  except (OSError, ValueError, TypeError, AttributeError, json.JSONDecodeError):
    return {}


def write_cached_mounts(mounts):
  try:
    STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    MOUNTS_PATH.write_text(json.dumps(mounts) + "\n", encoding="utf-8")
  except OSError:
    pass


def fetch_mount_types(account, passwords):
  """Map top-level folder name -> Nextcloud mount type ("group", "external", "").

  Team folders and external storages are served inside the user's root but do
  not count against the personal quota, so the panel reports them separately.
  """
  server_url = str(account.get("serverUrl", "")).rstrip("/")
  user = str(account.get("credentialUser", ""))
  if not server_url or not user or not passwords:
    return {}
  if rate_limited_seconds_left() > 0:
    return {}
  endpoint = server_url + "/remote.php/dav/files/" + urllib.parse.quote(user) + "/"
  body = ('<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:nc="http://nextcloud.org/ns">'
          '<d:prop><nc:mount-type/></d:prop></d:propfind>').encode("utf-8")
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
  if mounts:
    write_cached_mounts(mounts)
  return mounts


def fetch_server_quota(account, passwords):
  server_url = str(account.get("serverUrl", "")).rstrip("/")
  if not server_url or not account.get("credentialUser"):
    return None
  payload, error = ocs_json(account, server_url + "/ocs/v2.php/cloud/user?format=json", passwords, "quota")
  if error or not isinstance(payload, dict):
    return None
  quota = payload.get("ocs", {}).get("data", {}).get("quota", {})
  if not isinstance(quota, dict):
    return None

  def number(value):
    try:
      return float(value)
    except (TypeError, ValueError):
      return 0.0

  return {
    "usedBytes": max(0.0, number(quota.get("used"))),
    "totalBytes": number(quota.get("total")),
    "freeBytes": number(quota.get("free")),
    "relative": max(0.0, min(100.0, number(quota.get("relative")))),
  }


CLOUD_PROVIDER_SERVICE = "com.nextcloudgmbh.Nextcloud"
CLOUD_PROVIDER_ACCOUNT = "/com/nextcloudgmbh/Nextcloud/Folder/0"


def pause_action_state():
  code, output = command_output([
    "busctl", "--user", "--auto-start=no", "call",
    CLOUD_PROVIDER_SERVICE, CLOUD_PROVIDER_ACCOUNT,
    "org.gtk.Actions", "Describe", "s", "pause",
  ])
  if code != 0:
    return None
  try:
    tokens = shlex.split(output)
  except ValueError:
    return None
  if len(tokens) >= 2 and tokens[-2] == "b":
    return tokens[-1] == "true"
  return None


def set_sync_paused(paused):
  code, _ = command_output([
    "busctl", "--user", "--auto-start=no", "call",
    CLOUD_PROVIDER_SERVICE, CLOUD_PROVIDER_ACCOUNT,
    "org.gtk.Actions", "SetState", "sva{sv}",
    "pause", "b", "true" if paused else "false", "0",
  ])
  return code == 0


def dbus_status():
  """Return (statusDetails, status) from the CloudProviders account.

  status follows the CloudProviders enum: 0 invalid, 1 idle, 2 syncing,
  3 error; None when unavailable.
  """
  if not shutil.which("busctl"):
    return "", None
  # --auto-start=no is load-bearing: com.nextcloudgmbh.Nextcloud is a
  # D-Bus activatable name, so a plain call would relaunch a client that
  # is quitting or stopped.
  code, output = command_output([
    "busctl", "--user", "--auto-start=no", "call",
    "com.nextcloudgmbh.Nextcloud", "/com/nextcloudgmbh/Nextcloud",
    "org.freedesktop.DBus.ObjectManager", "GetManagedObjects",
  ])
  if code != 0:
    return "", None
  try:
    tokens = shlex.split(output)
  except ValueError:
    return "", None
  details = ""
  status = None
  for index, token in enumerate(tokens):
    if token == "StatusDetails" and details == "" and index + 2 < len(tokens) and tokens[index + 1] == "s":
      details = tokens[index + 2]
    elif token == "Status" and status is None and index + 2 < len(tokens) and tokens[index + 1] == "i":
      try:
        status = int(tokens[index + 2])
      except ValueError:
        pass
  return details, status


def notify_sync_error(error, details):
  state_path = Path.home() / ".local" / "state" / "omarchy" / "thefreshoffice.nextcloud" / "sync-error.json"
  previous = False
  try:
    previous = json.loads(state_path.read_text(encoding="utf-8")).get("error") is True
  except (OSError, ValueError, TypeError, json.JSONDecodeError):
    pass
  if error == previous:
    return
  try:
    state_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    state_path.write_text(json.dumps({"error": error, "changedTs": int(time.time())}) + "\n", encoding="utf-8")
  except OSError:
    pass
  if error and shutil.which("notify-send"):
    command_output([
      "notify-send", "--app-name=Nextcloud", "--icon=Nextcloud", "--urgency=critical",
      "Nextcloud sync error", html.escape(str(details or "Synchronization is failing")),
    ], timeout=2)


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


CONFLICT_PATTERN = re.compile(r"\(conflicted copy [^)]*\)|_conflict-")


def scan_files(root_path, limit, mounts=None):
  """Walk the sync folder. Returns (totals, recent, conflicts).

  Sizes are split by mount type: only files the user owns count toward the
  personal quota, while team folders and external storages are reported
  separately so the panel does not compare them against the wrong budget.
  """
  mounts = mounts or {}
  totals = {"personal": 0, "team": 0, "external": 0, "teamFolders": 0}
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
        total += stat.st_size
        rel = os.path.relpath(file_path, root_path)
        top = rel.split(os.sep, 1)[0] if os.sep in rel else ""
        kind = mounts.get(top, "") if top else ""
        bucket = "team" if kind == "group" else "external" if kind == "external" else "personal"
        totals[bucket] += stat.st_size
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
  state_path = Path.home() / ".local" / "state" / "omarchy" / "thefreshoffice.nextcloud" / "activity.json"
  newest = max((int(row.get("modifiedTs", 0)) for row in files), default=0)
  previous = 0
  known_conflicts = None
  try:
    state = json.loads(state_path.read_text(encoding="utf-8"))
    previous = int(state.get("lastModifiedTs", 0))
    raw_known = state.get("knownConflicts", [])
    known_conflicts = [str(path) for path in raw_known] if isinstance(raw_known, list) else []
  except (OSError, ValueError, TypeError, json.JSONDecodeError):
    pass
  conflict_paths = [str(row.get("path", "")) for row in conflicts]
  try:
    state_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    state_path.write_text(json.dumps({"lastModifiedTs": newest, "checkedTs": int(time.time()), "knownConflicts": conflict_paths}) + "\n", encoding="utf-8")
  except OSError:
    pass
  if not shutil.which("notify-send"):
    return
  # Only alert about conflicts that appeared since a previously recorded scan;
  # the first scan just records the baseline.
  if known_conflicts is not None:
    fresh = [row for row in conflicts if str(row.get("path", "")) not in known_conflicts]
    if fresh:
      if len(fresh) == 1:
        conflict_body = str(fresh[0].get("name", "A file has a sync conflict"))
      else:
        conflict_body = f"{len(fresh)} files have sync conflicts"
      command_output([
        "notify-send", "--app-name=Nextcloud", "--icon=Nextcloud", "--urgency=critical",
        "Nextcloud sync conflict", html.escape(conflict_body),
      ], timeout=2)
  if previous <= 0 or newest <= previous:
    return
  changed = [row for row in files if int(row.get("modifiedTs", 0)) > previous]
  if not changed:
    return
  if len(changed) == 1:
    body = str(changed[0].get("name", "A file changed"))
  else:
    body = f"{len(changed)} files changed; latest: {changed[0].get('name', 'file')}"
  command_output([
    "notify-send", "--app-name=Nextcloud", "--icon=Nextcloud", "--urgency=normal",
    "Nextcloud activity", html.escape(body),
  ], timeout=2)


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
    authenticated = bool(account.get("serverUrl")) and Path(account_path).is_dir()
    empty = {"personal": 0, "team": 0, "external": 0, "teamFolders": 0, "all": 0}
    totals, files, conflicts = scan_files(account_path, limit, read_cached_mounts()) if authenticated else (empty, [], [])
    statuses = socket_file_statuses([row["path"] for row in files]) if files else {}
    for row in files:
      row["syncStatus"] = statuses.get(row["path"], "")
    if "--notify" in sys.argv and authenticated:
      notify_new_activity(files, conflicts)
    print(json.dumps({"ok": True, "usedBytes": totals.get("personal", 0), "localBytes": totals.get("all", 0),
                      "teamBytes": totals.get("team", 0), "externalBytes": totals.get("external", 0),
                      "teamFolders": totals.get("teamFolders", 0), "files": files, "conflicts": conflicts}))
    return
  installed = shutil.which("nextcloud") is not None
  running = client_running()
  account = read_account()
  account_path = account.get("accountPath", "")
  authenticated = bool(account.get("serverUrl")) and Path(account_path).is_dir()
  details, sync_state = dbus_status() if running else ("", None)
  paused = bool(account.get("paused"))
  if running:
    action_paused = pause_action_state()
    if action_paused is not None:
      paused = paused or action_paused
  if sync_state is not None:
    syncing = sync_state == 2
    sync_error = sync_state == 3
  else:
    syncing = "sync" in details.lower() and "success" not in details.lower()
    sync_error = False
  notify_sync_error(running and sync_error, details)
  if not installed:
    status_text = "Nextcloud Desktop is not installed"
  elif not running:
    status_text = "Nextcloud Desktop is stopped"
  elif sync_error:
    status_text = details or "Synchronization error"
  elif paused:
    status_text = "Syncing paused"
  else:
    status_text = details or "Nextcloud Desktop is running"
  blocked_for = rate_limited_seconds_left()
  try:
    disk_free = shutil.disk_usage(account_path).free if account_path and Path(account_path).is_dir() else 0
  except OSError:
    disk_free = 0
  print(json.dumps({"ok": True, "installed": installed, "running": running, "authenticated": authenticated, "syncing": syncing, "syncError": sync_error, "paused": paused, "statusText": status_text, "accountPath": account_path, "serverUrl": account.get("serverUrl", ""), "displayName": account.get("displayName", ""), "authBlocked": blocked_for > 0, "authMessage": RATE_LIMIT_MESSAGE if blocked_for > 0 else "",
                    "vfsMode": account.get("vfsMode", "off"), "autoSyncNewMounts": account.get("autoSyncNewMounts", False),
                    "bigFolderLimitMb": account.get("bigFolderLimitMb", 0), "diskFreeBytes": disk_free,
                    "vfsAvailable": xattr_vfs_available(), "dismissedNotices": read_dismissed_notices(),
                    "clientSettings": read_client_settings()}))


if __name__ == "__main__":
  main()
