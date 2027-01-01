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

    property bool expandPinned: true
    property bool expandManaged: true
    property bool expandIdentified: false
    property bool expandUnidentified: false
    property var peerMap: ({})
    property int dataRevision: 0

    Layout.minimumWidth: Kirigami.Units.gridUnit * 19
    Layout.minimumHeight: Kirigami.Units.gridUnit * 14
    Layout.preferredWidth: Kirigami.Units.gridUnit * 22
    Layout.preferredHeight: Kirigami.Units.gridUnit * 19

    function peerForId(pid, rev) {
        if (!pid) {
            return null;
        }
        return fullRoot.peerMap[pid] || null;
    }

    function classifyGroup(p) {
        if (p.device_group === "pinned" || p.device_group === "managed" || p.device_group === "identified" || p.device_group === "unidentified") {
            return p.device_group;
        }
        if (p.pinned) {
            return "pinned";
        }
        if (p.managed) {
            return "managed";
        }
        if ((p.services && p.services.length > 0) || p.web_url || p.share_url || p.alias) {
            return "identified";
        }
        if (p.netbios_name || p.mdns_name || p.rdns_name || p.http_title) {
            return "identified";
        }
        var dt = String(p.device_type || "").toLowerCase();
        if (dt && dt !== "unknown device" && dt !== "phone / tablet") {
            return "identified";
        }
        return "unidentified";
    }

    function isBranchExpanded(groupKey) {
        if (groupKey === "pinned") {
            return fullRoot.expandPinned;
        }
        if (groupKey === "managed") {
            return fullRoot.expandManaged;
        }
        if (groupKey === "identified") {
            return fullRoot.expandIdentified;
        }
        return fullRoot.expandUnidentified;
    }

    function toggleBranch(groupKey) {
        if (groupKey === "pinned") {
            fullRoot.expandPinned = !fullRoot.expandPinned;
        } else if (groupKey === "managed") {
            fullRoot.expandManaged = !fullRoot.expandManaged;
        } else if (groupKey === "identified") {
            fullRoot.expandIdentified = !fullRoot.expandIdentified;
        } else if (groupKey === "unidentified") {
            fullRoot.expandUnidentified = !fullRoot.expandUnidentified;
        }
        fullRoot.syncTreeModel();
    }

    function syncTreeModel() {
        var savedY = listView.contentY;
        var list = fullRoot.plasmoidItem.peers || [];
        var newMap = ({});
        var buckets = {
            pinned: [],
            managed: [],
            identified: [],
            unidentified: []
        };
        var awakeCounts = {
            pinned: 0,
            managed: 0,
            identified: 0,
            unidentified: 0
        };

        for (var i = 0; i < list.length; ++i) {
            var p = list[i];
            if (!p || !p.id) {
                continue;
            }
            var pid = String(p.id);
            newMap[pid] = p;
            var g = fullRoot.classifyGroup(p);
            buckets[g].push(pid);
            var st = String(p.state || "");
            if (st === "awake" || st === "sleeping_soon" || st === "waking" || st === "rebooting") {
                awakeCounts[g] += 1;
            }
        }

        fullRoot.peerMap = newMap;
        fullRoot.dataRevision += 1;

        var specs = [
            { key: "pinned", title: "Pinned Devices" },
            { key: "managed", title: "Managed Devices (Agent)" },
            { key: "identified", title: "Identified Devices" },
            { key: "unidentified", title: "Unidentified Devices" }
        ];
        var desired = [];
        var desiredKeys = ({});
        for (var s = 0; s < specs.length; ++s) {
            var gk = specs[s].key;
            var ids = buckets[gk];
            if (ids.length === 0) {
                continue;
            }
            var exp = fullRoot.isBranchExpanded(gk);
            var hKey = "group:" + gk;
            desiredKeys[hKey] = true;
            desired.push({
                rowKey: hKey,
                rowType: "header",
                groupKey: gk,
                title: specs[s].title,
                count: ids.length,
                awakeCount: awakeCounts[gk],
                expanded: exp,
                peerId: ""
            });
            if (exp) {
                for (var j = 0; j < ids.length; ++j) {
                    var pKey = "peer:" + ids[j];
                    desiredKeys[pKey] = true;
                    desired.push({
                        rowKey: pKey,
                        rowType: "peer",
                        groupKey: gk,
                        title: "",
                        count: 0,
                        awakeCount: 0,
                        expanded: false,
                        peerId: ids[j]
                    });
                }
            }
        }

        // Incrementally patch treeModel in place (never call .clear()) to preserve scroll & delegates
        for (var r = treeModel.count - 1; r >= 0; --r) {
            if (!desiredKeys[treeModel.get(r).rowKey]) {
                treeModel.remove(r);
            }
        }

        for (var d = 0; d < desired.length; ++d) {
            var target = desired[d];
            var foundIdx = -1;
            for (var k = d; k < treeModel.count; ++k) {
                if (treeModel.get(k).rowKey === target.rowKey) {
                    foundIdx = k;
                    break;
                }
            }
            if (foundIdx === -1) {
                treeModel.insert(d, target);
            } else {
                if (foundIdx !== d) {
                    treeModel.move(foundIdx, d, 1);
                }
                var cur = treeModel.get(d);
                if (cur.groupKey !== target.groupKey) {
                    treeModel.setProperty(d, "groupKey", target.groupKey);
                }
                if (cur.title !== target.title) {
                    treeModel.setProperty(d, "title", target.title);
                }
                if (cur.count !== target.count) {
                    treeModel.setProperty(d, "count", target.count);
                }
                if (cur.awakeCount !== target.awakeCount) {
                    treeModel.setProperty(d, "awakeCount", target.awakeCount);
                }
                if (cur.expanded !== target.expanded) {
                    treeModel.setProperty(d, "expanded", target.expanded);
                }
            }
        }

        if (savedY > 0) {
            var maxY = Math.max(0, listView.contentHeight - listView.height);
            listView.contentY = Math.min(savedY, maxY);
        }
    }

    ListModel {
        id: treeModel
    }

    Connections {
        target: fullRoot.plasmoidItem
        function onPeersRevisionChanged() {
            fullRoot.syncTreeModel();
        }
    }

    Component.onCompleted: fullRoot.syncTreeModel()

    header: PlasmaExtras.PlasmoidHeading {
        RowLayout {
            anchors.fill: parent
            spacing: Kirigami.Units.smallSpacing

            PlasmaExtras.Heading {
                Layout.fillWidth: true
                level: 3
                text: "LanPulse v" + (Plasmoid.metaData.version || "0.5.7")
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
                    text: fullRoot.pendingAction === "remove"
                        ? "Remove " + fullRoot.pendingActionPeerName + " from LanPulse?"
                        : (fullRoot.pendingAction === "reboot" ? "Reboot " : "Shut down ")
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
                    text: fullRoot.pendingAction === "remove"
                        ? "Remove"
                        : (fullRoot.pendingAction === "reboot" ? "Reboot" : "Shutdown")
                    onClicked: {
                        if (fullRoot.pendingAction === "remove") {
                            fullRoot.plasmoidItem.removePeer(fullRoot.pendingActionPeerId);
                        } else {
                            fullRoot.plasmoidItem.powerPeer(fullRoot.pendingActionPeerId, fullRoot.pendingAction);
                        }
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
                model: treeModel
                spacing: Kirigami.Units.smallSpacing
                clip: true

                delegate: Item {
                    id: delegateRoot
                    required property string rowKey
                    required property string rowType
                    required property string groupKey
                    required property string title
                    required property int count
                    required property int awakeCount
                    required property bool expanded
                    required property string peerId

                    width: listView.width
                    implicitHeight: delegateRoot.rowType === "header"
                        ? headerRect.implicitHeight
                        : peerContainer.implicitHeight

                    Rectangle {
                        id: headerRect
                        visible: delegateRoot.rowType === "header"
                        width: parent.width
                        implicitHeight: headerRow.implicitHeight + Kirigami.Units.smallSpacing * 2
                        radius: 6
                        color: headerMouse.containsMouse
                            ? Qt.rgba(1, 1, 1, 0.10)
                            : Qt.rgba(1, 1, 1, 0.05)
                        border.width: 1
                        border.color: Qt.rgba(1, 1, 1, 0.12)

                        RowLayout {
                            id: headerRow
                            anchors.fill: parent
                            anchors.leftMargin: Kirigami.Units.smallSpacing + 2
                            anchors.rightMargin: Kirigami.Units.smallSpacing + 2
                            spacing: 6

                            PlasmaComponents.Label {
                                font.bold: true
                                text: delegateRoot.expanded ? "▾" : "▸"
                            }

                            PlasmaComponents.Label {
                                Layout.fillWidth: true
                                elide: Text.ElideRight
                                font.bold: true
                                text: delegateRoot.title
                            }

                            PlasmaComponents.Label {
                                opacity: 0.72
                                font.pointSize: Kirigami.Theme.smallFont.pointSize
                                text: delegateRoot.count + (delegateRoot.awakeCount > 0
                                    ? " · " + delegateRoot.awakeCount + " awake"
                                    : "")
                            }
                        }

                        MouseArea {
                            id: headerMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: fullRoot.toggleBranch(delegateRoot.groupKey)
                        }
                    }

                    Item {
                        id: peerContainer
                        visible: delegateRoot.rowType === "peer"
                        width: parent.width
                        implicitHeight: peerLoader.item ? peerLoader.item.implicitHeight : 0

                        Rectangle {
                            x: 4
                            width: 2
                            anchors.top: parent.top
                            anchors.bottom: parent.bottom
                            radius: 1
                            color: Qt.rgba(1, 1, 1, 0.14)
                        }

                        Loader {
                            id: peerLoader
                            anchors.left: parent.left
                            anchors.leftMargin: 12
                            anchors.right: parent.right
                            active: delegateRoot.rowType === "peer"
                            sourceComponent: peerRowComponent
                        }

                        Component {
                            id: peerRowComponent
                            PeerRow {
                                readonly property var livePeer: fullRoot.peerForId(delegateRoot.peerId, fullRoot.dataRevision)
                                width: peerLoader.width
                                peer: livePeer || ({ id: delegateRoot.peerId, name: "", state: "offline", services: [] })
                                sleepDelaySec: fullRoot.plasmoidItem.sleepDelaySec

                                onWakeClicked: fullRoot.plasmoidItem.wakePeer(delegateRoot.peerId)
                                onSleepClicked: fullRoot.plasmoidItem.sleepPeer(delegateRoot.peerId)
                                onCancelClicked: fullRoot.plasmoidItem.cancelPeerPower(delegateRoot.peerId)
                                onLaunchClicked: function(action) { fullRoot.plasmoidItem.launchAction(delegateRoot.peerId, action); }
                                onPinToggled: function(pinned) { fullRoot.plasmoidItem.setPeerPinned(delegateRoot.peerId, pinned); }
                                onRemoveRequested: {
                                    var cur = livePeer || {};
                                    fullRoot.pendingActionPeerId = delegateRoot.peerId;
                                    fullRoot.pendingActionPeerName = cur.display_name || cur.name || delegateRoot.peerId;
                                    fullRoot.pendingAction = "remove";
                                }
                                onConfirmPowerRequested: function(action) {
                                    var cur = livePeer || {};
                                    fullRoot.pendingActionPeerId = delegateRoot.peerId;
                                    fullRoot.pendingActionPeerName = cur.display_name || cur.name || delegateRoot.peerId;
                                    fullRoot.pendingAction = action;
                                }
                            }
                        }
                    }
                }

                PlasmaExtras.PlaceholderMessage {
                    anchors.centerIn: parent
                    width: parent.width - (Kirigami.Units.largeSpacing * 2)
                    visible: treeModel.count === 0 && fullRoot.plasmoidItem.daemonOnline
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
