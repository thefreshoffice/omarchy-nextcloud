import QtQuick
import QtQuick.Shapes
import qs.Commons
import qs.Commons as Commons

// A cloud with the client's state drawn inside. The Nextcloud mark is more than
// twice as wide as it is tall, which leaves it too small to read in a bar slot;
// the cloud fills the square like the icons around it.
Item {
  id: root
  property real iconSize: Style.font.icon
  property color color: Commons.Color.foreground
  // "synced", "syncing", "paused", "alert", or anything else for an empty cloud.
  property string mode: ""

  readonly property var glyphs: ({
    synced: "M8.6 14.3 L11 16.7 L15.4 12.1",
    syncing: "M9.6 16.6 V11.4 M7.9 13 L9.6 11.3 L11.3 13 M14.4 11.4 V16.6 M12.7 15 L14.4 16.7 L16.1 15",
    paused: "M10.2 12 V16.4 M13.8 12 V16.4",
    alert: "M12 9.4 V12.6 M12 16.7 V16.8"
  })

  width: iconSize
  height: iconSize
  implicitWidth: iconSize
  implicitHeight: iconSize

  Drawing {
    path: "M17.6 19.5 H6.9 A5.1 5.1 0 0 1 6.2 9.35 A6.6 6.6 0 0 1 18.75 10.9 A4.4 4.4 0 0 1 17.6 19.5 Z"
  }

  Drawing {
    id: glyph
    path: root.glyphs[root.mode] || ""
    weight: root.mode === "syncing" ? 1.5 : 1.9

    SequentialAnimation on opacity {
      running: root.mode === "syncing" && root.visible
      loops: Animation.Infinite
      onRunningChanged: if (!running) glyph.opacity = 1
      NumberAnimation { to: 0.3; duration: 600 }
      NumberAnimation { to: 1.0; duration: 600 }
    }
  }

  // Paths are drawn on a 24-unit square.
  component Drawing: Shape {
    id: drawing
    property string path: ""
    property real weight: 1.9
    readonly property real unit: root.iconSize / 24
    anchors.fill: parent
    antialiasing: true
    preferredRendererType: Shape.CurveRenderer
    layer.enabled: true
    layer.samples: 4

    ShapePath {
      scale: Qt.size(drawing.unit, drawing.unit)
      strokeColor: root.color
      strokeWidth: drawing.weight * drawing.unit
      fillColor: "transparent"
      capStyle: ShapePath.RoundCap
      joinStyle: ShapePath.RoundJoin
      PathSvg { path: drawing.path }
    }
  }
}
