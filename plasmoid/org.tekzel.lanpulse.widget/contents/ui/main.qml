import QtQuick
import org.kde.kirigami as Kirigami
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.plasmoid

PlasmoidItem {
    id: root

    switchWidth: Kirigami.Units.gridUnit * 14
    switchHeight: Kirigami.Units.gridUnit * 10

    property var peers: []
    property string lastPeersRaw: ""
    property int peersRevision: 0
    property var summary: ({
        total: 0,
        awake: 0,
        sleeping_soon: 0,
        asleep: 0,
        hibernating: 0,
        waking: 0,
        rebooting: 0,
        off: 0,
        offline: 0
    })
    property int sleepDelaySec: 15
    property var updateAvailable: null
    property bool daemonOnline: false
    property string lastError: ""

    readonly property string apiBase: (Plasmoid.configuration.apiUrl || "http://127.0.0.1:47556").replace(/\/+$/, "")
    readonly property int bgPollMs: Math.max(2000, (Plasmoid.configuration.pollSeconds || 10) * 1000)

    Plasmoid.title: "LanPulse"
    Plasmoid.icon: "org.tekzel.lanpulse"

    function fetchPeers() {
        var xhr = new XMLHttpRequest();
        var incSelf = Plasmoid.configuration.showSelf ? "true" : "false";
        xhr.open("GET", root.apiBase + "/api/peers?include_self=" + incSelf);
        xhr.timeout = 3000;
        xhr.onreadystatechange = function() {
            if (xhr.readyState !== XMLHttpRequest.DONE) {
                return;
            }
            if (xhr.status === 200) {
                if (xhr.responseText === root.lastPeersRaw) {
                    root.daemonOnline = true;
                    root.lastError = "";
                    return;
                }
                try {
                    var data = JSON.parse(xhr.responseText);
                    root.lastPeersRaw = xhr.responseText;
                    root.peers = data.peers || [];
                    root.summary = data.summary || root.summary;
                    root.sleepDelaySec = data.sleep_delay_sec !== undefined ? data.sleep_delay_sec : 15;
                    root.updateAvailable = data.update_available || null;
                    root.daemonOnline = true;
                    root.lastError = "";
                    root.peersRevision += 1;
                } catch (e) {
                    root.daemonOnline = false;
                    root.lastError = "Invalid API response";
                }
            } else {
                root.daemonOnline = false;
                root.lastError = "LanPulse monitor is not running";
            }
        };
        xhr.onerror = function() {
            root.daemonOnline = false;
            root.lastError = "LanPulse monitor is not running";
        };
        xhr.send();
    }

    function postJson(path, payload) {
        var xhr = new XMLHttpRequest();
        xhr.open("POST", root.apiBase + path);
        xhr.setRequestHeader("Content-Type", "application/json");
        xhr.timeout = 5000;
        xhr.onreadystatechange = function() {
            if (xhr.readyState === XMLHttpRequest.DONE) {
                if (xhr.status >= 400) {
                    try {
                        var err = JSON.parse(xhr.responseText);
                        root.lastError = err.error || "Action failed";
                    } catch (e) {
                        root.lastError = "Action failed";
                    }
                } else {
                    root.lastError = "";
                }
                root.fetchPeers();
            }
        };
        xhr.send(JSON.stringify(payload || {}));
    }

    function wakePeer(peerId) {
        postJson("/api/peers/" + encodeURIComponent(peerId) + "/wake", {});
    }

    function sleepPeer(peerId) {
        postJson("/api/peers/" + encodeURIComponent(peerId) + "/power", {
            action: "suspend",
            delay_sec: root.sleepDelaySec
        });
    }

    function cancelPeerPower(peerId) {
        postJson("/api/peers/" + encodeURIComponent(peerId) + "/power", {
            action: "cancel_power"
        });
    }

    function powerPeer(peerId, action) {
        postJson("/api/peers/" + encodeURIComponent(peerId) + "/power", {
            action: action
        });
    }

    function launchAction(peerId, action) {
        postJson("/api/peers/" + encodeURIComponent(peerId) + "/launch", {
            action: action
        });
    }

    function setPeerPinned(peerId, pinned) {
        postJson("/api/peers/" + encodeURIComponent(peerId) + "/pin", {
            pinned: Boolean(pinned)
        });
    }

    function removePeer(peerId) {
        postJson("/api/peers/" + encodeURIComponent(peerId) + "/remove", {});
    }

    function triggerScan() {
        postJson("/api/discover", { sweep: true });
    }

    function openDashboard() {
        postJson("/api/ui/show", {});
    }

    function promptUpdate() {
        postJson("/api/update/prompt", {});
    }

    Timer {
        id: pollTimer
        interval: root.expanded ? 1000 : root.bgPollMs
        repeat: true
        running: true
        triggeredOnStart: true
        onTriggered: root.fetchPeers()
    }

    compactRepresentation: CompactRepresentation {
        plasmoidItem: root
    }

    fullRepresentation: FullRepresentation {
        plasmoidItem: root
    }
}
