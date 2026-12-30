import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.components as PlasmaComponents

MouseArea {
    id: compactRoot

    required property var plasmoidItem
    readonly property int awakeCount: plasmoidItem.summary.awake || 0
    readonly property int asleepCount: (plasmoidItem.summary.asleep || 0) + (plasmoidItem.summary.hibernating || 0)
    readonly property bool hasSleepingSoon: (plasmoidItem.summary.sleeping_soon || 0) > 0

    implicitWidth: row.implicitWidth + Kirigami.Units.smallSpacing * 2
    implicitHeight: Math.max(row.implicitHeight, Kirigami.Units.iconSizes.smallMedium)
    Layout.minimumWidth: implicitWidth
    Layout.preferredWidth: implicitWidth
    Layout.minimumHeight: implicitHeight
    Layout.preferredHeight: implicitHeight
    hoverEnabled: true

    onClicked: plasmoidItem.expanded = !plasmoidItem.expanded

    RowLayout {
        id: row
        anchors.centerIn: parent
        spacing: Kirigami.Units.smallSpacing

        Item {
            implicitWidth: Kirigami.Units.iconSizes.smallMedium
            implicitHeight: Kirigami.Units.iconSizes.smallMedium
            Layout.preferredWidth: implicitWidth
            Layout.preferredHeight: implicitHeight

            Kirigami.Icon {
                anchors.fill: parent
                source: "network-workgroup"
                active: compactRoot.containsMouse
                opacity: compactRoot.plasmoidItem.daemonOnline ? 1.0 : 0.45
            }

            Rectangle {
                visible: compactRoot.hasSleepingSoon || compactRoot.asleepCount > 0 || !compactRoot.plasmoidItem.daemonOnline
                width: 8
                height: 8
                radius: 4
                anchors.right: parent.right
                anchors.top: parent.top
                border.width: 1
                border.color: Kirigami.Theme.backgroundColor
                color: !compactRoot.plasmoidItem.daemonOnline
                    ? "#ef4444"
                    : (compactRoot.hasSleepingSoon ? "#f59e0b" : "#818cf8")
            }
        }

        PlasmaComponents.Label {
            visible: compactRoot.plasmoidItem.daemonOnline
            text: String(compactRoot.awakeCount)
            font.bold: true
            font.pointSize: Kirigami.Theme.smallFont.pointSize
        }
    }
}
