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
  ipcTarget: "thefreshoffice.nextcloud"
  manageIpc: false

  property var anchorItem: null
  property var hostWidget: null
  readonly property var barIdentity: hostWidget || root
  property alias service: cloud
  property int fileIndex: 0
  property int actionIndex: 0
  property int activityIndex: 0
  property bool cursorActive: false
  property string focusSection: "header"
  property bool _activateByReturn: false
  property bool refreshHold: false
  property string activityView: "recent"
  readonly property bool headerHasCursor: cursorActive && focusSection === "header" && cloud.installed
  readonly property bool installHasCursor: cursorActive && focusSection === "header" && cloud.statusKnown && !cloud.installed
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

  function listVisible() {
    return cloud.authenticated && cloud.active
  }

  function listCount() {
    return activityView === "recent" ? cloud.files.length : cloud.activities.length
  }

  function listIndex() {
    return activityView === "recent" ? fileIndex : activityIndex
  }

  function setListIndex(value) {
    var index = Math.max(0, Math.min(listCount() - 1, value))
    if (activityView === "recent") fileIndex = index
    else activityIndex = index
    scrollCursorIntoView()
  }

  function selectFile(index) {
    cursorActive = true
    focusSection = "list"
    fileIndex = Math.max(0, Math.min(cloud.files.length - 1, index))
    scrollCursorIntoView()
  }

  function selectActivity(index) {
    cursorActive = true
    focusSection = "list"
    activityIndex = Math.max(0, Math.min(cloud.activities.length - 1, index))
    scrollCursorIntoView()
  }

  function selectAction(index) {
    cursorActive = true
    focusSection = "actions"
    actionIndex = index
  }

  function setHeaderCursor() {
    cursorActive = true
    focusSection = "header"
    panelFlick.contentY = 0
  }

  function actionEnabled(index) {
    var item = actionRow.children[index]
    return item ? item.enabled === true : false
  }

  function firstEnabledAction() {
    for (var i = 0; i < actionRow.children.length; i++) if (actionEnabled(i)) return i
    return -1
  }

  function moveAction(delta) {
    for (var i = actionIndex + delta; i >= 0 && i < actionRow.children.length; i += delta) {
      if (actionEnabled(i)) { actionIndex = i; return }
    }
  }

  function ensureCursor() {
    if (focusSection === "list" && (!listVisible() || listCount() === 0)) focusSection = "actions"
    if (focusSection === "actions" && !actionEnabled(actionIndex)) {
      var index = firstEnabledAction()
      if (index !== -1) actionIndex = index
    }
    if (fileIndex >= cloud.files.length) fileIndex = Math.max(0, cloud.files.length - 1)
    if (activityIndex >= cloud.activities.length) activityIndex = Math.max(0, cloud.activities.length - 1)
  }

  function moveCursor(dx, dy) {
    ensureCursor()
    if (dx !== 0) {
      if (focusSection === "actions") moveAction(dx)
      else switchView(dx)
      return
    }
    if (dy === 0) return
    if (focusSection === "header") {
      if (dy > 0) {
        if (firstEnabledAction() !== -1) { focusSection = "actions"; actionIndex = firstEnabledAction() }
        else if (listVisible() && listCount() > 0) { focusSection = "list"; setListIndex(0) }
      }
      return
    }
    if (focusSection === "actions") {
      if (dy < 0) setHeaderCursor()
      else if (dy > 0 && listVisible() && listCount() > 0) { focusSection = "list"; setListIndex(0) }
      return
    }
    if (focusSection === "list") {
      if (dy < 0 && listIndex() === 0) {
        if (firstEnabledAction() !== -1) { focusSection = "actions"; actionIndex = firstEnabledAction(); panelFlick.contentY = 0 }
        else setHeaderCursor()
      } else {
        setListIndex(listIndex() + dy)
      }
    }
  }

  function switchView(direction) {
    if (!listVisible()) return
    var view = direction > 0 ? "activities" : "recent"
    if (view === activityView) return
    activityView = view
    panelFlick.contentY = 0
    if (view === "recent") cloud.refreshFiles(false, false)
    else cloud.refreshActivities(false)
    if (cursorActive && focusSection === "list") {
      if (listCount() > 0) setListIndex(0)
      else ensureCursor()
    }
  }

  function activateCursor(byReturn) {
    ensureCursor()
    if (focusSection === "header") {
      if (!cloud.installed) {
        if (cloud.statusKnown) { cloud.installClient(); root.close() }
      } else if (!cloud.busy) {
        cloud.toggleRunning()
      }
      return
    }
    if (focusSection === "actions") {
      if (actionEnabled(actionIndex)) actionRow.children[actionIndex].triggered()
      return
    }
    if (focusSection !== "list" || listCount() === 0) return
    if (activityView === "recent") {
      cloud.openFile(cloud.files[fileIndex])
      return
    }
    var row = activityRepeater.itemAt(activityIndex)
    if (!row) return
    if (byReturn && row.hasLink) row.openLink()
    else row.toggleExpanded()
  }

  function scrollItemIntoView(item) {
    if (!panelFlick || !item) return
    Qt.callLater(function() {
      if (!item) return
      var margin = Style.space(6)
      var point = item.mapToItem(panelFlick.contentItem, 0, 0)
      var top = point.y
      var bottom = top + item.height
      var viewTop = panelFlick.contentY
      var viewBottom = viewTop + panelFlick.height
      var maxY = Math.max(0, panelFlick.contentHeight - panelFlick.height)
      if (top < viewTop + margin) panelFlick.contentY = Math.max(0, top - margin)
      else if (bottom > viewBottom - margin) panelFlick.contentY = Math.min(maxY, bottom + margin - panelFlick.height)
    })
  }

  function scrollCursorIntoView() {
    if (focusSection !== "list") return
    var item = activityView === "recent" ? fileRepeater.itemAt(fileIndex) : activityRepeater.itemAt(activityIndex)
    if (item) scrollItemIntoView(item)
  }

  onOpenedChanged: if (opened) {
    cursorActive = false
    focusSection = "header"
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
      if (root.cursorActive) root.ensureCursor()
    }
    function onFilesChanged() {
      if (root.cursorActive) root.ensureCursor()
    }
    function onActivitiesChanged() {
      if (root.cursorActive) root.ensureCursor()
    }
    function onBusyChanged() {
      if (cloud.busy) { root.refreshHold = true; refreshRelease.stop() }
      else refreshRelease.restart()
    }
  }

  Timer { id: refreshRelease; interval: 600; onTriggered: root.refreshHold = false }

  IpcHandler {
    target: root.ipcTarget
    function open(): void { root.open() }
    function close(): void { root.close() }
    function show(): void { root.open() }
    function hide(): void { root.close() }
    function toggle(): void { root.toggle() }
    function refresh(): string { cloud.refresh(); return "ok" }
    function status(): string { return cloud.statusText }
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
        if (dx !== 0 && (!root.cursorActive || root.focusSection !== "actions")) { root.switchView(dx); return }
        if (!root.cursorActive) { root.cursorActive = true; root.ensureCursor(); return }
        root.moveCursor(dx, dy)
      }
      onReturnRequested: root._activateByReturn = true
      onActivateRequested: {
        if (root.cursorActive) root.activateCursor(root._activateByReturn)
        root._activateByReturn = false
      }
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
                    hasCursor: root.headerHasCursor
                    onHovered: function(on) { if (on) root.setHeaderCursor() }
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

          Column {
            visible: cloud.statusKnown && !cloud.installed
            width: parent.width
            spacing: Style.space(6)

            Text {
              width: parent.width
              text: "Nextcloud Desktop is not installed."
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
              wrapMode: Text.WordWrap
            }

            Button {
              text: "Install Nextcloud Desktop"
              iconText: "󰇚"
              bordered: true
              foreground: root.foreground
              fontFamily: root.fontFamily
              hasCursor: root.installHasCursor
              onHovered: function(on) { if (on) root.setHeaderCursor() }
              onClicked: { cloud.installClient(); root.close() }
            }

            Text {
              width: parent.width
              text: "Installs the nextcloud-client package with the Omarchy package manager in a floating terminal, then starts the client."
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              wrapMode: Text.WordWrap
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
            id: actionRow
            width: parent.width
            spacing: Style.space(8)

            QuickAction { index: 0; label: "Folder"; iconText: "󰉋"; enabled: cloud.authenticated; onTriggered: cloud.openFolder() }
            QuickAction { index: 1; label: "Settings"; iconText: "󰒓"; enabled: cloud.running; onTriggered: cloud.openSettings() }
            QuickAction { index: 2; label: "Web"; iconText: "󰖟"; enabled: cloud.safeServerUrl !== ""; onTriggered: cloud.openServer() }
            QuickAction { index: 3; label: "Refresh"; iconText: "󰑐"; spinning: root.refreshHold; onTriggered: if (!cloud.busy) root.refreshVisible() }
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
                id: fileRepeater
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
              id: activityRepeater
              model: cloud.activities

              ActivityRow {
                required property var modelData
                required property int index
                width: parent.width
                activity: modelData
                rowIndex: index
              }
            }
          }
        }
      }
    }
  }

  component QuickAction: CursorSurface {
    id: quickAction
    property string label: ""
    property string iconText: ""
    property int index: 0
    property bool spinning: false
    signal triggered()
    Layout.fillWidth: true
    implicitHeight: actionColumn.implicitHeight + Style.space(12)
    foreground: root.foreground
    hasCursor: root.cursorActive && root.focusSection === "actions" && root.actionIndex === index && enabled
    opacity: enabled || spinning ? 1.0 : 0.45
    Behavior on opacity { NumberAnimation { duration: 250 } }
    onSpinningChanged: {
      if (spinning) { spinSettle.stop(); actionIcon.rotation = 0 }
      else { settleStep.duration = Math.max(150, Math.round((360 - actionIcon.rotation) * 12.5)); spinSettle.restart() }
    }
    MouseArea { anchors.fill: parent; enabled: parent.enabled; hoverEnabled: true; cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor; onEntered: root.selectAction(quickAction.index); onClicked: parent.triggered() }
    Column {
      id: actionColumn
      anchors.centerIn: parent
      spacing: Style.space(2)
      Text {
        id: actionIcon
        anchors.horizontalCenter: parent.horizontalCenter
        text: iconText
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.icon
        NumberAnimation on rotation {
          running: quickAction.spinning && root.opened
          from: 0; to: 360
          duration: 4500
          loops: Animation.Infinite
        }
        SequentialAnimation {
          id: spinSettle
          NumberAnimation { id: settleStep; target: actionIcon; property: "rotation"; to: 360; easing.type: Easing.OutSine }
          PropertyAction { target: actionIcon; property: "rotation"; value: 0 }
        }
      }
      Text { anchors.horizontalCenter: parent.horizontalCenter; text: label; color: root.dim; font.family: root.fontFamily; font.pixelSize: Style.font.caption }
    }
  }

  component FileRow: CursorSurface {
    property var file: null
    property int rowIndex: 0
    readonly property string fileName: file ? String(file.name || "Untitled") : "Untitled"
    hasCursor: root.cursorActive && root.focusSection === "list" && root.activityView === "recent" && root.fileIndex === rowIndex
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
    property int rowIndex: 0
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
    hasCursor: root.cursorActive && root.focusSection === "list" && root.activityView === "activities" && root.activityIndex === rowIndex
    implicitHeight: activityContent.implicitHeight + Style.spacing.rowPaddingX

    function openLink() {
      if (safeLink !== "") Qt.openUrlExternally(safeLink)
    }

    function toggleExpanded() {
      expanded = !expanded
    }

    MouseArea {
      id: activityMouse
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: activityRow.hasLink ? Qt.PointingHandCursor : Qt.ArrowCursor
      onEntered: root.selectActivity(activityRow.rowIndex)
      onClicked: activityRow.openLink()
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
