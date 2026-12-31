var IMAGE_EXTENSIONS = { jpg: true, jpeg: true, png: true, gif: true, webp: true, avif: true, heic: true, svg: true }
var VIDEO_EXTENSIONS = { mp4: true, mov: true, mkv: true, webm: true, avi: true, m4v: true }
var DOCUMENT_EXTENSIONS = { pdf: true, txt: true, md: true, doc: true, docx: true, xls: true, xlsx: true, ppt: true, pptx: true, odt: true, ods: true, csv: true }

function defaultStatus() {
  return { ok: true, installed: false, running: false, authenticated: false, syncing: false, statusText: "Unavailable", accountPath: "", serverUrl: "", displayName: "", usedBytes: 0, files: [], activities: [], activityError: "" }
}

function parseStatus(raw) {
  var text = String(raw || "").trim()
  if (text === "") return defaultStatus()
  try {
    var parsed = JSON.parse(text)
    parsed.files = Array.isArray(parsed.files) ? parsed.files : []
    parsed.activities = Array.isArray(parsed.activities) ? parsed.activities : []
    return parsed
  } catch (e) {
    var failed = defaultStatus()
    failed.ok = false
    failed.lastError = "Failed to parse Nextcloud status"
    return failed
  }
}

// Shared shell components render with Qt's AutoText default, so strings from
// outside lose anything that could be read as markup before they get there.
function plain(value) {
  return String(value || "").replace(/[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/g, " ")
    .replace(/</g, "‹").replace(/>/g, "›").replace(/&/g, "＆").slice(0, 300)
}

function fileExtension(name) {
  var value = String(name || "").toLowerCase()
  var index = value.lastIndexOf(".")
  return index >= 0 ? value.substring(index + 1) : ""
}

function fileGlyph(name) {
  var ext = fileExtension(name)
  if (IMAGE_EXTENSIONS[ext]) return "󰋩"
  if (VIDEO_EXTENSIONS[ext]) return "󰈫"
  if (DOCUMENT_EXTENSIONS[ext]) return "󰈙"
  return "󰈔"
}

function formatBytes(bytes) {
  var value = Number(bytes || 0)
  if (!isFinite(value) || value <= 0) return "0 B"
  // Binary steps labeled with decimal names, matching how Nextcloud itself
  // reports sizes and quotas: a "100 GB" quota is 100 GiB on the wire.
  var units = ["B", "KB", "MB", "GB", "TB"]
  var index = 0
  while (value >= 1024 && index < units.length - 1) { value /= 1024; index++ }
  var decimals = value >= 100 || index === 0 ? 0 : (value >= 10 ? 1 : 2)
  return value.toFixed(decimals).replace(/\.0+$/, "").replace(/(\.\d)0$/, "$1") + " " + units[index]
}

function relativeTime(timestampSec) {
  var ts = Number(timestampSec || 0)
  if (!isFinite(ts) || ts <= 0) return "Unknown time"
  var diff = Math.max(0, Math.floor((Date.now() - ts * 1000) / 1000))
  if (diff < 60) return "Just now"
  var minutes = Math.floor(diff / 60)
  if (minutes < 60) return minutes + "m ago"
  var hours = Math.floor(minutes / 60)
  if (hours < 24) return hours + "h ago"
  var days = Math.floor(hours / 24)
  return days < 30 ? days + "d ago" : Math.floor(days / 30) + "mo ago"
}

function fileMeta(file) {
  if (!file) return ""
  var parts = [relativeTime(file.modifiedTs)]
  if (file.folder) parts.push(String(file.folder))
  return parts.join(" · ")
}

// The settings of a widget on the bar, or null when it is not there.
function barEntry(layout, id) {
  for (var section in layout || {}) {
    var entries = layout[section]
    if (!Array.isArray(entries)) continue
    for (var i = 0; i < entries.length; i++) {
      if (entries[i] === id) return { id: id }
      if (entries[i] && entries[i].id === id) return entries[i]
    }
  }
  return null
}

function stringList(value) {
  return Array.isArray(value) ? value.filter(function(item) { return typeof item === "string" }) : []
}

// The list with one item added or taken out, everything else untouched.
function withItem(list, item, present) {
  var next = stringList(list).filter(function(other) { return other !== item })
  if (present) next.push(item)
  return next
}

function filePath(url) {
  return decodeURIComponent(String(url || "").replace(/^file:\/\//, ""))
}

if (typeof module !== "undefined") module.exports = { parseStatus: parseStatus, defaultStatus: defaultStatus, fileGlyph: fileGlyph, formatBytes: formatBytes, relativeTime: relativeTime, fileMeta: fileMeta, plain: plain, filePath: filePath, barEntry: barEntry, stringList: stringList, withItem: withItem }
