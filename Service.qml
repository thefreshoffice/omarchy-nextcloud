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
  property int _desired: -1
  property bool refreshing: false
  property bool activityRefreshing: false
  property double activitiesFetchedAt: 0
  property bool fileRefreshing: false
  property double filesFetchedAt: 0
  property string statusText: "Checking…"
  property string accountPath: ""
  property string serverUrl: ""
  property string displayName: ""
  property double usedBytes: 0
  property var files: []
  property var activities: []
  property string activityError: ""
  property string actionStatus: ""
  property string lastError: ""
  readonly property string helperPath: Model.filePath(Qt.resolvedUrl("status.py"))
  readonly property bool active: _desired === -1 ? running : _desired === 1
  readonly property bool busy: statusProcess.running || activityProcess.running || fileProcess.running || controlProcess.running
  readonly property int refreshIntervalSec: intSetting("refreshIntervalSec", 30, 10, 3600)
  readonly property bool notificationsEnabled: setting("notificationsEnabled", true) === true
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
    files = parsed.files || []
    filesFetchedAt = Date.now()
  }

  function applyActivities(raw) {
    var parsed = Model.parseStatus(raw)
    if (!parsed.ok) { activityError = parsed.lastError || "Could not read Nextcloud activities"; return }
    activities = parsed.activities || []
    activityError = String(parsed.activityError || "")
    if (activityError === "") activitiesFetchedAt = Date.now()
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
