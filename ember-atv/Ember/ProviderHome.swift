import SwiftUI

// MARK: - the services that get their own look
//
// Opening Netflix, Prime Video, Disney+... from Films or Series shows that service's own home page, in the look and
// the row order of its own TV app (filmed on the living-room TV, New Year 2027): its opening animation, its menu, its
// banner, its tiles and how they move. The titles come from lucapi's /provider/<key> (TMDB's UK listings for the
// service, your Top lists, and what you watch in Ember). The services' logos are loaded from TMDB and Wikidata when the
// page opens; none are kept in the app. The menus are drawn to look like the real ones; Back returns to Ember.

enum ProviderKey: String, CaseIterable, Identifiable {
    var id: String { rawValue }
    case netflix, prime, disney, iplayer, itvx, channel4, hbomax, appletv, now, paramount

    /// A tile's title -> the service it's for ("Netflix Shows", "Prime Video", "Disney+ Series"...).
    static func of(_ title: String) -> ProviderKey? {
        let t = title.lowercased()
        let table: [(String, ProviderKey)] = [
            ("^netflix", .netflix), ("^(amazon|prime video)", .prime), ("^disney\\s*(\\+|plus)", .disney),
            ("^(bbc )?iplayer", .iplayer), ("^itvx?\\b", .itvx), ("^(channel 4|all 4|c4)\\b", .channel4),
            ("^(hbo max|max)\\b", .hbomax), ("^apple tv", .appletv), ("^now( tv)?\\b", .now), ("^paramount", .paramount),
        ]
        return table.first { t.range(of: $0.0, options: .regularExpression) != nil }?.1
    }
}

/// How each service looks and moves.
struct ProviderLook {
    enum Nav { case topRight, topLeft, topCentre, leftRail }
    enum Hero { case card, follow, full, text, inset }
    enum Focus { case grow, ring, glow }

    let bg: Color
    var bg2: Color? = nil
    let family: String            // "Inter" or "Figtree"
    let accent: Color
    let nav: Nav
    let navItems: [String]
    var railIcons: [String] = []
    let hero: Hero
    let focus: Focus
    var tile = "land"              // land or port when resting
    var pill: Color = .white
    var pillInk: Color = .black
    var playLabel = "Play"
    var infoLabel = "More Info"
    var tagBg: Color = .white
    var tagInk: Color = .black
    var titleUnder = false         // the title (and category) printed under each tile

    static func of(_ k: ProviderKey) -> ProviderLook {
        switch k {
        case .netflix:
            return ProviderLook(bg: Color(hex: "#141414"), family: "Inter", accent: Color(hex: "#E50914"), nav: .topRight,
                                navItems: ["Home", "Series", "Films", "My Netflix"], hero: .card, focus: .grow, tile: "port",
                                pill: .white, pillInk: Color(hex: "#222222"), tagBg: Color.black.opacity(0.6), tagInk: .white)
        case .prime:
            return ProviderLook(bg: Color(hex: "#0F1E5A"), bg2: Color(hex: "#1B2C7A"), family: "Figtree", accent: Color(hex: "#1A98FF"),
                                nav: .topLeft, navItems: ["Home", "Movies", "TV shows", "Sports", "|prime", "Subscriptions"],
                                railIcons: ["magnifyingglass", "square.grid.2x2", "bookmark", "gearshape"],
                                hero: .follow, focus: .ring, playLabel: "Watch now", infoLabel: "More details",
                                tagBg: Color.white.opacity(0.92), tagInk: Color(hex: "#0B1A4A"))
        case .disney:
            return ProviderLook(bg: Color(hex: "#2A2F4A"), bg2: Color(hex: "#3B3F5E"), family: "Figtree", accent: Color(hex: "#3A8DFF"),
                                nav: .topCentre, navItems: ["For You", "@disney", "@hulu"],
                                railIcons: ["magnifyingglass", "house", "square.on.square", "film", "tv", "star", "gearshape"],
                                hero: .full, focus: .grow, tile: "port", playLabel: "DETAILS", infoLabel: "+",
                                tagBg: .white, tagInk: Color(hex: "#0E1430"))
        case .iplayer:
            return ProviderLook(bg: Color(hex: "#2B2452"), bg2: Color(hex: "#3A3270"), family: "Figtree", accent: Color(hex: "#FF4C98"),
                                nav: .leftRail, navItems: [],
                                railIcons: ["house", "tree", "tv", "folder", "magnifyingglass", "plus", "gearshape"],
                                hero: .text, focus: .grow, playLabel: "Play", infoLabel: "Watchlist", titleUnder: true)
        case .itvx:
            return ProviderLook(bg: Color(hex: "#3558C8"), bg2: Color(hex: "#3A60D6"), family: "Figtree", accent: Color(hex: "#DEEB52"),
                                nav: .leftRail, navItems: [],
                                railIcons: ["magnifyingglass", "house", "square.grid.2x2", "film", "xmark", "plus", "gearshape"],
                                hero: .inset, focus: .glow, tile: "port", pill: Color(hex: "#DEEB52"), pillInk: .black,
                                playLabel: "Watch now", infoLabel: "+", tagBg: Color(hex: "#DEEB52"), tagInk: Color(hex: "#203070"))
        case .channel4:
            return ProviderLook(bg: Color(hex: "#3A3B3F"), family: "Inter", accent: Color(hex: "#9BE870"), nav: .topCentre,
                                navItems: ["Home", "Search", "My4"], hero: .text, focus: .ring, playLabel: "Watch", infoLabel: "My List",
                                titleUnder: true)
        case .hbomax:
            return ProviderLook(bg: Color(hex: "#05060F"), bg2: Color(hex: "#15204A"), family: "Inter", accent: Color(hex: "#2E5BFF"),
                                nav: .leftRail, navItems: [], railIcons: ["magnifyingglass", "house", "tv", "film", "star", "sportscourt", "bookmark"],
                                hero: .full, focus: .ring, infoLabel: "My List", tagBg: Color(hex: "#2E5BFF"), tagInk: .white)
        case .appletv:
            return ProviderLook(bg: .black, family: "Inter", accent: .white, nav: .leftRail, navItems: [],
                                railIcons: ["magnifyingglass", "house", "appletv", "square.grid.2x2", "books.vertical"],
                                hero: .full, focus: .ring, playLabel: "Play", infoLabel: "+")
        case .now:
            return ProviderLook(bg: Color(hex: "#07121A"), bg2: Color(hex: "#0B1A24"), family: "Figtree", accent: Color(hex: "#00D1B2"),
                                nav: .leftRail, navItems: [], railIcons: ["magnifyingglass", "house", "tv", "film", "sportscourt", "bookmark"],
                                hero: .full, focus: .ring, pill: Color(hex: "#00D1B2"), pillInk: Color(hex: "#00201B"), playLabel: "Watch now",
                                infoLabel: "+", tagBg: Color(hex: "#00D1B2"), tagInk: Color(hex: "#00201B"))
        case .paramount:
            return ProviderLook(bg: Color(hex: "#081330"), bg2: Color(hex: "#0F2350"), family: "Inter", accent: Color(hex: "#0064FF"),
                                nav: .topLeft, navItems: ["Home", "Shows", "Movies", "Brands", "Watchlist"], hero: .full, focus: .ring,
                                pill: Color(hex: "#0064FF"), pillInk: .white, playLabel: "Watch Now", infoLabel: "+",
                                tagBg: Color(hex: "#0064FF"), tagInk: .white)
        }
    }

    func font(_ size: CGFloat, _ w: Font.Weight = .regular) -> Font {
        let suffix: String
        switch w {
        case .medium: suffix = "Medium"
        case .semibold: suffix = "SemiBold"
        case .bold: suffix = "Bold"
        case .heavy: suffix = "ExtraBold"
        case .black: suffix = "Black"
        default: suffix = "Regular"
        }
        return .custom("\(family)-\(suffix)", fixedSize: size)
    }
}

// MARK: - the page's data

struct ProviderMeta: Identifiable, Hashable {
    let meta: Meta
    var id: String { meta.id }
    let logo: URL?
    let hd: URL?
    let genres: [String]
    let runtime: Int?
    let age: String
    let tagline: String
    let seasons: Int?
    let progress: Double?
    let season: Int?
    let episode: Int?

    init(_ j: JSON, type: String) {
        meta = Meta(j, type: j.str("type") ?? type)
        logo = j.str("logo").flatMap(URL.init(string:))
        hd = j.str("backdropHD").flatMap(URL.init(string:))
        genres = j.strings("genres")
        runtime = j.int("runtime")
        age = j.str("age") ?? ""
        tagline = j.str("tagline") ?? ""
        seasons = j.int("seasons")
        progress = j.dbl("progress")
        season = j.int("season")
        episode = j.int("episode")
    }
    static func == (a: ProviderMeta, b: ProviderMeta) -> Bool { a.id == b.id }
    func hash(into h: inout Hasher) { h.combine(id) }

    /// "Series · Drama · 2027 · 15"
    var line: String {
        var bits: [String] = [meta.isSeries ? "Series" : "Film"]
        bits += genres.prefix(1)
        if !meta.year.isEmpty { bits.append(meta.year) }
        if meta.isSeries, let s = seasons { bits.append(s == 1 ? "1 Season" : "\(s) Seasons") }
        else if let r = runtime, r > 0 { bits.append(r >= 60 ? "\(r / 60)h \(r % 60)m" : "\(r)m") }
        return bits.joined(separator: " · ")
    }
}

struct ProviderRow: Identifiable {
    let id: String
    let kind: String
    let title: String
    let subtitle: String
    let items: [ProviderMeta]
    var top: Bool { kind == "top" }
    var cw: Bool { kind == "cw" }
}

@MainActor
final class ProviderModel: ObservableObject {
    @Published var hero: [ProviderMeta] = []
    @Published var rows: [ProviderRow] = []
    @Published var logo: URL?
    @Published var failed = false
    private static var memo: [ProviderKey: (Date, [ProviderMeta], [ProviderRow], URL?)] = [:]

    func load(_ key: ProviderKey) async {
        if let m = ProviderModel.memo[key], Date().timeIntervalSince(m.0) < 1800 {
            hero = m.1; rows = m.2; logo = m.3; return
        }
        var got: JSON?
        if ProcessInfo.processInfo.arguments.contains("-uitest-provider"),
           let u = Bundle.main.url(forResource: "provider-sample", withExtension: "json"), let d = try? Data(contentsOf: u) {
            got = try? JSONSerialization.jsonObject(with: d) as? JSON       // the simulator check: sample titles, no lucapi
        } else {
            got = try? await API.feedGet("/provider/\(key.rawValue)", timeout: 150)
        }
        guard let j = got else { failed = true; return }
        let h = j.arr("hero").map { ProviderMeta($0, type: "movie") }.filter { !$0.id.isEmpty }
        let r = j.arr("rows").enumerated().map { i, row -> ProviderRow in
            let typ = row.str("type") == "series" ? "series" : "movie"
            return ProviderRow(id: "\(key.rawValue)-\(i)", kind: row.str("kind") ?? "", title: row.str("title") ?? "",
                               subtitle: row.str("subtitle") ?? "",
                               items: row.arr("metas").map { ProviderMeta($0, type: typ) }.filter { !$0.id.isEmpty })
        }.filter { !$0.items.isEmpty }
        let l = j.str("logo").flatMap(URL.init(string:))
        hero = h; rows = r; logo = l
        ProviderModel.memo[key] = (Date(), h, r, l)
        for p in h.prefix(3) {
            _ = await ImageStore.shared.load(optional: p.hd ?? p.meta.backdropURL)
            _ = await ImageStore.shared.load(optional: p.logo)
        }
    }
}

// MARK: - the page

struct ProviderPage: View {
    @EnvironmentObject var store: Store
    let key: ProviderKey
    let tile: Tile?
    @StateObject private var model = ProviderModel()
    @State private var intro = true
    @State private var heroIdx = 0
    @State private var focusedItem: ProviderMeta?      // Prime: the banner follows the tile you're on
    @State private var inRows = false                  // the focus has gone below the banner
    @State private var focusRow = -1
    @FocusState private var heroButton: Int?

    private var look: ProviderLook { ProviderLook.of(key) }
    private var left: CGFloat { look.nav == .leftRail ? 170 : 110 }
    private var wordmark: URL? { tile?.logoKind == "wordmark" ? tile?.logo : nil }
    private var navLogo: URL? { wordmark ?? model.logo ?? tile?.logo }

    var body: some View {
        ZStack(alignment: .topLeading) {
            background
            if look.hero == .follow { followHero }
            ScrollViewReader { proxy in
                ScrollView(.vertical, showsIndicators: false) {
                    VStack(alignment: .leading, spacing: 0) {
                        Color.clear.frame(height: 0).id("top")
                        heroBlock
                        ForEach(Array(model.rows.enumerated()), id: \.element.id) { i, row in
                            ProviderRowView(row: row, look: look, left: left, onFocus: { item in
                                focusedItem = item
                                focusRow = i
                                if !inRows { withAnimation(.easeInOut(duration: 0.35)) { inRows = true } }
                                withAnimation(.easeInOut(duration: 0.4)) { proxy.scrollTo(row.id, anchor: rowAnchor) }
                            })
                            .id(row.id)
                            .opacity(look.hero == .follow && inRows && i < focusRow ? 0 : 1)
                            .animation(.easeInOut(duration: 0.35), value: focusRow)
                        }
                        if model.rows.isEmpty && !model.failed {
                            ProgressView().tint(look.accent).frame(maxWidth: .infinity).padding(.top, 80)
                        }
                        if model.failed {
                            Text("Couldn't load \(ProviderLook.name(key)) just now. Back, then try again.")
                                .font(look.font(26, .medium)).foregroundStyle(.white.opacity(0.8)).padding(.leading, left).padding(.top, 60)
                        }
                        Color.clear.frame(height: 400)
                    }
                }
                .scrollClipDisabled()
                .onChange(of: heroButton) { _, b in
                    if b != nil {
                        withAnimation(.easeInOut(duration: 0.35)) { inRows = false; focusRow = -1 }
                        withAnimation(.easeInOut(duration: 0.4)) { proxy.scrollTo("top", anchor: .top) }
                    }
                }
            }
            navBar.allowsHitTesting(false)
            if intro {
                ProviderIntro(key: key, logo: introLogo) { withAnimation(.easeOut(duration: 0.35)) { intro = false } }
                    .transition(.opacity)
                    .zIndex(10)
            }
        }
        .opacity(store.playing == nil ? 1 : 0)       // the page isn't drawn at all while something plays over it
        .ignoresSafeArea()
        .toolbar(.hidden, for: .tabBar)
        .task {
            intro = !ProviderIntro.played.contains(key)
            await model.load(key)
            if focusedItem == nil { focusedItem = model.hero.first ?? model.rows.first?.items.first }
        }
        .task(id: model.hero.count) {
            // the banner moves on by itself (not Netflix's billboard, or Prime's, which follows you)
            guard model.hero.count > 1, [.full, .text, .inset].contains(look.hero) else { return }
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 9_000_000_000)
                if Task.isCancelled { return }
                if heroButton == nil && inRows { continue }
                if store.playing != nil { continue }        // nothing moves behind the player
                let next = (heroIdx + 1) % model.hero.count
                _ = await ImageStore.shared.load(optional: model.hero[next].hd ?? model.hero[next].meta.backdropURL)
                withAnimation(.easeInOut(duration: 0.8)) { heroIdx = next }
            }
        }
    }

    private var introLogo: URL? {
        // Netflix's opening is its N: the app icon TMDB has; everyone else opens on their wordmark
        key == .netflix ? (model.logo ?? tile?.logo) : (wordmark ?? model.logo ?? tile?.logo)
    }

    /// Where the row you move to settles: just under the menu (Netflix, Disney+, iPlayer), low down under the
    /// banner (Prime, whose banner stays), or a third of the way down (the rest).
    private var rowAnchor: UnitPoint {
        if look.hero == .follow { return UnitPoint(x: 0, y: 0.85) }
        return UnitPoint(x: 0, y: look.focus == .grow ? 0.24 : 0.33)
    }

    private var current: ProviderMeta? {
        guard !model.hero.isEmpty else { return nil }
        return model.hero[min(heroIdx, model.hero.count - 1)]
    }

    // MARK: background

    @ViewBuilder private var background: some View {
        ZStack {
            LinearGradient(colors: [look.bg2 ?? look.bg, look.bg], startPoint: .top, endPoint: .bottom)
            if key == .disney, store.playing == nil, let c = current {
                // Disney+ takes the banner's colours into the whole page
                RemoteImage(url: c.meta.backdropURL) { Color.clear }
                    .frame(width: 1920, height: 1080).clipped()
                    .blur(radius: 90).opacity(0.55)
                    .overlay(LinearGradient(colors: [.clear, look.bg.opacity(0.9)], startPoint: .top, endPoint: .bottom))
                    .id(c.id).transition(.opacity)
            }
        }
        .ignoresSafeArea()
    }

    // MARK: banner

    @ViewBuilder private var heroBlock: some View {
        switch look.hero {
        case .follow:
            // Prime: the banner is behind the page; this keeps its buttons and leaves room above the first row
            VStack(alignment: .leading, spacing: 0) {
                Color.clear.frame(height: 560)
                heroButtons(for: focusedItem ?? current).padding(.leading, left)
                    .opacity(inRows ? 0 : 1).animation(.easeInOut(duration: 0.3), value: inRows)
                Color.clear.frame(height: 60)
            }
            .frame(height: 740, alignment: .top)
        case .card:
            netflixCard
        case .inset:
            itvxBanner
        default:
            fullBanner
        }
    }

    /// Netflix: a rounded billboard inside the page, the red N in its corner.
    private var netflixCard: some View {
        ZStack(alignment: .bottomLeading) {
            if let c = current {
                RemoteImage(url: c.hd ?? c.meta.backdropURL) { look.bg }
                    .frame(width: 1780, height: 700).clipped()
                LinearGradient(colors: [look.bg.opacity(0.88), look.bg.opacity(0.45), .clear], startPoint: .leading, endPoint: .trailing)
                VStack(alignment: .leading, spacing: 18) {
                    heroTitle(c, height: 170, width: 560)
                    Text(c.line + (c.age.isEmpty ? "" : " · ")).font(look.font(22, .bold)).foregroundStyle(.white)
                        + Text(c.age).font(look.font(18, .bold)).foregroundStyle(Color(hex: "#E64B8C"))
                    Text(c.meta.description).font(look.font(24, .medium)).foregroundStyle(.white).lineLimit(3)
                        .frame(maxWidth: 760, alignment: .leading)
                    heroButtons(for: c)
                }
                .padding(.leading, 50).padding(.bottom, 50)
                tag("Recently added").padding(24).frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottomTrailing)
                providerMark.padding(28).frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            }
        }
        .frame(width: 1780, height: 700)
        .clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
        .padding(.leading, 70).padding(.top, 130).padding(.bottom, 30)
        .opacity(inRows ? 0 : 1)
        .animation(.easeInOut(duration: 0.4), value: inRows)
    }

    /// Disney+, iPlayer, Channel 4 and the rest: the picture fills the screen, words on the left.
    private var fullBanner: some View {
        ZStack(alignment: .bottomLeading) {
            if let c = current {
                RemoteImage(url: c.hd ?? c.meta.backdropURL) { Color.clear }
                    .frame(width: 1920, height: 900).clipped()
                    .id(c.id).transition(.opacity)
                LinearGradient(colors: [look.bg.opacity(0.9), look.bg.opacity(0.45), .clear], startPoint: .leading, endPoint: UnitPoint(x: 0.65, y: 0.5))
                LinearGradient(colors: [look.bg, .clear], startPoint: .bottom, endPoint: UnitPoint(x: 0.5, y: 0.55))
                VStack(alignment: .leading, spacing: 16) {
                    if key == .disney, c.meta.year == String(Calendar.current.component(.year, from: Date())) || c.meta.year == String(Calendar.current.component(.year, from: Date()) - 1) {
                        Text(c.meta.isSeries ? "New Series" : "New Movie").font(look.font(18, .bold)).foregroundStyle(.white)
                            .padding(.horizontal, 12).padding(.vertical, 5).background(look.accent, in: RoundedRectangle(cornerRadius: 6))
                    }
                    if look.hero == .text {
                        Text(c.meta.name).font(look.font(70, .heavy)).foregroundStyle(.white).lineLimit(2)
                            .frame(maxWidth: 1000, alignment: .leading).shadow(color: .black.opacity(0.4), radius: 10)
                        if key == .channel4 {
                            Text(c.meta.year.isEmpty ? (c.genres.first ?? "") : "New for \(c.meta.year)").font(look.font(22, .bold)).foregroundStyle(look.accent)
                        } else {
                            Text(c.genres.first ?? (c.meta.isSeries ? "Series" : "Film")).font(look.font(24, .bold)).foregroundStyle(.white)
                        }
                    } else {
                        heroTitle(c, height: 180, width: 560)
                        if !c.tagline.isEmpty { Text(c.tagline).font(look.font(26, .heavy)).foregroundStyle(.white).lineLimit(1) }
                        Text(c.line).font(look.font(22, .semibold)).foregroundStyle(.white.opacity(0.9))
                    }
                    Text(c.meta.description).font(look.font(23, .medium)).foregroundStyle(.white.opacity(0.92)).lineLimit(3)
                        .frame(maxWidth: 760, alignment: .leading)
                    heroButtons(for: c)
                }
                .padding(.leading, left).padding(.bottom, 80)
                dots.padding(.bottom, 40).frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottom)
            }
        }
        .frame(width: 1920, height: 900)
        .clipped()
    }

    /// ITVX: a framed collection banner, inset, with dots under it.
    private var itvxBanner: some View {
        VStack(alignment: .leading, spacing: 14) {
            ZStack(alignment: .leading) {
                if let c = current {
                    LinearGradient(colors: [Color(hex: "#2B47A8"), Color(hex: "#3B63E0")], startPoint: .leading, endPoint: .trailing)
                    RemoteImage(url: c.hd ?? c.meta.backdropURL) { Color.clear }
                        .frame(width: 900, height: 560).clipped()
                        .mask(LinearGradient(colors: [.clear, .black, .black], startPoint: .leading, endPoint: UnitPoint(x: 0.35, y: 0.5)))
                        .frame(maxWidth: .infinity, alignment: .trailing)
                        .id(c.id).transition(.opacity)
                    VStack(alignment: .leading, spacing: 16) {
                        heroTitle(c, height: 160, width: 600)
                        Text(c.line.uppercased()).font(look.font(18, .heavy)).tracking(3).foregroundStyle(.white)
                        Text(c.meta.description).font(look.font(22, .semibold)).foregroundStyle(.white).lineLimit(3)
                            .frame(maxWidth: 640, alignment: .leading)
                        heroButtons(for: c)
                    }
                    .padding(.leading, 60)
                }
            }
            .frame(width: 1700, height: 560)
            .clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 22, style: .continuous).stroke(.white.opacity(0.85), lineWidth: 3))
            dots.frame(width: 1700)
        }
        .padding(.leading, left).padding(.top, 110).padding(.bottom, 20)
    }

    /// Prime: the banner always shows the tile you're on (crossfading as you move).
    private var followHero: some View {
        let c = focusedItem ?? current
        return ZStack(alignment: .topLeading) {
            if let c {
                RemoteImage(url: c.hd ?? c.meta.backdropURL) { Color.clear }
                    .frame(width: 1360, height: 760).clipped()
                    .frame(maxWidth: .infinity, alignment: .trailing)
                    .id("bg-\(c.id)").transition(.opacity)
                LinearGradient(colors: [look.bg2 ?? look.bg, (look.bg2 ?? look.bg).opacity(0.9), .clear], startPoint: .leading, endPoint: UnitPoint(x: 0.55, y: 0.5))
                LinearGradient(colors: [look.bg, .clear], startPoint: .bottom, endPoint: UnitPoint(x: 0.5, y: 0.6))
                VStack(alignment: .leading, spacing: 14) {
                    heroTitle(c, height: 170, width: 520)
                    if let r = c.meta.rating, let v = Double(r), v >= 7 {
                        Text("Rated \(r) on IMDb").font(look.font(22, .heavy)).foregroundStyle(Color(hex: "#7CE07C"))
                    }
                    Text(c.line + (c.age.isEmpty ? "" : "   \(c.age)") + "   UHD").font(look.font(21, .semibold)).foregroundStyle(.white.opacity(0.9))
                    Text(c.meta.description).font(look.font(22, .medium)).foregroundStyle(.white.opacity(0.9)).lineLimit(2)
                        .frame(maxWidth: 760, alignment: .leading)
                    HStack(spacing: 8) { Circle().fill(look.accent).frame(width: 14, height: 14); Text("Included with Prime") }
                        .font(look.font(19, .bold)).foregroundStyle(.white.opacity(0.9))
                }
                .id("tx-\(c.id)").transition(.opacity)
                .padding(.leading, left).padding(.top, 170)
            }
        }
        .frame(width: 1920, height: 760)
        .animation(.easeInOut(duration: 0.45), value: c?.id)
        .allowsHitTesting(false)
    }

    private var dots: some View {
        HStack(spacing: 8) {
            ForEach(0..<min(model.hero.count, 8), id: \.self) { i in
                Capsule().fill(.white.opacity(i == heroIdx ? 1 : 0.45)).frame(width: i == heroIdx ? 28 : 10, height: 10)
            }
        }
        .padding(.horizontal, key == .channel4 ? 12 : 0).padding(.vertical, key == .channel4 ? 8 : 0)
        .background(key == .channel4 ? Color.black.opacity(0.35) : .clear, in: Capsule())
    }

    @ViewBuilder private func heroTitle(_ c: ProviderMeta, height: CGFloat, width: CGFloat) -> some View {
        if let l = c.logo {
            RemoteImage(url: l, fit: true) { Text(c.meta.name).font(look.font(64, .heavy)).foregroundStyle(.white) }
                .frame(maxWidth: width, maxHeight: height, alignment: .bottomLeading)
                .frame(width: width, height: height, alignment: .bottomLeading)
        } else {
            TitleArt(meta: c.meta, height: height, width: width)
        }
    }

    @ViewBuilder private func heroButtons(for c: ProviderMeta?) -> some View {
        if let c {
            HStack(spacing: 16) {
                if key == .disney {
                    NavigationLink(value: c.meta) { Text(look.playLabel).tracking(3) }
                        .buttonStyle(ProviderButtonStyle(look: look, kind: .light)).focused($heroButton, equals: 0)
                    Button { Task { await store.toggleWatchlist(c.meta) } } label: { Image(systemName: store.watchlist.contains(c.meta.id) ? "checkmark" : "plus") }
                        .buttonStyle(ProviderButtonStyle(look: look, kind: .round)).focused($heroButton, equals: 1)
                } else {
                    Button { play(c.meta) } label: { Label(look.playLabel, systemImage: "play.fill") }
                        .buttonStyle(ProviderButtonStyle(look: look, kind: .primary)).focused($heroButton, equals: 0)
                    if look.infoLabel == "+" {
                        Button { Task { await store.toggleWatchlist(c.meta) } } label: { Image(systemName: store.watchlist.contains(c.meta.id) ? "checkmark" : "plus") }
                            .buttonStyle(ProviderButtonStyle(look: look, kind: .round)).focused($heroButton, equals: 1)
                    } else if look.infoLabel == "Watchlist" || look.infoLabel == "My List" {
                        Button { Task { await store.toggleWatchlist(c.meta) } } label: {
                            Label(look.infoLabel, systemImage: store.watchlist.contains(c.meta.id) ? "checkmark" : "plus")
                        }
                        .buttonStyle(ProviderButtonStyle(look: look, kind: .secondary)).focused($heroButton, equals: 1)
                    } else {
                        NavigationLink(value: c.meta) { Text(look.infoLabel) }
                            .buttonStyle(ProviderButtonStyle(look: look, kind: .secondary)).focused($heroButton, equals: 1)
                    }
                }
            }
            .focusSection()
        }
    }

    private func tag(_ s: String) -> some View {
        Text(s).font(look.font(16, .bold)).foregroundStyle(look.tagInk)
            .padding(.horizontal, 10).padding(.vertical, 5).background(look.tagBg, in: RoundedRectangle(cornerRadius: 6))
    }

    /// The service's little mark on its own artwork (Netflix's N).
    private var providerMark: some View {
        RemoteImage(url: model.logo, fit: true) { Color.clear }.frame(width: 44, height: 44)
            .clipShape(RoundedRectangle(cornerRadius: 6))
    }

    // MARK: menu

    @ViewBuilder private var navBar: some View {
        let ink = Color.white
        switch look.nav {
        case .topRight:
            // Netflix: your picture top left; Search, Home, Series, Films, My Netflix top right
            ZStack(alignment: .top) {
                LinearGradient(colors: [look.bg.opacity(inRows ? 1 : 0.0), look.bg.opacity(0)], startPoint: .top, endPoint: .bottom).frame(height: 190)
                HStack(spacing: 14) {
                    RoundedRectangle(cornerRadius: 8).fill(Color(hex: "#E87BA5")).frame(width: 56, height: 56)
                        .overlay(Image(systemName: "face.smiling").font(.system(size: 28)).foregroundStyle(.white))
                    Image(systemName: "chevron.down").font(.system(size: 16, weight: .bold)).foregroundStyle(.white.opacity(0.8))
                    emberHint.padding(.leading, 30)
                    Spacer()
                    Image(systemName: "magnifyingglass").font(.system(size: 28, weight: .semibold)).foregroundStyle(ink).padding(.trailing, 12)
                    ForEach(look.navItems, id: \.self) { s in navPill(s, on: s == "Home", soft: true) }
                }
                .padding(.horizontal, 70).padding(.top, 44)
            }
        case .topLeft:
            VStack(alignment: .leading, spacing: 0) {
                HStack(spacing: 12) {
                    ForEach(look.navItems, id: \.self) { s in
                        if s == "|prime" {
                            Rectangle().fill(.white.opacity(0.5)).frame(width: 2, height: 30)
                            RemoteImage(url: wordmark ?? navLogo, fit: true) { Text("prime").font(look.font(24, .heavy)) }.frame(width: 90, height: 38)
                        } else if s == "Subscriptions" {
                            Label(s, systemImage: "square.grid.2x2").font(look.font(23, .bold)).foregroundStyle(.white.opacity(0.9)).padding(.horizontal, 10)
                        } else {
                            navPill(s, on: s == "Home", soft: false)
                        }
                    }
                    Spacer()
                    emberHint
                }
                .padding(.leading, left).padding(.trailing, 70).padding(.top, 40)
                if !look.railIcons.isEmpty {
                    VStack(spacing: 38) { ForEach(look.railIcons, id: \.self) { i in Image(systemName: i).font(.system(size: 24)).foregroundStyle(.white.opacity(0.75)) } }
                        .padding(.leading, 36).padding(.top, 240)
                }
            }
            .opacity(inRows && key == .prime ? 0 : 1)
        case .topCentre:
            ZStack(alignment: .top) {
                if key == .disney {
                    rail.frame(maxWidth: .infinity, alignment: .leading)
                    HStack(spacing: 26) {
                        navPill("For You", on: true, soft: true)
                        RemoteImage(url: wordmark ?? navLogo, fit: true) { Text("Disney+").font(look.font(22, .bold)) }.frame(width: 100, height: 40)
                        Text("hulu").font(look.font(24, .heavy)).foregroundStyle(.white)
                    }
                    .padding(.top, 40).opacity(inRows ? 0 : 1)
                } else {
                    HStack(spacing: 4) { ForEach(look.navItems, id: \.self) { s in navPill(s, on: s == "Home", soft: false) } }
                        .padding(5).background(Color(white: 0.12).opacity(0.75), in: Capsule())
                        .padding(.top, 40).opacity(inRows ? 0 : 1)
                }
                emberHint.padding(.top, 52).padding(.trailing, 70).frame(maxWidth: .infinity, alignment: .trailing)
            }
        case .leftRail:
            ZStack(alignment: .topLeading) {
                rail
                emberHint.padding(.top, 50).padding(.trailing, 70).frame(maxWidth: .infinity, alignment: .trailing)
            }
        }
    }

    /// The thin column of icons on the left (Disney+, iPlayer, ITVX...), with the top: logo or profile.
    private var rail: some View {
        VStack(alignment: .center, spacing: 0) {
            Group {
                switch key {
                case .iplayer:
                    Circle().fill(Color(hex: "#5AA9E6")).frame(width: 52, height: 52)
                        .overlay(Text("E").font(look.font(24, .heavy)).foregroundStyle(.white))
                case .disney:
                    Circle().fill(Color(hex: "#8893B8")).frame(width: 56, height: 56).overlay(Image(systemName: "person.fill").foregroundStyle(.white))
                default:
                    RemoteImage(url: wordmark ?? navLogo, fit: true) { Color.clear }.frame(width: 110, height: 44)
                }
            }
            .padding(.top, 36).padding(.bottom, 70)
            VStack(spacing: 40) {
                ForEach(Array(look.railIcons.enumerated()), id: \.offset) { i, name in
                    let home = name == "house" || (key == .appletv && name == "appletv")
                    VStack(spacing: 6) {
                        Image(systemName: name).font(.system(size: 28, weight: .medium))
                            .foregroundStyle(home && key == .itvx ? look.accent : .white.opacity(home ? 1 : 0.8))
                        if home && key == .iplayer { Capsule().fill(look.accent).frame(width: 22, height: 4) }
                    }
                }
            }
            Spacer()
        }
        .frame(width: 120)
        .padding(.leading, 20)
        .background(LinearGradient(colors: [look.bg.opacity(0.85), .clear], startPoint: .leading, endPoint: .trailing).frame(width: 220).ignoresSafeArea(),
                    alignment: .leading)
    }

    private func navPill(_ s: String, on: Bool, soft: Bool) -> some View {
        Text(s).font(look.font(23, .bold))
            .foregroundStyle(on ? (soft ? .white : (key == .prime ? Color(hex: "#0B1A4A") : Color(hex: "#333333"))) : .white.opacity(0.85))
            .padding(.horizontal, 22).padding(.vertical, 8)
            .background(on ? (soft ? Color.white.opacity(0.24) : Color.white) : .clear, in: Capsule())
    }

    /// Back returns to Ember: said quietly in the corner, in Ember's colours.
    private var emberHint: some View {
        HStack(spacing: 8) {
            Image(systemName: "flame.fill").foregroundStyle(Theme.accent)
            Text("Back to Ember").font(.ember(17, .semibold)).foregroundStyle(.white.opacity(0.8))
        }
        .padding(.horizontal, 14).padding(.vertical, 7)
        .background(.black.opacity(0.45), in: Capsule())
    }

    private func play(_ m: Meta) {
        let p = store.progress[m.id]
        if m.isSeries {
            store.playBest(m, season: p?.season ?? 1, episode: p?.episode ?? 1, epTitle: p?.episodeTitle ?? "", start: p?.position ?? 0)
        } else {
            store.playBest(m, start: p?.position ?? 0)
        }
    }
}

extension ProviderLook {
    static func name(_ k: ProviderKey) -> String {
        ["netflix": "Netflix", "prime": "Prime Video", "disney": "Disney+", "iplayer": "BBC iPlayer", "itvx": "ITVX",
         "channel4": "Channel 4", "hbomax": "HBO Max", "appletv": "Apple TV", "now": "NOW", "paramount": "Paramount+"][k.rawValue] ?? ""
    }
}

// MARK: - buttons

struct ProviderButtonStyle: ButtonStyle {
    enum Kind { case primary, secondary, round, light }
    let look: ProviderLook
    let kind: Kind
    func makeBody(configuration: Configuration) -> some View {
        ProviderButtonBody(label: configuration.label, pressed: configuration.isPressed, look: look, kind: kind)
    }
}

private struct ProviderButtonBody<L: View>: View {
    let label: L
    let pressed: Bool
    let look: ProviderLook
    let kind: ProviderButtonStyle.Kind
    @Environment(\.isFocused) private var focused

    var body: some View {
        let fill: Color = {
            switch kind {
            case .primary: return focused ? look.pill : look.pill.opacity(0.88)
            case .light: return focused ? .white : .white.opacity(0.85)
            case .secondary, .round: return focused ? .white : .white.opacity(0.2)
            }
        }()
        let ink: Color = {
            switch kind {
            case .primary: return look.pillInk
            case .light: return Color(hex: "#444444")
            case .secondary, .round: return focused ? .black : .white
            }
        }()
        label
            .font(look.font(kind == .light ? 20 : 24, .bold))
            .foregroundStyle(ink)
            .padding(.horizontal, kind == .round ? 0 : 36)
            .frame(width: kind == .round ? 62 : nil, height: 62)
            .background { if kind == .round { Circle().fill(fill) } else { Capsule().fill(fill) } }
            .scaleEffect(pressed ? 0.95 : focused ? 1.07 : 1)
            .shadow(color: .black.opacity(focused ? 0.45 : 0), radius: 14, y: 6)
            .animation(.easeOut(duration: 0.18), value: focused)
    }
}

// MARK: - rows

struct ProviderRowView: View {
    let row: ProviderRow
    let look: ProviderLook
    let left: CGFloat
    let onFocus: (ProviderMeta) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                if row.title.hasPrefix("We think") { Image(systemName: "hand.thumbsup.fill").font(.system(size: 24)) }
                Text(row.title).font(look.font(28, .heavy))
                if !row.subtitle.isEmpty { Text(row.subtitle).font(look.font(28, .medium)).foregroundStyle(.white.opacity(0.75)) }
            }
            .foregroundStyle(.white)
            .padding(.leading, left)
            ScrollViewReader { proxy in
                ScrollView(.horizontal, showsIndicators: false) {
                    LazyHStack(alignment: .top, spacing: spacing) {
                        ForEach(Array(row.items.enumerated()), id: \.element.id) { i, item in
                            ProviderTile(item: item, rank: row.top ? i + 1 : nil, row: row, look: look) { w in
                                onFocus(item)
                                let x = min(1, max(0, (left - 20) / max(1, 1920 - w)))
                                withAnimation(.easeInOut(duration: 0.3)) { proxy.scrollTo(item.id, anchor: UnitPoint(x: x, y: 0.5)) }
                            }
                            .id(item.id)
                        }
                    }
                    .padding(.leading, left).padding(.trailing, 200)
                    .padding(.vertical, 26)
                }
                .scrollClipDisabled()
            }
        }
        .padding(.bottom, 24)
        .focusSection()
    }

    private var spacing: CGFloat { look.focus == .grow ? 18 : 22 }
}

struct ProviderTile: View {
    @EnvironmentObject var store: Store
    let item: ProviderMeta
    let rank: Int?
    let row: ProviderRow
    let look: ProviderLook
    let focusedNow: (CGFloat) -> Void

    var body: some View {
        NavigationLink(value: item.meta) {
            ProviderTileFace(item: item, rank: rank, row: row, look: look, focusedNow: focusedNow)
        }
        .buttonStyle(ProviderCardStyle())
        .onPlayPauseCommand { play() }
        .contextMenu { PosterMenu(meta: item.meta) }
    }

    private func play() {
        let p = store.progress[item.meta.id]
        if item.meta.isSeries {
            store.playBest(item.meta, season: item.season ?? p?.season ?? 1, episode: item.episode ?? p?.episode ?? 1,
                           epTitle: p?.episodeTitle ?? "", start: p?.position ?? 0)
        } else {
            store.playBest(item.meta, start: p?.position ?? 0)
        }
    }
}

/// No tvOS card lift: each service moves its tiles its own way (ProviderTileFace).
struct ProviderCardStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.scaleEffect(configuration.isPressed ? 0.97 : 1)
    }
}

private struct ProviderTileFace: View {
    @EnvironmentObject var store: Store
    @Environment(\.isFocused) private var focused
    let item: ProviderMeta
    let rank: Int?
    let row: ProviderRow
    let look: ProviderLook
    let focusedNow: (CGFloat) -> Void
    @State private var open = false
    @State private var resting = false

    // sizes: grow services open the tile you rest on into a big landscape card, the same height as the posters
    private var restSize: CGSize {
        if rank != nil { return look.focus == .ring && look.tile == "land" ? CGSize(width: 250, height: 141) : CGSize(width: 230, height: 345) }
        if row.cw { return CGSize(width: 400, height: 225) }
        return look.tile == "port" ? CGSize(width: 240, height: 360) : CGSize(width: 400, height: 225)
    }
    private var openSize: CGSize {
        if look.focus != .grow { return restSize }
        return look.tile == "port" || rank != nil ? CGSize(width: 640, height: 360) : CGSize(width: 620, height: 349)
    }
    private var size: CGSize { open ? openSize : restSize }
    private var landscape: Bool { size.width > size.height }

    var body: some View {
        HStack(alignment: look.focus == .grow ? .top : .bottom, spacing: -30) {
            if let rank {
                OutlinedText(text: "\(rank)", size: size.height * 0.95, font: look.family + "-Black", tracking: -10,
                             color: .white.opacity(0.55), lineWidth: 4)
                    .offset(y: look.focus == .grow ? size.height * 0.08 : size.height * 0.06)
            }
            VStack(alignment: .leading, spacing: 10) {
                picture
                    .frame(width: size.width, height: size.height)
                    .clipShape(RoundedRectangle(cornerRadius: radius, style: .continuous))
                    .overlay(ring)
                    .shadow(color: glow, radius: look.focus == .glow && focused ? 26 : 0)
                    .shadow(color: .black.opacity(focused ? 0.5 : 0), radius: 18, y: 10)
                    .scaleEffect(scale)
                if look.titleUnder && !open {
                    VStack(alignment: .leading, spacing: 2) {
                        if look.family == "Figtree" && !item.genres.isEmpty { Text(item.genres[0]).font(look.font(17, .semibold)).foregroundStyle(.white.opacity(0.75)) }
                        Text(item.meta.name).font(look.font(20, look.family == "Figtree" ? .heavy : .medium)).foregroundStyle(.white.opacity(0.9)).lineLimit(1)
                    }
                    .frame(width: size.width, alignment: .leading)
                }
                if open && look.focus == .grow {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(item.line + (item.age.isEmpty ? "" : " · \(item.age)")).font(look.font(21, .bold)).foregroundStyle(.white)
                        Text(item.meta.description).font(look.font(20, .medium)).foregroundStyle(.white.opacity(0.85)).lineLimit(2)
                    }
                    .frame(width: max(size.width, 700), alignment: .leading)
                    .transition(.opacity)
                }
                if look.focus == .glow && focused {
                    Text(([item.meta.isSeries ? "SERIES" : "FILM"] + item.genres.prefix(2).map { $0.uppercased() }).joined(separator: " · "))
                        .font(look.font(16, .heavy)).foregroundStyle(.white).frame(width: 600, alignment: .leading).lineLimit(1)
                }
            }
        }
        .frame(height: look.focus == .grow ? openSize.height + 96 : nil, alignment: .top)
        .animation(.spring(response: 0.38, dampingFraction: 0.86), value: open)
        .animation(.easeOut(duration: 0.2), value: focused)
        .onChange(of: focused) { _, on in
            if on { focusedNow(openSize.width + (rank != nil ? 150 : 0)) }
            guard look.focus == .grow else { return }
            resting = on
            if on {
                Task {
                    try? await Task.sleep(nanoseconds: 180_000_000)
                    if resting { open = true }
                }
            } else { open = false }
        }
        .onAppear { store.wantRelease(item.meta) }
    }

    private var radius: CGFloat { look.family == "Inter" && look.titleUnder ? 4 : (look.tile == "port" ? 12 : 8) }
    private var scale: CGFloat { focused && look.focus != .grow ? 1.06 : 1 }
    private var glow: Color { look.focus == .glow && focused ? look.accent.opacity(0.9) : .clear }

    @ViewBuilder private var ring: some View {
        let shape = RoundedRectangle(cornerRadius: radius, style: .continuous)
        if focused {
            switch look.focus {
            case .glow: shape.stroke(look.accent, lineWidth: 5)
            case .ring: shape.stroke(.white, lineWidth: 5)
            case .grow: shape.stroke(.white, lineWidth: 4)
            }
        }
    }

    @ViewBuilder private var picture: some View {
        ZStack(alignment: .bottomLeading) {
            if landscape {
                RemoteImage(url: item.meta.backdropURL) { placeholder }
                if open || row.cw || look.tile == "land" {
                    LinearGradient(colors: [.black.opacity(0.55), .clear], startPoint: .bottom, endPoint: .center)
                    if let l = item.logo, open || row.cw {
                        RemoteImage(url: l, fit: true) { Color.clear }
                            .frame(maxWidth: size.width * 0.5, maxHeight: size.height * 0.3, alignment: .bottomLeading)
                            .padding(18)
                    }
                }
            } else {
                RemoteImage(url: item.meta.posterURL) { placeholder }
            }
            if let p = item.progress, p > 0 {
                VStack { Spacer(); ZStack(alignment: .leading) {
                    Rectangle().fill(.white.opacity(0.3))
                    Rectangle().fill(look.accent == .white ? Theme.accent : (look.focus == .grow ? Color(hex: "#E50914") : look.accent))
                        .frame(width: size.width * CGFloat(min(p, 100) / 100))
                }.frame(height: 6) }
            }
            if let b = badge {
                Text(b).font(look.font(13, .heavy)).foregroundStyle(look.tagInk)
                    .padding(.horizontal, 8).padding(.vertical, 4)
                    .background(look.tagBg, in: RoundedRectangle(cornerRadius: 4))
                    .padding(10).frame(maxWidth: .infinity, maxHeight: .infinity, alignment: look.focus == .grow ? .bottomTrailing : .topTrailing)
            }
        }
    }

    private var placeholder: some View {
        ZStack { Color.white.opacity(0.08); Text(item.meta.name).font(look.font(18, .semibold)).foregroundStyle(.white.opacity(0.7)).multilineTextAlignment(.center).padding() }
    }

    /// The little tags the apps put on tiles.
    private var badge: String? {
        let thisYear = Calendar.current.component(.year, from: Date())
        let recent = Int(item.meta.year).map { $0 >= thisYear - 1 } ?? false
        switch look.focus {
        case .grow where open:
            return row.kind == "new" || recent ? "Recently added" : (rank.map { "No. \($0) in \(item.meta.isSeries ? "Series" : "Films")" })
        case .ring where look.tagBg != .white || look.family == "Figtree":
            if rank != nil { return ["MOST LIKED", "TRENDING", "NEW EPISODE", "TOP 10"][(rank! - 1) % 4] }
            if row.kind == "new" { return item.meta.isSeries ? "NEW EPISODE" : "NEW MOVIE" }
            if row.kind == "orig" { return "ORIGINAL" }
            return nil
        case .glow:
            return row.kind == "new" && recent ? "RECENTLY ADDED" : nil
        default:
            return nil
        }
    }
}

// MARK: - the openings

/// Each service's opening, full screen, once a session. Their logos come from TMDB/Wikidata; the light, chevrons,
/// arcs and glows are drawn here. No sound is copied.
struct ProviderIntro: View {
    static var played = Set<ProviderKey>()
    let key: ProviderKey
    let logo: URL?
    let done: () -> Void
    @State private var start: Date?
    @State private var logoImg: UIImage?

    private var length: Double {
        switch key {
        case .netflix: return 2.6
        case .itvx: return 1.7
        case .iplayer: return 1.9
        case .disney: return 2.0
        case .prime: return 1.8
        case .channel4: return 1.7
        default: return 1.4
        }
    }

    var body: some View {
        TimelineView(.animation) { ctx in
            let t = start.map { min(1, ctx.date.timeIntervalSince($0) / length) } ?? 0
            ZStack {
                switch key {
                case .netflix: netflix(t)
                case .prime: prime(t)
                case .disney: disney(t)
                case .iplayer: iplayer(t)
                case .itvx: itvx(t)
                case .channel4: channel4(t)
                default: plain(t)
                }
            }
        }
        .frame(width: 1920, height: 1080)
        .background(Color.black)
        .ignoresSafeArea()
        .task {
            ProviderIntro.played.insert(key)
            logoImg = await ImageStore.shared.load(optional: logo)      // the logo first, so it's there from frame one
            start = Date()
            try? await Task.sleep(nanoseconds: UInt64(length * 1_000_000_000))
            done()
        }
    }

    @ViewBuilder private func logoView(_ w: CGFloat, _ h: CGFloat) -> some View {
        if let logoImg { Image(uiImage: logoImg).resizable().scaledToFit().frame(width: w, height: h) }
    }

    /// Black; the N rises out of the dark with a red glow, then the camera flies into it and it bursts into ribbons of light.
    private func netflix(_ t: Double) -> some View {
        ZStack {
            Color.black
            // the ribbons: red and coloured light, stretching as the N is flown into
            HStack(spacing: 10) {
                ForEach(0..<34, id: \.self) { i in
                    let c: Color = [Color(hex: "#E50914"), Color(hex: "#B20710"), Color(hex: "#FF6B6B"), Color(hex: "#6FD3FF"), Color(hex: "#FFD23F"), Color(hex: "#E50914")][i % 6]
                    Rectangle().fill(c).frame(width: [6, 3, 8, 2, 4][i % 5])
                }
            }
            .frame(height: 1400)
            .scaleEffect(x: 1, y: NetflixPhase.streak(t))
            .opacity(NetflixPhase.streakOpacity(t))
            logoView(260, 360)
                .shadow(color: Color(hex: "#E50914").opacity(0.8), radius: 40)
                .scaleEffect(NetflixPhase.logoScale(t))
                .opacity(NetflixPhase.logoOpacity(t))
        }
    }

    /// Deep navy; the wordmark fades up and the blue smile sweeps in under it.
    private func prime(_ t: Double) -> some View {
        ZStack {
            Color(hex: "#0F1B3D")
            VStack(spacing: 6) {
                logoView(480, 170).opacity(min(1, t * 4)).opacity(t > 0.85 ? (1 - t) * 6 : 1)
                Smile().trim(from: 0, to: min(1, max(0, (t - 0.25) * 3))).stroke(Color(hex: "#1A98FF"), style: StrokeStyle(lineWidth: 10, lineCap: .round))
                    .frame(width: 300, height: 50).opacity(t > 0.85 ? (1 - t) * 6 : 1)
            }
        }
    }

    /// Dark blue with a glow rising from below; an arc of light sweeps over the logo.
    private func disney(_ t: Double) -> some View {
        ZStack {
            Color(hex: "#040714")
            RadialGradient(colors: [Color(hex: "#1D3A9C").opacity(0.9), .clear], center: .bottom, startRadius: 0, endRadius: 900)
                .opacity(0.4 + t * 0.6)
            Arc().trim(from: 0, to: min(1, t * 2.4)).stroke(.white, style: StrokeStyle(lineWidth: 5, lineCap: .round))
                .frame(width: 620, height: 620).shadow(color: Color(hex: "#9FD0FF"), radius: 18).offset(y: -60)
                .opacity(t > 0.7 ? max(0, (1 - t) * 3.3) : 1)
            logoView(440, 220).opacity(min(1, t * 3)).scaleEffect(0.94 + min(t, 0.4) * 0.15)
                .opacity(t > 0.85 ? (1 - t) * 6 : 1)
        }
    }

    /// The blue-to-purple gradient, the logo in the middle, then a small spinner.
    private func iplayer(_ t: Double) -> some View {
        ZStack {
            LinearGradient(colors: [Color(hex: "#4A6FE0"), Color(hex: "#5B4FC8"), Color(hex: "#8A5BD8")], startPoint: .topLeading, endPoint: .bottomTrailing)
            logoView(320, 180).opacity(t < 0.1 ? t * 10 : (t < 0.62 ? 1 : 0))
            if t > 0.66 { ProgressView().tint(.white).scaleEffect(1.6) }
        }
    }

    /// ITVX blue: chevrons either side slide in and close up into the X; "itv" fades in beside it.
    private func itvx(_ t: Double) -> some View {
        ZStack {
            Color(hex: "#3F66DA")
            ForEach(0..<3, id: \.self) { i in
                Chevron(right: true).stroke(.white, style: StrokeStyle(lineWidth: 22, lineCap: .round, lineJoin: .round))
                    .frame(width: 60, height: 110)
                    .offset(x: -330 + CGFloat(i) * 80 + CGFloat(min(1, t / 0.45)) * 260)
                    .scaleEffect(1 - CGFloat(min(1, t / 0.45)) * 0.7)
                    .opacity(t < 0.45 ? 1 : 0)
                    .shadow(color: .white.opacity(0.4), radius: 8, x: -14)
                Chevron(right: false).stroke(.white, style: StrokeStyle(lineWidth: 22, lineCap: .round, lineJoin: .round))
                    .frame(width: 60, height: 110)
                    .offset(x: 330 - CGFloat(i) * 80 - CGFloat(min(1, t / 0.45)) * 260)
                    .scaleEffect(1 - CGFloat(min(1, t / 0.45)) * 0.7)
                    .opacity(t < 0.45 ? 1 : 0)
                    .shadow(color: .white.opacity(0.4), radius: 8, x: 14)
            }
            logoView(380, 150)
                .opacity(t < 0.35 ? 0 : min(1, (t - 0.35) * 4))
                .scaleEffect(t < 0.35 ? 1.5 : max(1, 1.5 - (t - 0.35) * 2))
        }
    }

    /// The 4 glows white on black with a teal halo, then the pale page with a spinner.
    private func channel4(_ t: Double) -> some View {
        ZStack {
            if t < 0.45 {
                Color(hex: "#0A1418")
                RadialGradient(colors: [Color(hex: "#2E8C86"), Color(hex: "#0F3A44"), .clear], center: .center, startRadius: 0, endRadius: 700)
                logoView(230, 260).shadow(color: .white.opacity(0.6), radius: 24).opacity(min(1, t * 8))
            } else {
                Color(hex: "#9DB6F0")
                ProgressView().tint(.white).scaleEffect(1.4)
            }
        }
    }

    private func plain(_ t: Double) -> some View {
        ZStack { Color.black; logoView(420, 200).opacity(t < 0.8 ? min(1, t * 3) : (1 - t) * 5) }
    }
}

private enum NetflixPhase {
    static func logoScale(_ t: Double) -> CGFloat { t < 0.35 ? 0.6 + t / 0.35 * 0.4 : (t < 0.6 ? 1 + (t - 0.35) / 0.25 * 5 : 6) }
    static func logoOpacity(_ t: Double) -> Double { t < 0.08 ? t / 0.08 : (t < 0.55 ? 1 : max(0, 1 - (t - 0.55) / 0.08)) }
    static func streak(_ t: Double) -> CGFloat { t < 0.45 ? 0.01 : min(1.2, (t - 0.45) / 0.15) }
    static func streakOpacity(_ t: Double) -> Double { t < 0.45 ? 0 : (t < 0.7 ? 1 : max(0, 1 - (t - 0.7) / 0.2)) }
}

private struct Smile: Shape {
    func path(in r: CGRect) -> Path {
        var p = Path()
        p.move(to: CGPoint(x: r.minX, y: r.minY))
        p.addQuadCurve(to: CGPoint(x: r.maxX, y: r.minY + r.height * 0.2), control: CGPoint(x: r.midX, y: r.maxY * 1.3))
        return p
    }
}

private struct Arc: Shape {
    func path(in r: CGRect) -> Path {
        var p = Path()
        p.addArc(center: CGPoint(x: r.midX, y: r.midY), radius: r.width / 2, startAngle: .degrees(200), endAngle: .degrees(340), clockwise: false)
        return p
    }
}

private struct Chevron: Shape {
    let right: Bool
    func path(in r: CGRect) -> Path {
        var p = Path()
        if right {
            p.move(to: CGPoint(x: r.minX, y: r.minY)); p.addLine(to: CGPoint(x: r.maxX, y: r.midY)); p.addLine(to: CGPoint(x: r.minX, y: r.maxY))
        } else {
            p.move(to: CGPoint(x: r.maxX, y: r.minY)); p.addLine(to: CGPoint(x: r.minX, y: r.midY)); p.addLine(to: CGPoint(x: r.maxX, y: r.maxY))
        }
        return p
    }
}
