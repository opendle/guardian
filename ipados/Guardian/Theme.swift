import SwiftUI

enum Theme {
    static let accent = Color(red: 0.36, green: 0.42, blue: 0.96)
    static let calm = Color(red: 0.31, green: 0.74, blue: 0.62)
    static let warm = Color(red: 0.98, green: 0.62, blue: 0.35)
    static let cardRadius: CGFloat = 24
}

extension Font {
    static func rounded(_ size: CGFloat, _ weight: Font.Weight = .regular) -> Font {
        .system(size: size, weight: weight, design: .rounded)
    }
}

/// Capsule buttons matching the Mac app visual language.
struct PillButtonStyle: ButtonStyle {
    enum Kind { case primary, secondary, destructive, quiet }
    var kind: Kind = .primary
    var minWidth: CGFloat = 140
    var fullWidth = false

    func makeBody(configuration: Configuration) -> some View {
        PillBody(configuration: configuration, kind: kind, minWidth: minWidth, fullWidth: fullWidth)
    }

    private struct PillBody: View {
        let configuration: Configuration
        let kind: Kind
        let minWidth: CGFloat
        let fullWidth: Bool
        @Environment(\.isEnabled) private var enabled

        var body: some View {
            configuration.label
                .font(.rounded(16, .semibold))
                .lineLimit(1)
                .padding(.horizontal, 22)
                .frame(
                    minWidth: kind == .quiet ? nil : minWidth,
                    maxWidth: fullWidth ? .infinity : nil,
                    minHeight: 48
                )
                .foregroundStyle(foreground)
                .background(background, in: Capsule())
                .contentShape(Capsule())
                .scaleEffect(configuration.isPressed ? 0.97 : 1)
                .opacity(enabled ? 1 : 0.45)
                .animation(.spring(response: 0.25, dampingFraction: 0.8), value: configuration.isPressed)
        }

        private var foreground: Color {
            switch kind {
            case .primary: .white
            case .secondary: .primary
            case .destructive: .red
            case .quiet: .secondary
            }
        }

        private var background: AnyShapeStyle {
            switch kind {
            case .primary: AnyShapeStyle(Theme.accent.gradient)
            case .secondary: AnyShapeStyle(Color(.tertiarySystemFill))
            case .destructive: AnyShapeStyle(Color.red.opacity(0.12))
            case .quiet: AnyShapeStyle(.clear)
            }
        }
    }
}

/// Rounded badge icon + title header used across setup, status, and sheet screens.
struct HeroHeader: View {
    let symbol: String
    let tint: Color
    let title: String

    var body: some View {
        VStack(spacing: 16) {
            Image(systemName: symbol)
                .font(.system(size: 32, weight: .semibold))
                .foregroundStyle(.white)
                .frame(width: 68, height: 68)
                .background(tint.gradient, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
                .shadow(color: tint.opacity(0.3), radius: 12, y: 5)
            Text(title)
                .font(.rounded(26, .bold))
                .multilineTextAlignment(.center)
        }
    }
}
