import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents

Rectangle {
    id: rowRoot

    required property var peer
    property int sleepDelaySec: 15

    signal wakeClicked()
    signal sleepClicked()
    signal cancelClicked()
    signal launchClicked(string action)
    signal confirmPowerRequested(string action)
    signal pinToggled(bool pinned)
    signal removeRequested()

    readonly property string stateKey: String(peer.state || "offline")
    readonly property bool isWakeable: stateKey === "asleep" || stateKey === "hibernating" || stateKey === "off" || stateKey === "offline"
    readonly property bool canControl: Boolean(peer.managed && peer.paired)
    readonly property bool isUnpairedAgent: Boolean(peer.managed && !peer.paired)
    readonly property int countdownRem: Number(peer.countdown_remaining || 0)

    function hasService(svc) {
        var list = peer.services;
        if (!list || !list.length) {
            return false;
        }
        var target = String(svc).toLowerCase();
        for (var i = 0; i < list.length; ++i) {
            if (String(list[i]).toLowerCase() === target) {
                return true;
            }
        }
        return false;
    }

    readonly property bool showSsh: hasService("ssh") && !peer.is_self
    readonly property bool showFiles: (hasService("sftp") || hasService("smb") || Boolean(peer.share_url)) && !peer.is_self
    readonly property bool showRdp: hasService("rdp") && !peer.is_self
    readonly property bool showVnc: hasService("vnc") && !peer.is_self
    readonly property bool showWeb: Boolean(peer.web_url) && !peer.is_self
    readonly property bool showPowerOverflow: canControl && stateKey === "awake"
    readonly property bool hasAnyAction: showSsh || showFiles || showRdp || showVnc || showWeb || showPowerOverflow
    readonly property int updatesCount: Number(peer.updates_available || 0)
    readonly property string updatesSummary: String(peer.updates_summary || "")
    readonly property bool rebootRequired: Boolean(peer.reboot_required)

    function stateColor() {
        switch (stateKey) {
            case "awake": return "#22c55e";
            case "sleeping_soon": return "#f59e0b";
            case "asleep": return "#818cf8";
            case "hibernating": return "#6366f1";
            case "waking": return "#06b6d4";
            case "rebooting": return "#f59e0b";
            case "off": return "#ef4444";
            default: return "#64748b";
        }
    }

    function statusText() {
        if (stateKey === "sleeping_soon") {
            return "Sleeping in " + countdownRem + "s";
        }
        return String(peer.state_label || stateKey);
    }

    radius: 8
    color: Kirigami.Theme.backgroundColor
    border.width: 1
    border.color: stateKey === "sleeping_soon" ? "#f59e0b88" : Qt.rgba(1, 1, 1, 0.12)
    implicitHeight: content.implicitHeight + Kirigami.Units.smallSpacing * 2

    ColumnLayout {
        id: content
        anchors.fill: parent
        anchors.margins: Kirigami.Units.smallSpacing
        spacing: 4

        RowLayout {
            Layout.fillWidth: true
            spacing: 6

            Rectangle {
                width: 9
                height: 9
                radius: 5
                color: rowRoot.stateColor()
            }

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 0

                RowLayout {
                    id: nameRow
                    Layout.fillWidth: true
                    spacing: 5

                    PlasmaComponents.Label {
                        Layout.maximumWidth: Math.max(
                            40,
                            nameRow.width
                                - (unpdFlag.visible ? unpdFlag.implicitWidth + 5 : 0)
                                - (updFlag.visible ? updFlag.implicitWidth + 5 : 0)
                                - (rbtFlag.visible ? rbtFlag.implicitWidth + 5 : 0)
                        )
                        elide: Text.ElideRight
                        font.bold: true
                        text: String(peer.display_name || peer.name || peer.id)
                    }

                    FlagBadge {
                        id: unpdFlag
                        visible: rowRoot.isUnpairedAgent
                        labelText: "UNPD"
                        fillColor: "#38bdf8"
                        borderColor: "#0284c7"
                        textColor: "#0f172a"
                        tipText: "Agent detected, but pairing key does not match — open Settings → Pairing & Security on that PC and apply the shared pairing password"
                    }

                    FlagBadge {
                        id: updFlag
                        visible: rowRoot.updatesCount > 0
                        labelText: "UPD"
                        fillColor: "#facc15"
                        borderColor: "#ca8a04"
                        tipText: rowRoot.updatesSummary || (rowRoot.updatesCount + " pending update(s)")
                    }

                    FlagBadge {
                        id: rbtFlag
                        visible: rowRoot.rebootRequired
                        labelText: "RBT"
                        fillColor: "#fb923c"
                        borderColor: "#c2410c"
                        tipText: "System reboot required to finish applying updates"
                    }

                    Item { Layout.fillWidth: true }
                }

                PlasmaComponents.Label {
                    Layout.fillWidth: true
                    elide: Text.ElideRight
                    opacity: 0.7
                    font.pointSize: Kirigami.Theme.smallFont.pointSize
                    text: (peer.ip ? peer.ip : "no IP")
                        + " · "
                        + rowRoot.statusText()
                        + (!peer.managed && (peer.device_type || peer.vendor)
                            ? " · " + (peer.device_type || peer.vendor)
                            : "")
                }
            }

            PlasmaComponents.ToolButton {
                visible: !peer.is_self
                flat: true
                text: Boolean(peer.pinned) ? "★" : "☆"
                opacity: Boolean(peer.pinned) ? 1.0 : 0.65
                PlasmaComponents.ToolTip.text: Boolean(peer.pinned) ? "Unpin from top" : "Pin to top"
                PlasmaComponents.ToolTip.visible: hovered
                onClicked: rowRoot.pinToggled(!Boolean(peer.pinned))
            }

            PlasmaComponents.ToolButton {
                visible: !peer.is_self && (rowRoot.stateKey === "offline" || rowRoot.stateKey === "off")
                flat: true
                icon.name: "edit-delete"
                opacity: 0.75
                PlasmaComponents.ToolTip.text: "Remove device from LanPulse"
                PlasmaComponents.ToolTip.visible: hovered
                onClicked: rowRoot.removeRequested()
            }

            // Primary contextual button
            PlasmaComponents.Button {
                visible: rowRoot.stateKey === "sleeping_soon" && rowRoot.canControl
                text: "Cancel"
                onClicked: rowRoot.cancelClicked()
            }

            PlasmaComponents.Button {
                visible: rowRoot.isWakeable && Boolean(peer.mac)
                text: "Wake"
                icon.name: "system-reboot"
                onClicked: rowRoot.wakeClicked()
            }

            PlasmaComponents.Button {
                visible: rowRoot.stateKey === "awake" && rowRoot.canControl
                text: "Sleep"
                icon.name: "system-suspend"
                onClicked: rowRoot.sleepClicked()
            }
        }

        // Secondary compact action bar (only shows services that are actually available)
        RowLayout {
            Layout.fillWidth: true
            visible: (rowRoot.stateKey === "awake" || rowRoot.stateKey === "sleeping_soon") && !peer.is_self && rowRoot.hasAnyAction
            spacing: 4

            PlasmaComponents.ToolButton {
                visible: rowRoot.showSsh
                text: "SSH"
                icon.name: "utilities-terminal"
                onClicked: rowRoot.launchClicked("ssh")
            }

            PlasmaComponents.ToolButton {
                visible: rowRoot.showFiles
                text: "Files"
                icon.name: "folder-remote"
                onClicked: rowRoot.launchClicked("files")
            }

            PlasmaComponents.ToolButton {
                visible: rowRoot.showRdp
                text: "RDP"
                icon.name: "preferences-desktop-remote-desktop"
                onClicked: rowRoot.launchClicked("rdp")
            }

            PlasmaComponents.ToolButton {
                visible: rowRoot.showVnc
                text: "VNC"
                icon.name: "preferences-desktop-remote-desktop"
                onClicked: rowRoot.launchClicked("vnc")
            }

            PlasmaComponents.ToolButton {
                visible: rowRoot.showWeb
                text: "Web"
                icon.name: "internet-web-browser"
                onClicked: rowRoot.launchClicked("web")
            }

            Item { Layout.fillWidth: true }

            PlasmaComponents.ToolButton {
                visible: rowRoot.showPowerOverflow
                icon.name: "system-reboot"
                PlasmaComponents.ToolTip.text: "Reboot…"
                PlasmaComponents.ToolTip.visible: hovered
                onClicked: rowRoot.confirmPowerRequested("reboot")
            }

            PlasmaComponents.ToolButton {
                visible: rowRoot.showPowerOverflow
                icon.name: "system-shutdown"
                PlasmaComponents.ToolTip.text: "Shutdown…"
                PlasmaComponents.ToolTip.visible: hovered
                onClicked: rowRoot.confirmPowerRequested("poweroff")
            }
        }
    }
}
