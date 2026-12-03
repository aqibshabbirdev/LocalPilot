import AppKit
import SwiftUI

/// One command in the terminal: typed by you, or run by the assistant (its `bash` tool).
struct TermEntry: Identifiable, Equatable {
    let id = UUID()
    var toolId = ""                 // set for the assistant's commands
    let byAssistant: Bool
    let cwd: String
    let command: String
    var output = ""
    var running = true
    var exitCode: Int32?
}

/// The built-in terminal. Each command runs in a login shell (zsh -l) in the working folder.
/// `cd` carries over to the next command. Not a full-screen TTY: vim/top-style programs won't draw.
@MainActor
final class TerminalModel: ObservableObject {
    @Published var entries: [TermEntry] = []
    @Published var cwd: String = FileManager.default.homeDirectoryForCurrentUser.path
    @Published var history: [String] = []
    @Published var isRunning = false

    private var process: Process?
    private var runningId: UUID?
    private let cwdMarker = "__MINICLAUDE_CWD__"
    private static let maxOutput = 200_000

    /// Follow the app's working folder unless the user has cd'ed somewhere in the terminal.
    func follow(workingFolder: String) {
        if entries.allSatisfy({ $0.byAssistant }) && !workingFolder.isEmpty { cwd = workingFolder }
    }

    // MARK: your commands

    func run(_ raw: String) {
        let command = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !command.isEmpty, !isRunning else { return }
        if history.last != command { history.append(command) }
        if command == "clear" { clear(); return }

        let entry = TermEntry(byAssistant: false, cwd: cwd, command: command)
        entries.append(entry)
        runningId = entry.id
        isRunning = true

        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/zsh")
        // Run the command, then print the folder we ended in so `cd` carries over.
        let script = "{\n\(command)\n}\n__mc_ec=$?\nprintf '\\n\(cwdMarker)%s\\n' \"$PWD\"\nexit $__mc_ec"
        p.arguments = ["-l", "-c", script]
        p.currentDirectoryURL = URL(fileURLWithPath: cwd)
        var env = ProcessInfo.processInfo.environment
        env["TERM"] = "dumb"
        env["NO_COLOR"] = "1"
        env["CLICOLOR"] = "0"
        env["PAGER"] = "cat"
        env["GIT_PAGER"] = "cat"
        p.environment = env
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = pipe
        p.standardInput = FileHandle.nullDevice

        let id = entry.id
        pipe.fileHandleForReading.readabilityHandler = { [weak self] h in
            let data = h.availableData
            if data.isEmpty { h.readabilityHandler = nil; return }
            let text = String(decoding: data, as: UTF8.self)
            DispatchQueue.main.async { MainActor.assumeIsolated { self?.append(text, to: id) } }
        }
        p.terminationHandler = { [weak self] proc in
            DispatchQueue.main.async {
                MainActor.assumeIsolated { self?.finish(id, code: proc.terminationStatus) }
            }
        }
        do {
            try p.run()
            process = p
        } catch {
            append("Could not start the shell: \(error.localizedDescription)\n", to: id)
            finish(id, code: 127)
        }
    }

    func stop() {
        guard let p = process, p.isRunning else { return }
        p.interrupt()                                   // like Ctrl-C
        let pid = p.processIdentifier
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) {
            if p.isRunning { kill(pid, SIGKILL) }
        }
    }

    func clear() {
        entries.removeAll { !$0.running }
    }

    /// Text for "Add to chat": the last finished command and its output.
    var lastOutputForChat: String? {
        guard let e = entries.last(where: { !$0.running }) else { return nil }
        return "$ \(e.command)   (in \(e.cwd))\n\(e.output)" + (e.exitCode.map { "\n[exit code \($0)]" } ?? "")
    }

    private func append(_ text: String, to id: UUID) {
        guard let i = entries.firstIndex(where: { $0.id == id }) else { return }
        entries[i].output += Self.clean(text)
        if entries[i].output.count > Self.maxOutput {
            entries[i].output = "[… earlier output cut …]\n" + String(entries[i].output.suffix(Self.maxOutput))
        }
    }

    private func finish(_ id: UUID, code: Int32) {
        guard let i = entries.firstIndex(where: { $0.id == id }) else { return }
        // pick up the folder the command ended in, and hide the marker line
        if let r = entries[i].output.range(of: cwdMarker, options: .backwards) {
            let rest = entries[i].output[r.upperBound...]
            let newCwd = rest.split(separator: "\n").first.map(String.init) ?? ""
            if !newCwd.isEmpty, FileManager.default.fileExists(atPath: newCwd) { cwd = newCwd }
            entries[i].output = String(entries[i].output[..<r.lowerBound])
        }
        while entries[i].output.hasSuffix("\n") { entries[i].output.removeLast() }
        entries[i].running = false
        entries[i].exitCode = code
        if runningId == id {
            isRunning = false
            process = nil
            runningId = nil
        }
    }

    // MARK: the assistant's commands (shown live as it works)

    func assistantStarted(toolId: String, command: String, cwd folder: String) {
        var e = TermEntry(byAssistant: true, cwd: folder.isEmpty ? cwd : folder, command: command)
        e.toolId = toolId
        entries.append(e)
    }

    func assistantFinished(toolId: String, result: String) {
        guard let i = entries.lastIndex(where: { $0.toolId == toolId }) else { return }
        var out = result
        var code: Int32 = 0
        if let r = out.range(of: #"\[exit code (-?\d+)\]\s*$"#, options: .regularExpression) {
            let num = out[r].filter { $0.isNumber || $0 == "-" }
            code = Int32(num) ?? 0
            out = String(out[..<r.lowerBound])
        } else if out.hasPrefix("ERROR") || out.hasPrefix("The user denied") {
            code = 1
        }
        while out.hasSuffix("\n") { out.removeLast() }
        entries[i].output = Self.clean(out)
        entries[i].running = false
        entries[i].exitCode = code
    }

    /// Strip ANSI colour/cursor codes so output reads cleanly.
    static func clean(_ s: String) -> String {
        s.replacingOccurrences(of: #"\u{1B}\[[0-9;?]*[ -/]*[@-~]"#, with: "", options: .regularExpression)
            .replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\r", with: "\n")
    }
}

/// The terminal panel (right side, next to the browser).
struct TerminalPane: View {
    @ObservedObject var terminal: TerminalModel
    var onAddToChat: (String) -> Void = { _ in }
    @State private var input = ""
    @State private var historyIndex: Int?
    @FocusState private var focused: Bool

    private var shortCwd: String {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        return terminal.cwd.hasPrefix(home) ? "~" + terminal.cwd.dropFirst(home.count) : terminal.cwd
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                Image(systemName: "folder").foregroundStyle(Theme.muted)
                Text(shortCwd).font(Theme.mono).lineLimit(1).truncationMode(.head)
                Spacer()
                Button {
                    if let text = terminal.lastOutputForChat { onAddToChat(text) }
                } label: {
                    Label("Add to chat", systemImage: "plus.bubble").font(.system(size: 12, weight: .medium))
                }
                .help("Attach the last command's output to your next message")
                .disabled(terminal.lastOutputForChat == nil)
                Button { terminal.clear() } label: { Image(systemName: "trash") }
                    .help("Clear")
            }
            .buttonStyle(.borderless)
            .padding(8)
            Divider()

            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 10) {
                        if terminal.entries.isEmpty {
                            Text("Run a command below. Commands the assistant runs also show up here.")
                                .font(.system(size: 12)).foregroundStyle(Theme.muted)
                        }
                        ForEach(terminal.entries) { e in TermEntryView(entry: e) }
                        Color.clear.frame(height: 1).id("end")
                    }
                    .padding(10)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .background(Theme.codeBg)
                .onChange(of: terminal.entries) { proxy.scrollTo("end", anchor: .bottom) }
            }

            Divider()
            HStack(spacing: 8) {
                Text("$").font(Theme.mono).foregroundStyle(Theme.accent)
                TextField("Type a command and press Return", text: $input)
                    .textFieldStyle(.plain)
                    .font(Theme.mono)
                    .focused($focused)
                    .onSubmit(submit)
                    .onKeyPress(.upArrow) { browseHistory(-1); return .handled }
                    .onKeyPress(.downArrow) { browseHistory(1); return .handled }
                if terminal.isRunning {
                    Button(action: terminal.stop) {
                        Label("Stop", systemImage: "stop.fill").font(.system(size: 12))
                    }
                    .keyboardShortcut("c", modifiers: .control)
                    .help("Stop the running command (⌃C)")
                } else {
                    Button(action: submit) {
                        Image(systemName: "play.fill").font(.system(size: 11))
                    }
                    .buttonStyle(.borderless)
                    .foregroundStyle(Theme.accent)
                    .help("Run (Return)")
                    .disabled(input.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
            .padding(10)
        }
        .onAppear { focused = true }
    }

    private func submit() {
        let cmd = input
        input = ""
        historyIndex = nil
        terminal.run(cmd)
    }

    private func browseHistory(_ step: Int) {
        guard !terminal.history.isEmpty else { return }
        let next = (historyIndex ?? terminal.history.count) + step
        if next >= terminal.history.count {
            historyIndex = nil
            input = ""
        } else {
            historyIndex = max(0, next)
            input = terminal.history[historyIndex!]
        }
    }
}

struct TermEntryView: View {
    let entry: TermEntry

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 6) {
                if entry.byAssistant {
                    Text("Claude")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 5).padding(.vertical, 1)
                        .background(Theme.accent, in: RoundedRectangle(cornerRadius: 4))
                }
                Text("$ " + entry.command)
                    .font(Theme.mono.weight(.semibold))
                    .textSelection(.enabled)
                Spacer(minLength: 4)
                if entry.running {
                    ProgressView().controlSize(.mini)
                } else if let code = entry.exitCode, code != 0 {
                    Text("exit \(code)").font(.system(size: 10.5)).foregroundStyle(Theme.danger)
                }
            }
            if !entry.output.isEmpty {
                Text(entry.output)
                    .font(Theme.mono)
                    .foregroundStyle(entry.exitCode.map { $0 != 0 } == true ? Theme.danger : Theme.text)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }
}
