import QtQuick 2.15
import calamares.slideshow 1.0

Presentation {
    id: presentation
    function onActivate() { presentation.currentSlide = 0 }
    function onLeave() {}

    Slide {
        Column {
            anchors.centerIn: parent
            width: parent.width * 0.84
            spacing: 16

            Image {
                source: "mark.svg"
                width: 72
                height: 72
                anchors.horizontalCenter: parent.horizontalCenter
                fillMode: Image.PreserveAspectFit
            }
            Text {
                width: parent.width
                font.pixelSize: 25
                font.weight: Font.DemiBold
                color: "#192D48"
                text: qsTr("Starting Nautical for the first time")
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
            }
            Text {
                width: parent.width
                font.pixelSize: 16
                color: "#243E62"
                text: qsTr("When setup finishes, remove the installation media and choose your new drive from the UEFI boot menu. Your existing boot order stays in place.")
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
            }
            Text {
                width: parent.width
                font.pixelSize: 15
                color: "#335F99"
                text: qsTr("If you enabled disk encryption, enter your passphrase before signing in.")
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
            }
        }
    }
}
