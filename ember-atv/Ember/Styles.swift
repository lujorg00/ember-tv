import SwiftUI

enum Theme {
    static let accent = Color(red: 0.941, green: 0.627, blue: 0.294)     // #F0A04B, Ember's orange
    static let ink = Color(red: 0.10, green: 0.06, blue: 0.03)
    static let bg = Color(red: 0.055, green: 0.043, blue: 0.035)         // #0E0B09
    static let card = Color(red: 0.13, green: 0.10, blue: 0.08)
    static let muted = Color(white: 0.72)
}

/// Ember's buttons: a slim pill (or a round icon), glass when resting, white when selected, with a small lift.
/// Quieter than tvOS's standard buttons.
struct EmberButtonStyle: ButtonStyle {
    var primary = false
    var round = false
    func makeBody(configuration: Configuration) -> some View {
        EmberButtonBody(label: configuration.label, pressed: configuration.isPressed, primary: primary, round: round)
    }
}

private struct EmberButtonBody<L: View>: View {
    let label: L
    let pressed: Bool
    let primary: Bool
    let round: Bool
    @Environment(\.isFocused) private var focused

    private var fill: Color { focused ? .white : primary ? Theme.accent : Color.white.opacity(0.13) }
    private var ink: Color { focused || primary ? Theme.ink : .white }

    var body: some View {
        label
            .font(.ember(22, .semibold))
            .labelStyle(.titleAndIcon)
            .foregroundStyle(ink)
            .padding(.horizontal, round ? 0 : 28)
            .frame(width: round ? 60 : nil, height: 60)
            .background { if round { Circle().fill(fill) } else { Capsule().fill(fill) } }
            .overlay { if !focused && !primary { (round ? AnyShape(Circle()) : AnyShape(Capsule())).stroke(.white.opacity(0.12), lineWidth: 1) } }
            .scaleEffect(pressed ? 0.95 : focused ? (round ? 1.1 : 1.05) : 1)
            .focusShadow(focused, in: round ? AnyShape(Circle()) : AnyShape(Capsule()), color: .black.opacity(0.45), radius: 16, y: 8)
            .animation(.easeOut(duration: 0.16), value: focused)
    }
}

/// Season 1  Season 2 ...: text tabs, the chosen one white and underlined in Ember's orange.
struct TabTextStyle: ButtonStyle {
    let selected: Bool
    func makeBody(configuration: Configuration) -> some View { TabTextBody(label: configuration.label, selected: selected) }
}

private struct TabTextBody<L: View>: View {
    let label: L
    let selected: Bool
    @Environment(\.isFocused) private var focused
    var body: some View {
        VStack(spacing: 8) {
            label
                .font(.ember(24, selected ? .bold : .medium))
                .foregroundStyle(focused ? Theme.ink : selected ? .white : Theme.muted)
                .padding(.horizontal, 18).padding(.vertical, 8)
                .background(Capsule().fill(focused ? .white : .clear))
            Capsule().fill(selected ? Theme.accent : .clear).frame(width: 36, height: 4)
        }
        .scaleEffect(focused ? 1.03 : 1)
        .animation(.easeOut(duration: 0.15), value: focused)
    }
}

/// Rows in a list (New This Week, Your year's top shows): lit up in place when selected, never grown,
/// so they can't overlap the rows above and below.
struct RowButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View { RowButtonBody(label: configuration.label, pressed: configuration.isPressed) }
}

private struct RowButtonBody<L: View>: View {
    let label: L
    let pressed: Bool
    @Environment(\.isFocused) private var focused
    var body: some View {
        label
            .background(RoundedRectangle(cornerRadius: 10).fill(focused ? Color.white.opacity(0.18) : .clear))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(focused ? Theme.accent : .clear, lineWidth: 2))
            .opacity(pressed ? 0.8 : 1)
            .animation(.easeOut(duration: 0.12), value: focused)
    }
}


/// For the poster that opens out into the spotlight: lifts and casts a soft shadow that follows the card as it
/// widens (the system's card style keeps its sheen and shadow at the poster's size, which broke away from it).
struct LiftCardStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View { LiftBody(configuration: configuration) }
    private struct LiftBody: View {
        let configuration: Configuration
        @Environment(\.isFocused) private var focused
        var body: some View {
            configuration.label
                .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(.white.opacity(focused ? 0.55 : 0), lineWidth: 2))
                .scaleEffect(configuration.isPressed ? 1.0 : focused ? 1.06 : 1)
                // a shadow only under the focused card: one per poster in every row cost a drawing pass each
                .focusShadow(focused, in: AnyShape(RoundedRectangle(cornerRadius: 12, style: .continuous)), color: .black.opacity(0.55), radius: 22, y: 14)
                .animation(.easeOut(duration: 0.2), value: focused)
                .animation(.easeOut(duration: 0.1), value: configuration.isPressed)
        }
    }
}


extension View {
    /// The focused card's shadow, cast by a shape behind it. Switching the card itself between "with shadow" and
    /// "without" (shadowIf) made SwiftUI treat it as a new card on every focus move: it forgot its state, so the
    /// spotlight posters never opened out, and pictures were drawn again.
    func focusShadow(_ on: Bool, in shape: AnyShape, color: Color, radius: CGFloat, x: CGFloat = 0, y: CGFloat = 0) -> some View {
        background { if on { shape.fill(color).shadow(color: color, radius: radius, x: x, y: y) } }
    }

    /// For things whose shadow never changes once shown (big logos): a shadow that isn't drawn at all when it's off (a see-through shadow still costs a drawing pass).
    @ViewBuilder func shadowIf(_ on: Bool, color: Color, radius: CGFloat, x: CGFloat = 0, y: CGFloat = 0) -> some View {
        if on { self.shadow(color: color, radius: radius, x: x, y: y) } else { self }
    }
}
