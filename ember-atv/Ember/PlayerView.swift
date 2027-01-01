import SwiftUI
import UIKit
import AVKit
import AVFoundation
import CoreMedia

/// What the player screen shows and does: playback state from mpv, progress reports to lucapi,
/// giving up on a stream that won't start or keeps stalling, and the "Next episode" pop-up in the credits.
@MainActor
final class PlayerModel: ObservableObject, MPVEvents {
    @Published var pos: Double = 0
    @Published var dur: Double = 0
    @Published var paused = false
    @Published var buffering = true
    @Published var started = false
    @Published var controls = false
    @Published var subText = ""           // the current subtitle, drawn by Ember (text subtitles)
    @Published var ownSubs = false
    @Published var intro = false          // the title at the top for the first few seconds
    @Published var upNext = false
    @Published var countdown = 15
    @Published var tracks: [Track] = []
    @Published var subDelay: Double = 0
    @Published var subScale: Double = UserDefaults.standard.object(forKey: "subSize") as? Double ?? 1.0

    private(set) var core: PlayerCore = MPVCore()
    private var coreChosen = false
    /// Picks the engine for this stream, once, just before its picture is made.
    func prepareCore(youtube: Bool) -> PlayerCore {
        if !coreChosen {
            coreChosen = true
            core = PlayerEngine.make(youtube: youtube)
            core.events = self
            Diag.log("player: engine \(core.engineName)")
        }
        return core
    }
    private(set) var session: PlaySession?
    weak var store: Store?
    private var lastReport = Date.distantPast
    private var bufferingSince: Date?
    private var openedAt = Date()
    private var controlsUntil = Date.distantPast
    private var introUntil = Date.distantPast
    private var creditsWanted = false
    private var creditsChapter: Double?        // when the file marks where the credits start
    @Published var autoNext = false            // counting down to the next episode (only when the credits are marked)
    private var lastSkip = Date.distantPast
    private var skipStreak = 0
    private var skipTarget: Double?
    private var skipDir: Double = 0
    // sliding a finger on the remote's touch surface: where you'd land, and a picture of it
    @Published var scrubTo: Double?
    @Published var preview: UIImage?
    @Published var previewAt: Double = -1
    private var thumbs: Thumbnailer?
    private var playAfterScrub = false
    var lastScrub = Date.distantPast
    private var done = false
    private var ticker: Task<Void, Never>?
    private var observers: [NSObjectProtocol] = []
    private var switching = false        // the TV is changing mode (frame rate / HDR): playback held meanwhile
    // watch together
    @Published var tgNote: String?
    private var tgRoom: String?
    private var tgWantHost = false, tgMade = false, tgBusy = false
    private var tgSince = -2              // -2: not said hello yet; -1: first look (don't replay what happened before)
    private var tgQuietUntil = Date.distantPast, tgReadyAt = Date.distantFuture
    private var tgLastPos: Double?, tgLastAt = Date(), tgLastFix = Date.distantPast

    func begin(_ s: PlaySession, store: Store) {
        guard session == nil else { return }
        // the build's own player test (EmberUITests): open a slide by itself, to photograph the timeline mid-slide
        if ProcessInfo.processInfo.arguments.contains("-uitest-scrub") {
            Task { @MainActor [weak self] in
                try? await Task.sleep(nanoseconds: 6_000_000_000)
                self?.scrubBegin()
                self?.scrubMove(400, velocity: 0)
            }
        }
        Diag.log("player: \(s.title) · stream \(s.n + 1) of \(s.ranked.count) · \(s.stream.badges.joined(separator: " ")) · \(s.stream.label)")
        Diag.startedPlaying(s.title)
        session = s
        self.store = store
        core.events = self
        if s.together == "host" { tgWantHost = true } else if !s.together.isEmpty { tgRoom = s.together }
        openedAt = Date()
        ticker = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 1_000_000_000)
                self?.tick()
            }
        }
        // Home pressed or the TV went to sleep: save the exact spot so the PC can carry on from it
        let nc = NotificationCenter.default
        observers.append(nc.addObserver(forName: UIApplication.willResignActiveNotification, object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor in self?.report("paused"); self?.core.pause() }
        })
    }

    var hasNext: Bool { session?.next != nil || !(session?.yt?.queue.isEmpty ?? true) }
    var isYouTube: Bool { session?.yt != nil }
    private var sponsorSkipped = Set<Int>()
    var title: String { session?.title ?? "" }

    // MARK: mpv

    func mpvTime(_ t: Double) { pos = t }
    func mpvSubText(_ s: String) {
        let t = Subtitles.tidy(s)
        if t != subText { subText = t }
    }
    func mpvSubCodec(_ c: String) {
        let picture = ["hdmv_pgs_subtitle", "pgssub", "dvd_subtitle", "dvdsub", "dvb_subtitle", "dvbsub", "xsub"].contains(c.lowercased())
        let mine = !c.isEmpty && !picture
        if mine != ownSubs || c.isEmpty {
            ownSubs = mine
            core.subtitlesDrawnByEmber(mine)
        }
        Diag.log("subs: \(c.isEmpty ? "off" : c) · drawn by \(mine ? "Ember" : "mpv")")
    }
    func mpvDuration(_ d: Double) { dur = d }
    /// Keeps the screensaver away while a stream is playing (mpv doesn't tell tvOS, as Apple's own player does).
    /// Paused, stopped or finished: the Apple TV can sleep again as normal.
    private func stayAwake(_ on: Bool) {
        DispatchQueue.main.async { UIApplication.shared.isIdleTimerDisabled = on }
    }

    func mpvPaused(_ p: Bool) {
        paused = p
        stayAwake(!p && !done)
        if switching { return }
        if p && started && !done { report("paused") }
        if started && !done { tgSend(p ? "pause" : "play") }
        if p { showControls(for: 3600) } else { showControls() }
    }
    func mpvBuffering(_ b: Bool) {
        buffering = b
        bufferingSince = b && started ? Date() : nil
    }
    func mpvStarted() {
        if !started {
            Diag.log("playing: \(core.int("video-params/w"))x\(core.int("video-params/h")) \(core.string("video-params/gamma") ?? "?") \(String(format: "%.3f", core.double("container-fps")))fps \(core.string("audio-codec-name") ?? "") \(core.string("audio-params/channel-count") ?? "")ch")
            tracks = core.tracks()
            creditsChapter = findCreditsChapter()
            if session?.trailer != true { intro = true; introUntil = Date().addingTimeInterval(13) }
            matchDisplay()
            setupTracks()
            #if os(tvOS)
            limitBrightMaster()      // the Apple TV only: the iPhone's screen isn't an HDR TV
            #endif
        }
        started = true
        stayAwake(!paused && !done)
        buffering = false
        bufferingSince = nil
    }
    func mpvEnded(error: Bool) {
        guard !done else { return }
        if error { return fail(started ? "kept stalling" : "wouldn't play") }
        // a two-minute "this file is unavailable" video from the service instead of the episode: try the next stream
        if let s = session, !s.trailer, s.yt == nil, dur > 0, dur < 180, (s.meta.runtimeMinutes ?? 30) >= 10 {
            return fail("was unavailable")
        }
        // the stream just stopped well before the end (the connection dropped and the player took it as the end of
        // the file): don't count it as watched or drop back to the details page - carry on from here on the next stream
        if let s = session, !s.trailer, s.yt == nil, started, dur > 600, pos < dur - 300, pos / dur < 0.9 {
            Diag.log("player: ended early at \(Int(pos))s of \(Int(dur))s")
            return fail("stopped early")
        }
        report("stopped", finished: true)
        finish(hasNext ? .next : .stopped)
    }

    // MARK: every second

    private func tick() {
        guard !done else { return }
        let now = Date()
        // 25 s to open the file; once it's open (its length known) and it's still getting going, e.g. finding a
        // point 1 h 49 in a 60 GB remux, up to 75 s: 25 s was failing good streams when resuming late in big files
        if !started && now.timeIntervalSince(openedAt) > (dur > 0 ? 75 : 25) {
            Diag.log("player: no picture after \(Int(now.timeIntervalSince(openedAt)))s (file \(dur > 0 ? "open" : "not open"), cached \(core.string("demuxer-cache-duration") ?? "?")s)")
            return fail("wouldn't start")
        }
        if let b = bufferingSince, now.timeIntervalSince(b) > 12 { return fail("kept stalling") }
        if started && !paused && now.timeIntervalSince(lastReport) > 15 { report("playing") }
        if controls && now > controlsUntil && !paused { controls = false }
        // a slide left open (finger lifted, never clicked) for half a minute: back to where it was, playing again
        if scrubbing && now.timeIntervalSince(lastScrub) > 30 { scrubCancel() }
        if intro && now > introUntil { intro = false }
        creditsTick()
        sponsorTick()
        togetherTick()
        // once a minute while playing: how smoothly it's going (dropped and late frames), for the log on lucapi
        ticks += 1
        smoothTick()
        if started && !paused { dropHist.append(dropped()); if dropHist.count > 121 { dropHist.removeFirst() } }
        if started && !paused && ticks % 60 == 0 {
            Diag.log("frames: \(String(format: "%.3f", core.double("container-fps")))fps on a \(String(format: "%.2f", core.double("display-fps")))Hz screen, dropped \(core.int("frame-drop-count")) + \(core.int("decoder-frame-drop-count")) decoding, late \(core.int("vo-delayed-frame-count")), mistimed \(core.int("mistimed-frame-count")), sync \(core.string("video-sync") ?? "?"), a/v \(String(format: "%+.3f", core.double("avsync")))s, sound delay \(Int(audioDelay * 1000))ms")
        }
    }
    private var ticks = 0
    private var dropHist: [Int] = []

    // MARK: smooth picture
    // With HDR output on (the default), HDR goes to the TV as HDR and none of this is needed. Only when it's
    // converted to a normal picture (HDR output off, or the TV not in HDR) can the conversion fall behind on a big
    // 4K stream: then, if frames keep dropping, the costly brightness measuring is switched off. Logged on lucapi.
    private var lightOn = false
    private var dropMark = -1
    private var dropStrikes = 0
    private func dropped() -> Int {
        core.int("frame-drop-count") + core.int("decoder-frame-drop-count") + core.int("vo-delayed-frame-count")
    }
    private func smoothTick() {
        guard started, !paused, !lightOn, !buffering, ticks % 3 == 0,
              (core.string("video-params/gamma") ?? "") == "pq" || (core.string("video-params/gamma") ?? "") == "hlg",
              core.string("video-target-params/gamma").map({ $0 != "pq" && $0 != "hlg" }) ?? true else { return }
        let d = dropped()
        defer { dropMark = d }
        guard dropMark >= 0 else { return }
        if d - dropMark > 10 { dropStrikes += 1 } else { dropStrikes = 0 }
        if dropStrikes >= 2 { goLight("\(d - dropMark) frames dropped in 3 s") }
    }
    private func goLight(_ why: String) {
        lightOn = true
        Diag.log("smooth picture: on (\(why))")
        core.set("hdr-compute-peak", "no")
        core.set("hdr-contrast-recovery", "0")
    }

    /// Where the credits start, when the file's chapters say so ("Credits", "End Credits", "Outro"...).
    private func findCreditsChapter() -> Double? {
        let n = core.int("chapter-list/count")
        guard n > 1 else { return nil }
        for i in (0..<n).reversed() {
            let t = (core.string("chapter-list/\(i)/title") ?? "").lowercased()
            if t.contains("credit") || t.contains("outro") || t == "ending" || t == "end" {
                let at = core.double("chapter-list/\(i)/time")
                if at > 0 { return at }
            }
        }
        return nil
    }

    /// Next episode. If the file marks its credits, the card appears there and counts down from 15.
    /// Streams mostly don't say, and guessing cut the end off shows that play right to the last seconds
    /// (Law & Order: SVU), so otherwise the card only appears for the last 20 seconds and the next episode
    /// starts when this one has actually finished.
    /// YouTube: jump over the sponsor reads SponsorBlock knows about (each once; going back into one plays it).
    private func sponsorTick() {
        guard let y = session?.yt, started, !paused else { return }
        for (i, seg) in y.sponsor.enumerated() where !sponsorSkipped.contains(i) && pos >= seg[0] && pos < seg[1] - 1 {
            sponsorSkipped.insert(i)
            core.seek(to: seg[1])
            tgSay("Skipped sponsor")
            return
        }
    }

    private func creditsTick() {
        guard session?.yt == nil, hasNext, started, dur > 300 else { return }
        let marked = creditsChapter
        let creditsAt = marked ?? (dur - 20)
        if pos < creditsAt {
            if upNext { upNext = false }
            creditsWanted = false
            return
        }
        if creditsWanted { return }
        if !upNext {
            upNext = true
            autoNext = marked != nil
            countdown = 15
            controls = false
        } else if autoNext && !paused {
            countdown -= 1
            if countdown <= 0 { playNext() }
        }
    }

    // MARK: actions

    func showControls(for seconds: Double = 5) {
        controls = true
        controlsUntil = Date().addingTimeInterval(seconds)
    }
    // MARK: scrubbing with the touch surface (like Apple's player): slide to look, click to jump, Back to stay

    var scrubbing: Bool { scrubTo != nil }

    func scrubBegin() {
        guard started, dur > 0, !done, !upNext else { return }
        lastScrub = Date()
        if scrubTo == nil {
            swipeSpeed = 0
            Diag.log("player: slide started at \(Int(pos))s")
            skipTarget = nil
            skipStreak = 0
            scrubTo = pos
            playAfterScrub = !paused
            core.pause()
            if thumbs == nil, let s = session, let u = URL(string: s.stream.url) {
                let t = Thumbnailer(url: u)
                t.onImage = { [weak self] at, img in
                    guard let self, self.scrubTo != nil else { return }
                    self.preview = img
                    self.previewAt = at
                }
                thumbs = t
            }
            thumbs?.request(pos)
        }
        showControls(for: 3600)
    }

    /// dx: how far the finger moved. Like YouTube's: a slow slide is fine-grained (a whole swipe across the surface
    /// moves about 2.5% of the film, at least a minute), and the faster you swipe the further it goes (up to about a
    /// third of the film a swipe). The speed is smoothed, so one jittery reading doesn't fling the marker.
    private var swipeSpeed: CGFloat = 0
    func scrubMove(_ dx: CGFloat, velocity: CGFloat) {
        guard let t = scrubTo, dur > 0 else { return }
        lastScrub = Date()
        swipeSpeed = swipeSpeed * 0.75 + abs(velocity) * 0.25
        let base = max(60, dur * 0.025) / 1500
        let gain = 1 + min(13, pow(Double(swipeSpeed) / 1200, 2) * 6)
        let to = max(0, min(dur - 2, t + Double(dx) * base * gain))
        scrubTo = to
        thumbs?.request(to)
        showControls(for: 3600)
    }

    func scrubEnded() { lastScrub = Date(); panTravel = 0 }

    // A touch on the remote's surface only becomes a slide once the finger has really moved sideways: resting a
    // thumb on it (or picking the remote up) used to start one, which paused the film and waited for a click, so
    // Play/Pause then seemed to need several presses.
    private var panTravel: CGFloat = 0
    func panBegan() { panTravel = 0; scrubBegin() }   // the touch handler only says "began" after a deliberate sideways slide
    func panMoved(_ dx: CGFloat, velocity: CGFloat) {
        if !scrubbing { scrubBegin() }
        scrubMove(dx, velocity: velocity)
    }

    func scrubCommit() {
        guard let t = scrubTo else { return }
        Diag.log("player: scrubbed to \(Int(t))s")
        core.command(["seek", String(format: "%.1f", t), "absolute"])
        pos = t
        skipTarget = nil   // a quick press straight after mustn't jump from where the presses had got to before
        skipStreak = 0
        endScrub()
    }

    func scrubCancel() {
        Diag.log("player: slide cancelled")
        endScrub()
    }

    private func endScrub() {
        scrubTo = nil
        preview = nil
        previewAt = -1
        lastScrub = Date()
        if playAfterScrub { core.play() }
        playAfterScrub = false
        showControls()
    }

    /// Left/right on the timeline. Pressing (or holding) quickly speeds up: 10 s, then 30 s, then 1 and 2 minutes a press.
    func skip(_ s: Double) {
        // the move that ends a slide on the touch surface isn't a skip
        if Date().timeIntervalSince(lastScrub) < 0.5 { return }
        // while sliding, a press on the left or right of the remote nudges the marker 10 s, for the last bit of aim
        if let t = scrubTo {
            let to = max(0, min(dur - 2, t + s))
            scrubTo = to
            thumbs?.request(to)
            showControls(for: 3600)
            return
        }
        let now = Date()
        let dir: Double = s < 0 ? -1 : 1
        if now.timeIntervalSince(lastSkip) < 0.7 && dir == skipDir { skipStreak += 1 } else { skipStreak = 0; skipTarget = nil }
        lastSkip = now
        skipDir = dir
        let step = skipStreak < 3 ? 10.0 : skipStreak < 7 ? 30.0 : skipStreak < 12 ? 60.0 : 120.0
        let from = skipTarget ?? pos
        let to = max(0, min(dur > 0 ? dur - 2 : from + step, from + (s < 0 ? -step : step)))
        skipTarget = to
        core.command(["seek", String(format: "%.1f", to), "absolute+keyframes"])
        pos = to
        showControls()
        let mine = now
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) { [weak self] in
            guard let self, self.lastSkip == mine else { return }
            self.skipTarget = nil
            self.skipStreak = 0
        }
    }
    func togglePause() {
        if scrubbing { scrubCommit(); return }
        core.togglePause()
    }
    func refreshTracks() { tracks = core.tracks(); subDelay = core.double("sub-delay") }
    func selectSubtitle(_ t: Track?) {
        core.set("sid", t.map { String($0.id) } ?? "no")
        remember("sub", t.map { $0.lang.isEmpty ? "und" : $0.lang } ?? "off")
        refreshTracks()
        resync()
    }
    func selectAudio(_ t: Track) {
        core.set("aid", String(t.id))
        remember("audio", t.lang)
        refreshTracks()
        resync()
    }
    /// Switching a track makes the player re-read the stream around where you are, and on some streams the sound
    /// came back a little out of step with the picture. A seek to exactly where you are lines them up again.
    private func resync() {
        guard started else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { [weak self] in
            self?.core.command(["seek", "0", "relative+exact"])
        }
    }
    func setSubScale(_ v: Double) {
        subScale = v
        core.set("sub-scale", String(v))
        UserDefaults.standard.set(v, forKey: "subSize")
    }
    /// Sound earlier/later for this Apple TV (a soundbar adds its own delay); kept for every video.
    @Published var audioDelay = UserDefaults.standard.double(forKey: "audioDelay")
    func nudgeAudio(_ by: Double) {
        audioDelay = by == 0 ? 0 : ((audioDelay + by) * 1000).rounded() / 1000   // (was stuck at ±40 ms)
        UserDefaults.standard.set(audioDelay, forKey: "audioDelay")
        core.set("audio-delay", String(audioDelay))
        Diag.log("player: sound sync set to \(Int(audioDelay * 1000)) ms")
    }

    // MARK: Report a problem

    /// Everything about this moment that helps work out what went wrong, sent to lucapi with the log.
    func reportProblem(focus: String) {
        guard let s = session else { return }
        var st: [String: Any] = [
            "app": Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "",
            "title": s.title, "stream": s.stream.label, "badges": s.stream.badges.joined(separator: " "),
            "host": URL(string: s.stream.url)?.host ?? "", "position": pos, "duration": dur,
            "paused": paused, "buffering": buffering, "scrubbing": scrubbing, "controls": controls,
            "upNext": upNext, "focus": focus, "soundDelay": audioDelay, "subDelay": subDelay,
            "tracks": tracks.map { "\($0.type) \($0.id) \($0.label)\($0.selected ? " (on)" : "")" }]
        for p in ["video-params/w", "video-params/h", "video-params/gamma", "video-params/primaries", "video-format",
                  "hwdec-current", "container-fps", "display-fps", "estimated-display-fps", "avsync", "video-sync",
                  "audio-codec-name", "audio-params/channel-count", "current-ao", "sid", "aid", "frame-drop-count",
                  "decoder-frame-drop-count", "vo-delayed-frame-count", "mistimed-frame-count",
                  "demuxer-cache-duration", "cache-buffering-state", "target-colorspace-hint", "override-display-fps",
                  "vsync-ratio", "vsync-jitter", "display-sync-active", "estimated-vf-fps", "current-vo",
                  "video-target-params/gamma", "video-target-params/w", "video-target-params/primaries", "video-target-params/sig-peak", "video-target-params/max-luma", "video-params/primaries", "video-params/sig-peak", "video-params/max-luma", "video-params/max-cll", "video-params/max-fall", "video-params/min-luma", "video-params/colormatrix", "video-params/colorlevels", "tone-mapping", "target-peak", "target-trc", "target-prim", "hdr-compute-peak", "swapchain-depth", "cache-speed", "demuxer-cache-state/raw-input-rate", "video-bitrate", "audio-bitrate", "paused-for-cache"] {
            st[p] = core.string(p) ?? ""
        }
        st["screenFps"] = UIScreen.main.maximumFramesPerSecond
        // how late the sound reaches the speakers after it leaves the Apple TV (TV, soundbar), as tvOS sees it
        let au = AVAudioSession.sharedInstance()
        st["outputLatency"] = au.outputLatency
        st["ioBuffer"] = au.ioBufferDuration
        st["audioRoute"] = au.currentRoute.outputs.map { "\($0.portType.rawValue) \($0.portName) ch\($0.channels?.count ?? 0)" }.joined(separator: ", ")
        // frames dropped in each second of the last two minutes: shows whether it's steady or in bursts
        st["dropsPerSecond"] = zip(dropHist.dropFirst(), dropHist).map { $0 - $1 }.map(String.init).joined(separator: " ")
        Diag.log("report: sent from the player at \(Int(pos))s (focus \(focus))")
        Task {
            try? await Task.sleep(nanoseconds: 800_000_000)   // the log line above reaches lucapi first
            let ok = (try? await API.post("/report", ["device": API.deviceName, "state": st], timeout: 15)) != nil
            tgSay(ok ? "Reported. Tell Claude roughly when." : "Couldn't reach lucapi to send the report.")
        }
    }

    func nudgeSubs(_ by: Double) {
        if by == 0 { core.set("sub-delay", "0") } else { core.command(["add", "sub-delay", String(by)]) }
        refreshTracks()
    }

    // MARK: audio and subtitle choices, remembered per film or show

    private var tracksKey: String { "tracks:\(session?.meta.id ?? "")" }
    private func remember(_ k: String, _ v: String) {
        guard session?.trailer == false else { return }
        var d = UserDefaults.standard.dictionary(forKey: tracksKey) as? [String: String] ?? [:]
        d[k] = v
        UserDefaults.standard.set(d, forKey: tracksKey)
    }

    /// Your last choices for this show (or film) put back; English subtitles fetched from OpenSubtitles
    /// (the same source as Stremio's) when the file has none of its own.
    private func setupTracks() {
        guard let s = session, !s.trailer, s.yt == nil else { return }
        let saved = UserDefaults.standard.dictionary(forKey: tracksKey) as? [String: String] ?? [:]
        if let a = saved["audio"], !a.isEmpty, let t = tracks.first(where: { $0.type == "audio" && $0.lang == a && !$0.selected }) {
            core.set("aid", String(t.id))
        }
        // subtitles: full English by default (not the forced-only track); your choice for this title wins (Off stays off)
        let sub = saved["sub"] ?? "eng"
        if sub == "off" { core.set("sid", "no") }
        else if let t = tracks.first(where: { $0.type == "sub" && $0.lang == sub && !$0.forced })
                    ?? (["en", "eng"].contains(sub) ? tracks.first(where: { $0.type == "sub" && !$0.forced && ["en", "eng"].contains($0.lang) }) : nil) {
            core.set("sid", String(t.id))
        }
        let english = tracks.contains { $0.type == "sub" && !$0.forced && ["en", "eng"].contains($0.lang) }
        if !english {
            let wantNow = ["en", "eng"].contains(sub)
            let type = s.meta.isSeries ? "series" : "movie"
            let id = s.season != nil ? "\(s.meta.id):\(s.season!):\(s.episode ?? 1)" : s.meta.id
            Task {
                guard let j = try? await API.get("https://opensubtitles-v3.strem.io/subtitles/\(type)/\(id).json", timeout: 12) else { return }
                let eng = j.arr("subtitles").filter { ["eng", "en"].contains(($0.str("lang") ?? "").lowercased()) }.compactMap { $0.str("url") }
                Diag.log("subs: adding \(min(3, eng.count)) from OpenSubtitles")
                for (i, u) in eng.prefix(3).enumerated() {
                    core.commandAsync(["sub-add", u, i == 0 && wantNow ? "select" : "auto", "OpenSubtitles \(i + 1)", "eng"])
                }
                try? await Task.sleep(nanoseconds: 3_000_000_000)
                refreshTracks()
            }
        }
        refreshTracks()
    }

    // MARK: the TV's picture mode follows the video (frame rate, HDR), when "Match Content" is on in the Apple TV's settings

    #if os(tvOS)
    /// The TV's picture-mode switcher. Asked for carefully: if it isn't there, Ember just doesn't switch (it used to crash).
    private var displayManager: AVDisplayManager? {
        guard let win = UIApplication.shared.connectedScenes.compactMap({ ($0 as? UIWindowScene)?.keyWindow }).first,
              win.responds(to: NSSelectorFromString("avDisplayManager")) else {
            Diag.log("tv mode: switching isn't available")
            return nil
        }
        return win.avDisplayManager
    }

    private func matchDisplay() {
        guard let dm = displayManager, dm.isDisplayCriteriaMatchingEnabled else {
            Diag.log("tv mode: Match Content is off")
            tellScreenRate(0)
            return
        }
        let gamma = core.string("video-params/gamma") ?? ""
        let w = core.int("video-params/w"), h = core.int("video-params/h")
        let fps = core.double("container-fps")
        guard w > 0, h > 0 else { return }
        // Dolby Vision is shown as HDR10 by mpv, so the TV is asked for HDR10 then (not Dolby Vision mode)
        let hdr = gamma == "pq" || gamma == "hlg"
        let transfer = gamma == "pq" ? kCMFormatDescriptionTransferFunction_SMPTE_ST_2084_PQ
            : gamma == "hlg" ? kCMFormatDescriptionTransferFunction_ITU_R_2100_HLG : kCMFormatDescriptionTransferFunction_ITU_R_709_2
        let ext: [String: Any] = [
            kCMFormatDescriptionExtension_TransferFunction as String: transfer,
            kCMFormatDescriptionExtension_ColorPrimaries as String: hdr ? kCMFormatDescriptionColorPrimaries_ITU_R_2020 : kCMFormatDescriptionColorPrimaries_ITU_R_709_2,
            kCMFormatDescriptionExtension_YCbCrMatrix as String: hdr ? kCMFormatDescriptionYCbCrMatrix_ITU_R_2020 : kCMFormatDescriptionYCbCrMatrix_ITU_R_709_2,
        ]
        var fd: CMFormatDescription?
        CMVideoFormatDescriptionCreate(allocator: kCFAllocatorDefault, codecType: kCMVideoCodecType_HEVC,
                                       width: Int32(w), height: Int32(h), extensions: ext as CFDictionary, formatDescriptionOut: &fd)
        guard let fd else { return }
        Diag.log("tv mode: asking for \(String(format: "%.3f", fps))Hz \(hdr ? gamma : "SDR")")
        dm.preferredDisplayCriteria = AVDisplayCriteria(refreshRate: Float(fps), formatDescription: fd)
        // hold playback while the TV changes mode, so nothing is missed in the blank second or two
        switching = true
        core.pause()
        Task {
            try? await Task.sleep(nanoseconds: 500_000_000)
            for _ in 0..<50 where dm.isDisplayModeSwitchInProgress { try? await Task.sleep(nanoseconds: 150_000_000) }
            switching = false
            tellScreenRate(fps)
            core.play()
        }
    }
    /// Films mastered brighter than the TV (Harry Potter's 4K masters: 4000 nits) blew out the whites: the Apple TV
    /// doesn't pass the film's brightness data to the TV, so the LG clipped everything over its limit. For those
    /// only, the player brings them down to 1000 nits itself; everything else goes to the TV untouched.
    @Published var filmPeak: Double = 0      // nits the film is mastered to (0: not HDR to the TV)
    @Published var highlightLimit = UserDefaults.standard.integer(forKey: "hdrLimit")   // 0: automatic (1000)
    private func limitBrightMaster() {
        guard core.string("video-target-params/gamma") == "pq" else { return }   // TV in HDR (else mpv tone-maps anyway)
        filmPeak = core.double("video-params/max-luma")
        applyHighlights()
    }
    /// How bright the brightest parts may go, chosen in the Audio & picture menu and kept on this Apple TV: lower
    /// keeps more detail in the very brightest things (faces in glowing ghosts) if the TV is still clipping them.
    func setHighlights(_ nits: Int) {
        highlightLimit = nits
        UserDefaults.standard.set(nits, forKey: "hdrLimit")
        applyHighlights()
    }
    private func applyHighlights() {
        guard filmPeak > 0 else { return }
        let limit = Double(highlightLimit == 0 ? 1000 : highlightLimit)
        let on = filmPeak > limit * 1.1
        core.set("target-peak", on ? String(Int(limit)) : "auto")
        Diag.log("hdr: film mastered to \(Int(filmPeak)) nits, \(on ? "brought down to \(Int(limit))" : "sent as it is")")
    }

    /// mpv can't read the TV's refresh rate on the Apple TV (display-fps was blank in your report), so it can't
    /// line frames up with the screen and drops some. Tell it: the TV's current mode, exactly the film's rate when
    /// Match Frame Rate has switched the TV to it.
    private func tellScreenRate(_ fps: Double) {
        let screen = Double(UIScreen.main.maximumFramesPerSecond)
        let rate = fps > 0 && abs(screen - fps) < 1 ? fps : screen
        guard rate > 0 else { return }
        core.set("override-display-fps", String(format: "%.6f", rate))
        Diag.log("tv mode: screen at \(String(format: "%.3f", rate))Hz (screen says \(Int(screen))), told the player")
    }

    private func resetDisplay() { displayManager?.preferredDisplayCriteria = nil }
    #else
    private func matchDisplay() {}        // iPhone: no TV to switch
    private func resetDisplay() {}
    #endif
    func watchCredits() { creditsWanted = true; upNext = false }
    func playNext() {
        guard !done else { return }
        report("stopped", finished: true)
        finish(.next)
    }
    func stop() {
        guard !done else { return }
        report("stopped")
        finish(.stopped)
    }

    private func fail(_ why: String) {
        guard !done else { return }
        Diag.log("player: stream \(why)")
        if started && pos > 60 { report("stopped") }
        finish(.failed(why, started ? pos : (session?.start ?? 0)))
    }

    private func finish(_ how: PlayEnd) {
        if let room = tgRoom { API.fire("/together/\(room)", tgBody("bye")) }
        done = true
        stayAwake(false)
        Diag.log("player: closing (\(how))")
        Diag.stoppedPlaying()
        if case .next = how {} else { resetDisplay() }   // straight into the next episode: stay in this mode
        ticker?.cancel()
        thumbs?.close()
        thumbs = nil
        for o in observers { NotificationCenter.default.removeObserver(o) }
        observers = []
        core.shutdown()
        store?.playerEnded(how)
    }

    /// Where you are, to lucapi (the same report Ember PC and Ember TV send); lucapi passes it on to Trakt.
    // MARK: watch together
    // together "host": start a room once the stream's playing; a code: join it. Pause / play / seek go to everyone in
    // the room through lucapi; the host says where it is every second, and anyone 2 s off jumps back in line.

    static var togetherWho: String {
        if let w = UserDefaults.standard.string(forKey: "togetherWho") { return w }
        let w = "atv-" + String(UUID().uuidString.prefix(8)).lowercased()
        UserDefaults.standard.set(w, forKey: "togetherWho")
        return w
    }

    private func tgBody(_ action: String) -> JSON {
        ["who": Self.togetherWho, "name": API.deviceName, "action": action, "pos": pos]
    }

    private func tgSend(_ action: String) {
        guard let room = tgRoom, Date() >= tgQuietUntil, Date() >= tgReadyAt else { return }   // from the room, or start-up
        API.fire("/together/\(room)", tgBody(action))
    }

    private func tgQuiet() { tgQuietUntil = Date().addingTimeInterval(1.5) }

    private func tgSay(_ s: String) {
        tgNote = s
        Task { try? await Task.sleep(nanoseconds: 3_000_000_000); if tgNote == s { tgNote = nil } }
    }

    private func tgSeek(_ to: Double) {
        tgQuiet()
        core.seek(to: max(0, to))
        tgLastPos = to
    }

    private func togetherTick() {
        guard tgWantHost || tgRoom != nil, started, !done else { return }
        // a skip made here (the position jumped): the others follow
        let now = Date()
        if let last = tgLastPos {
            let expected = last + (paused ? 0 : now.timeIntervalSince(tgLastAt))
            if abs(pos - expected) > 3 { tgSend("seek") }
        }
        tgLastPos = pos
        tgLastAt = now
        guard !tgBusy else { return }
        guard let room = tgRoom else {   // hosting: make the room now the stream's really playing
            guard !tgMade, pos >= 1, let s = session else { return }
            tgMade = true
            tgBusy = true
            var meta: JSON = ["id": s.meta.id, "type": s.meta.isSeries ? "series" : "movie", "name": s.meta.name, "epTitle": s.epTitle]
            if let se = s.season, let ep = s.episode { meta["season"] = se; meta["episode"] = ep }
            var b = tgBody("start")
            b["url"] = s.stream.url
            b["paused"] = paused
            b["meta"] = meta
            b["title"] = s.title
            Task {
                let code = (try? await API.post("/together/start", b, timeout: 6))?.str("code")
                tgBusy = false
                if let code { tgRoom = code; tgSay("Watching together: your other Ember devices are being asked to join") }
                else { tgSay("Couldn't start watching together (lucapi didn't answer)") }
            }
            return
        }
        let hello = tgSince == -2
        if hello { tgSince = -1 }
        let since = max(tgSince, 0)
        tgBusy = true
        Task {
            if hello { _ = try? await API.post("/together/\(room)", tgBody("hello"), timeout: 4) }
            let j = try? await API.feedGet("/together/\(room)?since=\(since)&who=\(API.q(Self.togetherWho))", timeout: 4)
            tgBusy = false
            if hello { tgReadyAt = Date().addingTimeInterval(3) }
            if let j { tgApply(j) }
        }
    }

    private func tgApply(_ j: JSON) {
        guard !done, j["gone"] == nil else { return }
        let n = j.int("n") ?? 0
        if tgSince == -1 { tgSince = n }   // don't replay what happened before you joined
        else {
            tgSince = n
            for ev in j.arr("events") {
                let a = ev.str("action") ?? "", who = ev.str("name") ?? "Ember", p = ev.dbl("pos") ?? 0
                let far = abs(pos - p) > 2
                tgQuiet()
                switch a {
                case "pause": if far { tgSeek(p) }; core.pause(); tgSay("Paused by \(who)")
                case "play": if far { tgSeek(p) }; core.play(); tgSay("Playing (\(who))")
                case "seek": tgSeek(p); tgSay("\(who) skipped")
                case "hello": tgSay("\(who) joined")
                case "bye": tgSay("\(who) left")
                default: break
                }
            }
        }
        let host = (j["you_host"] as? Bool) ?? false
        if !host && Date() >= tgQuietUntil {   // in step with the host
            let shouldPause = (j["paused"] as? Bool) ?? false
            if shouldPause != paused { tgQuiet(); shouldPause ? core.pause() : core.play() }
            if let e = j.dbl("expect"), abs(pos - e) > 2, Date().timeIntervalSince(tgLastFix) > 10 {   // at most every 10 s
                tgLastFix = Date()
                tgSeek(e + 0.3)
            }
        }
        if host && !paused { tgSend("tick") }
    }

    func report(_ state: String, finished: Bool = false) {
        guard let s = session, !s.trailer, started, pos > 1 else { return }
        lastReport = Date()
        if let y = s.yt {   // YouTube: where you are (the red bars), and into your YouTube history
            API.fire("/yt/progress", ["id": y.id, "position": pos, "duration": dur, "state": state, "finished": finished])
            return
        }
        var b: JSON = ["imdb": s.meta.id, "type": s.meta.isSeries ? "series" : "movie", "position": pos,
                       "device": API.deviceName, "state": state, "finished": finished]
        if dur > 0 { b["duration"] = dur }
        if let se = s.season, let ep = s.episode { b["season"] = se; b["episode"] = ep; b["episodeTitle"] = s.epTitle }
        API.fire("/progress/report", b)
    }
}

/// mpv's picture inside SwiftUI.
struct MPVView: UIViewControllerRepresentable {
    let model: PlayerModel
    let url: URL
    let start: Double
    var audio: String? = nil
    var hdr = false
    func makeUIViewController(context: Context) -> UIViewController {
        model.prepareCore(youtube: audio != nil).makeHost(url: url, start: start, audio: audio, hdr: hdr)
    }
    func updateUIViewController(_ c: UIViewController, context: Context) {}
}

/// A button style that draws nothing: for the invisible button that takes the remote while the controls are hidden.
struct BareButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View { configuration.label }
}

#if os(tvOS)
struct PlayerScreen: View {
    @EnvironmentObject var store: Store
    let session: PlaySession
    @StateObject private var model = PlayerModel()
    @FocusState private var focus: Field?
    @State private var showSubs = false
    @State private var showAudio = false

    enum Field: Hashable { case catcher, bar, subs, audio, next, report, upPlay, upStay }

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()
            if let url = URL(string: session.stream.url) {
                // HDR output (experimental, Settings): only for streams named HDR / Dolby Vision. Otherwise HDR is
                // converted to a normal picture, which is what's been reliable.
                MPVView(model: model, url: url, start: session.start, audio: session.yt?.audio,
                        hdr: (UserDefaults.standard.object(forKey: "hdrOutput") as? Bool ?? true)
                            && session.stream.badges.contains { ["HDR", "HDR10+", "Dolby Vision"].contains($0) }).ignoresSafeArea()
            }
            if model.buffering { ProgressView().scaleEffect(1.8).tint(.white) }
            if model.ownSubs && !model.subText.isEmpty {
                SubtitleText(text: model.subText, scale: model.subScale)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottom)
                    .padding(.bottom, model.controls ? 330 : 64)
                    .animation(.easeOut(duration: 0.25), value: model.controls)
                    .allowsHitTesting(false)
            }

            // controls hidden: this invisible button has the remote. Click shows the controls; left/right skip 10 s.
            RemotePan(allowed: { (focus == .bar || focus == .catcher) && !showSubs && !showAudio && !model.upNext },
                      began: { model.panBegan() },
                      moved: { dx, v in model.panMoved(dx, velocity: v) },
                      ended: { model.scrubEnded() })
                .frame(width: 1, height: 1).allowsHitTesting(false)

            Button { model.togglePause(); model.showControls(); focus = .bar } label: { Color.clear.frame(maxWidth: .infinity, maxHeight: .infinity) }
                .buttonStyle(BareButtonStyle())
                .focused($focus, equals: .catcher)
                .disabled(model.controls || model.upNext)
                .onMoveCommand { d in
                    switch d {
                    case .left: model.skip(-10); focus = .bar
                    case .right: model.skip(10); focus = .bar
                    default: model.showControls(); focus = .bar
                    }
                }

            if model.intro && !model.controls { introTitle.transition(.opacity) }
            if model.controls { controls.transition(.opacity) }
            if model.upNext { upNextCard.transition(.move(edge: .trailing).combined(with: .opacity)) }
            if let note = model.tgNote {
                // watch together: who paused, joined, skipped...
                Label(note, systemImage: "person.2.fill").font(.ember(24, .semibold))
                    .padding(.horizontal, 26).padding(.vertical, 14)
                    .background(Theme.bg.opacity(0.88), in: Capsule())
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
                    .padding(.top, 60)
                    .allowsHitTesting(false)
                    .transition(.opacity)
            }
        }
        .animation(.easeInOut(duration: 0.3), value: model.tgNote)
        .animation(.easeInOut(duration: 0.25), value: model.controls)
        .animation(.easeInOut(duration: 1.2), value: model.intro)
        .animation(.easeInOut(duration: 0.3), value: model.upNext)
        .onAppear {
            model.begin(session, store: store)
            focus = .catcher
        }
        .onPlayPauseCommand { model.togglePause() }
        .onExitCommand {
            if model.scrubbing { model.scrubCancel(); return }
            // on a button under the timeline: Back goes up to the timeline first
            if model.controls, let f = focus, f == .subs || f == .audio || f == .next || f == .report { focus = .bar; model.showControls(); return }
            if model.controls && !model.paused { model.controls = false; focus = .catcher }
            else if model.upNext { model.watchCredits(); focus = .catcher }
            else { model.stop() }
        }
        .onChange(of: model.controls) { _, on in if !on && !model.upNext { focus = .catcher } }
        .onChange(of: model.scrubbing) { _, on in if on { focus = .bar } }
        // focus lost while the controls are up (a menu closing, a button going away): back onto the timeline,
        // so it can't end up stuck somewhere under it with nothing highlighted
        .onChange(of: focus) { _, f in
            if f == nil && model.controls && !showSubs && !showAudio {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) {
                    if focus == nil && model.controls && !showSubs && !showAudio { focus = .bar }
                }
            }
        }
        .onChange(of: showSubs) { _, open in if !open { model.showControls(); if focus == nil { focus = .subs } } }
        .onChange(of: showAudio) { _, open in if !open { model.showControls(); if focus == nil { focus = .audio } } }
        .onChange(of: model.upNext) { _, on in focus = on ? .upPlay : .catcher }
        .confirmationDialog("Subtitles", isPresented: $showSubs) {
            let subs = model.tracks.filter { $0.type == "sub" }
            Button((subs.contains { $0.selected } ? "" : "✓ ") + "Off") { model.selectSubtitle(nil) }
            ForEach(subs) { t in
                Button((t.selected ? "✓ " : "") + t.label) { model.selectSubtitle(t) }
            }
            Button("Size: " + (model.subScale < 0.95 ? "Small" : model.subScale > 1.05 ? "Large" : "Medium") + "  (change)") {
                model.setSubScale(model.subScale < 0.95 ? 1.0 : model.subScale > 1.05 ? 0.85 : 1.2)
                reopenSubs()
            }
            Button("Timing: show earlier (−0.5 s)") { model.nudgeSubs(-0.5); reopenSubs() }
            Button("Timing: show later (+0.5 s)") { model.nudgeSubs(0.5); reopenSubs() }
            if model.subDelay != 0 {
                Button("Timing: reset (now \(String(format: "%+.1f", model.subDelay)) s)") { model.nudgeSubs(0); reopenSubs() }
            }
        }
        .confirmationDialog("Audio and picture", isPresented: $showAudio) {
            ForEach(model.tracks.filter { $0.type == "audio" }) { t in
                Button((t.selected ? "✓ " : "") + t.label) { model.selectAudio(t) }
            }
            // lip sync: a soundbar runs a little behind the picture; set once, kept for every video on this Apple TV
            Button("Sound sync: sound earlier (−40 ms)") { model.nudgeAudio(-0.04); reopenAudio() }
            Button("Sound sync: sound later (+40 ms)") { model.nudgeAudio(0.04); reopenAudio() }
            if model.audioDelay != 0 {
                Button("Sound sync: reset (now \(Int(model.audioDelay * 1000)) ms)") { model.nudgeAudio(0); reopenAudio() }
            }
            // HDR films: how bright the brightest parts go (lower keeps detail in them if they look like white blobs)
            if model.filmPeak > 0 {
                ForEach([0, 800, 600, 400], id: \.self) { n in
                    let on = model.highlightLimit == n
                    Button((on ? "✓ " : "") + "Bright highlights: " + (n == 0 ? "automatic (up to 1000 nits)" : "up to \(n) nits")) {
                        model.setHighlights(n); reopenAudio()
                    }
                }
            }
        }
    }

    /// Size and timing changes keep the menu open (it closes itself after each choice), so you can see the effect and go again.
    private func reopenSubs() {
        Task { try? await Task.sleep(nanoseconds: 450_000_000); showSubs = true }
    }
    private func reopenAudio() {
        Task { try? await Task.sleep(nanoseconds: 450_000_000); showAudio = true }
    }

    // MARK: the title when a stream starts: stays about 13 s, then fades away

    private var introTitle: some View {
        VStack(alignment: .leading, spacing: 0) {
            LinearGradient(colors: [.black.opacity(0.65), .clear], startPoint: .top, endPoint: .bottom)
                .frame(height: 260)
                .overlay(alignment: .topLeading) {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(session.meta.name).font(.ember(40, .semibold)).lineLimit(1)
                        if let ch = session.yt?.channel, !ch.isEmpty {
                            Text(ch).font(.ember(26, .medium)).foregroundStyle(.white.opacity(0.8)).lineLimit(1)
                        }
                        if let se = session.season, let ep = session.episode {
                            Text("S\(se) E\(ep)" + (session.epTitle.isEmpty ? "" : "  ·  " + session.epTitle))
                                .font(.ember(26, .medium)).foregroundStyle(.white.opacity(0.8)).lineLimit(1)
                        }
                    }
                    .shadow(color: .black.opacity(0.5), radius: 10)
                    .padding(.leading, 90).padding(.top, 60)
                }
            Spacer()
        }
        .ignoresSafeArea()
        .allowsHitTesting(false)
    }

    // MARK: the controls: title, timeline, subtitles, audio, next episode

    private var controls: some View {
        VStack(alignment: .leading, spacing: 0) {
            LinearGradient(colors: [.black.opacity(0.7), .clear], startPoint: .top, endPoint: .bottom)
                .frame(height: 220)
                .overlay(alignment: .topLeading) {
                    Text(model.title).font(.ember(30, .semibold)).padding(.leading, 90).padding(.top, 60)
                }
            Spacer()
            VStack(alignment: .leading, spacing: 26) {
                Timeline(model: model, focused: focus == .bar, tint: session.yt != nil ? YT.red : Theme.accent)
                    .focusable()
                    .focused($focus, equals: .bar)
                    .onMoveCommand { d in
                        switch d {
                        case .left: model.skip(-10)
                        case .right: model.skip(10)
                        case .down:
                            if model.scrubbing { return }
                            // down to the first button there is (YouTube has no Subtitles/Audio; Next only with a next)
                            if session.yt == nil { focus = .subs } else if model.hasNext { focus = .next }
                            model.showControls()
                        default: model.showControls()
                        }
                    }
                    .onTapGesture {
                        if model.scrubbing { model.scrubCommit() } else { model.togglePause(); model.showControls() }
                    }
                HStack(spacing: 24) {
                    if session.yt == nil {
                    Button { showSubs = true; model.refreshTracks() } label: { Label("Subtitles", systemImage: "captions.bubble") }
                            .buttonStyle(EmberButtonStyle(primary: false))
                        .focused($focus, equals: .subs)
                    Button { showAudio = true; model.refreshTracks() } label: { Label("Audio", systemImage: "speaker.wave.2") }
                            .buttonStyle(EmberButtonStyle(primary: false))
                        .focused($focus, equals: .audio)
                    }
                    if model.hasNext {
                        Button { model.playNext() } label: { Label(session.yt != nil ? "Next video" : "Next episode", systemImage: "forward.end.fill") }
                            .buttonStyle(EmberButtonStyle(primary: false))
                            .focused($focus, equals: .next)
                    }
                    Spacer(minLength: 0)
                    // one press: what the player's doing right now, and the last few minutes of its log, go to lucapi
                    Button { model.reportProblem(focus: String(describing: focus)) } label: {
                        Label("Report a problem", systemImage: "exclamationmark.bubble")
                    }
                    .buttonStyle(EmberButtonStyle(primary: false))
                    .focused($focus, equals: .report)
                }
                .onMoveCommand { d in if d == .up { focus = .bar }; model.showControls() }
            }
            .padding(.horizontal, 90)
            .padding(.bottom, 60)
            .padding(.top, 120)
            .background(LinearGradient(colors: [.black.opacity(0.85), .clear], startPoint: .bottom, endPoint: .top))
        }
        .ignoresSafeArea()
    }

    private var upNextCard: some View {
        VStack {
            Spacer()
            HStack {
                Spacer()
                VStack(alignment: .leading, spacing: 18) {
                    Text(model.autoNext ? "Next episode in \(model.countdown)" : "Next episode").font(.ember(26, .semibold))
                    if let n = session.next {
                        Text("S\(n.season) E\(n.episode)\(n.title.isEmpty ? "" : " · " + n.title)").font(.ember(22)).foregroundStyle(Theme.muted).lineLimit(1)
                    }
                    HStack(spacing: 20) {
                        Button { model.playNext() } label: { Label("Play now", systemImage: "play.fill") }
                            .buttonStyle(EmberButtonStyle(primary: true))
                            .focused($focus, equals: .upPlay)
                        Button { model.watchCredits(); focus = .catcher } label: { Text("Watch credits") }
                            .buttonStyle(EmberButtonStyle(primary: false))
                            .focused($focus, equals: .upStay)
                    }
                }
                .padding(30)
                .frame(maxWidth: 640, alignment: .leading)
                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 24))
                .padding(.trailing, 90)
                .padding(.bottom, 80)
            }
        }
    }
}

/// The timeline: where you are, what's left. Selected, the dot grows and turns white; left/right skip 10 s.
struct Timeline: View {
    @ObservedObject var model: PlayerModel
    let focused: Bool
    var tint: Color = Theme.accent
    var body: some View {
        VStack(spacing: 14) {
            GeometryReader { g in
                let f = model.dur > 0 ? min(1, max(0, model.pos / model.dur)) : 0
                let sf = model.dur > 0 ? min(1, max(0, (model.scrubTo ?? 0) / model.dur)) : 0
                ZStack(alignment: .leading) {
                    Capsule().fill(.white.opacity(0.3)).frame(height: focused ? 12 : 8)
                    Capsule().fill(tint).frame(width: max(8, g.size.width * f), height: focused ? 12 : 8)
                    Circle().fill(model.scrubbing ? tint : focused ? .white : tint)
                        .frame(width: focused ? 34 : 18, height: focused ? 34 : 18)
                        .shadow(color: .black.opacity(0.5), radius: 6)
                        .offset(x: g.size.width * f - (focused ? 17 : 9))
                    if let t = model.scrubTo {
                        // where you'd land: a white marker, with the picture and time above it
                        Capsule().fill(.white).frame(width: 6, height: 34).offset(x: g.size.width * sf - 3)
                        let pw: CGFloat = 400, ph: CGFloat = 225
                        VStack(spacing: 10) {
                            ZStack {
                                RoundedRectangle(cornerRadius: 14).fill(Color.black.opacity(0.85))
                                if let img = model.preview {
                                    Image(uiImage: img).resizable().aspectRatio(contentMode: .fill)
                                        .frame(width: pw, height: ph).clipped()
                                        .clipShape(RoundedRectangle(cornerRadius: 14))
                                } else {
                                    ProgressView().tint(.white)
                                }
                            }
                            .frame(width: pw, height: ph)
                            .overlay(RoundedRectangle(cornerRadius: 14).stroke(.white.opacity(0.85), lineWidth: 3))
                            .shadow(color: .black.opacity(0.6), radius: 16)
                            Text(clock(t)).font(.ember(26, .semibold).monospacedDigit())
                                .shadow(color: .black, radius: 6)
                        }
                        .frame(width: pw)
                        .offset(x: min(max(0, g.size.width * sf - pw / 2), g.size.width - pw), y: -(ph / 2 + 60))
                    }
                }
                // a fixed height: the preview picture is taller than the bar, and with a stretchy height it made the
                // whole row that tall and pushed the bar down onto the buttons while you slid
                .frame(width: g.size.width, height: g.size.height)
            }
            .frame(height: 36)
            HStack {
                Text(clock(model.pos))
                if model.paused && !model.scrubbing { Image(systemName: "pause.fill").padding(.leading, 8) }
                Spacer()
                if model.scrubbing {
                    Text("Click to jump · Back to stay").foregroundStyle(.white.opacity(0.7))
                    Spacer()
                }
                Text("-" + clock(max(0, model.dur - model.pos)))
            }
            .font(.ember(22).monospacedDigit())
            .foregroundStyle(.white.opacity(0.9))
        }
        .animation(.easeOut(duration: 0.15), value: focused)
    }
}


// MARK: - subtitles, Netflix-style

/// A subtitle line: Ember's typeface, white, a fine dark edge and a soft shadow, no box.
#endif

struct SubtitleText: View {
    let text: String
    var scale: Double
    var body: some View {
        Text(text)
            .font(.ember(54 * scale, .semibold))
            .foregroundStyle(.white)
            .multilineTextAlignment(.center)
            .lineSpacing(4)
            .shadow(color: .black.opacity(0.95), radius: 1.2, x: 0, y: 0)
            .shadow(color: .black.opacity(0.85), radius: 1.2, x: 0, y: 1)
            .shadow(color: .black.opacity(0.55), radius: 9, x: 0, y: 3)
            .frame(maxWidth: 1400)
            .padding(.horizontal, 120)
    }
}

enum Subtitles {
    /// Cleans a subtitle for display; ALL-CAPS subtitles (common on TV captions) become sentence case.
    static func tidy(_ raw: String) -> String {
        let s = raw.replacingOccurrences(of: "\\N", with: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
        return sentenceCase(s)
    }

    static func sentenceCase(_ s: String) -> String {
        var letters = 0, upper = 0
        for ch in s.unicodeScalars where CharacterSet.letters.contains(ch) {
            letters += 1
            if CharacterSet.uppercaseLetters.contains(ch) { upper += 1 }
        }
        guard letters >= 4, Double(upper) / Double(letters) >= 0.8 else { return s }
        var out = ""
        var capNext = true
        for ch in s.lowercased() {
            if capNext, ch.isLetter {
                out.append(contentsOf: ch.uppercased())
                capNext = false
                continue
            }
            out.append(ch)
            if ch == "." || ch == "!" || ch == "?" || ch == "\n" { capNext = true }
            else if capNext, ch == "[" || ch == "(" { capNext = false }   // [door slams] stays lower case
        }
        // "i", "i'm", "i'll" on their own are always capitals
        return out.replacingOccurrences(of: "(?<![\\p{L}'’])i(?=$|[^\\p{L}])", with: "I", options: .regularExpression)
    }
}
