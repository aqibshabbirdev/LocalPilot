// Draws the app icon (1024×1024 PNG). Usage: swift make_icon.swift out.png
import AppKit

let size: CGFloat = 1024
let img = NSImage(size: NSSize(width: size, height: size))
img.lockFocus()
let rect = NSRect(x: 100, y: 100, width: 824, height: 824)
let path = NSBezierPath(roundedRect: rect, xRadius: 185, yRadius: 185)
NSGradient(colors: [NSColor(srgbRed: 0.85, green: 0.47, blue: 0.34, alpha: 1),
                    NSColor(srgbRed: 0.70, green: 0.33, blue: 0.22, alpha: 1)])!
    .draw(in: path, angle: -90)

let config = NSImage.SymbolConfiguration(pointSize: 480, weight: .medium)
    .applying(.init(paletteColors: [NSColor(srgbRed: 0.99, green: 0.97, blue: 0.93, alpha: 1)]))
if let sym = NSImage(systemSymbolName: "sparkle", accessibilityDescription: nil)?.withSymbolConfiguration(config) {
    let s = sym.size
    sym.draw(in: NSRect(x: (size - s.width) / 2, y: (size - s.height) / 2, width: s.width, height: s.height))
}
img.unlockFocus()

let rep = NSBitmapImageRep(data: img.tiffRepresentation!)!
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
