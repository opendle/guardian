import AppKit
import SwiftUI

enum Theme {
    static let accent = Color(red: 0.36, green: 0.42, blue: 0.96)
    static let calm = Color(red: 0.31, green: 0.74, blue: 0.62)
    static let warm = Color(red: 0.98, green: 0.62, blue: 0.35)
    static let cardRadius: CGFloat = 30
}

extension Font {
    static func rounded(_ size: CGFloat, _ weight: Font.Weight = .regular) -> Font {
        .system(size: size, weight: weight, design: .rounded)
    }
}

/// Capsule buttons for kid-facing and setup screens.
struct PillButtonStyle: ButtonStyle {
    enum Kind { case primary, secondary, quiet }
    var kind: Kind = .primary
    var minWidth: CGFloat = 132
    var tint = Theme.accent

    func makeBody(configuration: Configuration) -> some View {
        PillBody(configuration: configuration, kind: kind, minWidth: minWidth, tint: tint)
    }

    private struct PillBody: View {
        let configuration: Configuration
        let kind: Kind
        let minWidth: CGFloat
        let tint: Color
        @Environment(\.isEnabled) private var enabled
        @State private var hover = false

        var body: some View {
            configuration.label
                .font(.rounded(15, .semibold))
                .lineLimit(1)
                .padding(.horizontal, 22)
                .frame(minWidth: kind == .quiet ? nil : minWidth, minHeight: 44)
                .foregroundStyle(foreground)
                .background(background, in: Capsule())
                .contentShape(Capsule())
                .scaleEffect(configuration.isPressed ? 0.97 : 1)
                .brightness(hover && enabled ? 0.04 : 0)
                .opacity(enabled ? 1 : 0.45)
                .animation(.spring(response: 0.25, dampingFraction: 0.8), value: configuration.isPressed)
                .onHover { hover = $0 }
        }

        private var foreground: Color {
            switch kind {
            case .primary: .white
            case .secondary: .primary
            case .quiet: .secondary
            }
        }

        private var background: AnyShapeStyle {
            switch kind {
            case .primary: AnyShapeStyle(tint.gradient)
            case .secondary: AnyShapeStyle(.white.opacity(0.12))
            case .quiet: AnyShapeStyle(.clear)
            }
        }
    }
}

/// App icon with a round symbol badge.
struct BadgedIcon: View {
    let icon: NSImage?
    let symbol: String
    let tint: Color
    var size: CGFloat = 88

    var body: some View {
        ZStack(alignment: .bottomTrailing) {
            Group {
                if let icon {
                    Image(nsImage: icon).resizable().interpolation(.high)
                } else {
                    RoundedRectangle(cornerRadius: size * 0.22, style: .continuous).fill(.white.opacity(0.1))
                }
            }
            .frame(width: size, height: size)
            .shadow(color: .black.opacity(0.25), radius: 10, y: 4)

            Image(systemName: symbol)
                .font(.system(size: size * 0.2, weight: .bold))
                .foregroundStyle(.white)
                .frame(width: size * 0.38, height: size * 0.38)
                .background(tint.gradient, in: Circle())
                .overlay(Circle().strokeBorder(.white.opacity(0.9), lineWidth: 2.5))
                .offset(x: size * 0.08, y: size * 0.06)
        }
    }
}

struct VisualEffect: NSViewRepresentable {
    var material: NSVisualEffectView.Material = .fullScreenUI

    func makeNSView(context: Context) -> NSVisualEffectView {
        let v = NSVisualEffectView()
        v.material = material
        v.blendingMode = .behindWindow
        v.state = .active
        return v
    }

    func updateNSView(_ v: NSVisualEffectView, context: Context) { v.material = material }
}
