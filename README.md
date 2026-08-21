# Nextcloud for Omarchy

A Quattro bar widget for the Nextcloud Desktop client. It shows client and
sync status, recent local activity, storage use, and shortcuts for the local
folder, Nextcloud Activities, settings, and the configured server.

![Nextcloud panel](preview.png)

## Requirements

- Omarchy Quattro with the plugin-capable shell
- Nextcloud Desktop (`nextcloud`) — the client this widget monitors and
  controls. It is detected at runtime: without it the widget still installs
  and runs, and the panel offers a one-click install of the
  `nextcloud-client` package through the Omarchy package manager.
- Python 3, `busctl`, `gdbus`, `secret-tool`, `notify-send`, and Nautilus —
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

- Left click opens the details panel.
- Middle click opens the local Nextcloud folder.
- Right click refreshes status.
- The panel toggle starts or stops Nextcloud Desktop.
- Activity notifications can be disabled in the widget settings.
- **Recent changes** shows recently modified local files inside the widget.
- **Activities** displays the authenticated Nextcloud server activity feed
  directly in the widget. The existing desktop-client credential is read from
  the system keyring only when this tab needs fresh data and is never stored by
  this plugin. Periodic local-status polling does not access the keyring.
- Local-file scanning runs when Recent changes needs fresh data and at most once
  every five minutes for notifications; the 30-second status poll does not scan
  the synchronized folder.

## API security

Nextcloud app passwords are independently revocable, but Nextcloud does not
currently offer endpoint-level scopes for them. The plugin therefore enforces
least privilege locally: it selects only the configured account's keyring
entry, requests activities only when the Activities tab is opened or manually
refreshed, caches successful results for five minutes, sends only `GET` requests
to the fixed Activity API v2 endpoint, refuses redirects, limits responses to 1
MiB of JSON, and retains only the activity fields displayed by the panel.
Activity links are limited to HTTP(S) URLs on the configured Nextcloud server
origin.

The helper stores only an activity timestamp under
`~/.local/state/omarchy/thefreshoffice.nextcloud/` to avoid repeating notifications.

## Validate

```sh
omarchy plugin validate ~/.config/omarchy/plugins/thefreshoffice.nextcloud
qmllint -I /usr/share/omarchy/shell ~/.config/omarchy/plugins/thefreshoffice.nextcloud/*.qml
```

## Remove

```sh
omarchy plugin remove thefreshoffice.nextcloud
```

The optional notification timestamp can then be removed from
`~/.local/state/omarchy/thefreshoffice.nextcloud/`.
