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
  return {
    "accountPath": section.get("0\\Folders\\1\\localPath", "").rstrip("/"),
    "serverUrl": section.get("0\\url", ""),
    "displayName": section.get("0\\displayName", ""),
    "paused": section.getboolean("0\\Folders\\1\\paused", fallback=False),
    "credentialUser": section.get("0\\webflow_user", "") or section.get("0\\dav_user", ""),
  }


def keyring_passwords(account):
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
    if secret_code == 0 and password and password not in passwords:
      passwords.append(password)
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


def fetch_server_activity(account, limit):
  server_url = str(account.get("serverUrl", "")).rstrip("/")
  user = str(account.get("credentialUser", ""))
  if not server_url or not user:
    return [], "Nextcloud account details are unavailable"
  endpoint = server_url + "/ocs/v2.php/apps/activity/api/v2/activity?" + urllib.parse.urlencode({
    "format": "json", "limit": limit, "sort": "desc",
  })
  opener = urllib.request.build_opener(NoRedirectHandler())
  for password in keyring_passwords(account):
    token = base64.b64encode((user + ":" + password).encode("utf-8")).decode("ascii")
    request = urllib.request.Request(endpoint, method="GET", headers={
      "Accept": "application/json",
      "Authorization": "Basic " + token,
      "OCS-APIRequest": "true",
      "User-Agent": "Omarchy-Nextcloud-Plugin/1.0",
    })
    try:
      with opener.open(request, timeout=8) as response:
        content_type = response.headers.get_content_type()
        if content_type != "application/json":
          return [], "Nextcloud returned an unexpected activity response"
        raw_payload = response.read(1024 * 1024 + 1)
        if len(raw_payload) > 1024 * 1024:
          return [], "Nextcloud activity response was too large"
        payload = json.loads(raw_payload)
    except urllib.error.HTTPError as error:
      if error.code == 401:
        continue
      return [], f"Nextcloud activity request failed ({error.code})"
    except (OSError, ValueError, urllib.error.URLError):
      return [], "Could not reach the Nextcloud activity service"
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
  return [], "Could not unlock the Nextcloud account credential"


def dbus_status():
  if not shutil.which("busctl"):
    return ""
  # --auto-start=no is load-bearing: com.nextcloudgmbh.Nextcloud is a
  # D-Bus activatable name, so a plain call would relaunch a client that
  # is quitting or stopped.
  code, output = command_output([
    "busctl", "--user", "--auto-start=no", "call",
    "com.nextcloudgmbh.Nextcloud", "/com/nextcloudgmbh/Nextcloud",
    "org.freedesktop.DBus.ObjectManager", "GetManagedObjects",
  ])
  if code != 0:
    return ""
  try:
    tokens = shlex.split(output)
  except ValueError:
    return ""
  for index, token in enumerate(tokens):
    if token == "StatusDetails" and index + 2 < len(tokens) and tokens[index + 1] == "s":
      return tokens[index + 2]
  return ""


def scan_files(root_path, limit):
  total = 0
  counter = 0
  recent = []
  if not root_path or not Path(root_path).is_dir():
    return total, recent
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
        folder = os.path.dirname(rel)
        row = {"name": name, "path": file_path, "folder": "/" if folder in ("", ".") else folder, "modifiedTs": int(stat.st_mtime), "sizeBytes": stat.st_size}
        counter += 1
        entry = (row["modifiedTs"], counter, row)
        if len(recent) < limit:
          heapq.heappush(recent, entry)
        else:
          heapq.heappushpop(recent, entry)
  except OSError:
    pass
  return total, [entry[2] for entry in sorted(recent, reverse=True)]


def notify_new_activity(files):
  state_path = Path.home() / ".local" / "state" / "omarchy" / "thefreshoffice.nextcloud" / "activity.json"
  newest = max((int(row.get("modifiedTs", 0)) for row in files), default=0)
  previous = 0
  try:
    previous = int(json.loads(state_path.read_text(encoding="utf-8")).get("lastModifiedTs", 0))
  except (OSError, ValueError, TypeError, json.JSONDecodeError):
    pass
  try:
    state_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    state_path.write_text(json.dumps({"lastModifiedTs": newest, "checkedTs": int(time.time())}) + "\n", encoding="utf-8")
  except OSError:
    pass
  if previous <= 0 or newest <= previous or not shutil.which("notify-send"):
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
  try:
    arguments = [value for value in sys.argv[1:] if value not in ("--notify", "--activities", "--files")]
    limit = max(1, min(100, int(arguments[0]))) if arguments else 20
  except ValueError:
    limit = 20
  if "--activities" in sys.argv:
    account = read_account()
    activities, activity_error = fetch_server_activity(account, limit) if client_running() else ([], "Nextcloud Desktop is stopped")
    print(json.dumps({"ok": True, "activities": activities, "activityError": activity_error}))
    return
  if "--files" in sys.argv:
    account = read_account()
    account_path = account.get("accountPath", "")
    authenticated = bool(account.get("serverUrl")) and Path(account_path).is_dir()
    used, files = scan_files(account_path, limit) if authenticated else (0, [])
    if "--notify" in sys.argv and authenticated:
      notify_new_activity(files)
    print(json.dumps({"ok": True, "usedBytes": used, "files": files}))
    return
  installed = shutil.which("nextcloud") is not None
  running = client_running()
  account = read_account()
  account_path = account.get("accountPath", "")
  authenticated = bool(account.get("serverUrl")) and Path(account_path).is_dir()
  details = dbus_status() if running else ""
  paused = bool(account.get("paused"))
  syncing = "sync" in details.lower() and "success" not in details.lower()
  if not installed:
    status_text = "Nextcloud Desktop is not installed"
  elif not running:
    status_text = "Nextcloud Desktop is stopped"
  elif paused:
    status_text = "Syncing paused"
  else:
    status_text = details or "Nextcloud Desktop is running"
  print(json.dumps({"ok": True, "installed": installed, "running": running, "authenticated": authenticated, "syncing": syncing, "statusText": status_text, "accountPath": account_path, "serverUrl": account.get("serverUrl", ""), "displayName": account.get("displayName", "")}))


if __name__ == "__main__":
  main()
