import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

Panel {
  id: root
  moduleName: "io.github.thefreshoffice.nextcloud"
  ipcTarget: "io.github.thefreshoffice.nextcloud"
  manageIpc: false

  property var anchorItem: null
  property var hostWidget: null
  readonly property var barIdentity: hostWidget || root
  property alias service: cloud
  property int fileIndex: 0
  property int actionIndex: 0
  property int activityIndex: 0
  property int notificationIndex: 0
  property int conflictIndex: 0
  property bool cursorActive: false
  property string focusSection: "header"
  property bool _activateByReturn: false
  property bool refreshHold: false
  property bool advancedOpen: false
  property int headerIndex: 1
  property int settingIndex: 0
  property string activityView: "notifications"
  readonly property bool pauseAvailable: cloud.running && cloud.pausable
  // Omarchy's tray widget as configured on the bar, or null when there is none.
  readonly property var trayEntry: Model.barEntry(bar ? bar.layoutConfig : null, "omarchy.tray")
  readonly property var hiddenTrayIds: Model.stringList(trayEntry ? trayEntry.hidden : null)
  readonly property bool trayIconHidden: hiddenTrayIds.indexOf(cloud.trayId) !== -1
  // The focusable rows of the Advanced page, in the order they are drawn.
  readonly property var settingKeys: {
    var keys = []
    if (cloud.vfsAvailable) keys.push("vfs")
    keys.push("confirmExternalStorage")
    keys.push("useNewBigFolderSizeLimit")
    if (cloud.clientSetting("useNewBigFolderSizeLimit", true)) keys.push("bigFolderLimit")
    keys.push("moveToTrash")
    keys.push("promptDeleteAllFiles")
    keys.push("optionalServerNotifications")
    if (trayEntry) keys.push("trayIcon")
    keys.push("openSettings")
    return keys
  }
  readonly property string settingFocus: settingKeys.length === 0
    ? "" : settingKeys[Math.max(0, Math.min(settingKeys.length - 1, settingIndex))]
  readonly property bool headerHasCursor: cursorActive && focusSection === "header" && cloud.installed && headerIndex === 1
  readonly property bool pauseHasCursor: cursorActive && focusSection === "header" && pauseAvailable && headerIndex === 0
  readonly property bool installHasCursor: cursorActive && focusSection === "header" && cloud.statusKnown && !cloud.installed
  readonly property color foreground: bar ? bar.foreground : Commons.Color.foreground
  readonly property color urgent: bar ? bar.urgent : Commons.Color.urgent
  readonly property color dim: Qt.darker(foreground, 1.55)
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family
  readonly property color iconColor: cloud.active ? foreground : dim
  readonly property string toggleHint: cloud.active ? "Stop Nextcloud client" : "Start Nextcloud client"
  readonly property var viewOrder: ["notifications", "activities", "recent"]
  readonly property var visibleConflicts: cloud.conflicts.slice(0, 3)
  readonly property double quotaCapacityBytes: {
    if (!cloud.quotaKnown) return 0
    if (cloud.quotaTotalBytes > 0) return cloud.quotaTotalBytes
    if (cloud.quotaFreeBytes > 0) return cloud.quotaUsedBytes + cloud.quotaFreeBytes
    if (cloud.storageBudgetGb > 0) return cloud.storageBudgetGb * 1073741824.0
    return 0
  }
  readonly property real quotaFraction: quotaCapacityBytes > 0 ? Math.max(0, Math.min(1, cloud.quotaUsedBytes / quotaCapacityBytes)) : 0
  readonly property string quotaText: {
    if (!cloud.quotaKnown) return ""
    var used = Model.formatBytes(cloud.quotaUsedBytes)
    if (quotaCapacityBytes <= 0) return used + " used · unlimited"
    return used + " of " + Model.formatBytes(quotaCapacityBytes) + " (" + Math.round(quotaFraction * 100) + "%)"
  }

  function open() {
    root.controller.show()
    cloud.refresh()
    cloud.refreshQuota(false)
    // The storage lines above the tabs come from the file scan.
    cloud.refreshFiles(false, false)
    refreshView(root.activityView)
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
    cloud.refreshQuota(true)
    if (root.activityView === "activities") cloud.refreshActivities(true)
    else if (root.activityView === "notifications") cloud.refreshNotifications(true)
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
    return cloud.authenticated && cloud.active && !advancedOpen
  }

  function listCount() {
    if (activityView === "recent") return cloud.files.length
    if (activityView === "activities") return cloud.activities.length
    return cloud.notifications.length
  }

  function listIndex() {
    if (activityView === "recent") return fileIndex
    if (activityView === "activities") return activityIndex
    return notificationIndex
  }

  function setListIndex(value) {
    var index = Math.max(0, Math.min(listCount() - 1, value))
    if (activityView === "recent") fileIndex = index
    else if (activityView === "activities") activityIndex = index
    else notificationIndex = index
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

  function selectNotification(index) {
    cursorActive = true
    focusSection = "list"
    notificationIndex = Math.max(0, Math.min(cloud.notifications.length - 1, index))
    scrollCursorIntoView()
  }

  function selectConflict(index) {
    cursorActive = true
    focusSection = "conflicts"
    conflictIndex = Math.max(0, Math.min(visibleConflicts.length - 1, index))
  }

  onAdvancedOpenChanged: {
    panelFlick.contentY = 0
    settingIndex = 0
    if (cursorActive) ensureCursor()
  }

  function selectSetting(key) {
    if (!advancedOpen || key === "") return
    var index = settingKeys.indexOf(key)
    if (index === -1) return
    cursorActive = true
    focusSection = "settings"
    settingIndex = index
    scrollCursorIntoView()
  }

  function toggleSetting(name, fallback) {
    cloud.setClientSetting(name, cloud.clientSetting(name, fallback) ? "false" : "true")
  }

  function activateSetting() {
    var key = settingFocus
    if (key === "vfs") cloud.setVirtualFiles(!cloud.vfsEnabled)
    else if (key === "confirmExternalStorage") toggleSetting("confirmExternalStorage", true)
    else if (key === "useNewBigFolderSizeLimit") toggleSetting("useNewBigFolderSizeLimit", true)
    else if (key === "moveToTrash") toggleSetting("moveToTrash", false)
    else if (key === "promptDeleteAllFiles") toggleSetting("promptDeleteAllFiles", true)
    else if (key === "optionalServerNotifications") toggleSetting("optionalServerNotifications", true)
    else if (key === "trayIcon") cloud.setTrayIconHidden(hiddenTrayIds, !trayIconHidden)
    else if (key === "openSettings") { cloud.openSettings(); root.close() }
  }

  function adjustSetting(delta) {
    if (settingFocus !== "bigFolderLimit") return false
    var current = cloud.clientSetting("newBigFolderSizeLimit", 500)
    cloud.setClientSetting("newBigFolderSizeLimit", Math.max(0, current + delta * 50))
    return true
  }

  function selectAction(index) {
    cursorActive = true
    focusSection = "actions"
    actionIndex = index
  }

  function setHeaderCursor() {
    cursorActive = true
    focusSection = "header"
    if (!pauseAvailable) headerIndex = 1
    panelFlick.contentY = 0
  }

  function moveHeader(delta) {
    if (!pauseAvailable) { headerIndex = 1; return false }
    var next = headerIndex + delta
    if (next < 0 || next > 1) return false
    headerIndex = next
    return true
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
    // An empty list still owns the cursor while its tabs are on screen: left
    // and right switch views from here, so leaving would strand the user on
    // the empty tab with no way back.
    if (focusSection === "list" && !listVisible()) focusSection = "actions"
    if (focusSection === "conflicts" && cloud.conflicts.length === 0) focusSection = "actions"
    if (!pauseAvailable) headerIndex = 1
    if (focusSection === "settings" && !advancedOpen) focusSection = "actions"
    if (settingIndex >= settingKeys.length) settingIndex = Math.max(0, settingKeys.length - 1)
    if (focusSection === "actions" && !actionEnabled(actionIndex)) {
      var index = firstEnabledAction()
      if (index !== -1) actionIndex = index
    }
    if (fileIndex >= cloud.files.length) fileIndex = Math.max(0, cloud.files.length - 1)
    if (activityIndex >= cloud.activities.length) activityIndex = Math.max(0, cloud.activities.length - 1)
    if (notificationIndex >= cloud.notifications.length) notificationIndex = Math.max(0, cloud.notifications.length - 1)
    if (conflictIndex >= visibleConflicts.length) conflictIndex = Math.max(0, visibleConflicts.length - 1)
  }

  function moveCursor(dx, dy) {
    ensureCursor()
    if (dx !== 0) {
      if (focusSection === "actions") moveAction(dx)
      else if (focusSection === "header") { if (!moveHeader(dx)) switchView(dx) }
      else if (focusSection === "settings") adjustSetting(dx)
      else switchView(dx)
      return
    }
    if (dy === 0) return
    if (focusSection === "header") {
      if (dy > 0) {
        if (firstEnabledAction() !== -1) { focusSection = "actions"; actionIndex = firstEnabledAction() }
        else if (cloud.conflicts.length > 0) selectConflict(0)
        else if (listVisible()) { focusSection = "list"; setListIndex(0) }
      }
      return
    }
    if (focusSection === "actions") {
      if (dy < 0) setHeaderCursor()
      else if (dy > 0) {
        if (advancedOpen && settingKeys.length > 0) { focusSection = "settings"; settingIndex = 0; scrollCursorIntoView() }
        else if (cloud.conflicts.length > 0) selectConflict(0)
        else if (listVisible()) { focusSection = "list"; setListIndex(0) }
      }
      return
    }
    if (focusSection === "settings") {
      if (dy < 0 && settingIndex === 0) {
        if (firstEnabledAction() !== -1) { focusSection = "actions"; actionIndex = firstEnabledAction(); panelFlick.contentY = 0 }
        else setHeaderCursor()
      } else {
        settingIndex = Math.max(0, Math.min(settingKeys.length - 1, settingIndex + dy))
        scrollCursorIntoView()
      }
      return
    }
    if (focusSection === "conflicts") {
      if (dy < 0 && conflictIndex === 0) {
        if (firstEnabledAction() !== -1) { focusSection = "actions"; actionIndex = firstEnabledAction(); panelFlick.contentY = 0 }
        else setHeaderCursor()
      } else if (dy > 0 && conflictIndex >= visibleConflicts.length - 1) {
        if (listVisible()) { focusSection = "list"; setListIndex(0) }
      } else {
        selectConflict(conflictIndex + dy)
      }
      return
    }
    if (focusSection === "list") {
      if (dy < 0 && listIndex() === 0) {
        if (visibleConflicts.length > 0) selectConflict(visibleConflicts.length - 1)
        else if (firstEnabledAction() !== -1) { focusSection = "actions"; actionIndex = firstEnabledAction(); panelFlick.contentY = 0 }
        else setHeaderCursor()
      } else {
        setListIndex(listIndex() + dy)
      }
    }
  }

  function refreshView(view) {
    if (view === "recent") cloud.refreshFiles(false, false)
    else if (view === "activities") cloud.refreshActivities(false)
    else cloud.refreshNotifications(false)
  }

  function switchView(direction) {
    if (!listVisible()) return
    var index = Math.max(0, Math.min(viewOrder.length - 1, viewOrder.indexOf(activityView) + direction))
    var view = viewOrder[index]
    if (view === activityView) return
    activityView = view
    panelFlick.contentY = 0
    refreshView(view)
    if (cursorActive && focusSection === "list") setListIndex(0)
  }

  function activateCursor(byReturn) {
    ensureCursor()
    if (focusSection === "header") {
      if (!cloud.installed) {
        if (cloud.statusKnown) { cloud.installClient(); root.close() }
      } else if (headerIndex === 0 && pauseAvailable) {
        cloud.togglePaused()
      } else if (!cloud.busy) {
        cloud.toggleRunning()
      }
      return
    }
    if (focusSection === "actions") {
      if (actionEnabled(actionIndex)) actionRow.children[actionIndex].triggered()
      return
    }
    if (focusSection === "settings") {
      activateSetting()
      return
    }
    if (focusSection === "conflicts") {
      if (visibleConflicts.length > 0) cloud.openFile(visibleConflicts[conflictIndex])
      return
    }
    if (focusSection !== "list" || listCount() === 0) return
    if (activityView === "recent") {
      cloud.openFile(cloud.files[fileIndex])
      return
    }
    var row = activityView === "activities" ? activityRepeater.itemAt(activityIndex) : notificationRepeater.itemAt(notificationIndex)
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
    if (focusSection === "settings") {
      var key = settingFocus
      for (var i = 0; i < settingsColumn.children.length; i++) {
        var child = settingsColumn.children[i]
        if (child && child.focusKey === key && child.visible) { scrollItemIntoView(child); return }
      }
      return
    }
    if (focusSection !== "list") return
    var item = null
    if (activityView === "recent") item = fileRepeater.itemAt(fileIndex)
    else if (activityView === "activities") item = activityRepeater.itemAt(activityIndex)
    else item = notificationRepeater.itemAt(notificationIndex)
    if (item) scrollItemIntoView(item)
  }

  onOpenedChanged: if (opened) {
    cursorActive = false
    focusSection = "header"
    panelFlick.contentY = 0
    cloud.refresh()
    refreshView(root.activityView)
    Qt.callLater(function() { keyCatcher.forceActiveFocus() })
  }

  Service {
    id: cloud
    settings: root.settings
  }

  Connections {
    target: cloud
    function onAuthenticatedChanged() {
      if (cloud.authenticated && root.opened) cloud.refreshFiles(false, false)
    }
    function onRunningChanged() {
      if (cloud.running && root.opened && root.activityView !== "recent") root.refreshView(root.activityView)
      if (root.cursorActive) root.ensureCursor()
    }
    function onFilesChanged() {
      if (root.cursorActive) root.ensureCursor()
    }
    function onActivitiesChanged() {
      if (root.cursorActive) root.ensureCursor()
    }
    function onNotificationsChanged() {
      if (root.cursorActive) root.ensureCursor()
    }
    function onConflictsChanged() {
      if (root.cursorActive) root.ensureCursor()
    }
    function onBusyChanged() {
      if (cloud.busy) { root.refreshHold = true; refreshRelease.stop() }
      else refreshRelease.restart()
    }
  }

  Timer { id: refreshRelease; interval: 600; onTriggered: root.refreshHold = false }

  Timer {
    interval: 4000
    repeat: true
    running: root.opened && root.activityView === "recent" && cloud.files.length > 0
    triggeredOnStart: true
    onTriggered: cloud.pollFileStatuses()
  }

  IpcHandler {
    target: root.ipcTarget
    function open(): void { root.open() }
    function close(): void { root.close() }
    function show(): void { root.open() }
    function hide(): void { root.close() }
    function toggle(): void { root.toggle() }
    function refresh(): string { cloud.refresh(); return "ok" }
    function status(): string { return cloud.statusText }
    function pause(): string { cloud.setSyncPaused(true); return "ok" }
    function resume(): string { cloud.setSyncPaused(false); return "ok" }
    function advanced(state: string): string {
      root.advancedOpen = state !== "off"
      return root.advancedOpen ? "open" : "closed"
    }
    function view(name: string): string {
      if (root.viewOrder.indexOf(name) === -1) return "unknown view"
      root.activityView = name
      if (root.opened) root.refreshView(name)
      return "ok"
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
    contentHeight: panel.fittedContentHeight(staticColumn.implicitHeight + listColumn.implicitHeight + Style.space(12), Style.space(560))

    PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      onMoveRequested: function(dx, dy) {
        // Sections that own their horizontal movement handle dx themselves;
        // everywhere else left and right switch views.
        if (dx !== 0 && (!root.cursorActive || (root.focusSection !== "actions" && root.focusSection !== "header"))) { root.switchView(dx); return }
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
        else if (text === "a" || text === "A") root.advancedOpen = !root.advancedOpen
        else if (text === "D" && root.listVisible() && root.activityView === "notifications") cloud.dismissAllNotifications()
        else if ((text === "x" || text === "X") && root.cursorActive && root.focusSection === "list" && root.activityView === "notifications") {
          var row = notificationRepeater.itemAt(root.notificationIndex)
          if (row) row.dismiss()
        }
      }

      ColumnLayout {
        anchors.fill: parent
        spacing: Style.space(12)

        Column {
          id: staticColumn
          Layout.fillWidth: true
          spacing: Style.space(12)

          Item {
            id: header
            width: parent.width
            implicitHeight: hero.implicitHeight

            PanelHero {
              id: hero
              width: parent.width
              title: "Nextcloud"
              meta: cloud.active ? Model.plain(cloud.statusText) : "Client stopped"
              foreground: cloud.trouble ? root.urgent : root.foreground
              fontFamily: root.fontFamily
              iconOpacity: cloud.active ? 1.0 : 0.5
              iconComponent: Component {
                NextcloudIcon { iconSize: Style.font.display * 1.7; color: root.iconColor }
              }
              trailingControl: Component {
                Row {
                  visible: cloud.installed
                  spacing: Style.space(7)

                  PanelActionButton {
                    anchors.verticalCenter: parent.verticalCenter
                    visible: root.pauseAvailable
                    iconText: cloud.paused ? "󰐊" : "󰏤"
                    tooltipText: cloud.paused ? "Resume synchronization" : "Pause synchronization"
                    foreground: hero.foreground
                    fontFamily: root.fontFamily
                    hasCursor: root.pauseHasCursor
                    onHovered: function(on) { if (on) { root.setHeaderCursor(); root.headerIndex = 0 } }
                    onClicked: cloud.togglePaused()
                  }

                  Text {
                    anchors.verticalCenter: parent.verticalCenter
                    textFormat: Text.PlainText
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
                    onHovered: function(on) { if (on) { root.setHeaderCursor(); root.headerIndex = 1 } }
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
              textFormat: Text.PlainText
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
              textFormat: Text.PlainText
              text: "Installs the nextcloud-client package with the Omarchy package manager in a floating terminal, then starts the client."
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              wrapMode: Text.WordWrap
            }
          }

          Notice {
            visible: cloud.authBlocked
            message: Model.plain(cloud.authMessage)
          }

          Notice {
            visible: cloud.statusKnown && cloud.running && !cloud.authenticated
            tone: root.dim
            iconText: "󰋼"
            message: !cloud.accountConfigured
              ? "No Nextcloud account is set up yet. Open the client to sign in."
              : cloud.accountPath !== ""
                ? "The sync folder is missing: " + cloud.accountPath
                : "No sync folder is set up yet. Open the client to choose one."
          }

          Button {
            visible: cloud.statusKnown && cloud.running && !cloud.authenticated
            text: "Open Nextcloud"
            bordered: true
            foreground: root.foreground
            fontFamily: root.fontFamily
            onClicked: { cloud.openClient(); root.close() }
          }

          Notice {
            visible: cloud.diskLow
            message: "Only " + Model.formatBytes(cloud.diskFreeBytes) + " left on the sync disk. Pause syncing or free up space before more files arrive."
          }

          Notice {
            dismissKey: "autosync-mounts"
            visible: cloud.autoSyncNewMounts && (cloud.teamFolders > 0 || cloud.externalBytes > 0)
              && !cloud.vfsEnabled && !cloud.noticeDismissed("autosync-mounts")
            tone: root.dim
            iconText: "󰋼"
            message: cloud.bigFolderLimitMb > 0
              ? "New team folders and external storage download automatically; only folders above " + cloud.bigFolderLimitMb + " MB ask first."
              : "New team folders and external storage download automatically, with no size limit to stop them."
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

            QuickAction { index: 0; label: "Refresh"; iconText: "󰑐"; spinning: root.refreshHold; onTriggered: if (!cloud.busy) root.refreshVisible() }
            QuickAction { index: 1; label: "Folder"; iconText: "󰉋"; enabled: cloud.authenticated; onTriggered: cloud.openFolder() }
            QuickAction { index: 2; label: "Web"; iconText: "󰖟"; enabled: cloud.safeServerUrl !== ""; onTriggered: cloud.openServer() }
            QuickAction {
              index: 3
              label: "Advanced"
              iconText: "󰒓"
              enabled: cloud.authenticated
              current: root.advancedOpen
              indicator: root.advancedOpen ? "󰅃" : "󰅀"
              onTriggered: root.advancedOpen = !root.advancedOpen
            }
          }

          Column {
            visible: cloud.conflicts.length > 0
            width: parent.width
            spacing: Style.space(6)

            Text {
              textFormat: Text.PlainText
              text: "SYNC CONFLICTS (" + cloud.conflicts.length + ")"
              color: root.urgent
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              font.bold: true
              font.letterSpacing: 1.0
            }

            Repeater {
              id: conflictRepeater
              model: root.visibleConflicts
              ConflictRow { required property var modelData; required property int index; width: parent.width; file: modelData; rowIndex: index }
            }

            Text {
              visible: cloud.conflicts.length > root.visibleConflicts.length
              width: parent.width
              textFormat: Text.PlainText
              text: "+" + (cloud.conflicts.length - root.visibleConflicts.length) + " more conflicts in the folder"
              color: root.urgent
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: "Both versions were kept. Open a conflict to compare the copies and delete the one you don't want."
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              wrapMode: Text.WordWrap
            }
          }

          Column {
            visible: cloud.authenticated && cloud.active
            width: parent.width
            spacing: Style.spacing.labelGap

            InfoPair { label: "Personal files"; value: cloud.sizesKnown ? Model.formatBytes(cloud.usedBytes) : "Checking…" }
            InfoPair {
              visible: cloud.teamFolders > 0
              label: "Team folders"
              value: cloud.teamFolders + (cloud.teamFolders === 1 ? " folder \u00b7 " : " folders \u00b7 ") + (cloud.sizesKnown ? Model.formatBytes(cloud.teamBytes) : "Checking…")
            }
            InfoPair { visible: cloud.sharedBytes > 0; label: "Shared with you"; value: Model.formatBytes(cloud.sharedBytes) }
            InfoPair { visible: cloud.externalBytes > 0; label: "External storage"; value: Model.formatBytes(cloud.externalBytes) }
            InfoPair { visible: cloud.onlineOnlyFiles > 0; label: "On this device"; value: Model.formatBytes(cloud.localBytes) }
            InfoPair { visible: cloud.quotaKnown; label: "Server storage"; value: root.quotaText }

            Item {
              visible: cloud.quotaKnown && root.quotaCapacityBytes > 0
              width: parent.width
              height: Math.max(Style.space(4), Math.round(Style.spacing.controlHeight * 0.14))

              Rectangle {
                id: quotaTrack
                anchors.fill: parent
                radius: height / 2
                color: Style.selectedFillFor(root.foreground, Commons.Color.accent)
              }

              Rectangle {
                anchors.left: quotaTrack.left
                anchors.verticalCenter: quotaTrack.verticalCenter
                height: quotaTrack.height
                radius: quotaTrack.radius
                width: quotaTrack.width * root.quotaFraction
                color: root.quotaFraction >= 0.9 ? root.urgent : root.foreground

                Behavior on width {
                  NumberAnimation { duration: 160; easing.type: Easing.OutCubic }
                }
              }
            }
          }

          PanelSeparator { visible: cloud.authenticated && cloud.active; foreground: root.foreground }

          Row {
            id: activitySwitch
            visible: cloud.authenticated && cloud.active && !root.advancedOpen
            width: parent.width
            spacing: Style.spacing.md

            readonly property real cellWidth: (width - spacing * 2) / 3

            Button {
              width: activitySwitch.cellWidth
              text: "Notifications"
              selected: root.activityView === "notifications"
              bordered: true
              foreground: root.foreground
              fontFamily: root.fontFamily
              fontSize: Style.font.bodySmall
              verticalPadding: Style.spacing.controlPaddingY
              onClicked: {
                root.activityView = "notifications"
                cloud.refreshNotifications(false)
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
          }
        }

        Flickable {
          id: panelFlick
          Layout.fillWidth: true
          Layout.fillHeight: true
          contentWidth: width
          contentHeight: listColumn.implicitHeight
          clip: true
          boundsBehavior: Flickable.StopAtBounds
          flickableDirection: Flickable.VerticalFlick
          interactive: contentHeight > height
          ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

          Column {
            id: listColumn
            width: panelFlick.width
            spacing: Style.space(12)

            Column {
              id: settingsColumn
              visible: root.advancedOpen
              width: parent.width
              spacing: Style.spacing.labelGap

              InfoPair { label: "Account"; value: cloud.displayName || "Connected" }
              InfoPair { label: "Local folder"; value: cloud.accountPath }

              SettingRow {
                visible: cloud.vfsAvailable
                label: "On-demand files"
                focusKey: "vfs"
                checked: cloud.vfsEnabled
                hint: cloud.vfsEnabled
                  ? "Keep full copies again. Files that are online only will download."
                  : "Keep new files online; download them from Folio. Restarts the client."
                onToggled: cloud.setVirtualFiles(!cloud.vfsEnabled)
              }

              SettingRow {
                label: "Ask before new shared folders sync"
                focusKey: "confirmExternalStorage"
                checked: cloud.clientSetting("confirmExternalStorage", true)
                hint: "Confirm before new team folders and external storage download."
                onToggled: cloud.setClientSetting("confirmExternalStorage", !cloud.clientSetting("confirmExternalStorage", true) ? "true" : "false")
              }

              SettingRow {
                label: "Ask before large folders sync"
                focusKey: "useNewBigFolderSizeLimit"
                checked: cloud.clientSetting("useNewBigFolderSizeLimit", true)
                hint: "Confirm before downloading a newly discovered folder over the size limit."
                onToggled: cloud.setClientSetting("useNewBigFolderSizeLimit", !cloud.clientSetting("useNewBigFolderSizeLimit", true) ? "true" : "false")
              }

              Row {
                property string focusKey: "bigFolderLimit"
                visible: cloud.clientSetting("useNewBigFolderSizeLimit", true)
                width: parent.width
                spacing: Style.space(8)

                Text {
                  anchors.verticalCenter: parent.verticalCenter
                  textFormat: Text.PlainText
                  text: "Large folder limit"
                  color: root.foreground
                  opacity: 0.6
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.bodySmall
                }

                Item {
                  width: Math.max(0, parent.width - parent.children[0].implicitWidth - limitField.width - parent.spacing * 2)
                  height: 1
                }

                NumberField {
                  id: limitField
                  anchors.verticalCenter: parent.verticalCenter
                  hasCursor: root.cursorActive && root.focusSection === "settings" && root.settingFocus === "bigFolderLimit"
                  onHovered: function(on) { if (on) root.selectSetting("bigFolderLimit") }
                  value: cloud.clientSetting("newBigFolderSizeLimit", 500)
                  from: 0
                  to: 1000000
                  stepSize: 50
                  foreground: root.foreground
                  fontFamily: root.fontFamily
                  fontSize: Style.font.bodySmall
                  onModified: function(value) { cloud.setClientSetting("newBigFolderSizeLimit", value) }
                }
              }

              SettingRow {
                label: "Deleted files go to trash"
                focusKey: "moveToTrash"
                checked: cloud.clientSetting("moveToTrash", false)
                hint: "Move files deleted on the server to the local trash instead of removing them."
                onToggled: cloud.setClientSetting("moveToTrash", !cloud.clientSetting("moveToTrash", false) ? "true" : "false")
              }

              SettingRow {
                label: "Confirm mass deletions"
                focusKey: "promptDeleteAllFiles"
                checked: cloud.clientSetting("promptDeleteAllFiles", true)
                hint: "Ask before applying a sync that would delete all files."
                onToggled: cloud.setClientSetting("promptDeleteAllFiles", !cloud.clientSetting("promptDeleteAllFiles", true) ? "true" : "false")
              }

              SettingRow {
                label: "Server notifications"
                focusKey: "optionalServerNotifications"
                checked: cloud.clientSetting("optionalServerNotifications", true)
                hint: "Show notifications the Nextcloud server sends to this device."
                onToggled: cloud.setClientSetting("optionalServerNotifications", !cloud.clientSetting("optionalServerNotifications", true) ? "true" : "false")
              }

              SettingRow {
                visible: root.trayEntry !== null
                label: "Hide the client's tray icon"
                focusKey: "trayIcon"
                checked: root.trayIconHidden
                hint: "This widget already shows its status. The client keeps running."
                onToggled: cloud.setTrayIconHidden(root.hiddenTrayIds, !root.trayIconHidden)
              }

              Button {
                property string focusKey: "openSettings"
                width: parent.width
                hasCursor: root.cursorActive && root.focusSection === "settings" && root.settingFocus === "openSettings"
                onHovered: function(on) { if (on) root.selectSetting("openSettings") }
                text: "Open Nextcloud settings"
                iconText: "󰒓"
                bordered: true
                enabled: cloud.running
                foreground: root.foreground
                fontFamily: root.fontFamily
                fontSize: Style.font.bodySmall
                verticalPadding: Style.spacing.controlPaddingY
                onClicked: { cloud.openSettings(); root.close() }
              }
            }

            Column {
              visible: cloud.authenticated && cloud.active && root.activityView === "recent" && !root.advancedOpen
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
              visible: cloud.authenticated && cloud.active && root.activityView === "activities" && !root.advancedOpen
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

            Column {
              visible: cloud.authenticated && cloud.active && root.activityView === "notifications" && !root.advancedOpen
              width: parent.width
              spacing: Style.space(6)

              Text {
                visible: cloud.notificationError !== "" || cloud.notifications.length === 0
                width: parent.width
                text: cloud.notificationError !== ""
                  ? cloud.notificationError
                  : (cloud.notificationRefreshing ? "Loading Nextcloud notifications…" : "No pending notifications — all clear.")
                color: cloud.notificationError !== "" ? root.urgent : root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.body
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
              }

              Item {
                visible: cloud.notifications.length > 0
                width: parent.width
                implicitHeight: Math.max(notificationHeader.implicitHeight, dismissAllButton.implicitHeight)

                PanelSectionHeader {
                  id: notificationHeader
                  anchors.verticalCenter: parent.verticalCenter
                  text: "NOTIFICATIONS"
                  foreground: root.foreground
                  fontFamily: root.fontFamily
                }

                // The rows' own dismiss symbol, in line with theirs, plus a label.
                Row {
                  id: dismissAllButton
                  readonly property color tone: dismissAllArea.containsMouse ? root.urgent : root.foreground
                  visible: cloud.notifications.length > 1
                  opacity: cloud.busy ? 0.45 : 1.0
                  anchors.right: parent.right
                  anchors.rightMargin: Style.space(10) + Style.space(6)
                  anchors.verticalCenter: parent.verticalCenter
                  spacing: Style.space(8)

                  Text {
                    anchors.verticalCenter: parent.verticalCenter
                    textFormat: Text.PlainText
                    text: "Dismiss all"
                    color: dismissAllButton.tone
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.caption
                  }
                  Text {
                    anchors.verticalCenter: parent.verticalCenter
                    textFormat: Text.PlainText
                    text: "\u{F0156}"
                    color: dismissAllButton.tone
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.bodySmall
                  }
                }

                MouseArea {
                  id: dismissAllArea
                  anchors.fill: dismissAllButton
                  anchors.margins: -Style.space(6)
                  visible: dismissAllButton.visible
                  enabled: !cloud.busy
                  hoverEnabled: true
                  cursorShape: Qt.PointingHandCursor
                  onClicked: cloud.dismissAllNotifications()

                  PanelToolTip {
                    visible: dismissAllArea.containsMouse
                    text: "Dismiss every notification on the server (Shift+D)"
                    fontFamily: root.fontFamily
                  }
                }
              }

              Repeater {
                id: notificationRepeater
                model: cloud.notifications

                NotificationRow {
                  required property var modelData
                  required property int index
                  width: parent.width
                  notification: modelData
                  rowIndex: index
                }
              }
            }
          }
        }
      }
    }
  }

  component SettingRow: CursorSurface {
    id: settingRow
    property string label: ""
    property string hint: ""
    property bool checked: false
    property string focusKey: ""
    signal toggled()
    width: parent.width
    implicitHeight: settingContent.implicitHeight + Style.space(8)
    foreground: root.foreground
    hasCursor: root.cursorActive && root.focusSection === "settings" && root.settingFocus === focusKey

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onEntered: root.selectSetting(settingRow.focusKey)
      onClicked: settingRow.toggled()
    }

    Row {
      id: settingContent
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      anchors.leftMargin: Style.space(10)
      anchors.rightMargin: Style.space(10)
      spacing: Style.space(8)

      Text {
        id: settingLabel
        anchors.verticalCenter: parent.verticalCenter
        textFormat: Text.PlainText
        text: settingRow.label
        color: root.foreground
        opacity: 0.6
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        width: Math.min(implicitWidth, settingContent.width - settingToggle.width - settingContent.spacing)
        elide: Text.ElideRight
      }

      Item {
        width: Math.max(0, settingContent.width - settingLabel.width - settingToggle.width - settingContent.spacing * 2)
        height: 1
      }

      ToggleSwitch {
        id: settingToggle
        anchors.verticalCenter: parent.verticalCenter
        checked: settingRow.checked
        busy: cloud.busy
        trackHeight: Math.max(20, Math.round(Style.spacing.controlHeight * 0.5))
        foreground: root.foreground
        onToggled: settingRow.toggled()
        onHovered: function(on) { if (on) root.selectSetting(settingRow.focusKey) }

        PanelToolTip {
          visible: settingToggle.containsMouse && settingRow.hint !== ""
          text: settingRow.hint
          fontFamily: root.fontFamily
        }
      }
    }
  }

  component Notice: Row {
    id: notice
    property string iconText: "󰀦"
    property color tone: root.urgent
    property string message: ""
    property string dismissKey: ""
    width: parent.width
    spacing: Style.space(8)

    Text {
      anchors.verticalCenter: parent.verticalCenter
      textFormat: Text.PlainText
      text: notice.iconText
      color: notice.tone
      font.family: root.fontFamily
      font.pixelSize: Style.font.icon
    }

    Text {
      anchors.verticalCenter: parent.verticalCenter
      width: notice.width - Style.space(8) * 2 - Style.font.icon - (notice.dismissKey !== "" ? Style.space(26) : 0)
      text: notice.message
      color: notice.tone
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
      wrapMode: Text.WordWrap
      textFormat: Text.PlainText
    }

    PanelActionButton {
      anchors.verticalCenter: parent.verticalCenter
      visible: notice.dismissKey !== ""
      iconText: "󰅖"
      tooltipText: "Dismiss this notice"
      foreground: root.foreground
      fontFamily: root.fontFamily
      fontSize: Style.font.bodySmall
      onClicked: cloud.dismissNotice(notice.dismissKey)
    }
  }

  component QuickAction: CursorSurface {
    id: quickAction
    property string label: ""
    property string iconText: ""
    property int index: 0
    property bool spinning: false
    property string indicator: ""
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
        textFormat: Text.PlainText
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
      Row {
        anchors.horizontalCenter: parent.horizontalCenter
        spacing: Style.space(3)
        Text { textFormat: Text.PlainText; anchors.verticalCenter: parent.verticalCenter; text: quickAction.label; color: root.dim; font.family: root.fontFamily; font.pixelSize: Style.font.caption }
        Text {
          anchors.verticalCenter: parent.verticalCenter
          visible: quickAction.indicator !== ""
          textFormat: Text.PlainText
          text: quickAction.indicator
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
        }
      }
    }
  }

  component FileRow: CursorSurface {
    id: fileRow
    property var file: null
    property int rowIndex: 0
    readonly property string fileName: file ? String(file.name || "Untitled") : "Untitled"
    readonly property string syncState: file && file.syncStatus ? String(file.syncStatus) : ""
    readonly property bool syncingNow: syncState === "SYNC" || syncState === "NEW"
    readonly property bool syncFailed: syncState === "ERROR"
    hasCursor: root.cursorActive && root.focusSection === "list" && root.activityView === "recent" && root.fileIndex === rowIndex
    foreground: root.foreground
    implicitHeight: fileContent.implicitHeight + Style.spacing.rowPaddingX
    MouseArea { anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onEntered: root.selectFile(rowIndex); onClicked: cloud.openFile(file) }
    RowLayout {
      anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
      anchors.leftMargin: Style.space(10); anchors.rightMargin: Style.space(10); spacing: Style.space(8)
      Text {
        id: fileGlyph
        textFormat: Text.PlainText
        text: fileRow.syncingNow ? "󰑐" : fileRow.syncFailed ? "󰀦" : Model.fileGlyph(fileRow.fileName)
        color: fileRow.syncFailed ? root.urgent : fileRow.syncingNow ? Commons.Color.accent : root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.icon
        Layout.alignment: Qt.AlignVCenter

        NumberAnimation on rotation {
          running: fileRow.syncingNow && root.opened
          from: 0; to: 360
          duration: 2400
          loops: Animation.Infinite
        }

        Connections {
          target: fileRow
          function onSyncingNowChanged() { if (!fileRow.syncingNow) fileGlyph.rotation = 0 }
        }
      }
      ColumnLayout {
        id: fileContent
        Layout.fillWidth: true; spacing: Style.space(1)
        Text { Layout.fillWidth: true; text: fileName; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: Style.font.body; elide: Text.ElideRight }
        Text { Layout.fillWidth: true; text: Model.fileMeta(file); textFormat: Text.PlainText; color: root.dim; font.family: root.fontFamily; font.pixelSize: Style.font.caption; elide: Text.ElideRight }
      }
    }
  }

  component ConflictRow: CursorSurface {
    id: conflictRow
    property var file: null
    property int rowIndex: 0
    foreground: root.urgent
    hasCursor: root.cursorActive && root.focusSection === "conflicts" && root.conflictIndex === rowIndex
    implicitHeight: conflictContent.implicitHeight + Style.spacing.rowPaddingX

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onEntered: root.selectConflict(conflictRow.rowIndex)
      onClicked: cloud.openFile(conflictRow.file)
    }

    RowLayout {
      id: conflictContent
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      anchors.leftMargin: Style.space(10)
      anchors.rightMargin: Style.space(10)
      spacing: Style.space(8)

      Text {
        textFormat: Text.PlainText
        text: "󰀦"
        color: root.urgent
        font.family: root.fontFamily
        font.pixelSize: Style.font.icon
        Layout.alignment: Qt.AlignTop
      }

      ColumnLayout {
        Layout.fillWidth: true
        spacing: Style.space(1)

        Text {
          Layout.fillWidth: true
          text: conflictRow.file ? String(conflictRow.file.name || "Conflicted file") : ""
          color: root.foreground
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
          elide: Text.ElideMiddle
          textFormat: Text.PlainText
        }

        Text {
          Layout.fillWidth: true
          text: conflictRow.file ? String(conflictRow.file.folder || "/") : ""
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          elide: Text.ElideMiddle
          textFormat: Text.PlainText
        }
      }
    }
  }

  component NotificationRow: CursorSurface {
    id: notificationRow
    property var notification: null
    property int rowIndex: 0
    property bool expanded: false
    readonly property string safeLink: notification ? root.safeActivityLink(notification.link) : ""
    readonly property bool hasLink: safeLink !== ""
    readonly property string summary: {
      if (!notification) return ""
      var title = String(notification.title || "Nextcloud notification")
      var detail = String(notification.detail || "")
      return detail === "" ? title : title + "\n" + detail
    }
    foreground: root.foreground
    hasCursor: root.cursorActive && root.focusSection === "list" && root.activityView === "notifications" && root.notificationIndex === rowIndex
    implicitHeight: notificationContent.implicitHeight + Style.spacing.rowPaddingX

    function openLink() {
      if (safeLink !== "") Qt.openUrlExternally(safeLink)
    }

    function toggleExpanded() {
      expanded = !expanded
    }

    function dismiss() {
      if (notification) cloud.dismissNotification(notification.id)
    }

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: notificationRow.hasLink ? Qt.PointingHandCursor : Qt.ArrowCursor
      onEntered: root.selectNotification(notificationRow.rowIndex)
      onClicked: notificationRow.openLink()
    }

    RowLayout {
      id: notificationContent
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      anchors.leftMargin: Style.space(10)
      anchors.rightMargin: Style.space(10)
      spacing: Style.space(8)

      Text {
        textFormat: Text.PlainText
        text: "󰂚"
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.icon
        Layout.alignment: Qt.AlignTop
      }

      ColumnLayout {
        Layout.fillWidth: true
        spacing: Style.space(1)

        Text {
          Layout.fillWidth: true
          text: notificationRow.summary
          color: root.foreground
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
          wrapMode: Text.WordWrap
          textFormat: Text.PlainText
          maximumLineCount: notificationRow.expanded ? 100 : 2
          elide: notificationRow.expanded ? Text.ElideNone : Text.ElideRight
        }

        Text {
          Layout.fillWidth: true
          text: notification ? Model.relativeTime(notification.ts) + (notification.app ? " · " + Model.plain(notification.app) : "") : ""
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          textFormat: Text.PlainText
        }
      }

      Button {
        iconText: "󰅖"
        tooltipText: "Dismiss on the server"
        foreground: root.foreground
        fontFamily: root.fontFamily
        iconSize: Style.font.bodySmall
        horizontalPadding: Style.space(6)
        verticalPadding: Style.space(6)
        Layout.alignment: Qt.AlignVCenter
        onClicked: notificationRow.dismiss()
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
        textFormat: Text.PlainText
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
            textFormat: Text.PlainText
            text: activity ? Model.relativeTime(activity.ts) : ""
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }

          Text {
            id: expandLabel
            visible: activityRow.expanded || activitySummary.truncated
            textFormat: Text.PlainText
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
    Text { textFormat: Text.PlainText; text: parent.label; color: root.foreground; opacity: 0.6; font.family: root.fontFamily; font.pixelSize: Style.font.bodySmall }
    Item { width: Math.max(0, parent.width - parent.children[0].implicitWidth - parent.children[2].implicitWidth - parent.spacing * 2); height: 1 }
    Text { text: parent.value; textFormat: Text.PlainText; color: root.foreground; font.family: root.fontFamily; font.pixelSize: Style.font.bodySmall; elide: Text.ElideMiddle; width: Math.min(implicitWidth, parent.width * 0.65) }
  }
}
