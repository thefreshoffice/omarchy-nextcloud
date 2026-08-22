import QtQuick
import Quickshell
import Quickshell.Io
import "Model.js" as Model

Item {
  id: root
  property var settings: ({})
  property bool statusKnown: false
  property bool installed: false
  property bool running: false
  property bool authenticated: false
  property bool syncing: false
  property bool syncError: false
  property bool authBlocked: false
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
  property double teamBytes: 0
  property double externalBytes: 0
  property int teamFolders: 0
  property var files: []
  property var activities: []
  property string activityError: ""
  property string actionStatus: ""
  property string lastError: ""
  readonly property string helperPath: Model.filePath(Qt.resolvedUrl("status.py"))
  readonly property bool active: _desired === -1 ? running : _desired === 1
  readonly property bool busy: statusProcess.running || activityProcess.running || notificationProcess.running || fileProcess.running || controlProcess.running || opProcess.running || quotaProcess.running
  readonly property int refreshIntervalSec: intSetting("refreshIntervalSec", 30, 10, 3600)
  readonly property bool notificationsEnabled: setting("notificationsEnabled", true) === true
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

  function refresh() {
    if (statusProcess.running || helperPath === "") return
    refreshing = true
    statusProcess.command = ["python3", helperPath, "20"]
    statusProcess.running = true
  }

  function refreshActivities(force) {
    if (activityProcess.running || helperPath === "" || !running) return
    if (!force && activitiesFetchedAt > 0 && Date.now() - activitiesFetchedAt < 300000) return
    activityRefreshing = true
    activityError = ""
    activityProcess.command = ["python3", helperPath, "20", "--activities"]
    activityProcess.running = true
  }

  function refreshNotifications(force) {
    if (notificationProcess.running || helperPath === "" || !running) return
    if (!force && notificationsFetchedAt > 0 && Date.now() - notificationsFetchedAt < 300000) return
    notificationRefreshing = true
    notificationError = ""
    notificationProcess.command = ["python3", helperPath, "40", "--notifications"]
    notificationProcess.running = true
  }

  function refreshQuota(force) {
    if (quotaProcess.running || helperPath === "" || !running) return
    if (!force && quotaFetchedAt > 0 && Date.now() - quotaFetchedAt < 300000) return
    quotaProcess.command = ["python3", helperPath, "--quota"]
    quotaProcess.running = true
  }

  function dismissNotification(id) {
    var numeric = parseInt(String(id), 10)
    if (!isFinite(numeric) || numeric <= 0 || opProcess.running || helperPath === "") return
    opProcess.onDone = function() { refreshNotifications(true) }
    opProcess.command = ["python3", helperPath, "--dismiss-notification", String(numeric)]
    opProcess.running = true
  }

  function setSyncPaused(value) {
    if (opProcess.running || helperPath === "" || !running) return
    opProcess.onDone = function() { delayedRefresh.restart() }
    opProcess.command = ["python3", helperPath, value ? "--pause" : "--resume"]
    opProcess.running = true
  }

  function noticeDismissed(key) {
    return dismissedNotices.indexOf(key) !== -1
  }

  function dismissNotice(key) {
    if (opProcess.running || helperPath === "") return
    opProcess.onDone = function() { refresh() }
    opProcess.command = ["python3", helperPath, "--dismiss-notice", String(key)]
    opProcess.running = true
  }

  function clientSetting(name, fallback) {
    var value = clientSettings ? clientSettings[name] : undefined
    return value === undefined || value === null ? fallback : value
  }

  function setClientSetting(name, value) {
    if (opProcess.running || helperPath === "") return
    opProcess.onDone = function() { refresh() }
    opProcess.command = ["python3", helperPath, "--set", String(name), String(value)]
    opProcess.running = true
  }

  function setVirtualFiles(enabled) {
    if (opProcess.running || helperPath === "" || !installed) return
    actionStatus = enabled ? "Switching to on-demand files…" : "Downloading all files…"
    opProcess.onDone = function() { actionStatus = ""; delayedRefresh.restart() }
    opProcess.command = ["python3", helperPath, "--vfs", enabled ? "on" : "off"]
    opProcess.running = true
  }

  function togglePaused() {
    setSyncPaused(!paused)
  }

  function pollFileStatuses() {
    if (fileStatusProcess.running || helperPath === "" || files.length === 0) return
    var command = ["python3", helperPath, "--file-status"]
    for (var i = 0; i < files.length; i++) command.push(String(files[i].path))
    fileStatusProcess.command = command
    fileStatusProcess.running = true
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
    fileProcess.command = ["python3", helperPath, "20", "--files"]
    if (notify) fileProcess.command.push("--notify")
    fileProcess.running = true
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
    syncing = parsed.syncing === true
    syncError = parsed.syncError === true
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
    teamBytes = Number(parsed.teamBytes || 0)
    externalBytes = Number(parsed.externalBytes || 0)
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
    if (notificationError === "") notificationsFetchedAt = Date.now()
    applyQuota(parsed)
  }

  function openFolder() {
    if (accountPath) Quickshell.execDetached(["uwsm-app", "--", "nautilus", accountPath])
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
    if (running && helperPath) Quickshell.execDetached(["python3", helperPath, "--settings"])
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
    controlProcess.command = command
    controlProcess.running = true
  }

  function openServer() {
    if (safeServerUrl !== "") Qt.openUrlExternally(safeServerUrl)
  }

  function openFile(file) {
    if (!file || !file.path) return
    Quickshell.execDetached(["uwsm-app", "--", "nautilus", "--select", fileUri(String(file.path))])
  }

  function fileUri(path) {
    var parts = String(path || "").split("/")
    for (var i = 0; i < parts.length; i++) parts[i] = encodeURIComponent(parts[i])
    return "file://" + parts.join("/")
  }

  Timer { interval: root.refreshIntervalSec * 1000; repeat: true; running: true; triggeredOnStart: true; onTriggered: root.refresh() }
  Timer { interval: 300000; repeat: true; running: root.notificationsEnabled; triggeredOnStart: true; onTriggered: root.refreshFiles(false, true) }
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

  Process {
    id: statusProcess
    running: false
    command: []
    stdout: StdioCollector { id: statusOut; waitForEnd: true }
    stderr: StdioCollector { id: statusErr; waitForEnd: true }
    onExited: function(exitCode) {
      root.refreshing = false
      if (exitCode === 0) root.applyStatus(statusOut.text)
      else root.lastError = String(statusErr.text || statusOut.text || "Could not read Nextcloud status").trim()
    }
  }

  Process {
    id: activityProcess
    running: false
    command: []
    stdout: StdioCollector { id: activityOut; waitForEnd: true }
    stderr: StdioCollector { id: activityErr; waitForEnd: true }
    onExited: function(exitCode) {
      root.activityRefreshing = false
      if (exitCode === 0) root.applyActivities(activityOut.text)
      else root.activityError = String(activityErr.text || activityOut.text || "Could not read Nextcloud activities").trim()
    }
  }

  Process {
    id: quotaProcess
    running: false
    command: []
    stdout: StdioCollector { id: quotaOut; waitForEnd: true }
    stderr: StdioCollector { waitForEnd: true }
    onExited: function(exitCode) {
      if (exitCode !== 0) return
      var parsed = Model.parseStatus(quotaOut.text)
      if (!parsed.ok) return
      root.applyQuota(parsed)
      if (parsed.quota) root.quotaFetchedAt = Date.now()
    }
  }

  Process {
    id: notificationProcess
    running: false
    command: []
    stdout: StdioCollector { id: notificationOut; waitForEnd: true }
    stderr: StdioCollector { id: notificationErr; waitForEnd: true }
    onExited: function(exitCode) {
      root.notificationRefreshing = false
      if (exitCode === 0) root.applyNotifications(notificationOut.text)
      else root.notificationError = String(notificationErr.text || notificationOut.text || "Could not read Nextcloud notifications").trim()
    }
  }

  Process {
    id: opProcess
    property var onDone: null
    running: false
    command: []
    stdout: StdioCollector { id: opOut; waitForEnd: true }
    stderr: StdioCollector { id: opErr; waitForEnd: true }
    onExited: function(exitCode) {
      var callback = onDone
      onDone = null
      if (exitCode === 0) {
        if (callback) callback()
      } else {
        root.lastError = String(opErr.text || opOut.text || "Nextcloud command failed").trim()
      }
    }
  }

  Process {
    id: fileStatusProcess
    running: false
    command: []
    stdout: StdioCollector { id: fileStatusOut; waitForEnd: true }
    stderr: StdioCollector { waitForEnd: true }
    onExited: function(exitCode) {
      if (exitCode === 0) root.applyFileStatuses(fileStatusOut.text)
    }
  }

  Process {
    id: fileProcess
    running: false
    command: []
    stdout: StdioCollector { id: fileOut; waitForEnd: true }
    stderr: StdioCollector { id: fileErr; waitForEnd: true }
    onExited: function(exitCode) {
      root.fileRefreshing = false
      if (exitCode === 0) root.applyFiles(fileOut.text)
      else root.lastError = String(fileErr.text || fileOut.text || "Could not scan Nextcloud files").trim()
    }
  }

  Process {
    id: controlProcess
    running: false
    command: []
    stdout: StdioCollector { id: controlOut; waitForEnd: true }
    stderr: StdioCollector { id: controlErr; waitForEnd: true }
    onExited: function(exitCode) {
      if (exitCode !== 0) {
        root._desired = -1
        root.lastError = String(controlErr.text || controlOut.text || "Nextcloud command failed").trim()
        root.actionStatus = ""
      } else {
        settleTimer.ticks = 0
        settleTimer.restart()
        delayedRefresh.restart()
      }
    }
  }
}
