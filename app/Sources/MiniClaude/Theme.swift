import AppKit
import SwiftUI

extension Color {
    /// A color that switches between light and dark mode.
    static func dyn(_ light: UInt32, _ dark: UInt32) -> Color {
        func ns(_ hex: UInt32) -> NSColor {
            NSColor(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
                    blue: CGFloat(hex & 0xFF) / 255, alpha: 1)
        }
        return Color(nsColor: NSColor(name: nil) { appearance in
            appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? ns(dark) : ns(light)
        })
    }
}

enum Theme {
    static let background = Color.dyn(0xFAF9F5, 0x262624)
    static let sidebar    = Color.dyn(0xF3F1EA, 0x1F1E1D)
    static let userBubble = Color.dyn(0xEDEAE0, 0x141413)
    static let card       = Color.dyn(0xFFFFFF, 0x30302E)
    static let codeBg     = Color.dyn(0xF3F1EA, 0x1C1C1B)
    static let border     = Color.dyn(0xE3E0D5, 0x43423E)
    static let text       = Color.dyn(0x29261B, 0xECEAE3)
    static let muted      = Color.dyn(0x7A776D, 0x9D9A91)
    static let accent     = Color.dyn(0xBF5B3A, 0xD47A5A)
    static let success    = Color.dyn(0x3F7D4E, 0x7DBE8C)
    static let danger     = Color.dyn(0xB3452F, 0xE58A74)

    static let reading = Font.system(size: 15.5, design: .serif)
    static let ui = Font.system(size: 14)
    static let mono = Font.system(size: 12.5, design: .monospaced)
}
