import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import Qt5Compat.GraphicalEffects

Rectangle {
    id: root
    width: 1920
    height: 1080
    color: isDark ? "#080D16" : "#F3F6FA"

    readonly property bool isDark: (config.Variant || "twilight").toLowerCase() === "twilight"
    readonly property color glassFill: isDark ? "#D60F1726" : "#DCFFFFFF"
    readonly property color glassBorder: isDark ? "#CC1E2B42" : "#CCD2DCEB"
    readonly property color textPrimary: isDark ? "#E6EEF8" : "#0E1726"
    readonly property color textMuted: isDark ? "#8B9BB4" : "#4F607A"
    readonly property color accentColor: isDark ? "#8EC5FF" : "#1D63B8"
    readonly property color accentHover: isDark ? "#B5DAFF" : "#164E93"
    readonly property color accentFg: isDark ? "#080D16" : "#FFFFFF"
    readonly property color inputFill: isDark ? "#CC080D16" : "#EBFFFFFF"
    readonly property color dangerColor: isDark ? "#EF4444" : "#DC2626"
    readonly property string uiFont: config.Font || "IBM Plex Sans"

    property int sessionIndex: sessionModel.lastIndex >= 0 ? sessionModel.lastIndex : 0
    property int userIndex: userModel.lastIndex >= 0 ? userModel.lastIndex : 0
    property string errorMessage: ""
    property bool showPassword: false
    property bool capsLockOn: false

    function currentUserName() {
        if (userBox.currentIndex >= 0 && userModel.count > 0) {
            return userBox.currentValue || ""
        }
        return userModel.lastUser || ""
    }

    function cycleSession() {
        if (sessionModel.count > 0) {
            sessionBox.currentIndex = (sessionBox.currentIndex + 1) % sessionModel.count
        }
    }

    function cycleUser() {
        if (userModel.count > 0) {
            userBox.currentIndex = (userBox.currentIndex + 1) % userModel.count
        }
    }

    function attemptLogin() {
        errorMessage = ""
        var user = currentUserName()
        if (!user) {
            errorMessage = "Select a user account to sign in."
            return
        }
        sddm.login(user, passwordInput.text, sessionBox.currentIndex)
    }

    Component.onCompleted: {
        // Keep the session seeded for software-only virtual GPUs, even before first login.
        var preferred = (config.DefaultSession || "hyprland").toLowerCase()
        if (sessionModel.count > 0 && sessionModel.lastIndex < 0) {
            for (var i = 0; i < sessionModel.count; i++) {
                var name = sessionBox.textAt(i).toLowerCase()
                if (name.indexOf(preferred) !== -1) {
                    sessionBox.currentIndex = i
                    break
                }
            }
        }
        passwordInput.forceActiveFocus()
    }

    Connections {
        target: sddm
        function onLoginFailed() {
            errorMessage = "Authentication failed. Please check your password."
            showPassword = false
            passwordInput.text = ""
            passwordInput.forceActiveFocus()
        }
        function onLoginSucceeded() {
            errorMessage = ""
        }
    }

    // Global keyboard shortcuts for fast keyboard-only login and session control
    Shortcut {
        sequence: "F1"
        onActivated: root.cycleSession()
    }
    Shortcut {
        sequence: "F2"
        onActivated: root.cycleUser()
    }
    Shortcut {
        sequence: "Escape"
        onActivated: {
            passwordInput.text = ""
            errorMessage = ""
            passwordInput.forceActiveFocus()
        }
    }
    Shortcut {
        sequence: "Ctrl+Alt+S"
        onActivated: if (sddm.canSuspend) sddm.suspend()
    }
    Shortcut {
        sequence: "Ctrl+Alt+R"
        onActivated: if (sddm.canReboot) sddm.reboot()
    }
    Shortcut {
        sequence: "Ctrl+Alt+P"
        onActivated: if (sddm.canPowerOff) sddm.powerOff()
    }

    // Original Nautical SVG sea-horizon wallpaper (scales cleanly to any HiDPI display)
    Image {
        id: wallpaper
        anchors.fill: parent
        source: config.Background || "/usr/share/nautical/wallpapers/nautical-light.svg"
        sourceSize.width: root.width
        sourceSize.height: root.height
        fillMode: Image.PreserveAspectCrop
        smooth: true
        asynchronous: false
    }

    // Subtle atmospheric veil for legibility
    Rectangle {
        anchors.fill: parent
        color: isDark ? "#33050B18" : "#22F8FBFF"
    }

    // Soft ambient blur halo behind login card (inset so square blur never peeks past rounded corners)
    FastBlur {
        anchors.fill: loginCard
        anchors.margins: 6
        source: ShaderEffectSource {
            sourceItem: wallpaper
            sourceRect: Qt.rect(loginCard.x + 6, loginCard.y + 6, loginCard.width - 12, loginCard.height - 12)
        }
        radius: 36
        transparentBorder: false
        visible: wallpaper.status === Image.Ready
    }

    // Live clock header
    Timer {
        interval: 1000
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: {
            var now = new Date()
            clockLabel.text = Qt.formatTime(now, "HH:mm")
            dateLabel.text = Qt.formatDate(now, "dddd, MMMM d")
        }
    }

    ColumnLayout {
        visible: parent.height >= 650
        anchors.top: parent.top
        anchors.topMargin: parent.height < 735 ? 14 : Math.max(28, parent.height * 0.065)
        anchors.horizontalCenter: parent.horizontalCenter
        spacing: 4

        Label {
            id: clockLabel
            Layout.alignment: Qt.AlignHCenter
            font.family: root.uiFont
            font.pixelSize: root.height < 735 ? 44 : 64
            font.weight: Font.DemiBold
            color: root.textPrimary
        }

        Label {
            id: dateLabel
            Layout.alignment: Qt.AlignHCenter
            font.family: root.uiFont
            font.pixelSize: 16
            font.weight: Font.Medium
            color: root.textMuted
        }
    }

    // Frosted glass sign-in card
    Rectangle {
        id: loginCard
        width: Math.min(430, parent.width - 48)
        implicitHeight: cardColumn.implicitHeight + 56
        anchors.centerIn: parent
        anchors.verticalCenterOffset: parent.height < 650 ? -20 : 24
        radius: 20
        color: root.glassFill
        border.color: root.glassBorder
        border.width: 1.5

        ColumnLayout {
            id: cardColumn
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 28
            spacing: 14

            // Brand emblem + title
            RowLayout {
                Layout.alignment: Qt.AlignHCenter
                spacing: 12

                Image {
                    source: config.BrandMark || "/usr/share/nautical/brand/nautical-star.svg"
                    sourceSize.width: 44
                    sourceSize.height: 44
                    Layout.preferredWidth: 44
                    Layout.preferredHeight: 44
                    smooth: true
                }

                ColumnLayout {
                    spacing: 2
                    Label {
                        text: "Nautical OS"
                        font.family: root.uiFont
                        font.pixelSize: 20
                        font.weight: Font.Bold
                        color: root.textPrimary
                    }
                    Label {
                        text: sddm.hostName
                        font.family: root.uiFont
                        font.pixelSize: 12
                        color: root.textMuted
                    }
                }
            }

            // User selector
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 6

                Label {
                    text: "Account (F2)"
                    font.family: root.uiFont
                    font.pixelSize: 12
                    font.weight: Font.Medium
                    color: root.textMuted
                }

                ComboBox {
                    id: userBox
                    Layout.fillWidth: true
                    Layout.preferredHeight: 42
                    model: userModel
                    textRole: "realName"
                    valueRole: "name"
                    currentIndex: root.userIndex
                    font.family: root.uiFont
                    font.pixelSize: 14
                    KeyNavigation.tab: passwordInput

                    background: Rectangle {
                        radius: 10
                        color: root.inputFill
                        border.color: userBox.activeFocus ? root.accentColor : root.glassBorder
                        border.width: userBox.activeFocus ? 2 : 1
                    }

                    contentItem: Text {
                        leftPadding: 12
                        rightPadding: 28
                        text: userBox.displayText || root.currentUserName()
                        font: userBox.font
                        color: root.textPrimary
                        verticalAlignment: Text.AlignVCenter
                        elide: Text.ElideRight
                    }
                }
            }

            // Password input
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 6

                RowLayout {
                    Layout.fillWidth: true
                    Label {
                        text: "Password"
                        font.family: root.uiFont
                        font.pixelSize: 12
                        font.weight: Font.Medium
                        color: root.textMuted
                    }
                    Item { Layout.fillWidth: true }
                    Label {
                        visible: root.capsLockOn
                        text: "Caps Lock is ON"
                        font.family: root.uiFont
                        font.pixelSize: 11
                        font.weight: Font.DemiBold
                        color: "#D97706"
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8

                    TextField {
                        id: passwordInput
                        Layout.fillWidth: true
                        Layout.preferredHeight: 44
                        placeholderText: "Enter password..."
                        placeholderTextColor: root.textMuted
                        echoMode: root.showPassword ? TextInput.Normal : TextInput.Password
                        color: root.textPrimary
                        font.family: root.uiFont
                        font.pixelSize: 14
                        focus: true
                        selectByMouse: true
                        leftPadding: 12
                        rightPadding: 12
                        KeyNavigation.tab: sessionBox
                        KeyNavigation.backtab: userBox

                        background: Rectangle {
                            radius: 10
                            color: root.inputFill
                            border.color: passwordInput.activeFocus ? root.accentColor : root.glassBorder
                            border.width: passwordInput.activeFocus ? 2 : 1
                        }

                        Keys.onReturnPressed: root.attemptLogin()
                        Keys.onEnterPressed: root.attemptLogin()
                        Keys.onPressed: function(event) {
                            if (event.key === Qt.Key_CapsLock) {
                                root.capsLockOn = !root.capsLockOn
                            }
                        }
                    }

                    Button {
                        id: revealButton
                        Layout.preferredWidth: 44
                        Layout.preferredHeight: 44
                        text: root.showPassword ? "Hide" : "Show"
                        font.family: root.uiFont
                        font.pixelSize: 11
                        onClicked: {
                            root.showPassword = !root.showPassword
                            passwordInput.forceActiveFocus()
                        }
                        background: Rectangle {
                            radius: 10
                            color: revealButton.hovered ? root.glassBorder : root.inputFill
                            border.color: root.glassBorder
                            border.width: 1
                        }
                        contentItem: Text {
                            text: revealButton.text
                            font: revealButton.font
                            color: root.textMuted
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                    }
                }
            }

            // Session selector
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 6

                Label {
                    text: "Session (F1)"
                    font.family: root.uiFont
                    font.pixelSize: 12
                    font.weight: Font.Medium
                    color: root.textMuted
                }

                ComboBox {
                    id: sessionBox
                    Layout.fillWidth: true
                    Layout.preferredHeight: 42
                    model: sessionModel
                    textRole: "name"
                    currentIndex: root.sessionIndex
                    font.family: root.uiFont
                    font.pixelSize: 14
                    KeyNavigation.tab: signInButton
                    KeyNavigation.backtab: passwordInput

                    background: Rectangle {
                        radius: 10
                        color: root.inputFill
                        border.color: sessionBox.activeFocus ? root.accentColor : root.glassBorder
                        border.width: sessionBox.activeFocus ? 2 : 1
                    }

                    contentItem: Text {
                        leftPadding: 12
                        rightPadding: 28
                        text: sessionBox.displayText
                        font: sessionBox.font
                        color: root.textPrimary
                        verticalAlignment: Text.AlignVCenter
                        elide: Text.ElideRight
                    }
                }
            }

            // Error message
            Label {
                visible: root.errorMessage.length > 0
                Layout.fillWidth: true
                text: root.errorMessage
                wrapMode: Text.WordWrap
                font.family: root.uiFont
                font.pixelSize: 12
                font.weight: Font.Medium
                color: root.dangerColor
            }

            // Primary Sign In button
            Button {
                id: signInButton
                Layout.fillWidth: true
                Layout.preferredHeight: 44
                text: "Sign In"
                font.family: root.uiFont
                font.pixelSize: 14
                font.weight: Font.DemiBold
                KeyNavigation.tab: suspendButton
                KeyNavigation.backtab: sessionBox
                onClicked: root.attemptLogin()
                Keys.onReturnPressed: root.attemptLogin()
                Keys.onEnterPressed: root.attemptLogin()

                background: Rectangle {
                    radius: 10
                    color: signInButton.down || signInButton.hovered ? root.accentHover : root.accentColor
                    border.color: signInButton.activeFocus ? root.textPrimary : "transparent"
                    border.width: signInButton.activeFocus ? 2 : 0
                }

                contentItem: Text {
                    text: signInButton.text
                    font: signInButton.font
                    color: root.accentFg
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
            }
        }
    }

    // Bottom keyboard hints + power controls bar
    Rectangle {
        anchors.bottom: parent.bottom
        anchors.bottomMargin: parent.height < 735 ? 12 : 28
        anchors.horizontalCenter: parent.horizontalCenter
        implicitWidth: bottomRow.implicitWidth + 32
        height: 44
        radius: 14
        color: root.glassFill
        border.color: root.glassBorder
        border.width: 1

        RowLayout {
            id: bottomRow
            anchors.centerIn: parent
            spacing: 14

            Label {
                text: root.width < 860 ? "F1  Session   •   F2  User" : "Tab  Navigate   •   F1  Session   •   F2  User   •   Enter  Sign in"
                font.family: root.uiFont
                font.pixelSize: 12
                color: root.textMuted
            }

            Rectangle {
                width: 1
                height: 18
                visible: suspendButton.visible || sddm.canReboot || sddm.canPowerOff
                color: root.glassBorder
            }

            Button {
                id: suspendButton
                visible: sddm.canSuspend
                text: "Sleep"
                font.family: root.uiFont
                font.pixelSize: 12
                KeyNavigation.tab: rebootButton
                onClicked: sddm.suspend()
                background: Rectangle {
                    radius: 8
                    color: suspendButton.hovered || suspendButton.activeFocus ? root.glassBorder : "transparent"
                }
                contentItem: Text {
                    text: suspendButton.text
                    font: suspendButton.font
                    color: root.textPrimary
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    leftPadding: 8
                    rightPadding: 8
                }
            }

            Button {
                id: rebootButton
                visible: sddm.canReboot
                text: "Restart"
                font.family: root.uiFont
                font.pixelSize: 12
                KeyNavigation.tab: powerOffButton
                onClicked: sddm.reboot()
                background: Rectangle {
                    radius: 8
                    color: rebootButton.hovered || rebootButton.activeFocus ? root.glassBorder : "transparent"
                }
                contentItem: Text {
                    text: rebootButton.text
                    font: rebootButton.font
                    color: root.textPrimary
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    leftPadding: 8
                    rightPadding: 8
                }
            }

            Button {
                id: powerOffButton
                visible: sddm.canPowerOff
                text: "Power Off"
                font.family: root.uiFont
                font.pixelSize: 12
                KeyNavigation.tab: userBox
                onClicked: sddm.powerOff()
                background: Rectangle {
                    radius: 8
                    color: powerOffButton.hovered || powerOffButton.activeFocus ? root.dangerColor : "transparent"
                }
                contentItem: Text {
                    text: powerOffButton.text
                    font: powerOffButton.font
                    color: powerOffButton.hovered ? "#FFFFFF" : root.textPrimary
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    leftPadding: 8
                    rightPadding: 8
                }
            }
        }
    }
}
