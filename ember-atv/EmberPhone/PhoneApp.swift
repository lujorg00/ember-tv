import SwiftUI
import AVFoundation
import UIKit

/// Ember on the iPhone: the Apple TV app's brain (lucapi, your rows, the stream picker, mpv) with phone-sized screens.
/// At home it talks to lucapi on the Wi-Fi; anywhere else, through the Cloudflare tunnel with the key
/// (set by scanning the code lucapi/phone-setup.sh shows on the Pi).
@main
struct EmberPhoneApp: App {
    @StateObject private var store = Store()

    init() {
        URLCache.shared = URLCache(memoryCapacity: 64 << 20, diskCapacity: 512 << 20)
        Diag.installCrashHandlers()
        let audio = AVAudioSession.sharedInstance()
        try? audio.setCategory(.playback, mode: .moviePlayback)
        try? audio.setActive(true)
    }

    var body: some Scene {
        WindowGroup {
            PhoneRoot()
                .environmentObject(store)
                .preferredColorScheme(.dark)
                .tint(Theme.accent)
                .onOpenURL { url in PhoneSetup.apply(url, store: store) }
        }
    }
}

/// ember://setup?remote=https://…&key=…&home=http://…  (the code on the Pi). Saved on the phone only.
enum PhoneSetup {
    @MainActor static func apply(_ url: URL, store: Store) {
        guard url.scheme == "ember", let c = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return }
        let q = Dictionary((c.queryItems ?? []).map { ($0.name, $0.value ?? "") }, uniquingKeysWith: { a, _ in a })
        if let r = q["remote"], !r.isEmpty { UserDefaults.standard.set(r, forKey: "remoteFeed") }
        if let k = q["key"], !k.isEmpty { UserDefaults.standard.set(k, forKey: "remoteKey") }
        if let h = q["home"], !h.isEmpty { UserDefaults.standard.set(h, forKey: "feed") }
        store.say("Ember is set up for use away from home.")
        Task {
            await API.checkWhere()
            await store.loadHome()
        }
    }
}

struct PhoneRoot: View {
    @EnvironmentObject var store: Store
    @Environment(\.scenePhase) private var phase

    var body: some View {
        ZStack {
            TabView {
                PhoneHome().tabItem { Label("Home", systemImage: "house.fill") }
                PhoneSearch().tabItem { Label("Search", systemImage: "magnifyingglass") }
                PhoneSettings().tabItem { Label("Settings", systemImage: "gearshape.fill") }
            }
            if let l = store.loading { PhoneLoading(state: l).transition(.opacity).zIndex(2) }
            if let t = store.toast {
                VStack {
                    Spacer()
                    Text(t).font(.ember(16)).multilineTextAlignment(.center)
                        .padding(.horizontal, 18).padding(.vertical, 12)
                        .background(.regularMaterial, in: Capsule())
                        .padding(.bottom, 70).padding(.horizontal, 20)
                }
                .transition(.move(edge: .bottom).combined(with: .opacity))
                .allowsHitTesting(false)
                .zIndex(3)
            }
        }
        .animation(.easeInOut(duration: 0.25), value: store.loading != nil)
        .animation(.easeInOut(duration: 0.25), value: store.toast)
        .fullScreenCover(item: $store.playing) { s in
            PhonePlayer(session: s).environmentObject(store)
        }
        .task {
            Diag.log("app: started (iPhone), version \(Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "")")
            await API.checkWhere()
            await store.loadHome()
        }
        .onChange(of: phase) { _, p in
            // back in the app: you may have moved (home / away), or watched something on the TV meanwhile
            guard p == .active, store.homeLoaded, store.playing == nil else { return }
            Task {
                let was = API.away
                await API.checkWhere()
                if was != API.away { await store.loadHome() } else { store.refreshAfterPlay() }
            }
        }
    }
}

// MARK: - Home

struct PhoneHome: View {
    @EnvironmentObject var store: Store

    var body: some View {
        NavigationStack {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 28) {
                    if !store.cw.isEmpty {
                        PhoneSection(title: "Continue watching") {
                            ForEach(store.cw) { it in
                                NavigationLink(value: it.meta) { PhoneCWCard(item: it) }.buttonStyle(.plain)
                            }
                        }
                    }
                    ForEach(store.rows) { r in
                        PhoneSection(title: r.title, sub: r.kind) {
                            ForEach(Array(r.metas.prefix(30).enumerated()), id: \.offset) { i, m in
                                NavigationLink(value: m) {
                                    if r.wide { PhoneWideCard(meta: m) } else { PhonePoster(meta: m, rank: r.top && r.numbered ? i + 1 : nil) }
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }
                    if !store.homeLoaded {
                        ProgressView().frame(maxWidth: .infinity).padding(.top, 120)
                    } else if store.rows.isEmpty && store.cw.isEmpty {
                        Text(API.away && API.remoteFeed.isEmpty
                             ? "You're away from home and Ember isn't set up for that yet: see Settings."
                             : "No rows: Ember can't reach lucapi. Pull down to try again.")
                            .font(.ember(16)).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
                            .frame(maxWidth: .infinity).padding(40)
                    }
                }
                .padding(.vertical, 12)
            }
            .background(Theme.bg.ignoresSafeArea())
            .navigationTitle("Ember")
            .refreshable {
                await API.checkWhere()
                await store.loadHome()
            }
            .navigationDestination(for: Meta.self) { m in PhoneDetail(meta: m) }
        }
    }
}

struct PhoneSection<Content: View>: View {
    let title: String
    var sub: String? = nil
    @ViewBuilder let content: () -> Content
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(title).font(.ember(20, .bold))
                if let sub { Text(sub).font(.ember(14)).foregroundStyle(Theme.muted) }
            }
            .padding(.horizontal, 16)
            ScrollView(.horizontal, showsIndicators: false) {
                LazyHStack(alignment: .top, spacing: 12) { content() }.padding(.horizontal, 16)
            }
        }
    }
}

struct PhonePoster: View {
    let meta: Meta
    var rank: Int? = nil
    var width: CGFloat = 112
    var body: some View {
        ZStack(alignment: .bottomLeading) {
            RemoteImage(url: meta.posterURL) {
                ZStack { Theme.card; Text(meta.name).font(.ember(13, .semibold)).multilineTextAlignment(.center).padding(6) }
            }
            .frame(width: width, height: width * 1.5)
            .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            if let rank {
                Text("\(rank)").font(.ember(34, .bold)).foregroundStyle(.white)
                    .shadow(color: .black.opacity(0.8), radius: 4).padding(.leading, 6).padding(.bottom, 2)
            }
        }
    }
}

struct PhoneWideCard: View {
    let meta: Meta
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            RemoteImage(url: meta.backdropURL ?? meta.posterURL) { Theme.card }
                .frame(width: 240, height: 135)
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            Text(meta.name).font(.ember(14, .semibold)).lineLimit(1).frame(width: 240, alignment: .leading)
        }
    }
}

struct PhoneCWCard: View {
    let item: CWItem
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            ZStack(alignment: .bottom) {
                RemoteImage(url: item.art ?? item.meta.backdropURL) { Theme.card }
                    .frame(width: 260, height: 146)
                    .clipped()
                if let p = item.percent, p > 0 {
                    ZStack(alignment: .leading) {
                        Rectangle().fill(.white.opacity(0.3))
                        Rectangle().fill(Theme.accent).frame(width: 260 * min(1, max(0.03, p / 100)))
                    }
                    .frame(width: 260, height: 4)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            Text(CWName.clean(item.meta.name)).font(.ember(15, .semibold)).lineLimit(1)
            Text(item.label).font(.ember(13)).foregroundStyle(Theme.muted).lineLimit(1)
        }
        .frame(width: 260, alignment: .leading)
    }
}

// MARK: - A film or show

struct PhoneDetail: View {
    @EnvironmentObject var store: Store
    let meta: Meta
    @State private var m: Meta?
    @State private var saved: [String: Position] = [:]
    @State private var season = 1
    @State private var nextUp: (Int, Int)?

    private var mm: Meta { m ?? meta }
    private func key(_ s: Int?, _ e: Int?) -> String { "\(s.map(String.init) ?? ""):\(e.map(String.init) ?? "")" }
    private var seasons: [Int] { Array(Set(mm.videos.map(\.season))).sorted() }
    private var episodes: [Video] { mm.videos.filter { $0.season == season } }

    private var current: Video? {
        guard mm.isSeries else { return nil }
        if let p = store.progress[mm.id], let s = p.season, let e = p.episode,
           let v = mm.videos.first(where: { $0.season == s && $0.episode == e }) { return v }
        if let n = nextUp, let v = mm.videos.first(where: { $0.season == n.0 && $0.episode == n.1 }) { return v }
        return mm.videos.first { !(saved[key($0.season, $0.episode)]?.finished ?? false) } ?? mm.videos.first
    }

    private var playLabel: String {
        if mm.isSeries {
            guard let v = current else { return "Play" }
            let sp = saved[key(v.season, v.episode)]
            return sp?.resumable == true ? "Resume S\(v.season) E\(v.episode)" : "Play S\(v.season) E\(v.episode)"
        }
        return saved[key(nil, nil)]?.resumable == true ? "Resume" : "Play"
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                ZStack(alignment: .bottomLeading) {
                    RemoteImage(url: mm.backdropURL ?? mm.posterURL) { Theme.card }
                        .frame(maxWidth: .infinity).frame(height: 240).clipped()
                    LinearGradient(colors: [.clear, Theme.bg], startPoint: .center, endPoint: .bottom)
                    Group {
                        if let logo = mm.logoURL {
                            RemoteImage(url: logo, fit: true) {
                                Text(mm.name).font(.ember(28, .bold))
                            }
                            .frame(maxWidth: 230, maxHeight: 80, alignment: .bottomLeading)
                        } else {
                            Text(mm.name).font(.ember(28, .bold)).lineLimit(2)
                        }
                    }
                    .padding(16)
                }
                .frame(height: 240)

                VStack(alignment: .leading, spacing: 14) {
                    Text([mm.year, mm.rating.map { "IMDb \($0)" }, mm.runtime, mm.genres.prefix(2).joined(separator: ", ")]
                            .compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: "  ·  "))
                        .font(.ember(14)).foregroundStyle(Theme.muted)

                    HStack(spacing: 10) {
                        Button { play() } label: {
                            Label(playLabel, systemImage: "play.fill").font(.ember(17, .semibold))
                                .frame(maxWidth: .infinity).padding(.vertical, 13)
                        }
                        .buttonStyle(.borderedProminent).tint(Theme.accent).foregroundStyle(Theme.ink)
                        Button { Task { await store.toggleWatchlist(mm) } } label: {
                            Image(systemName: store.watchlist.contains(mm.id) ? "checkmark" : "plus")
                                .font(.system(size: 18, weight: .semibold)).frame(width: 30).padding(.vertical, 11)
                        }
                        .buttonStyle(.bordered)
                    }

                    if !mm.description.isEmpty {
                        Text(mm.description).font(.ember(15)).foregroundStyle(.white.opacity(0.85))
                    }

                    if mm.isSeries && !seasons.isEmpty {
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 8) {
                                ForEach(seasons, id: \.self) { s in
                                    Button { season = s } label: {
                                        Text("Season \(s)").font(.ember(14, .semibold))
                                            .padding(.horizontal, 14).padding(.vertical, 8)
                                            .background(season == s ? Theme.accent : Color.white.opacity(0.1), in: Capsule())
                                            .foregroundStyle(season == s ? Theme.ink : .white)
                                    }
                                }
                            }
                        }
                        .padding(.top, 6)
                        ForEach(episodes) { v in
                            Button { playEpisode(v) } label: { episodeRow(v) }.buttonStyle(.plain)
                        }
                    }
                }
                .padding(.horizontal, 16)
                .padding(.bottom, 30)
            }
        }
        .background(Theme.bg.ignoresSafeArea())
        .ignoresSafeArea(edges: .top)
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
        .onChange(of: store.progressVersion) { _, _ in Task { await loadSaved() } }
    }

    private func episodeRow(_ v: Video) -> some View {
        let sp = saved[key(v.season, v.episode)]
        let done = sp?.finished ?? false
        return HStack(spacing: 12) {
            ZStack(alignment: .bottom) {
                RemoteImage(url: v.thumbnail ?? mm.backdropURL) { Theme.card }
                    .frame(width: 128, height: 72).clipped()
                if let sp, !sp.finished, sp.percent > 0 {
                    Rectangle().fill(Theme.accent).frame(width: 128 * min(1, sp.percent / 100), height: 3)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
            VStack(alignment: .leading, spacing: 3) {
                Text("\(v.episode). \(v.title.isEmpty ? "Episode \(v.episode)" : v.title)")
                    .font(.ember(15, .semibold)).lineLimit(2).multilineTextAlignment(.leading)
                if done { Text("Watched").font(.ember(12)).foregroundStyle(Theme.muted) }
                else if !v.aired { Text("Not out yet").font(.ember(12)).foregroundStyle(Theme.muted) }
            }
            Spacer(minLength: 0)
            Image(systemName: done ? "checkmark.circle.fill" : "play.circle")
                .font(.system(size: 20)).foregroundStyle(done ? Theme.accent : Theme.muted)
        }
        .padding(.vertical, 4)
        .contentShape(Rectangle())
    }

    private func load() async {
        m = await MetaCache.shared.full(meta)
        await loadSaved()
        if mm.isSeries, store.progress[mm.id] == nil,
           let n = try? await API.feedGet("/next/\(mm.id)", timeout: 6), let s = n.int("season"), let e = n.int("episode") {
            nextUp = (s, e)
        }
        if let v = current { season = v.season } else if let first = seasons.first { season = first }
    }

    private func loadSaved() async {
        guard let j = try? await API.feedGet("/progress/\(meta.id)", timeout: 6) else { return }
        var out: [String: Position] = [:]
        for p in j.arr("positions").map(Position.init) { out[key(p.season, p.episode)] = p }
        saved = out
    }

    private func play() {
        if mm.isSeries {
            guard let v = current else { return store.say("Pick an episode.") }
            playEpisode(v)
        } else {
            let sp = saved[key(nil, nil)]
            store.playBest(mm, start: sp?.resumable == true ? sp!.position : 0)
        }
    }

    private func playEpisode(_ v: Video) {
        let sp = saved[key(v.season, v.episode)]
        store.playBest(mm, season: v.season, episode: v.episode, epTitle: v.title, start: sp?.resumable == true ? sp!.position : 0)
    }
}

// MARK: - Search

struct PhoneSearch: View {
    @State private var q = ""
    @State private var series: [Meta] = []
    @State private var films: [Meta] = []

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 26) {
                    if !series.isEmpty { PhoneSection(title: "Series") { ForEach(series) { m in link(m) } } }
                    if !films.isEmpty { PhoneSection(title: "Films") { ForEach(films) { m in link(m) } } }
                    if q.count >= 2 && series.isEmpty && films.isEmpty {
                        Text("Nothing yet for “\(q)”.").font(.ember(15)).foregroundStyle(Theme.muted).padding(.horizontal, 16)
                    }
                }
                .padding(.vertical, 12)
            }
            .background(Theme.bg.ignoresSafeArea())
            .navigationTitle("Search")
            .searchable(text: $q, prompt: "Films and series")
            .navigationDestination(for: Meta.self) { m in PhoneDetail(meta: m) }
            .task(id: q) {
                let term = q.trimmingCharacters(in: .whitespaces)
                guard term.count >= 2 else { series = []; films = []; return }
                try? await Task.sleep(nanoseconds: 400_000_000)
                if Task.isCancelled { return }
                async let s = search("series", term)
                async let f = search("movie", term)
                let (rs, rf) = await (s, f)
                if Task.isCancelled { return }
                series = rs
                films = rf
            }
        }
    }

    private func link(_ m: Meta) -> some View {
        NavigationLink(value: m) { PhonePoster(meta: m) }.buttonStyle(.plain)
    }

    private func search(_ type: String, _ term: String) async -> [Meta] {
        let j = try? await API.get("\(API.cinemeta)/catalog/\(type)/top/search=\(API.q(term)).json", timeout: 15)
        return (j?.arr("metas") ?? []).map { Meta($0, type: type) }.filter { !$0.id.isEmpty }
    }
}

// MARK: - Settings

struct PhoneSettings: View {
    @EnvironmentObject var store: Store
    @AppStorage("feed") private var home = ""
    @AppStorage("remoteFeed") private var remote = ""
    @State private var whereNow = ""

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    LabeledContent("Right now", value: whereNow)
                    Button("Check again") { Task { await check() } }
                } footer: {
                    Text("At home Ember talks to lucapi on the Wi-Fi; anywhere else it goes through your tunnel.")
                }
                Section {
                    LabeledContent("Tunnel", value: remote.isEmpty ? "not set up" : remote)
                    LabeledContent("Key", value: API.remoteKey.isEmpty ? "not set" : "set")
                } header: {
                    Text("Away from home")
                } footer: {
                    Text("To set it up, run  bash lucapi/phone-setup.sh  on the Pi and scan the code it shows with the iPhone's camera.")
                }
                Section("At home") {
                    TextField(API.defaultFeed, text: $home).keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                }
                Section {
                    LabeledContent("Version", value: Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "")
                    LabeledContent("Reports as", value: API.deviceName)
                }
            }
            .navigationTitle("Settings")
            .task { await check() }
        }
    }

    private func check() async {
        whereNow = "checking…"
        await API.checkWhere()
        whereNow = API.away ? (API.remoteFeed.isEmpty ? "away, not set up" : "away (through the tunnel)") : "at home"
    }
}

// MARK: - Getting a stream

struct PhoneLoading: View {
    @EnvironmentObject var store: Store
    let state: LoadState
    var body: some View {
        ZStack {
            Color.black.opacity(0.75).ignoresSafeArea()
            VStack(spacing: 16) {
                Text(state.title).font(.ember(22, .bold)).multilineTextAlignment(.center)
                if !state.sub.isEmpty { Text(state.sub).font(.ember(15)).foregroundStyle(Theme.muted) }
                ProgressView().tint(Theme.accent).padding(.top, 4)
                if state.steps.indices.contains(state.step) {
                    Text(state.steps[state.step]).font(.ember(14)).foregroundStyle(Theme.muted)
                }
                if !state.note.isEmpty { Text(state.note).font(.ember(13)).foregroundStyle(Theme.muted).multilineTextAlignment(.center) }
                Button("Cancel") { store.cancelLoading() }.buttonStyle(.bordered).padding(.top, 6)
            }
            .padding(30)
        }
    }
}
