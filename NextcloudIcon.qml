import QtQuick
import QtQuick.Shapes
import qs.Commons
import qs.Commons as Commons

// Proportions measured from the official mark shipped with Nextcloud Desktop
// (/usr/share/icons/hicolor/1024x1024/apps/Nextcloud.png): three rings of
// uniform stroke, a large centre ring flanked by two smaller ones whose
// strokes just touch it. The logo has no bar joining the rings.
Item {
  id: root
  // The mark is 851x388 in the source art: wide and short. Bar icons line up
  // by width, so iconSize sets the overall width and the height follows.
  property real iconSize: Style.font.icon
  property color color: Commons.Color.foreground

  readonly property real unit: iconSize / 851
  readonly property real stroke: 74 * unit
  readonly property real centerRadius: 157 * unit
  readonly property real sideRadius: 89.5 * unit
  readonly property real sideOffset: 300.5 * unit

  width: iconSize
  height: 388 * unit
  implicitWidth: width
  implicitHeight: height

  Shape {
    anchors.fill: parent
    antialiasing: true
    preferredRendererType: Shape.CurveRenderer
    layer.enabled: true
    layer.samples: 4

    Ring { cx: root.width / 2 - root.sideOffset; radius: root.sideRadius }
    Ring { cx: root.width / 2; radius: root.centerRadius }
    Ring { cx: root.width / 2 + root.sideOffset; radius: root.sideRadius }
  }

  component Ring: ShapePath {
    property real cx: 0
    property real radius: 0
    readonly property real cy: root.height / 2
    strokeColor: root.color
    strokeWidth: root.stroke
    fillColor: "transparent"
    capStyle: ShapePath.RoundCap
    startX: cx + radius
    startY: cy
    PathArc { x: cx - radius; y: cy; radiusX: radius; radiusY: radius; useLargeArc: true }
    PathArc { x: cx + radius; y: cy; radiusX: radius; radiusY: radius; useLargeArc: true }
  }
}
