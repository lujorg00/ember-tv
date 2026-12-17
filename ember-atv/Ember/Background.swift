import SwiftUI

/// Ember's sky, behind the pages (as on Ember PC): warm sunlight by day, rising embers in the evening,
/// twinkling stars at night, timed to today's sunrise and sunset from lucapi.
struct AmbientBackground: View {
    enum Mode { case day, evening, night }
    struct Particle { let x, y, r, s, p: Double }

    @EnvironmentObject var store: Store
    @State private var mode: Mode = .night
    @State private var snow = false     // December: light snow over whichever scene is showing
    @State private var started = false

    var body: some View {
        ZStack {
            Theme.bg
            glow
            // Snow, stars, embers and motes are run by Core Animation, on the graphics side, not redrawn by the app
            // 30 times a second: they keep moving smoothly however busy the app is (they froze and then leapt
            // ahead whenever a row change kept the app busy), and cost the app nothing. Stopped under the player.
            SkyParticles(mode: mode, snow: snow, paused: store.playing != nil)
        }
        .ignoresSafeArea()
        .allowsHitTesting(false)
        .task {
            var rise = 7 * 60, set = 17 * 60
            if let w = try? await API.feedGet("/weather", timeout: 6) {
                func hm(_ s: String?) -> Int? {
                    let p = (s ?? "").split(separator: ":").compactMap { Int($0) }
                    return p.count >= 2 ? p[0] * 60 + p[1] : nil
                }
                rise = hm(w.str("sunrise")) ?? rise
                set = hm(w.str("sunset")) ?? set
            }
            while !Task.isCancelled {
                let c = Calendar.current.dateComponents([.hour, .minute], from: Date())
                let m = (c.hour ?? 0) * 60 + (c.minute ?? 0)
                let now: Mode = m < rise + 20 || m > set + 45 ? .night : m > set - 75 ? .evening : .day
                if now != mode || !started {
                    mode = now
                    started = true
                    snow = Calendar.current.component(.month, from: Date()) == 12
                }
                try? await Task.sleep(nanoseconds: 60_000_000_000)
            }
        }
    }

    /// A soft glow: the light falls away on an eased curve through many steps, so there are no visible rings,
    /// with a faint grain over it to break up the banding a dark TV picture shows.
    private func soft(_ r: Double, _ g: Double, _ b: Double, _ a: Double, at c: UnitPoint, radius: CGFloat) -> RadialGradient {
        let stops = (0...16).map { k -> Gradient.Stop in
            let t = Double(k) / 16
            return .init(color: Color(red: r, green: g, blue: b).opacity(a * pow(1 - t, 2.2) * (1 - t * 0.15)), location: t)
        }
        return RadialGradient(gradient: Gradient(stops: stops), center: c, startRadius: 0, endRadius: radius)
    }

    @ViewBuilder private var glow: some View {
        ZStack {
            switch mode {
            case .day:
                LinearGradient(colors: [Color(red: 0.11, green: 0.08, blue: 0.055), Color(red: 0.07, green: 0.05, blue: 0.04), Theme.bg],
                               startPoint: .top, endPoint: .bottom)
                soft(1, 0.81, 0.55, 0.30, at: UnitPoint(x: 0.92, y: -0.12), radius: 1500)
                soft(1, 0.9, 0.75, 0.14, at: UnitPoint(x: 1, y: 0), radius: 900)
            case .evening:
                soft(0.94, 0.47, 0.16, 0.24, at: UnitPoint(x: 0, y: 1.08), radius: 1200)
                soft(1, 0.67, 0.31, 0.12, at: UnitPoint(x: 0.06, y: 1), radius: 700)
            case .night:
                soft(0.35, 0.41, 0.67, 0.15, at: UnitPoint(x: 0.86, y: -0.12), radius: 1200)
            }
            Image(uiImage: Grain.image).resizable(resizingMode: .tile).opacity(0.05).blendMode(.overlay)
        }
    }
}

/// A tile of fine random grain (made once).
enum Grain {
    static let image: UIImage = {
        let n = 160
        var px = [UInt8](repeating: 255, count: n * n * 4)
        for i in 0..<(n * n) {
            let v = UInt8.random(in: 0...255)
            px[i * 4] = v; px[i * 4 + 1] = v; px[i * 4 + 2] = v; px[i * 4 + 3] = 255
        }
        let data = Data(px)
        guard let provider = CGDataProvider(data: data as CFData),
              let cg = CGImage(width: n, height: n, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: n * 4,
                               space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.noneSkipLast.rawValue),
                               provider: provider, decode: nil, shouldInterpolate: false, intent: .defaultIntent)
        else { return UIImage() }
        return UIImage(cgImage: cg)
    }()
}


/// The moving part of the sky, as Core Animation layers.
struct SkyParticles: UIViewRepresentable {
    let mode: AmbientBackground.Mode
    let snow: Bool
    let paused: Bool

    func makeUIView(context: Context) -> SkyView { SkyView() }
    func updateUIView(_ v: SkyView, context: Context) { v.set(mode: mode, snow: snow, paused: paused) }

    final class SkyView: UIView {
        private var mode: AmbientBackground.Mode?
        private var snow = false
        private let scene = CAEmitterLayer()
        private let flakes = CAEmitterLayer()
        private var stars: [CALayer] = []

        override init(frame: CGRect) {
            super.init(frame: frame)
            isUserInteractionEnabled = false
            backgroundColor = .clear
            layer.addSublayer(scene)
            layer.addSublayer(flakes)
        }
        required init?(coder: NSCoder) { fatalError() }

        /// a soft round dot, white, tinted by each cell's colour
        private static let dot: CGImage? = {
            let n = 32
            let r = UIGraphicsImageRenderer(size: CGSize(width: n, height: n))
            return r.image { c in
                let colors = [UIColor(white: 1, alpha: 1).cgColor, UIColor(white: 1, alpha: 0.55).cgColor, UIColor(white: 1, alpha: 0).cgColor] as CFArray
                let g = CGGradient(colorsSpace: CGColorSpaceCreateDeviceRGB(), colors: colors, locations: [0, 0.45, 1])!
                c.cgContext.drawRadialGradient(g, startCenter: CGPoint(x: n / 2, y: n / 2), startRadius: 0,
                                               endCenter: CGPoint(x: n / 2, y: n / 2), endRadius: CGFloat(n) / 2, options: [])
            }.cgImage
        }()

        private func cell(_ color: UIColor, rate: Float, life: Float, v: CGFloat, vr: CGFloat, angle: CGFloat, range: CGFloat,
                          scale: CGFloat, scaleRange: CGFloat, alphaSpeed: Float = 0, xAcc: CGFloat = 0, yAcc: CGFloat = 0) -> CAEmitterCell {
            let c = CAEmitterCell()
            c.contents = Self.dot
            c.color = color.cgColor
            c.birthRate = rate
            c.lifetime = life
            c.velocity = v
            c.velocityRange = vr
            c.emissionLongitude = angle
            c.emissionRange = range
            c.scale = scale
            c.scaleRange = scaleRange
            c.alphaSpeed = alphaSpeed
            c.alphaRange = 0.3
            c.xAcceleration = xAcc
            c.yAcceleration = yAcc
            return c
        }

        func set(mode m: AmbientBackground.Mode, snow sn: Bool, paused: Bool) {
            isHidden = paused
            layer.speed = paused ? 0 : 1
            guard m != mode || sn != snow else { return }
            mode = m
            snow = sn
            build()
        }

        private var builtSize: CGSize = .zero
        override func layoutSubviews() {
            super.layoutSubviews()
            if bounds.size != builtSize { build() }   // only when the size really changes (rebuilding restarts them)
        }

        private func build() {
            guard let m = mode, bounds.width > 0 else { return }
            let W = bounds.width, H = bounds.height
            builtSize = bounds.size
            CATransaction.begin()
            CATransaction.setDisableActions(true)
            scene.frame = bounds
            flakes.frame = bounds
            stars.forEach { $0.removeFromSuperlayer() }
            stars = []
            scene.emitterCells = nil
            switch m {
            case .day:
                // motes of dust drifting slowly down through the light at the top right
                scene.emitterShape = .rectangle
                scene.emitterPosition = CGPoint(x: W * 0.78, y: H * 0.18)
                scene.emitterSize = CGSize(width: W * 0.45, height: H * 0.3)
                scene.emitterCells = [cell(UIColor(red: 1, green: 0.93, blue: 0.78, alpha: 0.55), rate: 3, life: 12, v: 14, vr: 8,
                                           angle: .pi * 0.6, range: 0.5, scale: 0.13, scaleRange: 0.05, alphaSpeed: -0.04)]
            case .evening:
                // embers drifting up from the bottom left, fading as they rise
                scene.emitterShape = .line
                scene.emitterPosition = CGPoint(x: W * 0.22, y: H + 10)
                scene.emitterSize = CGSize(width: W * 0.45, height: 1)
                scene.emitterCells = [cell(UIColor(red: 1, green: 0.66, blue: 0.27, alpha: 0.65), rate: 2.4, life: 14, v: 70, vr: 30,
                                           angle: -.pi / 2 + 0.3, range: 0.25, scale: 0.17, scaleRange: 0.08, alphaSpeed: -0.045)]
            case .night:
                // twinkling stars across the top of the sky
                for _ in 0..<90 {
                    let d = CGFloat.random(in: 1.6...3.8)
                    let s = CALayer()
                    s.frame = CGRect(x: .random(in: 0...W), y: .random(in: 0...(H * 0.7)), width: d, height: d)
                    s.cornerRadius = d / 2
                    s.backgroundColor = UIColor(red: 0.91, green: 0.93, blue: 1, alpha: 1).cgColor
                    s.opacity = 0.2
                    let a = CABasicAnimation(keyPath: "opacity")
                    a.fromValue = 0.2
                    a.toValue = Float.random(in: 0.5...0.8)
                    a.duration = .random(in: 2...6)
                    a.autoreverses = true
                    a.repeatCount = .infinity
                    a.timeOffset = .random(in: 0...6)
                    a.timingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
                    s.add(a, forKey: "twinkle")
                    layer.insertSublayer(s, below: flakes)
                    stars.append(s)
                }
            }
            // snow: slow, soft flakes drifting down and a little to the right, nearer (bigger) ones quicker
            if snow {
                let tint = m == .evening ? UIColor(red: 1, green: 0.89, blue: 0.79, alpha: 0.6)
                    : m == .day ? UIColor(red: 1, green: 0.97, blue: 0.92, alpha: 0.6) : UIColor(red: 0.91, green: 0.93, blue: 1, alpha: 0.6)
                flakes.emitterShape = .line
                flakes.emitterPosition = CGPoint(x: W / 2, y: -20)
                flakes.emitterSize = CGSize(width: W * 1.2, height: 1)
                // a steady slant, not a push to the side: the push kept building over a flake's minute-long fall, so
                // they ended up streaking sideways
                let far = cell(tint.withAlphaComponent(0.35), rate: 2.2, life: Float(H / 18) + 10, v: 20, vr: 5, angle: .pi / 2 - 0.12, range: 0.08,
                               scale: 0.12, scaleRange: 0.03)
                let near = cell(tint, rate: 1.1, life: Float(H / 32) + 6, v: 34, vr: 8, angle: .pi / 2 - 0.15, range: 0.1,
                                scale: 0.2, scaleRange: 0.05)
                flakes.emitterCells = [far, near]
            } else {
                flakes.emitterCells = nil
            }
            // start full: as if they'd been falling for a minute already, not empty and filling up
            scene.beginTime = CACurrentMediaTime() - 60
            flakes.beginTime = CACurrentMediaTime() - 90
            CATransaction.commit()
        }
    }
}

/// The background's own clock: stands still while the background isn't being drawn (under the player), so it
/// carries on from where it was instead of everything jumping forward.
final class SceneClock {
    private var last: Double = 0
    private var gaps: Double = 0
    func time(_ d: Date) -> Double {
        let now = d.timeIntervalSinceReferenceDate
        if last > 0, now - last > 0.2 { gaps += now - last - 1.0 / 30 }
        last = now
        return now - gaps
    }
}

/// While a page scrolls up or down, the moving background holds still, so all the Apple TV's effort goes on the scroll.
final class ScrollQuiet: ObservableObject {
    static let shared = ScrollQuiet()
    @Published var moving = false
}

extension View {
    @ViewBuilder func quietWhileScrolling() -> some View {
        if #available(tvOS 18.0, *) {
            self.onScrollPhaseChange { _, phase in
                let m = phase != .idle
                if ScrollQuiet.shared.moving != m { ScrollQuiet.shared.moving = m }
            }
        } else { self }
    }
}
