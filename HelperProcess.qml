import QtQuick
import Quickshell.Io

// Runs one bundled helper command at a time. Output and run time are capped,
// so a misbehaving command cannot grow or stall the shared shell process.
// The helper prints ASCII-only JSON, so chunks never split a character.
Process {
  id: root
  property int maxChars: 1048576
  property int timeoutSec: 60
  property string output: ""
  property string errorOutput: ""
  property string stopReason: ""
  signal finished(bool ok, string output, string error)

  function start(args) {
    if (running) return false
    output = ""
    errorOutput = ""
    stopReason = ""
    command = args
    running = true
    deadline.restart()
    return true
  }

  function abort(reason) {
    if (stopReason !== "") return
    stopReason = reason
    signal(15)
    killTimer.restart()
  }

  stdout: SplitParser {
    splitMarker: ""
    onRead: function(chunk) {
      if (root.stopReason !== "") return
      if (root.output.length + chunk.length > root.maxChars) root.abort("Nextcloud helper returned too much data")
      else root.output += chunk
    }
  }
  stderr: SplitParser {
    splitMarker: ""
    onRead: function(chunk) { root.errorOutput = (root.errorOutput + chunk).slice(0, 500) }
  }

  onExited: function(exitCode) {
    deadline.stop()
    killTimer.stop()
    var text = output
    output = ""
    finished(exitCode === 0 && stopReason === "", text, stopReason || errorOutput.trim())
  }

  property Timer deadline: Timer {
    interval: root.timeoutSec * 1000
    onTriggered: root.abort("Nextcloud helper took too long")
  }
  property Timer killTimer: Timer { interval: 2000; onTriggered: root.signal(9) }

  Component.onDestruction: if (running) signal(15)
}
