import AppKit
import SwiftUI

@main
struct MiniClaudeApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var appDelegate
    @StateObject private var engine = Engine()

    var body: some Scene {
        Window("Mini Claude", id: "main") {
            ContentView()
                .environmentObject(engine)
                .frame(minWidth: 780, minHeight: 540)
        }
        .defaultSize(width: 1100, height: 760)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("New Chat") { engine.newChat() }.keyboardShortcut("n")
            }
            CommandMenu("Chat") {
                Button("Stop Answer") { engine.stop() }
                    .keyboardShortcut(".", modifiers: .command)
                    .disabled(!engine.busy)
                Button("Choose Working Folder…") { engine.chooseFolder() }
                    .keyboardShortcut("o")
                Button("Attach Files…") { engine.pickFiles() }
                    .keyboardShortcut("u")
                Button(engine.showBrowser && engine.sidePanel == "browser" ? "Hide Browser" : "Show Browser") {
                    engine.togglePanel("browser")
                }
                    .keyboardShortcut("b", modifiers: [.command, .shift])
                Button(engine.showBrowser && engine.sidePanel == "terminal" ? "Hide Terminal" : "Show Terminal") {
                    engine.togglePanel("terminal")
                }
                .keyboardShortcut("`", modifiers: .control)
                Divider()
                Button("Restart Engine") { engine.restart() }
                Button("Show Engine Log") {
                    NSWorkspace.shared.open(URL(fileURLWithPath: Engine.logPath))
                }
            }
        }

        Settings {
            SettingsView().environmentObject(engine)
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    /// Files dropped on the Dock icon or opened with "Open With → Mini Claude" become attachments.
    func application(_ application: NSApplication, open urls: [URL]) {
        NotificationCenter.default.post(name: .attachFiles, object: urls)
    }
}

extension Notification.Name {
    static let attachFiles = Notification.Name("MiniClaudeAttachFiles")
}

struct SettingsView: View {
    @EnvironmentObject var engine: Engine
    @State private var memoryDraft = ""

    var body: some View {
        Form {
            Section("Model") {
                ModelManager()
            }
            Section("Context size") {
                ContextChoices()
            }
            Section("Memory") {
                TextEditor(text: $memoryDraft)
                    .font(.system(size: 12.5))
                    .frame(height: 110)
                HStack {
                    Text("Facts the assistant remembers in every chat. One per line.")
                        .font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    Button("Save") { engine.saveMemory(memoryDraft) }
                        .disabled(memoryDraft == engine.memoryText)
                }
            }
            Section("Permissions") {
                Toggle("Auto-approve file edits and commands",
                       isOn: Binding(get: { engine.yolo }, set: { engine.setYolo($0) }))
            }
            Section("Working folder") {
                HStack {
                    Text(engine.cwd).font(.caption).lineLimit(1).truncationMode(.middle)
                    Spacer()
                    Button("Choose…") { engine.chooseFolder() }
                }
            }
        }
        .formStyle(.grouped)
        .frame(width: 560, height: 640)
        .onAppear { engine.loadMemory(); engine.refreshModels() }
        .onChange(of: engine.memoryText) { memoryDraft = engine.memoryText }
    }
}
