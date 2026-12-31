import Foundation
import UIKit
import libmpv

/// MoltenVK sometimes asks for a 1x1 drawable to finish a frame; ignoring that stops flicker (mpv #13651).
final class MetalLayer: CAMetalLayer {
    override var drawableSize: CGSize {
        get { super.drawableSize }
        set { if Int(newValue.width) > 1 && Int(newValue.height) > 1 { super.drawableSize = newValue } }
    }
}

@MainActor
protocol MPVEvents: AnyObject {
    func mpvTime(_ t: Double)
    func mpvDuration(_ d: Double)
    func mpvPaused(_ p: Bool)
    func mpvBuffering(_ b: Bool)
    func mpvStarted()
    func mpvEnded(error: Bool)
    func mpvSubText(_ s: String)
    func mpvSubCodec(_ c: String)
}

/// What the player screen needs from a playing engine. Two engines: mpv (MPVCore, below) and KSPlayer (KSCore,
/// the engine Omni plays through: Apple's own decoding and display, so HDR highlights and frame timing come out
/// right). Property names are mpv's; KSCore answers the ones the player screen asks for.
@MainActor
protocol PlayerCore: AnyObject {
    var events: MPVEvents? { get set }
    var engineName: String { get }
    func makeHost(url: URL, start: Double, audio: String?, hdr: Bool) -> UIViewController
    func load(_ url: URL, start: Double, audio: String?)
    func command(_ args: [String])
    func commandAsync(_ args: [String])
    func set(_ name: String, _ value: String)
    func int(_ name: String) -> Int
    func double(_ name: String) -> Double
    func string(_ name: String) -> String?
    func subtitlesDrawnByEmber(_ on: Bool)
    var paused: Bool { get }
    func togglePause()
    func pause()
    func play()
    func seek(to s: Double)
    func tracks() -> [Track]
    func shutdown()
}

/// Which engine plays: KSPlayer on the Apple TV unless it's switched off in Settings (or for YouTube, whose picture
/// and sound come as two streams, which only mpv takes); mpv on the iPhone.
enum PlayerEngine {
    static var useKS: Bool {
        #if os(tvOS) && canImport(KSPlayer)
        return UserDefaults.standard.object(forKey: "engineKS") as? Bool ?? true
        #else
        return false
        #endif
    }
    @MainActor static func make(youtube: Bool) -> PlayerCore {
        #if os(tvOS) && canImport(KSPlayer)
        if useKS && !youtube { return KSCore() }
        #endif
        return MPVCore()
    }
}

struct Track: Identifiable, Hashable {
    let id: Int
    let type: String       // "audio", "sub", "video"
    let label: String
    let selected: Bool
    var lang: String = ""
    var forced: Bool = false
}

/// Hosts mpv's picture: a Metal layer filling the screen.
final class MPVHostController: UIViewController {
    var metalLayer = MetalLayer()
    let core: MPVCore
    var url: URL?
    var start: Double = 0
    var audio: String?      // a separate audio stream (YouTube sends picture and sound apart)
    var hdr = false

    init(core: MPVCore) {
        self.core = core
        super.init(nibName: nil, bundle: nil)
    }
    required init?(coder: NSCoder) { fatalError("not used") }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .black
        metalLayer.frame = view.bounds
        metalLayer.contentsScale = UIScreen.main.nativeScale
        metalLayer.framebufferOnly = true
        metalLayer.backgroundColor = UIColor.black.cgColor
        view.layer.addSublayer(metalLayer)
        Diag.log("mpv: creating (hdr output \(hdr ? "on" : "off"))")
        core.setup(layer: &metalLayer, hdr: hdr)
        Diag.log("mpv: ready")
        if let url { core.load(url, start: start, audio: audio) }
    }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        metalLayer.frame = view.bounds
    }
}

/// mpv (the same player Ember PC uses), drawing with Metal: plays MKV, HEVC, Dolby Vision, DTS and TrueHD.
final class MPVCore: PlayerCore {
    var engineName: String { "mpv" }
    func makeHost(url: URL, start: Double, audio: String?, hdr: Bool) -> UIViewController {
        let c = MPVHostController(core: self)
        c.url = url
        c.start = start
        c.audio = audio
        c.hdr = hdr
        return c
    }

    private(set) var mpv: OpaquePointer?
    weak var events: MPVEvents?
    private let queue = DispatchQueue(label: "ember.mpv", qos: .userInitiated)

    private func opt(_ name: String, _ value: String) {
        guard let mpv else { return }
        mpv_set_option_string(mpv, name, value)
    }

    func setup(layer: inout MetalLayer, hdr: Bool) {
        guard mpv == nil, let m = mpv_create() else { return }
        mpv = m
        mpv_request_log_messages(m, "no")
        mpv_set_option(m, "wid", MPV_FORMAT_INT64, &layer)
        opt("vo", "gpu-next")
        opt("gpu-api", "vulkan")
        opt("gpu-context", "moltenvk")
        opt("hwdec", "videotoolbox")
        opt("video-rotate", "no")
        // letterbox bars jet black; HDR passed to the TV as HDR when the Apple TV is outputting HDR, and when it
        // isn't, a tone-mapping that keeps contrast (not the flat, washed-out look)
        opt("background-color", "#000000")
        // only for HDR streams (it can't be changed once playing; SDR ones don't need it)
        opt("target-colorspace-hint", hdr ? "yes" : "no")
        if hdr {
            // HDR to the TV, untouched. Only films mastered brighter than 1000 nits get brought down (see
            // limitBrightMaster in the player), with the film's own brightness data, not measured frame by frame:
            // measuring every 4K frame (with target-peak set for every film) dropped Harry Potter to ~6 frames a second
            opt("tone-mapping", "spline")
            opt("hdr-compute-peak", "no")
            opt("hdr-contrast-recovery", "0")
        } else {
            opt("tone-mapping", "bt.2446a")
            opt("hdr-contrast-recovery", "0.30")
        }
        // English audio and subtitles first, as on the PC; forced subtitles (foreign bits) still show
        opt("alang", "en,eng")
        opt("slang", "en,eng")
        opt("subs-fallback", "yes")
        // subtitles like Netflix's: plain white text with a soft dark edge and shadow, never a black box
        // (styled subtitles that ask for a box get an outline instead; picture-based ones can't be restyled)
        opt("sub-font", "Helvetica Neue")
        opt("sub-bold", "no")
        opt("sub-font-size", "46")
        opt("sub-color", "#FFFFFF")
        opt("sub-back-color", "#00000000")
        opt("sub-border-color", "#E6000000")
        opt("sub-border-size", "2.6")
        opt("sub-shadow-offset", "1.6")
        opt("sub-shadow-color", "#99000000")
        opt("sub-margin-y", "50")
        opt("sub-ass-override", "scale")
        opt("sub-ass-style-overrides", "BorderStyle=1")
        opt("sub-scale", String(UserDefaults.standard.object(forKey: "subSize") as? Double ?? 1.0))
        // Frames timed to the sound (mpv's default). Timing them to the screen instead (display-resample) made the
        // picture worse on the Apple TV: mpv can't read the TV's real refresh rate through MoltenVK, so after Match
        // Frame Rate changed the TV's mode it was timing frames to the wrong rate (Dec 2026).
        opt("video-sync", "audio")
        // Lip sync with a soundbar: a fixed offset you set once in the player's Audio menu (kept on this Apple TV)
        opt("audio-delay", String(UserDefaults.standard.double(forKey: "audioDelay")))
        opt("cache", "yes")
        opt("demuxer-max-bytes", "400MiB")   // ~45 s of a big 4K remux (was 150: ~15 s), rides out slow patches
        opt("demuxer-max-back-bytes", "40MiB")
        opt("network-timeout", "20")
        opt("keep-open", "no")
        mpv_initialize(m)
        mpv_observe_property(m, 0, "time-pos", MPV_FORMAT_DOUBLE)
        mpv_observe_property(m, 0, "duration", MPV_FORMAT_DOUBLE)
        mpv_observe_property(m, 0, "pause", MPV_FORMAT_FLAG)
        mpv_observe_property(m, 0, "paused-for-cache", MPV_FORMAT_FLAG)
        mpv_observe_property(m, 0, "sub-text", MPV_FORMAT_STRING)
        mpv_observe_property(m, 0, "current-tracks/sub/codec", MPV_FORMAT_STRING)
        mpv_set_wakeup_callback(m, { ctx in
            guard let ctx else { return }
            Unmanaged<MPVCore>.fromOpaque(ctx).takeUnretainedValue().readEvents()
        }, Unmanaged.passUnretained(self).toOpaque())
    }

    func load(_ url: URL, start: Double, audio: String?) {
        guard let mpv else { return }
        mpv_set_property_string(mpv, "start", start > 1 ? String(Int(start)) : "none")
        if let audio, !audio.isEmpty {   // added whole (a list "set" would split the link at its colons)
            command(["change-list", "audio-files", "clr", ""])
            command(["change-list", "audio-files", "append", audio])
        }
        Diag.log("mpv: loading from \(Int(start))s")
        command(["loadfile", url.absoluteString, "replace"])
    }

    /// Without waiting (subtitles from the internet: a slow download mustn't freeze the app).
    func commandAsync(_ args: [String]) {
        guard let mpv else { return }
        var cargs: [UnsafePointer<CChar>?] = args.map { UnsafePointer(strdup($0)) }
        cargs.append(nil)
        defer { for p in cargs { if let p { free(UnsafeMutablePointer(mutating: p)) } } }
        mpv_command_async(mpv, 0, &cargs)
    }

    func command(_ args: [String]) {
        guard let mpv else { return }
        var cargs: [UnsafePointer<CChar>?] = args.map { UnsafePointer(strdup($0)) }
        cargs.append(nil)
        defer { for p in cargs { if let p { free(UnsafeMutablePointer(mutating: p)) } } }
        mpv_command(mpv, &cargs)
    }

    func setFlag(_ name: String, _ v: Bool) {
        guard let mpv else { return }
        var d: Int32 = v ? 1 : 0
        mpv_set_property(mpv, name, MPV_FORMAT_FLAG, &d)
    }

    func flag(_ name: String) -> Bool {
        guard let mpv else { return false }
        var d: Int32 = 0
        mpv_get_property(mpv, name, MPV_FORMAT_FLAG, &d)
        return d != 0
    }

    func int(_ name: String) -> Int {
        guard let mpv else { return 0 }
        var d: Int64 = 0
        mpv_get_property(mpv, name, MPV_FORMAT_INT64, &d)
        return Int(d)
    }

    func double(_ name: String) -> Double {
        guard let mpv else { return 0 }
        var d: Double = 0
        mpv_get_property(mpv, name, MPV_FORMAT_DOUBLE, &d)
        return d
    }

    func string(_ name: String) -> String? {
        guard let mpv, let c = mpv_get_property_string(mpv, name) else { return nil }
        defer { mpv_free(c) }
        return String(cString: c)
    }

    func set(_ name: String, _ value: String) {
        guard let mpv else { return }
        mpv_set_property_string(mpv, name, value)
    }

    /// Text subtitles are drawn by Ember itself (its font, sentence case for ALL-CAPS ones): mpv still times them
    /// but draws them invisibly. Picture subtitles (Blu-ray PGS, DVD) can only be drawn by mpv, in its own style.
    func subtitlesDrawnByEmber(_ on: Bool) {
        set("sub-ass-override", on ? "strip" : "scale")
        set("sub-color", on ? "#00000000" : "#FFFFFF")
        set("sub-border-color", on ? "#00000000" : "#E6000000")
        set("sub-shadow-color", on ? "#00000000" : "#99000000")
    }

    var paused: Bool { flag("pause") }
    func togglePause() { setFlag("pause", !paused) }
    func pause() { setFlag("pause", true) }
    func play() { setFlag("pause", false) }
    func seek(by s: Double) { command(["seek", String(Int(s)), "relative"]) }
    func seek(to s: Double) { command(["seek", String(Int(s)), "absolute"]) }

    /// The audio and subtitle tracks in the file, named for people ("English · 5.1 · E-AC-3").
    func tracks() -> [Track] {
        let n = int("track-list/count")
        var out: [Track] = []
        for i in 0..<n {
            guard let type = string("track-list/\(i)/type"), type != "video" else { continue }
            let id = int("track-list/\(i)/id")
            let lang = string("track-list/\(i)/lang") ?? ""
            let title = string("track-list/\(i)/title") ?? ""
            let codec = (string("track-list/\(i)/codec") ?? "").uppercased()
            let ch = string("track-list/\(i)/demux-channels") ?? ""
            let forced = flag("track-list/\(i)/forced")
            let name = Locale.current.localizedString(forLanguageCode: lang) ?? (lang.isEmpty ? "Track \(id)" : lang)
            var parts = [name]
            if !title.isEmpty && title.lowercased() != name.lowercased() { parts.append(title) }
            if type == "audio" { if !ch.isEmpty { parts.append(ch) }; if !codec.isEmpty { parts.append(codec) } }
            if forced { parts.append("Forced") }
            if flag("track-list/\(i)/external") && type == "sub" && title.isEmpty { parts.append("Downloaded") }
            out.append(Track(id: id, type: type, label: parts.joined(separator: " · "), selected: flag("track-list/\(i)/selected"),
                             lang: lang.lowercased(), forced: forced))
        }
        return out
    }

    private func readEvents() {
        queue.async { [weak self] in
            while let self, let m = self.mpv {
                guard let ev = mpv_wait_event(m, 0) else { break }
                let e = ev.pointee
                if e.event_id == MPV_EVENT_NONE { break }
                switch e.event_id {
                case MPV_EVENT_PROPERTY_CHANGE:
                    guard let pp = e.data?.assumingMemoryBound(to: mpv_event_property.self).pointee, let cname = pp.name else { break }
                    let name = String(cString: cname)
                    if name == "sub-text" || name == "current-tracks/sub/codec" {
                        var text = ""
                        if pp.format == MPV_FORMAT_STRING, let p = pp.data?.assumingMemoryBound(to: UnsafeMutablePointer<CChar>?.self).pointee {
                            text = String(cString: p)
                        }
                        Task { @MainActor in
                            if name == "sub-text" { self.events?.mpvSubText(text) } else { self.events?.mpvSubCodec(text) }
                        }
                        break
                    }
                    if pp.format == MPV_FORMAT_DOUBLE, let v = pp.data?.assumingMemoryBound(to: Double.self).pointee {
                        Task { @MainActor in
                            if name == "time-pos" { self.events?.mpvTime(v) } else if name == "duration" { self.events?.mpvDuration(v) }
                        }
                    } else if pp.format == MPV_FORMAT_FLAG, let v = pp.data?.assumingMemoryBound(to: Int32.self).pointee {
                        let on = v != 0
                        Task { @MainActor in
                            if name == "pause" { self.events?.mpvPaused(on) } else if name == "paused-for-cache" { self.events?.mpvBuffering(on) }
                        }
                    }
                case MPV_EVENT_PLAYBACK_RESTART:
                    Task { @MainActor in self.events?.mpvStarted() }
                case MPV_EVENT_END_FILE:
                    guard let ef = e.data?.assumingMemoryBound(to: mpv_event_end_file.self).pointee else { break }
                    let err = ef.reason == MPV_END_FILE_REASON_ERROR
                    Diag.log("mpv: file ended (\(err ? "error \(ef.error)" : "reason \(ef.reason.rawValue)"))")
                    if err || ef.reason == MPV_END_FILE_REASON_EOF {
                        Task { @MainActor in self.events?.mpvEnded(error: err) }
                    }
                case MPV_EVENT_SHUTDOWN:
                    return
                default:
                    break
                }
            }
        }
    }

    /// Stops and frees mpv. Called when the player closes.
    func shutdown() {
        guard let m = mpv else { return }
        mpv = nil
        events = nil
        mpv_set_wakeup_callback(m, nil, nil)
        queue.async { mpv_terminate_destroy(m) }
    }

    deinit { if let m = mpv { mpv_set_wakeup_callback(m, nil, nil); mpv_terminate_destroy(m) } }
}
