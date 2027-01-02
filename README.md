# Nextcloud for Omarchy

A Quattro bar widget for the Nextcloud Desktop client. It shows client and
sync status, recent local activity, server activities and notifications,
storage use and server quota, sync-conflict alerts, pause/resume control,
and shortcuts for the local folder, settings, and the configured server.

![Nextcloud for Omarchy: sync status, notifications, activities, the Folio menu, storage and alerts](preview.png)

## Requirements

- Omarchy Quattro with the plugin-capable shell
- Nextcloud Desktop (`nextcloud`) — the client this widget monitors and
  controls. It is detected at runtime: without it the widget still installs
  and runs, and the panel offers a one-click install of the
  `nextcloud-client` package through the Omarchy package manager.
- Python 3, `busctl`, `gdbus`, `secret-tool`, `notify-send`, and `xdg-open` —
  all included in a stock Omarchy install. `secret-tool` and `gdbus` serve
  the native Settings action and on-demand Activity authentication;
  `notify-send` delivers notifications through Omarchy's integrated
  notification daemon, history, and Do Not Disturb handling.

The plugin runs unsandboxed with the current user's permissions and does not
require root access. To load Activities, its helper reads the matching
Nextcloud Desktop credential from the system keyring only for the duration of
the request; it does not store or print the credential.

## Install

```sh
omarchy plugin add https://github.com/thefreshoffice/omarchy-nextcloud.git --enable
```

No further setup is required. The widget detects the Nextcloud Desktop
client automatically and reflects its installed, running, and signed-in
state; existing client accounts are picked up as-is.

## Usage

![The panel on Notifications, on Recent changes and on the Advanced page, showing example data](panel.png)

- Left click opens the details panel.
- Middle click opens the local Nextcloud folder.
- Folders open in your default file manager. Clicking a file also selects it in
  Folio, Flea, Nautilus, Dolphin, Nemo and Caja; other file managers open the
  folder that holds it.
- Right click refreshes status.
- The panel toggle starts or stops Nextcloud Desktop.
- Activity notifications can be disabled in the widget settings.
- The client keeps its own tray icon. To see only this widget, turn on **Hide the
  client's tray icon** under Advanced. That adds Nextcloud to the hidden icons of
  Omarchy's own tray in `~/.config/omarchy/shell.json` and leaves the others
  alone. Nothing is hidden until you do, and the client keeps running.
- **Notifications**, the tab the panel opens on, lists the server's pending
  notification-bell items and can dismiss them on the server — unlike closing the client's popup, a dismissed
  notification stays gone after the client reconnects. With the cursor on a
  notification, `x` dismisses it. **Dismiss all** above the list, or
  `Shift+D`, clears every pending notification on the server at once, including
  any not shown here.
- **Activities** displays the authenticated Nextcloud server activity feed
  directly in the widget. The existing desktop-client credential is read from
  the system keyring only when this tab needs fresh data and is never stored by
  this plugin. Periodic local-status polling does not access the keyring.
- **Recent changes** shows recently modified local files inside the widget.
  Files currently being synchronized spin an accent sync icon (queried from
  the client's local socket, refreshed every few seconds while the panel is
  open); files whose sync failed show an urgent warning icon.
- **Pause/Resume**: the small pause button beside the client toggle in the
  panel header pauses or resumes every sync folder via the client's
  CloudProviders D-Bus action. It appears once the client has a sync folder;
  until then the panel says what is missing.
- **Sync conflicts** found in the local folder are listed in an alert section
  and announced with an urgent desktop notification when new ones appear;
  opening one shows the file in your file manager.
- **Safety notices** appear in the panel when the client is configured in a way
  that can fill the disk unattended: when new team folders and external
  storages are set to sync without confirmation (naming the big-folder size
  limit that still applies, or warning when none does), and when the sync disk
  drops below 5 GB free. Both read local client settings only. The advisory can
  be dismissed with its ✕ and stays dismissed; the urgent ones cannot.
- **Advanced** replaces the old Settings shortcut. One click opens a settings
  page in place of the file list: account name, local folder, on-demand files,
  whether new shared or large folders ask before syncing (with the size limit),
  whether deleted files go to the trash, mass-deletion confirmation, and server
  notifications — plus a button to open the client's own settings dialog for
  anything not covered. Use the Advanced quick action, which stays highlighted
  while the page is open, or press `a`. The page is fully keyboard driven: the
  cursor walks the rows, Enter or Space flips a switch, and left and right step
  the large-folder limit. Settings are written straight into the
  client's configuration, `~/.config/Nextcloud/nextcloud.cfg`, without undoing
  what the client saves there. While it writes, the widget holds the client's
  own settings lock (`nextcloud.cfg.lock`, taken and removed the way the
  client does it), so the client waits instead of saving in between, and it
  notices the changed file before its own next save. Right before the widget
  replaces the file it reads it once more, and replaces it only if that still
  is the same file with the same contents. If it is not, the change is made
  again on the new contents, and after three tries the panel says so and
  leaves the file alone. That last look is for programs that write the file
  without taking the lock; what such a program writes in the instant after it
  can still be replaced. A lock that is in use is waited for, three seconds at
  most, and never removed. One left behind by a program that no longer runs is
  cleared away, by the rule the client itself uses and only with the file
  system's proof that nobody holds it. Entries read only at start-up (like
  on-demand files) restart the client to apply.
- **On-demand files** can be switched on and off from Advanced when the client
  ships the `xattr` virtual-files plugin. On-demand keeps new files on the
  server, which also stops new team folders and external storages from filling
  the disk. With the client as Arch and Omarchy package it,
  opening an online-only file does not download it:
  apps see an empty placeholder and may call it damaged. Use
  **Nextcloud > Download and Open** in the [Folio menu](#folio-menu) instead.
  The file then stays on this device until you free up its space. Switching restarts the client, and turning it back off
  downloads everything that is currently online-only. The `suffix` plugin is
  deliberately not offered: it renames every file on disk.
- **The bar icon** is the Nextcloud mark with its state in the corner: a check
  mark when everything is synced, a turning arc while syncing, bars when paused,
  and an exclamation mark when something needs attention, such as a conflict.
  It is dimmed, without a mark, when the client is stopped. It is drawn as
  shapes, so it stays sharp at every display scale.
- **Connection trouble** turns the bar icon and the panel header the theme's urgent color, the one Omarchy's own warning indicators use: when
  the client cannot reach the server or is signed out, when the server blocks
  this device, or when the sync folder is missing. A lost connection has to
  fail two checks in a row, so a short interruption does not flash.
- **Sync errors** reported by the client turn the bar icon
  and the panel header urgent, and raise a one-shot urgent notification
  when the account enters the error state.
- **Team folders and external storage are accounted separately.** They are
  served inside your sync folder but belong to the team folder or storage
  owner, not to your personal quota. The panel therefore reports *Personal
  files* (what the quota counts), *Team folders* (count and size), and
  *Shared with you* and *External storage* on their own lines, so the local
  numbers agree with the server's. Mount types come from a `nc:mount-type` PROPFIND on the account
  root and are cached, so the local scan needs no network.
- **On this device** appears when files are online-only, and shows how much is
  really stored here. The other lines then use the server's sizes, because an
  online-only file takes up no space locally.
- **Server storage** shows the account quota with a usage meter once the
  Activities or Notifications tab has loaded. Capped accounts use the server
  quota; unlimited accounts use the server's reported free space, or the
  "Storage meter capacity" widget setting when the server reports neither.
- Local-file scanning runs when the panel needs fresh data and at most once
  every five minutes for notifications; the 30-second status poll does not scan
  the synchronized folder.

## Folio menu

When the Folio file manager is installed, the widget adds a Folio plugin to
`~/.local/share/folio/plugins/nextcloud/` and keeps it up to date. Press F5 in
an open Folio window to load it.

![The Nextcloud submenu in Folio's right-click menu, on example files](folio-menu.png)

It gives you:

- A **Nextcloud** submenu when you right-click files or folders in a sync
  folder: download and open, open in the browser, share options, copy internal
  link, file actions, activity, lock or unlock, always keep on this device, and
  free up local space.
- The sync folder's status in Folio's sidebar.
- Sync and storage state in the details column.

The entries call the running client over its local socket, and only when the
client offers them for that selection. Folio menus are fixed, so an entry that
does not apply says so in the status bar. Only the last two entries take several
items, and a selection that mixes files and folders shows no menu. *Leave this
share* is left out, because Folio cannot ask for confirmation first.

*Download and Open* waits for the client to fetch the file, and not forever: it
gives up when the client leaves the file alone for 30 seconds, and after ten
minutes in any case, however busy the client says it is. Folio's status bar
then says which of the two it was. The client keeps downloading by itself, so
a large file can be opened as usual once it has arrived.

Turn off **Nextcloud menu in Folio** in the widget settings to remove it. A
Folio plugin named `nextcloud` that did not come from this widget is never
touched.

## API security

Nextcloud app passwords are independently revocable, but Nextcloud does not
currently offer endpoint-level scopes for them. The plugin therefore enforces
least privilege locally: it selects only the configured account's keyring
entry, requests server data only when the panel is opened, on its Notifications
tab, when the Activities tab is opened, or on a manual refresh, caches
successful results for five minutes,
refuses redirects, limits responses to 1 MiB, and retains only the
fields displayed by the panel. The credential is only sent over HTTPS, or to a
server on this device (`127.0.0.1` or `::1`). With a plain `http://` server the
file and sync features still work, but Notifications, Activities and server
storage stay empty. The endpoints used are fixed: `GET` on the
Activity API v2 and Notifications API v2, `GET` on `cloud/user` for the
quota, `PROPFIND` on the account's top-level WebDAV folder for mount types and
sizes, and `DELETE` on a single Notifications API v2 id or on the whole
notification list — the only writes, sent exclusively when the user dismisses
that notification or all of them. Activity and
notification links are limited to HTTP(S) URLs on the configured Nextcloud
server origin.

### Credential selection and rate limiting

Keyrings often hold several app passwords for the same Nextcloud account after
re-authentication, and only the newest one still works. Trying them all would
generate failed logins and trip the server's brute-force protection, so the
helper: remembers which keyring entry last succeeded (its identity, never the
secret) and tries it first, attempts at most two credentials per run, and stops
immediately when the server answers `429`, recording a ten-minute cooldown
during which no authenticated request is sent at all. While a block is active
the panel shows an explanatory banner, and the widget tells you to sign in on
the server once or wait — signing in successfully clears the server's counter.
If every stored credential is rejected, the panel says so and points at
re-adding the account and pruning obsolete keyring entries.

The helper stores its state as private files under
`~/.local/state/omarchy/io.github.thefreshoffice.nextcloud/`: the time of the
last seen change, the paths of known sync conflicts, a sync-error flag, the
top-level folder names with their mount type and size, dismissed notices, and the
identity of the working keyring entry.

## Upgrading from 1.5.1 or older

Version 1.6.0 has a new plugin ID, because the marketplace retired the old one.
Add the new version, then remove the old one and set any widget settings again:

```sh
omarchy plugin add https://github.com/thefreshoffice/omarchy-nextcloud.git --enable
omarchy plugin remove thefreshoffice.nextcloud
```

State from the old version is read from
`~/.local/state/omarchy/thefreshoffice.nextcloud/` until the new version has
written its own.

## Validate

```sh
omarchy plugin validate ~/.config/omarchy/plugins/io.github.thefreshoffice.nextcloud
qmllint -I /usr/share/omarchy/shell ~/.config/omarchy/plugins/io.github.thefreshoffice.nextcloud/*.qml
python3 -m unittest discover tests
```

## Remove

Turn off **Nextcloud menu in Folio** in the widget settings first, or delete
`~/.local/share/folio/plugins/nextcloud/` afterwards.

If you hid the client's tray icon, turn that off under Advanced first as well.
Afterwards, the arrow in the Omarchy tray can still show it again.

```sh
omarchy plugin remove io.github.thefreshoffice.nextcloud
```

This leaves the state files in
`~/.local/state/omarchy/io.github.thefreshoffice.nextcloud/`, which you can
delete. The Nextcloud client, its settings and your files are not touched.
