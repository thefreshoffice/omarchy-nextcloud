import QtQuick
import Quickshell
import qs.Commons
import qs.Ui

BarWidget {
  id: root
  moduleName: "thefreshoffice.nextcloud"

  readonly property var service: panelLoader.item ? panelLoader.item.service : null
  readonly property bool active: service ? service.active : false
  readonly property bool syncing: service ? service.syncing : false
  readonly property bool syncError: service ? service.syncError : false
  readonly property color iconColor: syncError
    ? (bar ? bar.urgent : Color.urgent)
    : active
      ? (bar ? bar.barForeground : Color.foreground)
      : Qt.darker(bar ? bar.barForeground : Color.foreground, 1.55)
  readonly property bool opened: panelLoader.item ? panelLoader.item.opened === true : false
  readonly property bool popoutSwitchClosing: panelLoader.item
    ? panelLoader.item.popoutSwitchClosing === true
    : false

  // Tooltip text renders with Qt's AutoText default, so external strings
  // must be neutralized the same way Panel.plainStatus does.
  function plain(value) {
    return String(value || "").replace(/[\u0000-\u001f\u007f]/g, " ").replace(/</g, "‹").replace(/>/g, "›").replace(/&/g, "＆")
  }

  function injectPanel() {
    var target = panelLoader.item
    if (!target) return
    if ("bar" in target) target.bar = root.bar
    if ("settings" in target) target.settings = root.settings
    if ("anchorItem" in target) target.anchorItem = button
    if ("hostWidget" in target) target.hostWidget = root
  }

  function open() { if (panelLoader.item) panelLoader.item.open() }
  function close() { if (panelLoader.item) panelLoader.item.close() }
  function toggle() { if (panelLoader.item) panelLoader.item.toggle() }
  function closeForPopoutSwitch() {
    if (panelLoader.item) panelLoader.item.closeForPopoutSwitch()
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  onBarChanged: injectPanel()
  onSettingsChanged: injectPanel()

  Loader {
    id: panelLoader
    active: true
    source: Qt.resolvedUrl("Panel.qml")
    visible: false
    onLoaded: {
      root.injectPanel()
      Qt.callLater(root.injectPanel)
    }
  }

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    tooltipText: root.service ? root.plain(root.service.statusText) : "Checking Nextcloud…"
    iconComponent: Component {
      Item {
        NextcloudIcon {
          anchors.centerIn: parent
          iconSize: Style.space(15)
          color: root.iconColor
          opacity: root.active ? 1.0 : 0.6
        }

        Rectangle {
          id: badge
          width: Style.space(4)
          height: width
          radius: width / 2
          anchors.right: parent.right
          anchors.bottom: parent.bottom
          color: root.syncError ? (root.bar ? root.bar.urgent : Color.urgent) : Color.accent
          visible: root.syncing || root.syncError

          SequentialAnimation on opacity {
            running: root.syncing && !root.syncError
            loops: Animation.Infinite
            onRunningChanged: if (!running) badge.opacity = 1
            NumberAnimation { to: 0.25; duration: 500 }
            NumberAnimation { to: 1.0; duration: 500 }
          }
        }
      }
    }
    onPressed: function(buttonCode) {
      if (buttonCode === Qt.RightButton && root.service) root.service.refresh()
      else if (buttonCode === Qt.MiddleButton && root.service) root.service.openFolder()
      else root.toggle()
    }
  }
}
