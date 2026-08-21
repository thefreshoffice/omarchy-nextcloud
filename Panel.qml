import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Ui
import "Model.js" as Model

Panel {
  id: root
  moduleName: "thefreshoffice.nextcloud"
  ipcTarget: "thefreshoffice.nextcloud.panel"
  manageIpc: false

  property var anchorItem: null
  property var hostWidget: null
  readonly property var barIdentity: hostWidget || root
  property alias service: cloud
  property int fileIndex: 0
  property bool cursorActive: false
  property string activityView: "recent"
  readonly property color foreground: bar ? bar.foreground : Color.foreground
  readonly property color urgent: bar ? bar.urgent : Color.urgent
  readonly property color dim: Qt.darker(foreground, 1.55)
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family
  readonly property color iconColor: cloud.active ? foreground : dim
  readonly property string toggleHint: cloud.active ? "Stop Nextcloud client" : "Start Nextcloud client"

  function plainStatus(value) {
    return String(value || "").replace(/[\u0000-\u001f\u007f]/g, " ").replace(/</g, "‹").replace(/>/g, "›").replace(/&/g, "＆")
  }

  function open() {
    root.controller.show()
    cloud.refresh()
    if (root.activityView === "recent") cloud.refreshFiles(false, false)
    if (root.activityView === "activities") cloud.refreshActivities(false)
  }

  function close() {
    root.controller.hide()
  }

  function toggle() {
    if (root.opened) close()
    else open()
  }

  function switchPanel(direction) {
    if (root.bar && typeof root.bar.switchPanelFrom === "function")
      return root.bar.switchPanelFrom(root.barIdentity, direction)
    return false
  }

  function closeForPopoutSwitch() { root.close() }

  function refreshVisible() {
    cloud.refresh()
    if (root.activityView === "activities") cloud.refreshActivities(true)
    else cloud.refreshFiles(true, false)
  }

  function webOrigin(value) {
    var text = String(value || "")
    if (/[\u0000-\u001f\u007f]/.test(text)) return ""
    var match = text.match(/^(https?):\/\/([^\/?#]+)(?:[\/?#]|$)/i)
    if (!match || match[2].indexOf("@") !== -1) return ""
    return match[1].toLowerCase() + "://" + match[2].toLowerCase()
  }

  function safeActivityLink(value) {
    var link = String(value || "")
    var linkOrigin = webOrigin(link)
    var serverOrigin = webOrigin(cloud.serverUrl)
    return linkOrigin !== "" && linkOrigin === serverOrigin ? link : ""
  }

  function selectFile(index) {
    cursorActive = true
    fileIndex = Math.max(0, Math.min(cloud.files.length - 1, index))
    if (fileColumn && fileIndex < fileColumn.children.length) {
      var item = fileColumn.children[fileIndex]
      Qt.callLater(function() {
        var point = item.mapToItem(panelFlick.contentItem, 0, 0)
        if (point.y < panelFlick.contentY) panelFlick.contentY = point.y
        else if (point.y + item.height > panelFlick.contentY + panelFlick.height) panelFlick.contentY = point.y + item.height - panelFlick.height
      })
    }
  }

  onOpenedChanged: if (opened) {
    cursorActive = false
    panelFlick.contentY = 0
    cloud.refresh()
    if (root.activityView === "recent") cloud.refreshFiles(false, false)
    if (root.activityView === "activities") cloud.refreshActivities(false)
    Qt.callLater(function() { keyCatcher.forceActiveFocus() })
  }

  Service {
    id: cloud
    settings: root.settings
  }

  Connections {
    target: cloud
    function onAuthenticatedChanged() {
      if (cloud.authenticated && root.opened && root.activityView === "recent") cloud.refreshFiles(false, false)
    }
    function onRunningChanged() {
      if (cloud.running && root.opened && root.activityView === "activities") cloud.refreshActivities(false)
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: root.anchorItem
    owner: root.barIdentity
    bar: root.bar
    open: root.opened
    centerOnBar: false
    focusTarget: keyCatcher
    contentWidth: panel.fittedContentWidth(Style.space(380))
    contentHeight: panel.fittedContentHeight(column.implicitHeight, Style.space(560))

    PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      onMoveRequested: function(dx, dy) {
        if (cloud.files.length === 0) return
        if (!root.cursorActive) root.selectFile(0)
        else if (dy !== 0) root.selectFile(root.fileIndex + dy)
      }
      onActivateRequested: if (root.cursorActive && cloud.files.length > 0) cloud.openFile(cloud.files[root.fileIndex])
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }
      onTextKey: function(text) {
        if (text === "r" || text === "R") root.refreshVisible()
        else if (text === "o" || text === "O") cloud.openFolder()
        else if (text === "c" || text === "C") cloud.openClient()
      }

      Flickable {
        id: panelFlick
        anchors.fill: parent
        contentWidth: width
        contentHeight: column.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick
        interactive: contentHeight > height
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        Column {
          id: column
          width: panelFlick.width
          spacing: Style.space(12)

          Item {
            id: header
            width: parent.width
            implicitHeight: hero.implicitHeight

            PanelHero {
              id: hero
              width: parent.width
              title: "Nextcloud"
              meta: cloud.active ? root.plainStatus(cloud.statusText) : "Client stopped"
              foreground: root.foreground
              fontFamily: root.fontFamily
              iconOpacity: cloud.active ? 1.0 : 0.5
              iconComponent: Component {
                NextcloudIcon { iconSize: Style.font.display; color: root.iconColor }
              }
              trailingControl: Component {
                Row {
                  visible: cloud.installed
                  spacing: Style.space(7)

                  Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "CLIENT"
                    color: root.dim
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.caption
                    font.bold: true
                    font.letterSpacing: 1.0
                  }

                  ToggleSwitch {
                    id: clientSwitch
                    anchors.verticalCenter: parent.verticalCenter
                    checked: cloud.active
                    busy: cloud.busy
                    trackHeight: Math.max(24, Math.round(Style.spacing.controlHeight * 0.62))
                    foreground: hero.foreground
                    onToggled: cloud.toggleRunning()

                    PanelToolTip {
                      visible: clientSwitch.containsMouse
                      text: root.toggleHint
                      fontFamily: hero.fontFamily
                    }
                  }
                }
              }
            }
          }

          Text {
            visible: cloud.actionStatus !== "" || cloud.lastError !== ""
            width: parent.width
            text: cloud.actionStatus !== "" ? cloud.actionStatus : cloud.lastError
            color: cloud.lastError !== "" && cloud.actionStatus === "" ? root.urgent : root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
          }

          RowLayout {
            width: parent.width
            spacing: Style.space(8)

            QuickAction { label: "Folder"; iconText: "󰉋"; enabled: cloud.authenticated; onTriggered: cloud.openFolder() }
            QuickAction { label: "Settings"; iconText: "󰒓"; enabled: cloud.running; onTriggered: cloud.openSettings() }
            QuickAction { label: "Web"; iconText: "󰖟"; enabled: cloud.safeServerUrl !== ""; onTriggered: cloud.openServer() }
            QuickAction { label: "Refresh"; iconText: "󰑐"; enabled: !cloud.busy; onTriggered: root.refreshVisible() }
          }

          Column {
            visible: cloud.authenticated && cloud.active
            width: parent.width
            spacing: Style.spacing.labelGap
            InfoPair { label: "Account"; value: cloud.displayName || "Connected" }
            InfoPair { label: "Local folder"; value: cloud.accountPath }
            InfoPair { label: "Stored locally"; value: Model.formatBytes(cloud.usedBytes) }
          }

          PanelSeparator { visible: cloud.authenticated && cloud.active; foreground: root.foreground }

          Row {
            id: activitySwitch
            visible: cloud.authenticated && cloud.active
            width: parent.width
            spacing: Style.spacing.md

            readonly property real cellWidth: (width - spacing) / 2

            Button {
              width: activitySwitch.cellWidth
              text: "Recent changes"
              selected: root.activityView === "recent"
              bordered: true
              foreground: root.foreground
              fontFamily: root.fontFamily
              fontSize: Style.font.bodySmall
              verticalPadding: Style.spacing.controlPaddingY
              onClicked: {
                root.activityView = "recent"
                cloud.refreshFiles(false, false)
                panelFlick.contentY = 0
              }
            }

            Button {
              width: activitySwitch.cellWidth
              text: "Activities"
              selected: root.activityView === "activities"
              bordered: true
              foreground: root.foreground
              fontFamily: root.fontFamily
              fontSize: Style.font.bodySmall
              verticalPadding: Style.spacing.controlPaddingY
              onClicked: {
                root.activityView = "activities"
                cloud.refreshActivities(false)
              }
            }
          }

          Column {
            visible: cloud.authenticated && cloud.active && root.activityView === "recent"
            width: parent.width
            spacing: Style.space(10)

            PanelSectionHeader { text: "ACTIVITY"; foreground: root.foreground; fontFamily: root.fontFamily }

            Text {
              visible: cloud.files.length === 0
              width: parent.width
              text: cloud.fileRefreshing ? "Checking Nextcloud activity…" : "No recent activity found."
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
              horizontalAlignment: Text.AlignHCenter
              textFormat: Text.PlainText
            }

            Column {
              id: fileColumn
              visible: cloud.files.length > 0
              width: parent.width
              spacing: Style.space(6)

              Repeater {
                model: cloud.files
                FileRow { required property var modelData; required property int index; width: fileColumn.width; file: modelData; rowIndex: index }
              }
            }
          }

          Column {
            visible: cloud.authenticated && cloud.active && root.activityView === "activities"
            width: parent.width
            spacing: Style.space(6)

            Text {
              visible: cloud.activityError !== "" || cloud.activities.length === 0
              width: parent.width
              text: cloud.activityError !== ""
                ? cloud.activityError
                : (cloud.activityRefreshing ? "Loading Nextcloud activities…" : "No server activities found.")
              color: cloud.activityError !== "" ? root.urgent : root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
              horizontalAlignment: Text.AlignHCenter
              wrapMode: Text.WordWrap
              textFormat: Text.PlainText
            }

            Repeater {
              model: cloud.activities

              ActivityRow {
                required property var modelData
                width: parent.width
                activity: modelData
              }
            }
          }
        }
      }
    }
  }

  component QuickAction: CursorSurface {
    property string label: ""
    property string iconText: ""
    signal triggered()
    Layout.fillWidth: true
    implicitHeight: actionColumn.implicitHeight + Style.space(12)
    foreground: root.foreground
    opacity: enabled ? 1.0 : 0.45
    MouseArea { anchors.fill: parent; enabled: parent.enabled; hoverEnabled: true; cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor; onClicked: parent.triggered() }
    Column {
      id: actionColumn
      anchors.centerIn: parent
      spacing: Style.space(2)
      Text { anchors.horizontalCenter: parent.horizontalCenter; text: iconText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: Style.font.icon }
      Text { anchors.horizontalCenter: parent.horizontalCenter; text: label; color: root.dim; font.family: root.fontFamily; font.pixelSize: Style.font.caption }
    }
  }

  component FileRow: CursorSurface {
    property var file: null
    property int rowIndex: 0
    readonly property string fileName: file ? String(file.name || "Untitled") : "Untitled"
    hasCursor: root.cursorActive && root.fileIndex === rowIndex
    foreground: root.foreground
    implicitHeight: fileContent.implicitHeight + Style.spacing.rowPaddingX
    MouseArea { anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onEntered: root.selectFile(rowIndex); onClicked: cloud.openFile(file) }
    RowLayout {
      anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
      anchors.leftMargin: Style.space(10); anchors.rightMargin: Style.space(10); spacing: Style.space(8)
      Text { text: Model.fileGlyph(fileName); color: root.foreground; font.family: root.fontFamily; font.pixelSize: Style.font.icon; Layout.alignment: Qt.AlignVCenter }
      ColumnLayout {
        id: fileContent
        Layout.fillWidth: true; spacing: Style.space(1)
        Text { Layout.fillWidth: true; text: fileName; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: Style.font.body; elide: Text.ElideRight }
        Text { Layout.fillWidth: true; text: Model.fileMeta(file); textFormat: Text.PlainText; color: root.dim; font.family: root.fontFamily; font.pixelSize: Style.font.caption; elide: Text.ElideRight }
      }
    }
  }

  component ActivityRow: CursorSurface {
    id: activityRow
    property var activity: null
    property bool expanded: false
    readonly property string safeLink: activity ? root.safeActivityLink(activity.link) : ""
    readonly property bool hasLink: safeLink !== ""
    readonly property string summary: {
      if (!activity) return ""
      var title = String(activity.title || "Nextcloud activity")
      var detail = String(activity.detail || "")
      return detail === "" ? title : title + "\n" + detail
    }
    foreground: root.foreground
    hasCursor: (activityMouse.containsMouse && hasLink) || expandMouse.containsMouse
    implicitHeight: activityContent.implicitHeight + Style.spacing.rowPaddingX

    MouseArea {
      id: activityMouse
      anchors.fill: parent
      enabled: parent.hasLink
      hoverEnabled: true
      cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
      onClicked: if (activityRow.safeLink !== "") Qt.openUrlExternally(activityRow.safeLink)
    }

    RowLayout {
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      anchors.leftMargin: Style.space(10)
      anchors.rightMargin: Style.space(10)
      spacing: Style.space(8)

      Text {
        text: "󰋚"
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.icon
        Layout.alignment: Qt.AlignTop
      }

      ColumnLayout {
        id: activityContent
        Layout.fillWidth: true
        spacing: Style.space(1)

        Text {
          id: activitySummary
          Layout.fillWidth: true
          text: activityRow.summary
          color: root.foreground
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
          wrapMode: Text.WordWrap
          textFormat: Text.PlainText
          maximumLineCount: activityRow.expanded ? 100 : 2
          elide: activityRow.expanded ? Text.ElideNone : Text.ElideRight
        }

        RowLayout {
          Layout.fillWidth: true
          spacing: Style.space(8)

          Text {
            Layout.fillWidth: true
            text: activity ? Model.relativeTime(activity.ts) : ""
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }

          Text {
            id: expandLabel
            visible: activityRow.expanded || activitySummary.truncated
            text: activityRow.expanded ? "Show less" : "Show more"
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            font.bold: true

            MouseArea {
              id: expandMouse
              anchors.fill: parent
              anchors.margins: -Style.space(4)
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: activityRow.expanded = !activityRow.expanded
            }
          }
        }
      }
    }
  }

  component InfoPair: Row {
    property string label: ""
    property string value: ""
    width: parent.width
    spacing: Style.space(8)
    Text { text: parent.label; color: root.foreground; opacity: 0.6; font.family: root.fontFamily; font.pixelSize: Style.font.bodySmall }
    Item { width: Math.max(0, parent.width - parent.children[0].implicitWidth - parent.children[2].implicitWidth - parent.spacing * 2); height: 1 }
    Text { text: parent.value; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: Style.font.bodySmall; elide: Text.ElideMiddle; width: Math.min(implicitWidth, parent.width * 0.65) }
  }
}
