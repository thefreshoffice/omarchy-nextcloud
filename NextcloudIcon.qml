import QtQuick
import QtQuick.Shapes
import qs.Commons

Item {
  id: root
  property real iconSize: Style.font.icon
  property color color: Color.foreground

  width: iconSize * 1.35
  height: iconSize
  implicitWidth: width
  implicitHeight: height

  Shape {
    anchors.fill: parent
    antialiasing: true
    layer.enabled: true
    layer.samples: 4

    ShapePath {
      strokeColor: root.color
      strokeWidth: Math.max(1.5, root.iconSize * 0.12)
      fillColor: "transparent"
      capStyle: ShapePath.RoundCap
      startX: root.width * 0.28
      startY: root.height * 0.50
      PathLine { x: root.width * 0.43; y: root.height * 0.50 }
      PathLine { x: root.width * 0.57; y: root.height * 0.50 }
      PathLine { x: root.width * 0.72; y: root.height * 0.50 }
    }

    Circle { cx: root.width * 0.20; cy: root.height * 0.50; radius: root.iconSize * 0.18 }
    Circle { cx: root.width * 0.50; cy: root.height * 0.50; radius: root.iconSize * 0.25 }
    Circle { cx: root.width * 0.80; cy: root.height * 0.50; radius: root.iconSize * 0.18 }
  }

  component Circle: ShapePath {
    property real cx: 0
    property real cy: 0
    property real radius: 0
    strokeColor: root.color
    strokeWidth: Math.max(1.5, root.iconSize * 0.12)
    fillColor: "transparent"
    capStyle: ShapePath.RoundCap
    startX: cx + radius
    startY: cy
    PathArc { x: cx - radius; y: cy; radiusX: radius; radiusY: radius; useLargeArc: true }
    PathArc { x: cx + radius; y: cy; radiusX: radius; radiusY: radius; useLargeArc: true }
  }
}
