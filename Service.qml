import QtQuick
import Quickshell
import "Model.js" as Model

Item {
  id: root
  property var settings: ({})
  property bool statusKnown: false
  property bool installed: false
  property bool running: false
  property bool authenticated: false
  property bool accountConfigured: false
  property bool pausable: false
  property bool syncing: false
  property bool syncError: false
  property bool connectionLost: false
  property bool synced: false
  // The state NextcloudIcon marks.
  readonly property string iconMode: !active ? "" : trouble ? "alert" : paused ? "paused" : syncing ? "syncing"
    : conflicts.length > 0 ? "alert" : synced ? "synced" : ""
  property int _lostChecks: 0
  property bool authBlocked: false
  // Anything that keeps files from syncing until it is resolved. A client that
  // is stopped or paused on purpose is not trouble.
  readonly property bool trouble: active && (syncError || connectionLost || authBlocked || (accountConfigured && !authenticated))
  property string authMessage: ""
  property string vfsMode: "off"
  property bool autoSyncNewMounts: false
  property int bigFolderLimitMb: 0
  property double diskFreeBytes: 0
  property bool vfsAvailable: false
  property var dismissedNotices: []
  property var clientSettings: ({})
  readonly property bool vfsEnabled: vfsMode !== "" && vfsMode !== "off"
  // Warn while the disk still has room to recover, not once it is already full.
  readonly property bool diskLow: diskFreeBytes > 0 && diskFreeBytes < 5368709120
  property int _desired: -1
  property bool refreshing: false
  property bool activityRefreshing: false
  property double activitiesFetchedAt: 0
  property bool notificationRefreshing: false
  property double notificationsFetchedAt: 0
  property double quotaFetchedAt: 0
  property bool fileRefreshing: false
  property double filesFetchedAt: 0
  property bool paused: false
  property var conflicts: []
  property var notifications: []
  property string notificationError: ""
  property double quotaUsedBytes: 0
  property double quotaTotalBytes: 0
  property double quotaFreeBytes: 0
  property double quotaRelative: 0
  property bool quotaKnown: false
  property string statusText: "Checking…"
  property string accountPath: ""
  property string serverUrl: ""
  property string displayName: ""
  property double usedBytes: 0
  property double localBytes: 0
  property int onlineOnlyFiles: 0
  // False until the server has told how large the online-only files are.
  property bool sizesKnown: true
  property double teamBytes: 0
  property double externalBytes: 0
  property double sharedBytes: 0
  property int teamFolders: 0
  property var files: []
  property var activities: []
  property string activityError: ""
  property string actionStatus: ""
  property string lastError: ""
  // What the client calls its own icon in the system tray.
  readonly property string trayId: "Nextcloud"
  readonly property string helperPath: Model.filePath(Qt.resolvedUrl("status.py"))
  readonly property bool active: _desired === -1 ? running : _desired === 1
  readonly property bool busy: statusProcess.running || activityProcess.running || notificationProcess.running || fileProcess.running || controlProcess.running || opProcess.running || quotaProcess.running
  readonly property int refreshIntervalSec: intSetting("refreshIntervalSec", 30, 10, 3600)
  readonly property bool notificationsEnabled: setting("notificationsEnabled", true) === true
  readonly property bool folioMenu: setting("folioMenu", true) === true
  readonly property int storageBudgetGb: intSetting("storageBudgetGb", 0, 0, 1000000)
  readonly property string safeServerUrl: safeHttpUrl(serverUrl)

  function setting(name, fallback) {
    var value = settings ? settings[name] : undefined
    return value === undefined || value === null ? fallback : value
  }

  function intSetting(name, fallback, min, max) {
    var value = parseInt(String(setting(name, fallback)), 10)
    if (!isFinite(value)) value = fallback
    return Math.max(min, Math.min(max, value))
  }

  function safeHttpUrl(value) {
    var text = String(value || "")
    if (/[\u0000-\u001f\u007f]/.test(text)) return ""
    var match = text.match(/^(https?):\/\/([^\/?#]+)(?:[\/?#]|$)/i)
    return match && match[2].indexOf("@") === -1 ? text : ""
  }

  // Settings arrive just after start-up, so wait for them to settle: a menu
  // that is switched off must not appear for a moment first.
  onFolioMenuChanged: folioTimer.restart()
  onAccountPathChanged: folioTimer.restart()

  function refresh() {
    if (statusProcess.running || helperPath === "") return
    refreshing = true
    statusProcess.start(["/usr/bin/python3", "-I", helperPath, "20"])
  }

  function refreshActivities(force) {
    if (activityProcess.running || helperPath === "" || !running) return
    if (!force && activitiesFetchedAt > 0 && Date.now() - activitiesFetchedAt < 300000) return
    activityRefreshing = true
    activityError = ""
    activityProcess.start(["/usr/bin/python3", "-I", helperPath, "20", "--activities"])
  }

  function refreshNotifications(force) {
    if (notificationProcess.running || helperPath === "" || !running) return
    if (!force && notificationsFetchedAt > 0 && Date.now() - notificationsFetchedAt < 300000) return
    notificationRefreshing = true
    notificationError = ""
    notificationProcess.start(["/usr/bin/python3", "-I", helperPath, "40", "--notifications"])
  }

  function refreshQuota(force) {
    if (quotaProcess.running || helperPath === "" || !running) return
    if (!force && quotaFetchedAt > 0 && Date.now() - quotaFetchedAt < 300000) return
    quotaProcess.start(["/usr/bin/python3", "-I", helperPath, "--quota"])
  }

  function dismissNotification(id) {
    var numeric = parseInt(String(id), 10)
    if (!isFinite(numeric) || numeric <= 0 || opProcess.running || helperPath === "") return
    opProcess.onDone = function() { refreshNotifications(true) }
    opProcess.start(["/usr/bin/python3", "-I", helperPath, "--dismiss-notification", String(numeric)])
  }

  function dismissAllNotifications() {
    if (notifications.length === 0 || opProcess.running || helperPath === "") return
    actionStatus = "Dismissing all notifications…"
    opProcess.onDone = function() { actionStatus = ""; refreshNotifications(true) }
    opProcess.start(["/usr/bin/python3", "-I", helperPath, "--dismiss-all-notifications"])
  }

  function setSyncPaused(value) {
    if (opProcess.running || helperPath === "" || !running) return
    opProcess.onDone = function() { delayedRefresh.restart() }
    opProcess.start(["/usr/bin/python3", "-I", helperPath, value ? "--pause" : "--resume"])
  }

  function noticeDismissed(key) {
    return dismissedNotices.indexOf(key) !== -1
  }

  function dismissNotice(key) {
    if (opProcess.running || helperPath === "") return
    opProcess.onDone = function() { refresh() }
    opProcess.start(["/usr/bin/python3", "-I", helperPath, "--dismiss-notice", String(key)])
  }

  function clientSetting(name, fallback) {
    var value = clientSettings ? clientSettings[name] : undefined
    return value === undefined || value === null ? fallback : value
  }

  function setClientSetting(name, value) {
    if (opProcess.running || helperPath === "") return
    opProcess.onDone = function() { refresh() }
    opProcess.start(["/usr/bin/python3", "-I", helperPath, "--set", String(name), String(value)])
  }

  // The tray's hidden list belongs to Omarchy, so its own command changes it.
  // Every other icon in the list stays as it is.
  function setTrayIconHidden(hiddenIds, hide) {
    if (opProcess.running) return
    var next = Model.withItem(hiddenIds, trayId, hide)
    opProcess.onDone = null
    opProcess.start(["/usr/bin/omarchy", "bar", "set", "omarchy.tray", "hidden", JSON.stringify(next), "--json"])
  }

  function setVirtualFiles(enabled) {
    if (opProcess.running || helperPath === "" || !installed) return
    actionStatus = enabled ? "Switching to on-demand files…" : "Downloading all files…"
    opProcess.onDone = function() { actionStatus = ""; delayedRefresh.restart() }
    opProcess.start(["/usr/bin/python3", "-I", helperPath, "--vfs", enabled ? "on" : "off"])
  }

  function togglePaused() {
    setSyncPaused(!paused)
  }

  function pollFileStatuses() {
    if (fileStatusProcess.running || helperPath === "" || files.length === 0) return
    var command = ["/usr/bin/python3", "-I", helperPath, "--file-status"]
    for (var i = 0; i < files.length; i++) command.push(String(files[i].path))
    fileStatusProcess.start(command)
  }

  function applyFileStatuses(raw) {
    var parsed = Model.parseStatus(raw)
    if (!parsed.ok || !parsed.statuses || typeof parsed.statuses !== "object") return
    var changed = false
    var updated = files.map(function(row) {
      var status = parsed.statuses[row.path]
      if (status === undefined || status === row.syncStatus) return row
      changed = true
      var copy = {}
      for (var key in row) copy[key] = row[key]
      copy.syncStatus = status
      return copy
    })
    if (changed) files = updated
  }

  function refreshFiles(force, notify) {
    if (fileProcess.running || helperPath === "" || !authenticated) return
    if (!force && filesFetchedAt > 0 && Date.now() - filesFetchedAt < 300000) return
    fileRefreshing = true
    fileProcess.start(["/usr/bin/python3", "-I", helperPath, "20", "--files"].concat(notify ? ["--notify"] : []))
  }

  function applyStatus(raw) {
    var parsed = Model.parseStatus(raw)
    if (!parsed.ok) { lastError = parsed.lastError || "Could not read Nextcloud status"; return }
    statusKnown = true
    installed = parsed.installed === true
    running = parsed.running === true
    if (_desired !== -1 && running === (_desired === 1)) {
      _desired = -1
      actionStatus = ""
      settleTimer.ticks = 0
      settleTimer.stop()
    }
    authenticated = parsed.authenticated === true
    accountConfigured = parsed.accountConfigured === true
    pausable = parsed.pausable === true
    syncing = parsed.syncing === true
    syncError = parsed.syncError === true
    synced = parsed.synced === true
    // The client is briefly offline while it starts or the network changes, so
    // only a second failed check in a row counts.
    _lostChecks = parsed.connectionLost === true ? _lostChecks + 1 : 0
    connectionLost = _lostChecks >= 2
    if (_lostChecks === 1) recheckTimer.restart()
    authBlocked = parsed.authBlocked === true
    authMessage = String(parsed.authMessage || "")
    vfsMode = String(parsed.vfsMode || "off")
    autoSyncNewMounts = parsed.autoSyncNewMounts === true
    bigFolderLimitMb = Number(parsed.bigFolderLimitMb || 0)
    diskFreeBytes = Number(parsed.diskFreeBytes || 0)
    vfsAvailable = parsed.vfsAvailable === true
    dismissedNotices = parsed.dismissedNotices || []
    clientSettings = parsed.clientSettings || ({})
    paused = parsed.paused === true
    statusText = String(parsed.statusText || "Unavailable")
    accountPath = String(parsed.accountPath || "")
    serverUrl = String(parsed.serverUrl || "")
    displayName = String(parsed.displayName || "")
    lastError = ""
  }

  function applyFiles(raw) {
    var parsed = Model.parseStatus(raw)
    if (!parsed.ok) { lastError = parsed.lastError || "Could not scan Nextcloud files"; return }
    usedBytes = Number(parsed.usedBytes || 0)
    localBytes = Number(parsed.localBytes || 0)
    onlineOnlyFiles = Number(parsed.onlineOnlyFiles || 0)
    sizesKnown = parsed.sizesKnown !== false
    teamBytes = Number(parsed.teamBytes || 0)
    externalBytes = Number(parsed.externalBytes || 0)
    sharedBytes = Number(parsed.sharedBytes || 0)
    teamFolders = Number(parsed.teamFolders || 0)
    files = parsed.files || []
    conflicts = parsed.conflicts || []
    filesFetchedAt = Date.now()
  }

  function applyQuota(parsed) {
    var quota = parsed ? parsed.quota : null
    if (!quota || typeof quota !== "object") return
    quotaUsedBytes = Number(quota.usedBytes || 0)
    quotaTotalBytes = Number(quota.totalBytes || 0)
    quotaFreeBytes = Number(quota.freeBytes || 0)
    quotaRelative = Number(quota.relative || 0)
    quotaKnown = true
  }

  function applyActivities(raw) {
    var parsed = Model.parseStatus(raw)
    if (!parsed.ok) { activityError = parsed.lastError || "Could not read Nextcloud activities"; return }
    activities = parsed.activities || []
    activityError = String(parsed.activityError || "")
    if (activityError === "") activitiesFetchedAt = Date.now()
    applyQuota(parsed)
  }

  function applyNotifications(raw) {
    var parsed = Model.parseStatus(raw)
    if (!parsed.ok) { notificationError = parsed.lastError || "Could not read Nextcloud notifications"; return }
    notifications = parsed.notifications || []
    notificationError = String(parsed.notificationError || "")
    if (notificationError === "") {
      notificationsFetchedAt = Date.now()
      // The same request brought the sizes.
      if (!sizesKnown) refreshFiles(true, false)
    }
    applyQuota(parsed)
  }

  function openFolder() {
    if (accountPath) Quickshell.execDetached(["uwsm-app", "--", "xdg-open", accountPath])
  }

  function installClient() {
    if (installed) return
    Quickshell.execDetached(["omarchy-install-and-launch", "Nextcloud", "nextcloud-client", "com.nextcloud.desktopclient.nextcloud"])
    delayedRefresh.restart()
  }

  function openClient() {
    Quickshell.execDetached(running ? ["nextcloud"] : ["uwsm-app", "--", "nextcloud"])
    delayedRefresh.restart()
  }

  function openActivities() {
    if (running) Quickshell.execDetached(["nextcloud"])
    else startClient()
    delayedRefresh.restart()
  }

  function openSettings() {
    if (running && helperPath) Quickshell.execDetached(["/usr/bin/python3", "-I", helperPath, "--settings"])
  }

  function startClient() {
    if (!installed || _desired === 1) return
    _desired = 1
    actionStatus = "Starting Nextcloud…"
    lastError = ""
    Quickshell.execDetached(["uwsm-app", "--", "nextcloud", "--background"])
    settleTimer.ticks = 0
    settleTimer.restart()
    delayedRefresh.restart()
  }

  function stopClient() {
    runControl(["nextcloud", "--quit"], 0)
  }

  function toggleRunning() {
    if (active) stopClient()
    else startClient()
  }

  function runControl(command, desired) {
    if (!installed || controlProcess.running) return
    _desired = desired
    actionStatus = desired === 1 ? "Starting Nextcloud…" : "Stopping Nextcloud…"
    lastError = ""
    controlProcess.start(command)
  }

  function openServer() {
    if (safeServerUrl !== "") Qt.openUrlExternally(safeServerUrl)
  }

  function openFile(file) {
    if (!file || !file.path) return
    Quickshell.execDetached(["/usr/bin/python3", "-I", helperPath, "--reveal", String(file.path)])
  }

  Timer { interval: root.refreshIntervalSec * 1000; repeat: true; running: true; triggeredOnStart: true; onTriggered: root.refresh() }
  Timer { interval: 300000; repeat: true; running: root.notificationsEnabled; triggeredOnStart: true; onTriggered: root.refreshFiles(false, true) }
  Timer {
    id: folioTimer
    interval: 3000
    running: true
    onTriggered: {
      if (folioProcess.running) restart()
      else folioProcess.start(["/usr/bin/python3", "-I", root.helperPath, "--folio", root.folioMenu ? "on" : "off"])
    }
  }
  Timer { id: recheckTimer; interval: 8000; repeat: false; onTriggered: root.refresh() }
  Timer { id: delayedRefresh; interval: 1500; repeat: false; onTriggered: root.refresh() }
  Timer {
    id: settleTimer
    property int ticks: 0
    interval: 1000
    repeat: true
    running: false
    onTriggered: {
      ticks += 1
      root.refresh()
      if (ticks >= 8) {
        ticks = 0
        running = false
        root._desired = -1
        root.actionStatus = ""
      }
    }
  }

  HelperProcess {
    id: statusProcess
    onFinished: function(ok, output, error) {
      root.refreshing = false
      if (ok) root.applyStatus(output)
      else root.lastError = error || "Could not read Nextcloud status"
    }
  }

  HelperProcess {
    id: activityProcess
    onFinished: function(ok, output, error) {
      root.activityRefreshing = false
      if (ok) root.applyActivities(output)
      else root.activityError = error || "Could not read Nextcloud activities"
    }
  }

  HelperProcess {
    id: quotaProcess
    onFinished: function(ok, output) {
      if (!ok) return
      var parsed = Model.parseStatus(output)
      if (!parsed.ok) return
      root.applyQuota(parsed)
      if (parsed.quota) root.quotaFetchedAt = Date.now()
    }
  }

  HelperProcess {
    id: notificationProcess
    onFinished: function(ok, output, error) {
      root.notificationRefreshing = false
      if (ok) root.applyNotifications(output)
      else root.notificationError = error || "Could not read Nextcloud notifications"
    }
  }

  HelperProcess {
    id: opProcess
    property var onDone: null
    onFinished: function(ok, output, error) {
      var callback = onDone
      onDone = null
      if (!ok) {
        root.actionStatus = ""
        root.lastError = error || "Nextcloud command failed"
      } else if (callback) callback()
    }
  }

  HelperProcess {
    id: folioProcess
    onFinished: function(ok, output, error) { if (!ok) console.warn("Nextcloud: " + (error || "Could not update the Folio menu")) }
  }

  HelperProcess {
    id: fileStatusProcess
    onFinished: function(ok, output) { if (ok) root.applyFileStatuses(output) }
  }

  HelperProcess {
    id: fileProcess
    // Walks the whole sync folder, which takes a while on a large account.
    timeoutSec: 300
    onFinished: function(ok, output, error) {
      root.fileRefreshing = false
      if (ok) root.applyFiles(output)
      else root.lastError = error || "Could not scan Nextcloud files"
    }
  }

  HelperProcess {
    id: controlProcess
    onFinished: function(ok, output, error) {
      if (!ok) {
        root._desired = -1
        root.lastError = error || "Nextcloud command failed"
        root.actionStatus = ""
      } else {
        settleTimer.ticks = 0
        settleTimer.restart()
        delayedRefresh.restart()
      }
    }
  }
}
