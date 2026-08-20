# Nextcloud for Omarchy

A Quattro bar widget for the Nextcloud Desktop client. It shows client and
sync status, recent local activity, storage use, and shortcuts for the local
folder, Nextcloud Activities, settings, and the configured server.

![Nextcloud panel](preview.png)

## Requirements

- Omarchy Quattro with the plugin-capable shell
- Nextcloud Desktop (`nextcloud`)
- Python 3
- `busctl` and `gdbus` for the native Settings action
- `notify-send` for notifications delivered through Omarchy's integrated
  notification daemon, history, and Do Not Disturb handling
- Nautilus for file and folder actions

The plugin runs unsandboxed with the current user's permissions. It does not
require root access and does not handle Nextcloud credentials.

## Install

```sh
omarchy plugin add https://github.com/thefreshoffice/omarchy-nextcloud.git --enable
```

## Usage

- Left click opens the details panel.
- Middle click opens the local Nextcloud folder.
- Right click refreshes status.
- The panel toggle starts or stops Nextcloud Desktop.
- Activity notifications can be disabled in the widget settings.
- **Recent changes** shows recently modified local files inside the widget.
- **Activities** displays the authenticated Nextcloud server activity feed
  directly in the widget. The existing desktop-client credential is read from
  the system keyring at request time and is never stored by this plugin.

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
