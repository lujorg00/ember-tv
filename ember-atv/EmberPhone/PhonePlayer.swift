import SwiftUI
import UIKit

/// The player on the iPhone: Ember's mpv player (every stream plays: MKV, 4K, HDR), turned sideways,
/// with touch controls. Tap to show them; double-tap either side to jump 10 s.
struct PhonePlayer: View {
    @EnvironmentObject var store: Store
    let session: PlaySession
    @StateObject private var model = PlayerModel()
    @State private var dragging: Double?

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()
            if let url = URL(string: session.stream.url) {
                MPVView(model: model, url: url, start: session.start, audio: session.yt?.audio, hdr: false)
                    .ignoresSafeArea()
            }
            // taps: one shows or hides the controls; two on the left or right half jump back or on 10 s
            HStack(spacing: 0) {
                Color.clear.contentShape(Rectangle())
                    .onTapGesture(count: 2) { model.skip(-10) }
                    .onTapGesture { toggleControls() }
                Color.clear.contentShape(Rectangle())
                    .onTapGesture(count: 2) { model.skip(10) }
                    .onTapGesture { toggleControls() }
            }
            .ignoresSafeArea()
            if model.buffering { ProgressView().scaleEffect(1.4).tint(.white).allowsHitTesting(false) }
            if model.ownSubs && !model.subText.isEmpty {
                SubtitleText(text: model.subText, scale: 0.42 * model.subScale)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottom)
                    .padding(.bottom, model.controls ? 90 : 18)
                    .allowsHitTesting(false)
            }
            if model.controls { controls.transition(.opacity) }
            if model.upNext && !model.controls {
                Button { model.playNext() } label: {
                    Label("Next episode", systemImage: "forward.end.fill").font(.ember(15, .semibold))
                        .padding(.horizontal, 16).padding(.vertical, 10)
                        .background(Theme.accent, in: Capsule()).foregroundStyle(Theme.ink)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottomTrailing)
                .padding(24)
            }
        }
        .animation(.easeOut(duration: 0.2), value: model.controls)
        .statusBarHidden(true)
        .persistentSystemOverlays(.hidden)
        .onAppear {
            model.begin(session, store: store)
            Self.orient(.landscape)
        }
        .onDisappear { Self.orient(.portrait) }
    }

    private func toggleControls() {
        if model.controls { model.controls = false } else { model.showControls(for: 4) }
    }

    private var controls: some View {
        ZStack {
            LinearGradient(colors: [.black.opacity(0.7), .clear, .clear, .black.opacity(0.75)], startPoint: .top, endPoint: .bottom)
                .ignoresSafeArea().allowsHitTesting(false)
            VStack {
                HStack(alignment: .top, spacing: 14) {
                    Button { model.stop() } label: {
                        Image(systemName: "xmark").font(.system(size: 20, weight: .semibold)).frame(width: 40, height: 40)
                    }
                    VStack(alignment: .leading, spacing: 2) {
                        Text(session.meta.name).font(.ember(17, .semibold)).lineLimit(1)
                        if let s = session.season, let e = session.episode {
                            Text("S\(s) E\(e)\(session.epTitle.isEmpty ? "" : " · " + session.epTitle)")
                                .font(.ember(13)).foregroundStyle(.white.opacity(0.75)).lineLimit(1)
                        }
                    }
                    Spacer()
                    trackMenus
                }
                Spacer()
                HStack(spacing: 54) {
                    Button { model.skip(-10); model.showControls(for: 4) } label: { Image(systemName: "gobackward.10") }
                    Button { model.togglePause(); model.showControls(for: 4) } label: {
                        Image(systemName: model.paused ? "play.fill" : "pause.fill").font(.system(size: 40))
                    }
                    Button { model.skip(10); model.showControls(for: 4) } label: { Image(systemName: "goforward.10") }
                }
                .font(.system(size: 30, weight: .semibold))
                Spacer()
                VStack(spacing: 4) {
                    Slider(value: Binding(get: { dragging ?? model.pos },
                                          set: { dragging = $0; model.showControls(for: 4) }),
                           in: 0...max(1, model.dur)) { editing in
                        if !editing, let t = dragging {
                            model.core.seek(to: t)
                            model.pos = t
                            dragging = nil
                        }
                    }
                    .tint(Theme.accent)
                    HStack {
                        Text(clock(dragging ?? model.pos))
                        Spacer()
                        if model.hasNext {
                            Button { model.playNext() } label: { Label("Next", systemImage: "forward.end.fill") }
                                .font(.ember(13, .semibold))
                            Spacer()
                        }
                        Text("-" + clock(max(0, model.dur - (dragging ?? model.pos))))
                    }
                    .font(.system(size: 13, weight: .medium).monospacedDigit())
                    .foregroundStyle(.white.opacity(0.85))
                }
            }
            .foregroundStyle(.white)
            .padding(.horizontal, 20).padding(.vertical, 12)
        }
    }

    private var trackMenus: some View {
        HStack(spacing: 6) {
            Menu {
                let subs = model.tracks.filter { $0.type == "sub" }
                Button { model.selectSubtitle(nil) } label: { Label("Off", systemImage: subs.contains { $0.selected } ? "" : "checkmark") }
                ForEach(subs) { t in
                    Button { model.selectSubtitle(t) } label: { Label(t.label, systemImage: t.selected ? "checkmark" : "") }
                }
            } label: {
                Image(systemName: "captions.bubble").font(.system(size: 20, weight: .semibold)).frame(width: 40, height: 40)
            }
            Menu {
                ForEach(model.tracks.filter { $0.type == "audio" }) { t in
                    Button { model.selectAudio(t) } label: { Label(t.label, systemImage: t.selected ? "checkmark" : "") }
                }
            } label: {
                Image(systemName: "speaker.wave.2").font(.system(size: 20, weight: .semibold)).frame(width: 40, height: 40)
            }
        }
        .simultaneousGesture(TapGesture().onEnded { model.refreshTracks(); model.showControls(for: 8) })
    }

    private func clock(_ s: Double) -> String {
        let t = Int(max(0, s))
        return t >= 3600 ? String(format: "%d:%02d:%02d", t / 3600, t / 60 % 60, t % 60) : String(format: "%d:%02d", t / 60, t % 60)
    }

    static func orient(_ m: UIInterfaceOrientationMask) {
        guard let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first else { return }
        scene.requestGeometryUpdate(.iOS(interfaceOrientations: m)) { _ in }
    }
}
