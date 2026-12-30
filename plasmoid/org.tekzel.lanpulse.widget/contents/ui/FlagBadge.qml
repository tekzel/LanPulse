import QtQuick
import org.kde.plasma.components as PlasmaComponents

Item {
    id: flagRoot

    property string labelText: ""
    property string fillColor: "#facc15"
    property string borderColor: "#ca8a04"
    property string textColor: "#0f172a"
    property string tipText: ""

    implicitWidth: badgeLabel.implicitWidth + 16
    implicitHeight: Math.max(17, badgeLabel.implicitHeight + 2)

    onWidthChanged: flagCanvas.requestPaint()
    onHeightChanged: flagCanvas.requestPaint()
    onFillColorChanged: flagCanvas.requestPaint()
    onBorderColorChanged: flagCanvas.requestPaint()
    onVisibleChanged: if (visible) flagCanvas.requestPaint()

    Canvas {
        id: flagCanvas
        anchors.fill: parent
        antialiasing: true

        onPaint: {
            var ctx = getContext("2d");
            var w = width;
            var h = height;
            ctx.reset();
            if (w <= 2 || h <= 2) {
                return;
            }
            var tip = 6.0;
            var r = 3.0;
            ctx.beginPath();
            ctx.moveTo(1.0, h / 2.0);
            ctx.lineTo(tip, 1.0);
            ctx.lineTo(w - 1.0 - r, 1.0);
            ctx.quadraticCurveTo(w - 1.0, 1.0, w - 1.0, 1.0 + r);
            ctx.lineTo(w - 1.0, h - 1.0 - r);
            ctx.quadraticCurveTo(w - 1.0, h - 1.0, w - 1.0 - r, h - 1.0);
            ctx.lineTo(tip, h - 1.0);
            ctx.closePath();

            ctx.fillStyle = flagRoot.fillColor;
            ctx.fill();
            ctx.lineWidth = 1.0;
            ctx.strokeStyle = flagRoot.borderColor;
            ctx.stroke();
        }
    }

    Text {
        id: badgeLabel
        anchors.verticalCenter: parent.verticalCenter
        anchors.left: parent.left
        anchors.leftMargin: 8
        font.bold: true
        font.pixelSize: 10
        color: flagRoot.textColor
        text: flagRoot.labelText
    }

    MouseArea {
        id: flagMouse
        anchors.fill: parent
        hoverEnabled: true
    }

    PlasmaComponents.ToolTip.text: flagRoot.tipText
    PlasmaComponents.ToolTip.visible: flagMouse.containsMouse && flagRoot.tipText.length > 0
}
