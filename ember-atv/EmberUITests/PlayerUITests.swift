import XCTest

/// The build's own check of the player, on an Apple TV simulator: plays the bundled test video and works the
/// remote through the controls, photographing each step (the pictures come back with the build, for checking that
/// nothing overlaps, gets stuck or loses its focus).
final class PlayerUITests: XCTestCase {
    private let remote = XCUIRemote.shared

    override func setUp() {
        continueAfterFailure = true
    }

    private func shot(_ name: String) {
        let a = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        a.name = name
        a.lifetime = .keepAlways
        add(a)
    }

    private func wait(_ s: Double) { Thread.sleep(forTimeInterval: s) }

    func testControls() {
        let app = XCUIApplication()
        app.launchArguments = ["-uitest-player"]
        app.launch()
        wait(8)
        shot("01 playing (title showing)")
        remote.press(.select)                // a click: pause and show the controls
        wait(1.5)
        shot("02 paused, controls up")
        remote.press(.right)                 // skip 10 s on
        wait(1.5)
        shot("03 after skipping 10 s")
        remote.press(.down)                  // onto the buttons
        wait(1)
        shot("04 on the Subtitles button")
        remote.press(.select)
        wait(1.5)
        shot("05 Subtitles menu")
        remote.press(.menu)
        wait(1.5)
        shot("06 back from the Subtitles menu")
        remote.press(.right)
        wait(1)
        remote.press(.select)
        wait(1.5)
        shot("07 Audio menu")
        remote.press(.menu)
        wait(1.5)
        remote.press(.right)
        wait(1)
        shot("08 on Report a problem")
        remote.press(.menu)                  // Back from the buttons: up to the timeline
        wait(1)
        shot("09 Back from the buttons: on the timeline")
        remote.press(.playPause)             // play again
        wait(6)
        shot("10 playing, controls gone")
        remote.press(.menu)                  // Back while playing: leaves the player
        wait(3)
        shot("11 after leaving the player")
        app.terminate()
    }

    func testSliding() {
        let app = XCUIApplication()
        app.launchArguments = ["-uitest-player", "-uitest-scrub"]
        app.launch()
        wait(9)                              // the app opens a slide by itself after 6 s
        shot("21 mid-slide: preview above the bar, bar above the buttons")
        remote.press(.right)                 // nudge 10 s while sliding
        wait(1.5)
        shot("22 mid-slide after a nudge")
        remote.press(.select)                // jump there
        wait(3)
        shot("23 after jumping")
        app.terminate()
    }

    /// The service pages (Netflix, Prime Video...): the opening, the page, and moving down and along the rows.
    func testLiveTV() {
        let app = XCUIApplication()
        app.launchArguments = ["-uitest-live"]
        app.launch()
        wait(2)
        // along the tab bar to Live TV (Home, Films, Series, Live TV)
        for _ in 0..<3 { remote.press(.right); wait(0.6) }
        wait(2.5)
        shot("live 1 page")
        remote.press(.down); wait(0.6)
        remote.press(.down); wait(2.5)
        shot("live 2 on a channel, playing in the corner")
        remote.press(.down); wait(0.5)
        remote.press(.right); wait(2.5)
        shot("live 3 along the row")
        // back along to the channel's logo (what's on now), and watch it
        for _ in 0..<8 { remote.press(.left); wait(0.5) }
        wait(1)
        shot("live 3b on the logo")
        remote.press(.select); wait(3)
        shot("live 4 full screen with the banner")
        wait(7)
        shot("live 5 full screen, banner gone")
        remote.press(.down); wait(2.5)
        shot("live 6 next channel")
        remote.press(.menu); wait(2)
        shot("live 7 back to the guide")
        for _ in 0..<5 { remote.press(.right); wait(0.5) }
        wait(1.5)
        shot("live 8 guide moved on")
        app.terminate()
    }

    func testProviderPages() {
        for key in ["netflix", "prime", "disney", "iplayer", "itvx", "channel4"] {
            let app = XCUIApplication()
            app.launchArguments = ["-uitest-provider", key]
            app.launch()
            wait(0.9)
            shot("\(key) 1 opening")
            wait(4)
            shot("\(key) 2 page")
            remote.press(.down)
            wait(1.5)
            shot("\(key) 3 first row")
            remote.press(.down)
            wait(1.5)
            shot("\(key) 4 second row")
            remote.press(.right)
            wait(0.5)
            remote.press(.right)
            wait(1.5)
            shot("\(key) 5 along the row")
            app.terminate()
        }
    }
}
