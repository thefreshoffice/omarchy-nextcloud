import QtQuick
import QtQuick.Shapes
import qs.Commons
import qs.Commons as Commons

// The official mark: three rings of one stroke, a large one flanked by two
// smaller ones whose strokes just touch it. Its proportions are measured from
// /usr/share/icons/hicolor/1024x1024/apps/Nextcloud.png (851x388). The client's
// state sits in the free corner under the right ring, clear of the mark, so it
// needs no backdrop and works on a transparent bar. Everything is drawn as
// shapes at the display's own resolution, so it scales without blurring.
Item {
  id: root
  // Sets the width of the mark, which is what bar icons line up by.
  property real iconSize: Style.font.icon
  property color color: Commons.Color.foreground
  // "synced", "syncing", "paused", "alert", or anything else for the mark alone.
  property string mode: ""

  readonly property real unit: iconSize / 851
  readonly property real stroke: 74 * unit

  // Drawn in a 10-unit square.
  readonly property var glyphs: ({
    synced: "M0.8 5.4 L3.7 8.3 L9.2 2.2",
    syncing: "M9 5 A4 4 0 1 1 5 1",
    paused: "M2.6 1.2 V8.8 M7.4 1.2 V8.8",
    alert: "M5 0.8 V5.2 M5 8.95 V9.05"
  })

  width: iconSize
  height: 388 * unit
  implicitWidth: width
  implicitHeight: height

  Shape {
    anchors.fill: parent
    preferredRendererType: Shape.CurveRenderer
    Ring { cx: 126.5; outer: 126.5 }
    Ring { cx: 425.5; outer: 194 }
    Ring { cx: 724.5; outer: 126.5 }
  }

  Shape {
    id: state
    readonly property real side: root.iconSize * 0.32
    visible: root.mode in root.glyphs
    width: side
    height: side
    x: root.width - width
    y: 376 * root.unit
    preferredRendererType: Shape.CurveRenderer

    ShapePath {
      scale: Qt.size(state.side / 10, state.side / 10)
      strokeColor: root.color
      strokeWidth: state.side * 0.21
      fillColor: "transparent"
      capStyle: ShapePath.RoundCap
      joinStyle: ShapePath.RoundJoin
      PathSvg { path: root.glyphs[root.mode] || "" }
    }

    RotationAnimator on rotation {
      running: root.mode === "syncing" && root.visible
      from: 0; to: 360; duration: 1400
      loops: Animation.Infinite
      onRunningChanged: if (!running) state.rotation = 0
    }
  }

  // Center and outer radius in the artwork's own units.
  component Ring: ShapePath {
    id: ring
    property real cx: 0
    property real outer: 0
    strokeColor: root.color
    strokeWidth: root.stroke
    fillColor: "transparent"
    PathAngleArc {
      centerX: ring.cx * root.unit; centerY: 194 * root.unit
      radiusX: (ring.outer - 37) * root.unit; radiusY: radiusX
      startAngle: 0; sweepAngle: 360
    }
  }
}
