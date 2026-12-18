import QtQuick 2.15
import calamares.slideshow 1.0

Presentation {
    id: presentation
    function onActivate() { presentation.currentSlide = 0 }
    function onLeave() {}

    Rectangle {
        anchors.fill: parent
        color: "#080D16"
        z: -1
    }

    Slide {
        Rectangle {
            anchors.fill: parent
            color: "#080D16"

            Image {
                anchors.fill: parent
                source: "starfield.jpg"
                fillMode: Image.PreserveAspectCrop
                opacity: 0.34
            }

            Rectangle {
                anchors.centerIn: parent
                width: parent.width * 0.86
                height: slideColumn.implicitHeight + 48
                radius: 10
                color: "#D80F1726"
                border.color: "#1E2B42"
                border.width: 1

                Column {
                    id: slideColumn
                    anchors.centerIn: parent
                    width: parent.width - 48
                    spacing: 14

                    Image {
                        source: "mark.svg"
                        width: 68
                        height: 68
                        anchors.horizontalCenter: parent.horizontalCenter
                        fillMode: Image.PreserveAspectFit
                    }
                    Text {
                        width: parent.width
                        font.pixelSize: 24
                        font.weight: Font.DemiBold
                        color: "#E6EEF8"
                        text: qsTr("Starting Nautical for the first time")
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.WordWrap
                    }
                    Text {
                        width: parent.width
                        font.pixelSize: 15
                        color: "#8B9BB4"
                        text: qsTr("When setup finishes, remove the installation media and choose your new drive from the UEFI boot menu. Your existing boot order stays in place.")
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.WordWrap
                    }
                    Text {
                        width: parent.width
                        font.pixelSize: 14
                        color: "#8EC5FF"
                        text: qsTr("If you enabled disk encryption, enter your passphrase before signing in.")
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.WordWrap
                    }
                }
            }
        }
    }
}
