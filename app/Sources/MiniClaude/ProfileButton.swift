import AppKit
import SwiftUI

/// Bottom-left of the sidebar: your name + current model; click for Settings and other actions.
struct ProfileButton: View {
    @EnvironmentObject var engine: Engine
    @Environment(\.openSettings) private var openSettings

    private var fullName: String {
        let n = NSFullUserName()
        return n.isEmpty ? NSUserName() : n
    }

    private var initials: String {
        let parts = fullName.split(separator: " ").prefix(2)
        let s = parts.compactMap { $0.first }.map(String.init).joined()
        return s.isEmpty ? "?" : s.uppercased()
    }

    private var modelLabel: String { engine.modelLabel }

    @State private var open = false

    var body: some View {
        Button { open.toggle() } label: {
            HStack(spacing: 10) {
                Text(initials)
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(.white)
                    .frame(width: 30, height: 30)
                    .background(Theme.accent, in: Circle())
                VStack(alignment: .leading, spacing: 1) {
                    Text(fullName).font(.system(size: 13, weight: .medium)).lineLimit(1)
                    HStack(spacing: 4) {
                        Circle()
                            .fill(engine.state == "ready" ? Theme.success
                                  : engine.state == "error" ? Theme.danger : Theme.accent)
                            .frame(width: 6, height: 6)
                        Text(engine.state == "ready" ? (modelLabel.isEmpty ? "Ready" : modelLabel)
                             : engine.state == "error" ? "Engine problem" : "Loading…")
                            .font(.system(size: 11)).foregroundStyle(Theme.muted).lineLimit(1)
                    }
                }
                Spacer(minLength: 4)
                Image(systemName: "gearshape")
                    .font(.system(size: 13))
                    .foregroundStyle(Theme.muted)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 8)
            .background(open ? Theme.card : Color.clear, in: RoundedRectangle(cornerRadius: 10))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help("Settings and more")
        .popover(isPresented: $open, arrowEdge: .top) {
            VStack(alignment: .leading, spacing: 2) {
                item("Settings…", "gearshape", shortcut: "⌘,") { openSettings() }
                item("Choose Working Folder…", "folder") { engine.chooseFolder() }
                item("Locate Model…", "cpu") { engine.locateModel() }
                Divider().padding(.vertical, 4)
                item(engine.yolo ? "Turn Off Auto-approve" : "Turn On Auto-approve",
                     engine.yolo ? "bolt.slash" : "bolt") { engine.setYolo(!engine.yolo) }
                Divider().padding(.vertical, 4)
                item("Show Engine Log", "doc.text") { NSWorkspace.shared.open(URL(fileURLWithPath: Engine.logPath)) }
                item("Restart Engine", "arrow.clockwise") { engine.restart() }
            }
            .padding(8)
            .frame(width: 250)
        }
    }

    private func item(_ title: String, _ icon: String, shortcut: String = "",
                      action: @escaping () -> Void) -> some View {
        Button {
            open = false
            DispatchQueue.main.async(execute: action)
        } label: {
            HStack(spacing: 8) {
                Image(systemName: icon).frame(width: 16).foregroundStyle(Theme.muted)
                Text(title)
                Spacer()
                if !shortcut.isEmpty { Text(shortcut).foregroundStyle(Theme.muted).font(.caption) }
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 6)
            .contentShape(Rectangle())
        }
        .buttonStyle(MenuRowStyle())
    }
}

/// Highlights a popover row on hover, like a menu item.
struct MenuRowStyle: ButtonStyle {
    @State private var hovering = false
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 13))
            .background((hovering || configuration.isPressed) ? Theme.accent.opacity(0.15) : .clear,
                        in: RoundedRectangle(cornerRadius: 6))
            .onHover { hovering = $0 }
    }
}
