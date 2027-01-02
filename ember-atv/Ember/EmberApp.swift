import SwiftUI
import AVFoundation


@main
struct EmberApp: App {
    @StateObject private var store = Store()
    @StateObject private var notices = Notices()

    init() {
        // posters and backdrops: keep plenty on disk so rows come back instantly
        URLCache.shared = URLCache(memoryCapacity: 96 << 20, diskCapacity: 768 << 20)
        Diag.installCrashHandlers()
        // films and shows: full surround to the TV or soundbar (5.1 / 7.1), not stereo
        let audio = AVAudioSession.sharedInstance()
        try? audio.setCategory(.playback, mode: .moviePlayback)
        try? audio.setActive(true)
        try? audio.setPreferredOutputNumberOfChannels(audio.maximumOutputNumberOfChannels)
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(store)
                .environmentObject(notices)
                .preferredColorScheme(.dark)
                .tint(Theme.accent)
        }
    }
}

struct RootView: View {
    @EnvironmentObject var store: Store
    @EnvironmentObject var notices: Notices
    @Environment(\.scenePhase) private var phase
    @State private var lastCrash: [String]?
    @State private var testProvider: ProviderKey?

    private var inviteTitle: String {
        guard let inv = notices.invite else { return "" }
        let m = inv["meta"] as? JSON ?? [:]
        var what = m.str("name") ?? inv.str("title") ?? "something"
        if let se = m.int("season"), let ep = m.int("episode") { what += " S\(se) E\(ep)" }
        return "\(inv.str("name") ?? "Ember") is watching \(what)"
    }

    var body: some View {
        ZStack {
            Theme.bg.ignoresSafeArea()
            // picking the tab you're already on (Home, say) takes it back to its first page
            TabView(selection: Binding(get: { store.tab }, set: { t in if t == store.tab { store.goHome(t) } else { store.tab = t } })) {
                HomeView()
                    .tabItem { Label("Home", systemImage: "house") }.tag(0)
                BrowseView(type: "movie")
                    .tabItem { Label("Films", systemImage: "film") }.tag(1)
                BrowseView(type: "series")
                    .tabItem { Label("Series", systemImage: "play.rectangle.on.rectangle") }.tag(2)
                LiveTVView()
                    .tabItem { Label("Live TV", systemImage: "tv") }.tag(8)
                YouTubeView()
                    .tabItem { Label("YouTube", systemImage: "play.rectangle.fill") }.tag(7)
                SearchView()
                    .tabItem { Label("Search", systemImage: "magnifyingglass") }.tag(3)
                WhatToWatchView()
                    .tabItem { Label("What to watch?", systemImage: "heart") }.tag(4)
                YearView()
                    .tabItem { Label("Your year", systemImage: "chart.bar") }.tag(5)
                SettingsView()
                    .tabItem { Label("Settings", systemImage: "slider.horizontal.3") }.tag(6)
            }
            if let l = store.loading { LoadingView(state: l, cancel: { store.cancelLoading() }).transition(.opacity).zIndex(2) }
            NoticeOverlay().zIndex(4)
            if let t = store.toast {
                VStack {
                    Spacer()
                    Text(t)
                        .font(.ember(22))
                        .padding(.horizontal, 28).padding(.vertical, 16)
                        .background(.regularMaterial, in: Capsule())
                        .padding(.bottom, 50)
                }
                .transition(.move(edge: .bottom).combined(with: .opacity))
                .zIndex(3)
                .allowsHitTesting(false)
            }
        }
        .animation(.easeInOut(duration: 0.3), value: store.loading != nil)
        .animation(.easeInOut(duration: 0.3), value: store.toast)
        .sheet(isPresented: Binding(get: { lastCrash != nil }, set: { if !$0 { lastCrash = nil } })) {
            CrashReport(lines: lastCrash ?? [])
        }
        .alert(inviteTitle, isPresented: Binding(get: { notices.invite != nil && store.playing == nil },
                                                  set: { if !$0 { notices.invite = nil } })) {
            Button("Join in") {
                if let inv = notices.invite { store.joinTogether(inv) }
                notices.invite = nil
            }
            Button("Not now", role: .cancel) { notices.invite = nil }
        } message: { Text("Watch together: same picture, pause and skips on both.") }
        .fullScreenCover(item: $testProvider) { k in
            NavigationStack {
                ProviderPage(key: k, tile: nil)
                    .navigationDestination(for: Meta.self) { m in DetailView(meta: m) }
            }
            .environmentObject(store).environmentObject(notices)
        }
        .fullScreenCover(item: $store.playing) { s in
            PlayerScreen(session: s).environmentObject(store).environmentObject(notices)
                .overlay { NoticeOverlay().environmentObject(notices) }
        }
        .task {
            // the build's own check of the service pages: straight into one, with sample titles, no lucapi
            let args = ProcessInfo.processInfo.arguments
            if let i = args.firstIndex(of: "-uitest-provider"), i + 1 < args.count, let k = ProviderKey(rawValue: args[i + 1]) {
                testProvider = k
                return
            }
            // the build's own check of Live TV: straight to its tab, with made-up channels
            if args.contains("-uitest-live") { store.tab = 8; return }
            // the build's own player test (EmberUITests): straight into the player with the test video, no lucapi
            if ProcessInfo.processInfo.arguments.contains("-uitest-player"),
               let url = Bundle.main.url(forResource: "ember-test", withExtension: "mp4") {
                store.playing = PlaySession(meta: Meta(["id": "tt0000001", "type": "movie", "name": "Test video"]),
                                            season: nil, episode: nil, epTitle: "", start: 0,
                                            ranked: [Ranked(["url": url.absoluteString, "name": "Test", "title": "Test video 360p"])])
                return
            }
            lastCrash = Diag.reportLastRun()
            Diag.log("app: started, version \(Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "")")
            notices.start()
            await store.loadHome()
        }
        .onChange(of: phase) { _, p in
            // back from another app or the screensaver: you may have watched something on the PC meanwhile
            if p == .active, store.homeLoaded, store.playing == nil { store.refreshAfterPlay() }
        }
        // and every 2 minutes while Ember sits open (the TV switched to the Chromecast and back, say): Continue
        // watching follows what you watched on the other devices
        .task {
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 120_000_000_000)
                if phase == .active, store.homeLoaded, store.playing == nil, store.loading == nil { store.refreshAfterPlay() }
            }
        }
    }
}

/// After a crash: what Ember was doing, on screen (take a photo of it).
struct CrashReport: View {
    let lines: [String]
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Ember closed unexpectedly last time").font(.ember(34, .bold))
            Text("A photo of this helps track it down. It has also been sent to lucapi.").font(.ember(20)).foregroundStyle(Theme.muted)
            ScrollView {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(lines.indices, id: \.self) { i in
                        Text(lines[i]).font(.system(size: 17, design: .monospaced)).lineLimit(3).frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
            }
            .focusable()
        }
        .padding(50)
        .frame(width: 1600, height: 950, alignment: .topLeading)
    }
}
