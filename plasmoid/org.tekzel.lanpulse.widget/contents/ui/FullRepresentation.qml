import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.extras as PlasmaExtras
import org.kde.plasma.components as PlasmaComponents
import org.kde.plasma.plasmoid

PlasmaExtras.Representation {
    id: fullRoot

    Plasmoid.backgroundHints: PlasmaCore.Types.DefaultBackground

    required property var plasmoidItem
    property string pendingActionPeerId: ""
    property string pendingActionPeerName: ""
    property string pendingAction: ""

    Layout.minimumWidth: Kirigami.Units.gridUnit * 19
    Layout.minimumHeight: Kirigami.Units.gridUnit * 14
    Layout.preferredWidth: Kirigami.Units.gridUnit * 22
    Layout.preferredHeight: Kirigami.Units.gridUnit * 19

    header: PlasmaExtras.PlasmoidHeading {
        RowLayout {
            anchors.fill: parent
            spacing: Kirigami.Units.smallSpacing

            PlasmaExtras.Heading {
                Layout.fillWidth: true
                level: 3
                text: "LanPulse v" + (Plasmoid.metaData.version || "0.4.3")
            }

            PlasmaComponents.ToolButton {
                icon.name: "view-refresh"
                PlasmaComponents.ToolTip.text: "Scan network"
                PlasmaComponents.ToolTip.visible: hovered
                onClicked: fullRoot.plasmoidItem.triggerScan()
            }

            PlasmaComponents.ToolButton {
                icon.name: "window-new"
                PlasmaComponents.ToolTip.text: "Open full dashboard"
                PlasmaComponents.ToolTip.visible: hovered
                onClicked: fullRoot.plasmoidItem.openDashboard()
            }
        }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: Kirigami.Units.smallSpacing

        // Update available banner
        Rectangle {
            Layout.fillWidth: true
            visible: fullRoot.plasmoidItem.updateAvailable !== null
            radius: 6
            color: "#2563eb26"
            border.color: "#3b82f688"
            implicitHeight: updRow.implicitHeight + Kirigami.Units.smallSpacing * 2

            RowLayout {
                id: updRow
                anchors.fill: parent
                anchors.margins: Kirigami.Units.smallSpacing
                spacing: Kirigami.Units.smallSpacing

                PlasmaComponents.Label {
                    Layout.fillWidth: true
                    font.pointSize: Kirigami.Theme.smallFont.pointSize
                    text: fullRoot.plasmoidItem.updateAvailable
                        ? "Update available: v" + fullRoot.plasmoidItem.updateAvailable.latest
                        : ""
                }

                PlasmaComponents.Button {
                    text: "Update"
                    onClicked: fullRoot.plasmoidItem.promptUpdate()
                }
            }
        }

        // Inline error or offline banner
        Rectangle {
            Layout.fillWidth: true
            visible: !fullRoot.plasmoidItem.daemonOnline || fullRoot.plasmoidItem.lastError.length > 0
            radius: 6
            color: "#ef444426"
            border.color: "#ef444466"
            implicitHeight: errLabel.implicitHeight + Kirigami.Units.smallSpacing * 2

            PlasmaComponents.Label {
                id: errLabel
                anchors.fill: parent
                anchors.margins: Kirigami.Units.smallSpacing
                wrapMode: Text.WordWrap
                text: fullRoot.plasmoidItem.lastError || "LanPulse monitor is not running. Start LanPulse to see live device status."
                color: "#fca5a5"
                font.pointSize: Kirigami.Theme.smallFont.pointSize
            }
        }

        // Inline confirmation bar for Reboot / Shutdown
        Rectangle {
            Layout.fillWidth: true
            visible: fullRoot.pendingAction.length > 0
            radius: 6
            color: "#f59e0b26"
            border.color: "#f59e0b88"
            implicitHeight: confirmRow.implicitHeight + Kirigami.Units.smallSpacing * 2

            RowLayout {
                id: confirmRow
                anchors.fill: parent
                anchors.margins: Kirigami.Units.smallSpacing
                spacing: Kirigami.Units.smallSpacing

                PlasmaComponents.Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pointSize: Kirigami.Theme.smallFont.pointSize
                    text: (fullRoot.pendingAction === "reboot" ? "Reboot " : "Shut down ")
                        + fullRoot.pendingActionPeerName + "?"
                }

                PlasmaComponents.Button {
                    text: "Cancel"
                    onClicked: {
                        fullRoot.pendingAction = "";
                        fullRoot.pendingActionPeerId = "";
                        fullRoot.pendingActionPeerName = "";
                    }
                }

                PlasmaComponents.Button {
                    text: fullRoot.pendingAction === "reboot" ? "Reboot" : "Shutdown"
                    onClicked: {
                        fullRoot.plasmoidItem.powerPeer(fullRoot.pendingActionPeerId, fullRoot.pendingAction);
                        fullRoot.pendingAction = "";
                        fullRoot.pendingActionPeerId = "";
                        fullRoot.pendingActionPeerName = "";
                    }
                }
            }
        }

        PlasmaComponents.ScrollView {
            Layout.fillWidth: true
            Layout.fillHeight: true

            ListView {
                id: listView
                model: fullRoot.plasmoidItem.peers
                spacing: Kirigami.Units.smallSpacing
                clip: true

                delegate: PeerRow {
                    required property var modelData
                    width: listView.width
                    peer: modelData
                    sleepDelaySec: fullRoot.plasmoidItem.sleepDelaySec

                    onWakeClicked: fullRoot.plasmoidItem.wakePeer(modelData.id)
                    onSleepClicked: fullRoot.plasmoidItem.sleepPeer(modelData.id)
                    onCancelClicked: fullRoot.plasmoidItem.cancelPeerPower(modelData.id)
                    onLaunchClicked: function(action) { fullRoot.plasmoidItem.launchAction(modelData.id, action); }
                    onConfirmPowerRequested: function(action) {
                        fullRoot.pendingActionPeerId = modelData.id;
                        fullRoot.pendingActionPeerName = modelData.display_name || modelData.name || modelData.id;
                        fullRoot.pendingAction = action;
                    }
                }

                PlasmaExtras.PlaceholderMessage {
                    anchors.centerIn: parent
                    width: parent.width - (Kirigami.Units.largeSpacing * 2)
                    visible: listView.count === 0 && fullRoot.plasmoidItem.daemonOnline
                    text: "No devices discovered yet"
                    helpfulAction: Kirigami.Action {
                        text: "Scan Network"
                        icon.name: "view-refresh"
                        onTriggered: fullRoot.plasmoidItem.triggerScan()
                    }
                }
            }
        }
    }
}
