import QtQuick
import QtQuick.Controls as QQC2
import org.kde.kirigami as Kirigami
import org.kde.kcmutils as KCMUtils

KCMUtils.SimpleKCM {
    property alias cfg_apiUrl: apiUrlField.text
    property alias cfg_pollSeconds: pollSpin.value
    property alias cfg_showSelf: showSelfCheck.checked

    Kirigami.FormLayout {
        QQC2.TextField {
            id: apiUrlField
            Kirigami.FormData.label: "LanPulse API URL:"
            placeholderText: "http://127.0.0.1:47556"
        }

        QQC2.SpinBox {
            id: pollSpin
            Kirigami.FormData.label: "Background refresh (s):"
            from: 2
            to: 60
        }

        QQC2.CheckBox {
            id: showSelfCheck
            Kirigami.FormData.label: "Display:"
            text: "Show this computer (Altair) in widget list"
        }
    }
}
