#if os(tvOS) && canImport(KSPlayer)
import AVFoundation
import Combine
import Foundation
import KSPlayer
import UIKit

/// KSPlayer's options as Ember wants them. The TV's picture mode (frame rate, HDR) is switched by Ember's own
/// matchDisplay, as for mpv, so KSPlayer's own switching is turned off here (two switches would fight).
final class EmberKSOptions: KSOptions {
    override func updateVideo(refreshRate: Float, isDovi: Bool, formatDescription: CMFormatDescription) {}
}

/// Hosts KSPlayer's picture (Apple's own video layer) and its picture-subtitle layer.
final class KSHostController: UIViewController {
    let core: KSCore
    let url: URL
    let start: Double

    init(core: KSCore, url: URL, start: Double) {
        self.core = core
        self.url = url
        self.start = start
        super.init(nibName: nil, bundle: nil)
    }
    required init?(coder: NSCoder) { fatalError("not used") }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .black
        core.load(url, start: start, audio: nil)
        if let v = core.layer?.makeUIView() {
            v.frame = view.bounds
            v.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            view.addSubview(v)
        }
        // picture subtitles (Blu-ray PGS): drawn by KSPlayer; text ones are drawn by Ember, like with mpv
        if let sub = core.layer?.subtitleView, sub.superview == nil {
            sub.frame = view.bounds
            sub.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            sub.isUserInteractionEnabled = false
            view.addSubview(sub)
        }
    }
}

/// KSPlayer (FFmpeg to open any file, the Apple TV's own decoder and display to show it): the engine Omni uses.
/// Answers the same calls as MPVCore, with mpv's property names, so the player screen works unchanged.
@MainActor
final class KSCore: NSObject, PlayerCore, KSPlayerLayerDelegate {
    weak var events: MPVEvents?
    var engineName: String { "KSPlayer" }
    private(set) var layer: KSPlayerLayer?
    private var subs: AnyCancellable?
    private var startedOnce = false
    private var lastDur: Double = 0
    private var wasBuffering = false
    private var lastSubText = ""

    func makeHost(url: URL, start: Double, audio: String?, hdr: Bool) -> UIViewController {
        KSHostController(core: self, url: url, start: start)
    }

    func load(_ url: URL, start: Double, audio: String?) {
        guard layer == nil else { return }
        KSOptions.firstPlayerType = KSMEPlayer.self
        KSOptions.secondPlayerType = nil
        KSOptions.isAutoPlay = true
        KSOptions.isAccurateSeek = true
        let o = EmberKSOptions()
        o.startPlayTime = start > 1 ? start : 0
        o.isAutoPlay = true
        o.autoSelectEmbedSubtitle = false        // Ember picks the subtitles (English, or off when you've said so)
        o.registerRemoteControll = false         // the remote belongs to Ember's player screen
        o.preferredForwardBufferDuration = 8
        o.maxBufferDuration = 60                 // about a minute read ahead: rides out slow patches
        // lip sync with a soundbar: Ember's "sound earlier" is the picture a little later, and the reverse
        o.videoDelay = -UserDefaults.standard.double(forKey: "audioDelay")
        Diag.log("ks: loading from \(Int(start))s")
        let l = KSPlayerLayer(url: url, options: o, delegate: self)
        layer = l
        // text subtitles go to Ember's own subtitle drawing (its font and placement, as with mpv)
        subs = l.subtitleModel.$parts.receive(on: RunLoop.main).sink { [weak self] parts in
            guard let self else { return }
            var lines: [String] = []
            for p in parts {
                if case let .right(t) = p.render { lines.append(t.text.string) }
            }
            let text = lines.joined(separator: "\n")
            if text != self.lastSubText {
                self.lastSubText = text
                self.events?.mpvSubText(text)
            }
        }
    }

    // MARK: KSPlayerLayerDelegate

    func player(layer: KSPlayerLayer, state: KSPlayerState) {
        switch state {
        case .readyToPlay:
            Diag.log("ks: ready · \(layer.player.videoFormat ?? "?") · \(dynamicRangeName) · \(String(format: "%.3f", layer.player.nominalFrameRate))fps · \(layer.player.audioFormat ?? "?")")
            events?.mpvDuration(layer.player.duration)
            events?.mpvSubCodec("")
            if !startedOnce { startedOnce = true; events?.mpvStarted() }
        case .buffering:
            if !wasBuffering { wasBuffering = true; events?.mpvBuffering(true) }
        case .bufferFinished:
            if wasBuffering { wasBuffering = false; events?.mpvBuffering(false) }
            events?.mpvPaused(false)
            events?.mpvStarted()
        case .paused:
            events?.mpvPaused(true)
        case .playedToTheEnd:
            events?.mpvEnded(error: false)
        case .error:
            Diag.log("ks: error")
            events?.mpvEnded(error: true)
        default:
            break
        }
    }

    func player(layer: KSPlayerLayer, currentTime: TimeInterval, totalTime: TimeInterval) {
        events?.mpvTime(currentTime)
        if totalTime > 0, abs(totalTime - lastDur) > 0.5 { lastDur = totalTime; events?.mpvDuration(totalTime) }
    }

    func player(layer: KSPlayerLayer, finish error: Error?) {
        if let error {
            Diag.log("ks: finished with error: \(error.localizedDescription)")
            events?.mpvEnded(error: true)
        }
    }

    func player(layer: KSPlayerLayer, bufferedCount: Int, consumeTime: TimeInterval) {}

    // MARK: control

    var paused: Bool { !(layer?.player.isPlaying ?? false) }
    func togglePause() { paused ? play() : pause() }
    func pause() { layer?.pause(); events?.mpvPaused(true) }
    func play() { layer?.play(); events?.mpvPaused(false) }

    func seek(to s: Double) { seekAbs(s) }
    private func seekAbs(_ t: Double) {
        guard let layer else { return }
        let resume = !paused
        let to = max(0, layer.player.duration > 0 ? min(t, layer.player.duration - 1) : t)
        events?.mpvTime(to)
        layer.seek(time: to, autoPlay: resume) { _ in }
    }

    /// The mpv commands the player screen sends, done KSPlayer's way.
    func command(_ args: [String]) {
        guard let first = args.first else { return }
        switch first {
        case "seek":
            guard args.count >= 2, let v = Double(args[1]) else { return }
            let mode = args.count > 2 ? args[2] : "relative"
            if mode.hasPrefix("absolute") {
                seekAbs(v)
            } else if v != 0 {
                seekAbs((layer?.player.currentPlaybackTime ?? 0) + v)
            }
            // "seek 0 relative+exact" (mpv's lip-sync nudge after a track change): KSPlayer doesn't need it
        case "add":
            if args.count >= 3, args[1] == "sub-delay", let v = Double(args[2]) {
                layer?.subtitleModel.subtitleDelay += v
            }
        default:
            Diag.log("ks: (no \(first))")
        }
    }

    /// Subtitles from the internet (OpenSubtitles): not taken by this engine yet.
    func commandAsync(_ args: [String]) {
        if args.first == "sub-add" { Diag.log("ks: downloaded subtitles not added (KSPlayer engine)") }
    }

    func set(_ name: String, _ value: String) {
        guard let layer else { return }
        switch name {
        case "sid":
            if value == "no" {
                layer.select(subtitleInfo: nil)
            } else if let i = Int(value), let s = subtitleInfos.indices.contains(i - 1000) ? subtitleInfos[i - 1000] : nil {
                layer.select(subtitleInfo: s)
            }
            events?.mpvSubText("")
        case "aid":
            if let id = Int32(value), let t = layer.player.tracks(mediaType: .audio).first(where: { $0.trackID == id }) {
                layer.player.select(track: t)
            }
        case "audio-delay":
            layer.options.videoDelay = -(Double(value) ?? 0)
        case "sub-delay":
            layer.subtitleModel.subtitleDelay = Double(value) ?? 0
        default:
            break   // mpv-only settings (sub styling, tone mapping, display rate): nothing to do here
        }
    }

    private var subtitleInfos: [any SubtitleInfo] { layer?.subtitleModel.subtitleInfos ?? [] }

    private var dynamicRangeName: String {
        switch layer?.player.dynamicRange {
        case .hdr10: return "HDR10"
        case .hlg: return "HLG"
        case .dolbyVision: return "Dolby Vision"
        default: return "SDR"
        }
    }

    func int(_ name: String) -> Int {
        guard let p = layer?.player else { return 0 }
        switch name {
        case "video-params/w": return Int(p.naturalSize.width)
        case "video-params/h": return Int(p.naturalSize.height)
        case "frame-drop-count": return Int(p.dynamicInfo.droppedVideoFrameCount)
        case "decoder-frame-drop-count": return Int(p.dynamicInfo.droppedVideoPacketCount)
        case "chapter-list/count": return p.chapters.count
        default: return 0
        }
    }

    func double(_ name: String) -> Double {
        guard let p = layer?.player else { return 0 }
        switch name {
        case "container-fps": return Double(p.nominalFrameRate)
        case "display-fps": return Double(p.dynamicInfo.displayFPS)
        case "avsync": return Double(p.dynamicInfo.audioVideoSyncDiff)
        case "sub-delay": return layer?.subtitleModel.subtitleDelay ?? 0
        default:
            if let i = chapterIndex(name, "time"), i < p.chapters.count { return p.chapters[i].start }
            return 0
        }
    }

    func string(_ name: String) -> String? {
        guard let p = layer?.player else { return nil }
        switch name {
        case "video-params/gamma":
            switch p.dynamicRange {
            case .hdr10, .dolbyVision: return "pq"
            case .hlg: return "hlg"
            default: return "bt.1886"
            }
        case "video-target-params/gamma": return nil   // brightness limiting is mpv's; KSPlayer hands HDR to the TV itself
        case "video-format": return p.videoFormat
        case "audio-codec-name": return p.audioFormat
        case "hwdec-current": return "videotoolbox"
        case "video-sync": return "KSPlayer (\(dynamicRangeName))"
        case "demuxer-cache-duration": return String(format: "%.1f", max(0, p.playableTime - p.currentPlaybackTime))
        case "cache-speed": return String(format: "%.1f Mbit/s", Double(p.dynamicInfo.networkSpeed) * 8 / 1_000_000)
        case "video-bitrate": return String(p.dynamicInfo.videoBitrate)
        case "audio-bitrate": return String(p.dynamicInfo.audioBitrate)
        case "container-fps": return String(format: "%.3f", p.nominalFrameRate)
        case "display-fps": return String(format: "%.3f", p.dynamicInfo.displayFPS)
        case "avsync": return String(format: "%.4f", p.dynamicInfo.audioVideoSyncDiff)
        case "frame-drop-count": return String(p.dynamicInfo.droppedVideoFrameCount)
        case "decoder-frame-drop-count": return String(p.dynamicInfo.droppedVideoPacketCount)
        case "video-params/w": return String(Int(p.naturalSize.width))
        case "video-params/h": return String(Int(p.naturalSize.height))
        default:
            if let i = chapterIndex(name, "title"), i < p.chapters.count { return p.chapters[i].title }
            return nil
        }
    }

    /// "chapter-list/3/time" → 3
    private func chapterIndex(_ name: String, _ field: String) -> Int? {
        let parts = name.split(separator: "/")
        guard parts.count == 3, parts[0] == "chapter-list", parts[2] == field else { return nil }
        return Int(parts[1])
    }

    /// Ember draws text subtitles itself; picture ones are KSPlayer's (nothing to switch).
    func subtitlesDrawnByEmber(_ on: Bool) {}

    func tracks() -> [Track] {
        guard let layer else { return [] }
        var out: [Track] = []
        for t in layer.player.tracks(mediaType: .audio) {
            let lang = (t.languageCode ?? "").lowercased()
            let name = Locale.current.localizedString(forLanguageCode: lang) ?? (lang.isEmpty ? "Track \(t.trackID)" : lang)
            var parts = [name]
            if !t.name.isEmpty, t.name.lowercased() != name.lowercased() { parts.append(t.name) }
            out.append(Track(id: Int(t.trackID), type: "audio", label: parts.joined(separator: " · "), selected: t.isEnabled, lang: lang))
        }
        let chosen = layer.subtitleModel.selectedSubtitleInfo?.subtitleID
        for (i, s) in subtitleInfos.enumerated() {
            let lang = (s.languageCode ?? "").lowercased()
            let name = Locale.current.localizedString(forLanguageCode: lang) ?? (lang.isEmpty ? "Subtitles \(i + 1)" : lang)
            var parts = [name]
            if !s.name.isEmpty, s.name.lowercased() != name.lowercased() { parts.append(s.name) }
            let forced = s.name.lowercased().contains("forced")
            out.append(Track(id: 1000 + i, type: "sub", label: parts.joined(separator: " · "), selected: s.subtitleID == chosen,
                             lang: lang, forced: forced))
        }
        return out
    }

    func shutdown() {
        subs = nil
        events = nil
        layer?.delegate = nil
        layer?.stop()
        layer = nil
    }
}
#endif
