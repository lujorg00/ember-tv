import Combine
import SwiftUI
import UIKit

// MARK: - Live TV (your IPTV provider, through lucapi)
// Like Ember PC's: a guide with the channels' logos, the channel you're on playing live in the corner, and when you
// pick one it goes full screen with a Sky-style banner (what's on, how long is left, what's next). Up and down change
// channel; the banner comes back whenever you press something. One player for all of it, so changing channel or
// going full screen doesn't open a second connection to the provider (many allow only one).

struct LiveChannel: Identifiable, Hashable {
    let id: Int
    let num: Int
    let name: String
    let logo: URL?
    let archive: Int          // days of catch-up the channel keeps (0: none)
    init(_ j: JSON) {
        id = j.int("id") ?? 0
        num = j.int("num") ?? 0
        name = j.str("name") ?? ""
        logo = j.str("logo").flatMap { URL(string: $0) }
        archive = j.int("archive") ?? 0
    }
}

struct LiveProg: Hashable {
    let s: Int
    let e: Int
    let t: String
    init(_ j: JSON) {
        s = j.int("s") ?? 0
        e = j.int("e") ?? 0
        t = j.str("t") ?? ""
    }
    init(s: Int, e: Int, t: String) { self.s = s; self.e = e; self.t = t }
}

struct LiveGroup: Identifiable, Hashable {
    let id: String
    let name: String
}

private func clock(_ t: Int) -> String {
    let f = DateFormatter()
    f.dateFormat = "HH:mm"
    return f.string(from: Date(timeIntervalSince1970: TimeInterval(t)))
}

@MainActor
final class LiveModel: ObservableObject, MPVEvents {
    @Published var groups: [LiveGroup] = []
    @Published var group = "all"
    @Published var channels: [LiveChannel] = []
    @Published var progs: [Int: [LiveProg]] = [:]
    @Published var total = 0
    @Published var error: String?
    @Published var loading = false
    // the guide shows two hours at a time, from winStart; left and right at its edges move it half an hour
    @Published var winStart = 0
    var dataFrom = 0
    var dataTo = 0
    static let win = 7200
    // what's playing
    @Published var tuned: LiveChannel?
    @Published var catchup: LiveProg?
    @Published var buffering = false
    @Published var started = false
    @Published var pos: Double = 0
    @Published var dur: Double = 0
    @Published var failed = false
    @Published var desc: [String: String] = [:]      // "ch|s" -> the programme's description
    @Published var favs: Set<Int> = []
    let core = MPVCore()
    private var loadingMore = false
    private var tuneTask: Task<Void, Never>?

    // MPVEvents
    func mpvTime(_ t: Double) { pos = t }
    func mpvDuration(_ d: Double) { dur = d }
    func mpvPaused(_ p: Bool) {}
    func mpvBuffering(_ b: Bool) { buffering = b }
    func mpvStarted() { started = true; buffering = false; failed = false }
    func mpvEnded(error: Bool) { if error { failed = true }; started = false }
    func mpvSubText(_ s: String) {}
    func mpvSubCodec(_ c: String) {}

    var now: Int { Int(Date().timeIntervalSince1970) }
    private var halfHour: Int { now / 1800 * 1800 }

    static let uitest = ProcessInfo.processInfo.arguments.contains("-uitest-live")

    func start() async {
        core.events = self
        if LiveModel.uitest { sample(); return }
        if groups.isEmpty { await loadGroups() }
        if let j = try? await API.feedGet("/live/favourites", timeout: 10) {
            favs = Set((j["favourites"] as? [Any])?.compactMap { ($0 as? NSNumber)?.intValue } ?? [])
        }
        if channels.isEmpty { await loadChannels(reset: true) }
    }

    /// The build's own check (EmberUITests): made-up channels and programmes, and the test video, no lucapi.
    private func sample() {
        guard channels.isEmpty else { return }
        winStart = halfHour; dataFrom = halfHour - 7200; dataTo = halfHour + 8 * 3600
        groups = [LiveGroup(id: "fav", name: "Favourites"), LiveGroup(id: "all", name: "All channels"),
                  LiveGroup(id: "1", name: "UK Entertainment"), LiveGroup(id: "2", name: "UK Sport"), LiveGroup(id: "3", name: "UK News")]
        let names = ["BBC One", "BBC Two", "ITV1", "Channel 4", "Channel 5", "Sky Showcase", "Sky Atlantic", "Sky Max",
                     "Sky Sports Main Event", "Sky Sports Premier League", "TNT Sports 1", "BBC News", "Sky News", "Dave",
                     "E4", "Film4", "Comedy Central", "Gold", "Discovery", "National Geographic"]
        let titles = ["Match of the Day", "EastEnders", "The Chase", "Gogglebox", "Live Premier League", "Pointless",
                      "The Simpsons", "Taskmaster", "Would I Lie to You?", "Top Gear", "News at Ten", "Bake Off",
                      "Only Connect", "Landward", "Masterchef", "Film: Heat", "Grand Designs", "QI"]
        channels = names.enumerated().map { i, n in LiveChannel(["id": 100 + i, "num": 101 + i, "name": n, "archive": i % 3 == 0 ? 7 : 0]) }
        var p: [Int: [LiveProg]] = [:]
        for (i, c) in channels.enumerated() {
            var t = dataFrom + (i % 4) * 600
            var k = i
            var list: [LiveProg] = []
            while t < dataTo {
                let len = [1800, 3600, 2700, 5400, 1800][k % 5]
                list.append(LiveProg(s: t, e: t + len, t: titles[k % titles.count]))
                t += len; k += 7
            }
            p[c.id] = list
        }
        progs = p
        total = channels.count
        favs = [100, 108]
        desc["\(channels[0].id)|\(current(channels[0])?.s ?? 0)"] = "The best of the day's football, with goals and analysis."
    }

    func loadGroups() async {
        do {
            let j = try await API.feedGet("/live/groups", timeout: 20)
            if let e = j.str("error"), j.arr("groups").isEmpty { error = e; return }
            var g: [LiveGroup] = []
            if (j.int("favourites") ?? 0) > 0 { g.append(LiveGroup(id: "fav", name: "Favourites")) }
            g.append(LiveGroup(id: "all", name: "All channels"))
            g += j.arr("groups").compactMap { x in
                guard let id = x.str("id"), let n = x.str("name") else { return nil }
                return LiveGroup(id: id, name: n)
            }
            groups = g
            group = g.first?.id ?? "all"
            error = nil
        } catch {
            self.error = "Couldn't reach Live TV on lucapi."
        }
    }

    func choose(_ g: String) async {
        guard g != group || channels.isEmpty else { return }
        group = g
        await loadChannels(reset: true)
    }

    func loadChannels(reset: Bool) async {
        if reset {
            winStart = halfHour
            dataFrom = halfHour - 7200
            dataTo = halfHour + 8 * 3600
        }
        guard !loadingMore else { return }
        loadingMore = true
        loading = reset
        defer { loadingMore = false; loading = false }
        let offset = reset ? 0 : channels.count
        let g = group.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? group
        do {
            let j = try await API.feedGet("/live/guide?group=\(g)&offset=\(offset)&limit=60&from=\(dataFrom)&hours=10", timeout: 25)
            let chs = j.arr("channels").map(LiveChannel.init)
            var p = reset ? [:] : progs
            for (k, v) in j.obj("progs") {
                if let id = Int(k), let list = v as? [JSON] { p[id] = list.map(LiveProg.init) }
            }
            progs = p
            channels = reset ? chs : channels + chs.filter { c in !channels.contains { $0.id == c.id } }
            total = j.int("total") ?? channels.count
            error = channels.isEmpty ? "No channels in this group." : nil
        } catch {
            if reset { self.error = "Couldn't load the guide." }
        }
    }

    func moreIfNeeded(_ ch: LiveChannel) {
        guard channels.count < total, let i = channels.firstIndex(of: ch), i >= channels.count - 12 else { return }
        Task { await loadChannels(reset: false) }
    }

    func programmes(_ ch: LiveChannel) -> [LiveProg] { progs[ch.id] ?? [] }

    func current(_ ch: LiveChannel, at t: Int? = nil) -> LiveProg? {
        let at = t ?? now
        return programmes(ch).first { $0.s <= at && $0.e > at }
    }

    func next(_ ch: LiveChannel) -> LiveProg? { programmes(ch).first { $0.s >= now } }

    func shift(_ by: Int) -> Bool {
        let to = winStart + by
        guard to >= dataFrom, to + LiveModel.win <= dataTo else { return false }
        winStart = to
        return true
    }

    /// Plays a channel live (or one of its programmes from the start, on channels that keep catch-up).
    func tune(_ ch: LiveChannel, from prog: LiveProg? = nil) {
        if tuned?.id == ch.id && catchup == prog && (started || buffering) { return }
        tuned = ch
        catchup = prog
        started = false
        failed = false
        buffering = true
        pos = 0
        tuneTask?.cancel()
        tuneTask = Task {
            if LiveModel.uitest, let u = Bundle.main.url(forResource: "ember-test", withExtension: "mp4") {
                core.load(u, start: 0, audio: nil); return
            }
            var path = "/live/play/\(ch.id)"
            if let p = prog { path += "?start=\(p.s)&minutes=\((p.e - p.s) / 60 + 10)" }
            guard let j = try? await API.feedGet(path, timeout: 15), let s = j.str("url"), let u = URL(string: s) else {
                if !Task.isCancelled { failed = true; buffering = false }
                return
            }
            if Task.isCancelled { return }
            core.set("sid", "no")        // no subtitles on live TV unless asked for
            core.load(u, start: 0, audio: nil)
            Diag.log("live: tuned to channel \(ch.num)")
        }
        Task { await describe(ch, prog ?? current(ch)) }
    }

    func stop() {
        tuneTask?.cancel()
        core.command(["stop"])
        tuned = nil
        catchup = nil
        started = false
        buffering = false
    }

    /// The channel before or after the one you're on, in the guide's order (loading more of the list if needed).
    func step(_ by: Int) {
        guard let t = tuned, let i = channels.firstIndex(of: t), !channels.isEmpty else { return }
        var n = i + by
        if n >= channels.count {
            if channels.count < total { Task { await loadChannels(reset: false); step(by) }; return }
            n = 0
        }
        if n < 0 { n = channels.count - 1 }
        tune(channels[n])
    }

    func describe(_ ch: LiveChannel, _ p: LiveProg?) async {
        guard let p, !LiveModel.uitest else { return }
        let k = "\(ch.id)|\(p.s)"
        if desc[k] != nil { return }
        if let j = try? await API.feedGet("/live/prog?ch=\(ch.id)&at=\(p.s + 1)", timeout: 10) {
            desc[k] = j.obj("prog").str("d") ?? ""
        }
    }

    func toggleFavourite(_ ch: LiveChannel) async -> Bool {
        guard let j = try? await API.post("/live/favourite", ["id": ch.id]) else { return false }
        let favs = (j["favourites"] as? [Any])?.compactMap { ($0 as? NSNumber)?.intValue } ?? []
        self.favs = Set(favs)
        let on = favs.contains(ch.id)
        let hadFav = groups.contains { $0.id == "fav" }
        if !favs.isEmpty && !hadFav { groups.insert(LiveGroup(id: "fav", name: "Favourites"), at: 0) }
        if favs.isEmpty && hadFav { groups.removeAll { $0.id == "fav" } }
        if group == "fav" { await loadChannels(reset: true) }
        return on
    }
}

/// The live picture: one mpv for the whole Live TV page.
private struct LiveVideo: UIViewControllerRepresentable {
    let core: MPVCore
    func makeUIViewController(context: Context) -> MPVHostController { MPVHostController(core: core) }
    func updateUIViewController(_ c: MPVHostController, context: Context) {}
}

struct LiveTVView: View {
    @EnvironmentObject var store: Store
    @StateObject private var m = LiveModel()
    @State private var full = false
    @State private var banner = false
    @State private var bannerUntil = Date.distantPast
    @State private var sel: (LiveChannel, LiveProg?)?
    @State private var note: String?
    @State private var previewTask: Task<Void, Never>?
    @FocusState private var focus: String?
    @State private var tick = Date()

    // layout (1920 x 1080, drawn under the tab bar)
    private let side: CGFloat = 80
    private let logoW: CGFloat = 200
    private let rowH: CGFloat = 92
    private var gridW: CGFloat { 1920 - side * 2 - logoW - 12 }
    private var pps: CGFloat { gridW / CGFloat(LiveModel.win) }
    private let previewRect = CGRect(x: 80, y: 130, width: 608, height: 342)
    private var previewScale: CGFloat { previewRect.width / 1920 }

    var body: some View {
        ZStack(alignment: .topLeading) {
            Theme.bg
            // always there (mpv draws into the one view it was set up with), hidden until a channel's tuned
            // always full size (mpv keeps the size it started with), shrunk into the corner when in the guide
            LiveVideo(core: m.core)
                .frame(width: 1920, height: 1080)
                .clipShape(RoundedRectangle(cornerRadius: full ? 0 : 14 / previewScale))
                .scaleEffect(full ? 1 : previewScale, anchor: .topLeading)
                .offset(x: full ? 0 : previewRect.minX, y: full ? 0 : previewRect.minY)
                .opacity(m.tuned == nil ? 0 : 1)
                .animation(.easeInOut(duration: 0.35), value: full)
                .allowsHitTesting(false)
            if full {
                fullScreen
            } else {
                guide
            }
        }
        .frame(width: 1920, height: 1080)
        .ignoresSafeArea()
        .toolbar(full ? .hidden : .visible, for: .tabBar)
        .task { await m.start() }
        .onReceive(Timer.publish(every: 1, on: .main, in: .common).autoconnect()) { t in
            // the guide redraws every half minute (the now line, minutes left); the banner every second
            if full || Int(t.timeIntervalSince1970) % 30 == 0 { tick = t }
            if banner && t > bannerUntil { withAnimation(.easeOut(duration: 0.4)) { banner = false } }
        }
        .onChange(of: store.tab) { _, t in if t != 8 { full = false; m.stop() } }
        .onChange(of: store.playing?.id) { _, id in if id != nil { full = false; m.stop() } }
        .onDisappear { m.stop() }
    }

    // MARK: the guide

    private var guide: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .top, spacing: 40) {
                previewBox
                info.frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(height: previewRect.height)
            .padding(.top, previewRect.minY)
            .padding(.horizontal, side)

            groupBar.padding(.top, 26)
            ruler.padding(.top, 14)
            grid
        }
        .frame(width: 1920, height: 1080, alignment: .topLeading)
    }

    private var previewBox: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 14).fill(Color.black.opacity(m.tuned == nil ? 0.5 : 0))
            if m.tuned == nil {
                VStack(spacing: 10) {
                    Image(systemName: "tv").font(.system(size: 54, weight: .light))
                    Text("Rest on a channel to watch it here").font(.ember(20)).foregroundStyle(.white.opacity(0.6))
                }
            } else if m.failed {
                Text("This channel isn't playing right now").font(.ember(20)).foregroundStyle(.white.opacity(0.75))
            } else if m.buffering || !m.started {
                ProgressView().scaleEffect(1.5).tint(.white)
            }
        }
        .frame(width: previewRect.width, height: previewRect.height)
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(.white.opacity(0.1), lineWidth: 1))
    }

    private var info: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let cur = sel {
                let ch = cur.0, p = cur.1
                HStack(spacing: 18) {
                    ChannelLogo(ch: ch, w: 150, h: 64)
                    Text("\(ch.num)").font(.ember(22, .semibold)).foregroundStyle(.white.opacity(0.55))
                    if (m.favs.contains(ch.id)) { Image(systemName: "star.fill").foregroundStyle(Theme.accent) }
                }
                Text(p?.t ?? ch.name).font(.ember(44, .bold)).lineLimit(2)
                if let p {
                    HStack(spacing: 14) {
                        Text("\(clock(p.s)) – \(clock(p.e))").font(.ember(22, .medium)).foregroundStyle(.white.opacity(0.8))
                        statusChip(ch, p)
                    }
                    if p.s <= m.now && p.e > m.now {
                        LiveBar(value: Double(m.now - p.s) / Double(max(1, p.e - p.s))).frame(width: 420)
                    }
                    if let d = m.desc["\(ch.id)|\(p.s)"], !d.isEmpty {
                        Text(d).font(.ember(20)).foregroundStyle(.white.opacity(0.75)).lineLimit(4)
                    }
                }
                Spacer(minLength: 0)
                Text(note ?? "Select to watch full screen  ·  Hold select for favourites")
                    .font(.ember(18)).foregroundStyle(note == nil ? .white.opacity(0.45) : Theme.accent)
            } else if let e = m.error {
                Text("Live TV").font(.ember(44, .bold))
                Text(e).font(.ember(22)).foregroundStyle(.white.opacity(0.75))
            } else {
                Text("Live TV").font(.ember(44, .bold))
                Text(m.loading ? "Loading the guide…" : "Move down to the guide to pick a channel.")
                    .font(.ember(22)).foregroundStyle(.white.opacity(0.7))
            }
        }
        .frame(height: previewRect.height, alignment: .topLeading)
    }

    @ViewBuilder private func statusChip(_ ch: LiveChannel, _ p: LiveProg) -> some View {
        let n = m.now
        if p.s <= n && p.e > n {
            chip("\((p.e - n) / 60 + 1) min left", Theme.accent)
        } else if p.e <= n {
            if ch.archive > 0 && n - p.s < ch.archive * 86400 { chip("Catch-up", .white.opacity(0.85)) }
        } else {
            chip("Starts \(clock(p.s))", .white.opacity(0.6))
        }
    }

    private func chip(_ t: String, _ c: Color) -> some View {
        Text(t).font(.ember(17, .bold)).foregroundStyle(c)
            .padding(.horizontal, 12).padding(.vertical, 4)
            .background(Capsule().stroke(c.opacity(0.7), lineWidth: 1.5))
    }

    private var groupBar: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            LazyHStack(spacing: 14) {
                ForEach(m.groups) { g in
                    Button { Task { await m.choose(g.id) } } label: { Text(g.name) }
                        .buttonStyle(ChipStyle(on: m.group == g.id))
                }
            }
            .padding(.horizontal, side)
            .padding(.vertical, 14)
        }
        .frame(height: 76)
        .scrollClipDisabled()
    }

    private var ruler: some View {
        HStack(spacing: 0) {
            Text(dayLabel).font(.ember(18, .semibold)).foregroundStyle(.white.opacity(0.5))
                .frame(width: logoW + 12, alignment: .leading)
            ForEach(0..<4, id: \.self) { i in
                Text(clock(m.winStart + i * 1800)).font(.ember(18, .medium)).foregroundStyle(.white.opacity(0.6))
                    .frame(width: gridW / 4, alignment: .leading)
            }
        }
        .padding(.horizontal, side)
    }

    private var dayLabel: String {
        let d = Date(timeIntervalSince1970: TimeInterval(m.winStart))
        if Calendar.current.isDateInToday(d) { return "Today" }
        if Calendar.current.isDateInTomorrow(d) { return "Tomorrow" }
        let f = DateFormatter(); f.dateFormat = "EEE d MMM"
        return f.string(from: d)
    }

    private var grid: some View {
        ScrollView(.vertical, showsIndicators: false) {
            LazyVStack(alignment: .leading, spacing: 8) {
                ForEach(m.channels) { ch in
                    row(ch).onAppear { m.moreIfNeeded(ch) }
                }
            }
            .padding(.horizontal, side)
            .padding(.vertical, 12)
        }
        .background(alignment: .topLeading) { nowLine }
        .onChange(of: focus) { _, k in focusMoved(k) }
    }

    @ViewBuilder private var nowLine: some View {
        let n = m.now
        if n >= m.winStart && n < m.winStart + LiveModel.win {
            Rectangle().fill(Theme.accent).frame(width: 3)
                .frame(maxHeight: .infinity)
                .offset(x: side + logoW + 12 + CGFloat(n - m.winStart) * pps)
                .allowsHitTesting(false)
        }
    }

    private func row(_ ch: LiveChannel) -> some View {
        HStack(spacing: 0) {
            Button { watch(ch, nil) } label: {
                LiveCellBody(kind: .logo, tuned: m.tuned?.id == ch.id) {
                    ChannelLogo(ch: ch, w: 150, h: 56)
                }
            }
            .buttonStyle(BareButtonStyle())
            .frame(width: logoW, height: rowH)
            .focused($focus, equals: "\(ch.id)|L")
            .contextMenu { favButton(ch) }
            Color.clear.frame(width: 12)
            cells(ch)
            // past the right edge: moving here moves the guide on half an hour
            Button {} label: { Color.clear.frame(width: 2, height: rowH) }
                .buttonStyle(BareButtonStyle())
                .focused($focus, equals: "\(ch.id)|R")
        }
        .frame(height: rowH)
    }

    @ViewBuilder private func cells(_ ch: LiveChannel) -> some View {
        let a = m.winStart, b = m.winStart + LiveModel.win
        let list = m.programmes(ch).filter { $0.e > a && $0.s < b }
        HStack(spacing: 0) {
            if list.isEmpty {
                cell(ch, nil, width: gridW)
            } else {
                let lead = max(0, list[0].s - a)
                if lead > 0 { cell(ch, LiveProg(s: a, e: list[0].s, t: ""), width: CGFloat(lead) * pps) }
                ForEach(Array(list.enumerated()), id: \.offset) { i, p in
                    let x0 = max(p.s, a), x1 = min(p.e, b)
                    // a gap in the guide before the next programme
                    let gapTo = i + 1 < list.count ? list[i + 1].s : x1
                    cell(ch, p, width: CGFloat(x1 - x0) * pps)
                    if gapTo > x1 { Color.clear.frame(width: CGFloat(gapTo - x1) * pps) }
                }
            }
        }
        .frame(width: gridW, alignment: .leading)
        .clipped()
    }

    private func cell(_ ch: LiveChannel, _ p: LiveProg?, width: CGFloat) -> some View {
        let n = m.now
        let kind: LiveCellKind = p == nil || (p!.s <= n && p!.e > n) ? .now : p!.e <= n ? .past : .future
        return Button { watch(ch, p) } label: {
            LiveCellBody(kind: kind, tuned: m.tuned?.id == ch.id && kind == .now) {
                AnyView(VStack(alignment: .leading, spacing: 4) {
                    Text(p.map { $0.t.isEmpty ? "No information" : $0.t } ?? "No information")
                        .font(.ember(21, .semibold)).lineLimit(1)
                    if let p, !p.t.isEmpty, width > 150 {
                        Text("\(clock(p.s)) – \(clock(p.e))").font(.ember(16)).opacity(0.6).lineLimit(1)
                    }
                }
                .padding(.horizontal, width > 60 ? 16 : 4)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading))
            }
        }
        .buttonStyle(BareButtonStyle())
        .frame(width: max(8, width - 6), height: rowH)
        .padding(.trailing, 6)
        .focused($focus, equals: "\(ch.id)|\(p?.s ?? 0)")
        .contextMenu { favButton(ch) }
    }

    private func favButton(_ ch: LiveChannel) -> some View {
        Button {
            Task {
                let on = await m.toggleFavourite(ch)
                store.say(on ? "\(ch.name) added to Favourites" : "\(ch.name) taken out of Favourites")
            }
        } label: {
            Label(m.favs.contains(ch.id) ? "Remove from Favourites" : "Add to Favourites", systemImage: "star")
        }
    }

    private func key(_ k: String?) -> (LiveChannel, String)? {
        guard let k, let bar = k.firstIndex(of: "|"), let id = Int(k[..<bar]),
              let ch = m.channels.first(where: { $0.id == id }) else { return nil }
        return (ch, String(k[k.index(after: bar)...]))
    }

    private func focusMoved(_ k: String?) {
        guard let hit = key(k) else { return }
        let ch = hit.0, rest = hit.1
        note = nil
        if rest == "R" {   // the right edge: on half an hour, and back onto the programme now at the edge
            let edge = m.winStart + LiveModel.win
            if m.shift(1800) {
                let p = m.programmes(ch).first { $0.s < edge && $0.e >= edge } ?? m.programmes(ch).first { $0.s >= edge }
                focus = "\(ch.id)|\(p?.s ?? 0)"
            } else {
                focus = "\(ch.id)|\(m.programmes(ch).last { $0.s < edge }?.s ?? 0)"
            }
            return
        }
        if rest == "L" {   // the logo: back half an hour first, if the guide's been moved on
            if m.winStart > m.now / 1800 * 1800 && m.shift(-1800) {
                let p = m.programmes(ch).first { $0.e > m.winStart }
                focus = "\(ch.id)|\(p?.s ?? 0)"
                return
            }
            sel = (ch, m.current(ch))
        } else {
            let s = Int(rest) ?? 0
            sel = (ch, s == 0 ? m.current(ch) : m.programmes(ch).first { $0.s == s })
        }
        Task { await m.describe(ch, sel?.1) }
        // resting on a channel plays it in the corner
        previewTask?.cancel()
        previewTask = Task {
            try? await Task.sleep(nanoseconds: 800_000_000)
            if Task.isCancelled { return }
            if m.tuned?.id != ch.id || m.catchup != nil { m.tune(ch) }
        }
    }

    private func watch(_ ch: LiveChannel, _ p: LiveProg?) {
        let n = m.now
        if let p, p.s > n, !p.t.isEmpty {
            note = "\(p.t) starts at \(clock(p.s))"
            return
        }
        if let p, p.e <= n, !p.t.isEmpty {
            guard ch.archive > 0, n - p.s < ch.archive * 86400 else {
                note = "This channel doesn't keep catch-up"
                return
            }
            previewTask?.cancel()
            m.tune(ch, from: p)
        } else {
            previewTask?.cancel()
            if m.tuned?.id != ch.id || m.catchup != nil { m.tune(ch) }
        }
        goFull()
    }

    // MARK: full screen

    private func goFull() {
        withAnimation(.easeInOut(duration: 0.35)) { full = true }
        showBanner()
        focus = "full"
    }

    private func showBanner(_ secs: Double = 6) {
        bannerUntil = Date().addingTimeInterval(secs)
        withAnimation(.easeOut(duration: 0.25)) { banner = true }
    }

    private var fullScreen: some View {
        ZStack(alignment: .bottom) {
            // the remote: select shows the banner, up and down change channel, back returns to the guide
            Button { showBanner() } label: { Color.clear.frame(width: 1920, height: 1080) }
                .buttonStyle(BareButtonStyle())
                .focused($focus, equals: "full")
                .onMoveCommand { d in
                    switch d {
                    case .up: m.step(-1)
                    case .down: m.step(1)
                    case .left: if m.catchup != nil { m.core.seek(by: -30) }
                    case .right: if m.catchup != nil { m.core.seek(by: 30) }
                    default: break
                    }
                    showBanner()
                }
                .onPlayPauseCommand { m.core.togglePause(); showBanner() }
                .onExitCommand {
                    withAnimation(.easeInOut(duration: 0.35)) { full = false; banner = false }
                    if let t = m.tuned { focus = "\(t.id)|\(m.current(t)?.s ?? 0)" }
                }
                .contextMenu { if let t = m.tuned { favButton(t) } }
            if m.failed {
                Text("This channel isn't playing right now. Try another.").font(.ember(26, .semibold))
                    .padding(24).background(.black.opacity(0.6), in: RoundedRectangle(cornerRadius: 14))
                    .frame(maxHeight: .infinity)
            } else if m.buffering || !m.started {
                ProgressView().scaleEffect(1.8).tint(.white).frame(maxHeight: .infinity)
            }
            if banner, let t = m.tuned {
                LiveBanner(m: m, ch: t, tick: tick)
                    .transition(.move(edge: .bottom).combined(with: .opacity))
                    .allowsHitTesting(false)
            }
        }
        .frame(width: 1920, height: 1080)
    }
}

/// Sky's banner: the channel, what's on, the time left, and what's next.
private struct LiveBanner: View {
    @ObservedObject var m: LiveModel
    let ch: LiveChannel
    let tick: Date

    var body: some View {
        let now = m.now
        let p = m.catchup ?? m.current(ch)
        let nx = m.catchup == nil ? m.next(ch) : nil
        HStack(alignment: .center, spacing: 34) {
            VStack(spacing: 8) {
                ChannelLogo(ch: ch, w: 190, h: 86)
                Text("\(ch.num)").font(.ember(22, .semibold)).foregroundStyle(.white.opacity(0.6))
            }
            .frame(width: 210)
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 12) {
                    Text(m.catchup == nil ? "LIVE" : "CATCH-UP").font(.ember(16, .bold)).foregroundStyle(Theme.ink)
                        .padding(.horizontal, 10).padding(.vertical, 3)
                        .background(Capsule().fill(m.catchup == nil ? Color(red: 0.9, green: 0.2, blue: 0.2) : Theme.accent))
                    Text(p?.t ?? ch.name).font(.ember(38, .bold)).lineLimit(1)
                }
                if let p {
                    HStack(spacing: 18) {
                        Text(clock(p.s)).font(.ember(20, .medium)).foregroundStyle(.white.opacity(0.75))
                        if m.catchup == nil {
                            LiveBar(value: Double(now - p.s) / Double(max(1, p.e - p.s))).frame(width: 760)
                        } else {
                            LiveBar(value: m.dur > 0 ? m.pos / m.dur : 0).frame(width: 760)
                        }
                        Text(clock(p.e)).font(.ember(20, .medium)).foregroundStyle(.white.opacity(0.75))
                        if m.catchup == nil {
                            Text("\((p.e - now) / 60 + 1) min left").font(.ember(20, .semibold)).foregroundStyle(Theme.accent)
                        }
                    }
                    if let d = m.desc["\(ch.id)|\(p.s)"], !d.isEmpty {
                        Text(d).font(.ember(19)).foregroundStyle(.white.opacity(0.72)).lineLimit(2).frame(maxWidth: 1200, alignment: .leading)
                    }
                }
                if let nx {
                    Text("Next  \(clock(nx.s))  \(nx.t)").font(.ember(20, .medium)).foregroundStyle(.white.opacity(0.6)).lineLimit(1)
                }
            }
            Spacer(minLength: 0)
            VStack(alignment: .trailing, spacing: 6) {
                Text(clock(now)).font(.ember(30, .semibold))
                Text(m.catchup == nil ? "▲ ▼ change channel" : "◀ ▶ 30 seconds").font(.ember(16)).foregroundStyle(.white.opacity(0.45))
            }
        }
        .padding(.horizontal, 90)
        .padding(.top, 40)
        .padding(.bottom, 60)
        .frame(width: 1920)
        .background(LinearGradient(colors: [.clear, .black.opacity(0.75), .black.opacity(0.92)], startPoint: .top, endPoint: .bottom))
    }
}

private struct LiveBar: View {
    let value: Double
    var body: some View {
        GeometryReader { g in
            ZStack(alignment: .leading) {
                Capsule().fill(.white.opacity(0.18))
                Capsule().fill(Theme.accent).frame(width: g.size.width * CGFloat(min(1, max(0, value))))
            }
        }
        .frame(height: 6)
    }
}

/// The channel's logo; its name (and number) if there's no logo or it won't load.
private struct ChannelLogo: View {
    let ch: LiveChannel
    let w: CGFloat
    let h: CGFloat
    var body: some View {
        RemoteImage(url: ch.logo, fit: true) {
            Text(ch.name).font(.ember(18, .semibold)).multilineTextAlignment(.center).lineLimit(2).minimumScaleFactor(0.7)
        }
        .frame(width: w, height: h)
    }
}

/// A guide cell: dark at rest, white when you're on it, with what's on now a little lighter than the rest.
enum LiveCellKind { case logo, now, past, future }

private struct LiveCellBody<L: View>: View {
    let kind: LiveCellKind
    let tuned: Bool
    @ViewBuilder var label: () -> L
    @Environment(\.isFocused) private var focused

    var body: some View {
        let fill: Color = focused ? .white : kind == .now ? Color.white.opacity(0.12) : kind == .logo ? .clear : Color.white.opacity(0.06)
        label()
            .foregroundStyle(focused ? Theme.ink : kind == .past ? .white.opacity(0.55) : .white)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(RoundedRectangle(cornerRadius: 10).fill(fill))
            .overlay(alignment: .leading) {
                if tuned && !focused { Rectangle().fill(Theme.accent).frame(width: 4).clipShape(Capsule()) }
            }
            .scaleEffect(focused ? 1.03 : 1)
            .shadow(color: .black.opacity(focused ? 0.45 : 0), radius: 12, y: 6)
            .animation(.easeOut(duration: 0.14), value: focused)
    }
}
