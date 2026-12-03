import AppKit
import Foundation
import PDFKit
import SwiftUI
import UniformTypeIdentifiers

struct ChatSummary: Identifiable, Hashable {
    let id: String
    var title: String
    var updated: Double
}

enum ItemKind { case user, assistant, tool, notice }

struct ChatItem: Identifiable {
    let id = UUID()
    var kind: ItemKind
    var text = ""
    var attachments: [String] = []
    var reasoning = ""
    var stats = ""
    // tool calls
    var toolId = ""
    var toolName = ""
    var toolArgs = ""
    var result: String?
    var isError = false
    var permissionId: String?
    var permissionReason = ""
}

struct TodoItem: Identifiable, Equatable {
    var id: String { content }
    let content: String
    let status: String      // pending | in_progress | completed

    static func parse(_ any: Any?) -> [TodoItem] {
        (any as? [[String: Any]] ?? []).compactMap {
            guard let c = $0["content"] as? String else { return nil }
            return TodoItem(content: c, status: $0["status"] as? String ?? "pending")
        }
    }
}

struct ContextOption: Identifiable, Equatable {
    var id: Int { tokens }
    let tokens: Int
    let gb: Double
    let fits: Bool
    let why: String
}

struct ContextInfo: Equatable {
    var tokens = 0, setting = 0, auto = 0, safe = 0, modelMax = 0
    var note = ""
    var options: [ContextOption] = []

    init() {}
    init(_ d: [String: Any]) {
        tokens = d["tokens"] as? Int ?? 0
        setting = d["setting"] as? Int ?? 0
        auto = d["auto"] as? Int ?? 0
        safe = d["safe"] as? Int ?? 0
        modelMax = d["model_max"] as? Int ?? 0
        note = d["note"] as? String ?? ""
        options = (d["options"] as? [[String: Any]] ?? []).map {
            ContextOption(tokens: $0["tokens"] as? Int ?? 0, gb: $0["gb"] as? Double ?? 0,
                          fits: $0["fits"] as? Bool ?? false, why: $0["why"] as? String ?? "")
        }
    }

    static func k(_ t: Int) -> String { "\(t / 1024)K" }
}

struct ModelInfo: Identifiable, Equatable {
    var id: String { path.isEmpty ? name : path }
    let name: String, label: String, path: String, source: String, why: String, detail: String
    let sizeGB: Double
    let tools: Bool, fits: Bool, current: Bool

    /// What to send to the engine to use this model.
    var useKey: String { (source == "folder" || source == "gguf") ? path : name }
    var isRemote: Bool { source == "remote" }
    var remoteId: String { name.hasPrefix("remote:") ? String(name.dropFirst(7)) : "" }

    init(_ d: [String: Any]) {
        name = d["name"] as? String ?? ""
        detail = d["detail"] as? String ?? ""
        label = d["label"] as? String ?? name
        path = d["path"] as? String ?? ""
        source = d["source"] as? String ?? ""
        why = d["why"] as? String ?? ""
        sizeGB = d["size_gb"] as? Double ?? 0
        tools = d["tools"] as? Bool ?? true
        fits = d["fits"] as? Bool ?? true
        current = d["current"] as? Bool ?? false
    }
}

struct RemoteProbe: Equatable {
    let ok: Bool
    let host: String
    let models: [String]
    let error: String
}

struct RecommendedModel: Identifiable, Equatable {
    var id: String { name }
    let name: String, about: String
    let sizeGB: Double
    let fits: Bool, downloaded: Bool

    init(_ d: [String: Any]) {
        name = d["name"] as? String ?? ""
        about = d["about"] as? String ?? ""
        sizeGB = d["size_gb"] as? Double ?? 0
        fits = d["fits"] as? Bool ?? true
        downloaded = d["downloaded"] as? Bool ?? false
    }
}

struct Attachment: Identifiable, Equatable {
    let id = UUID()
    let name: String
    let path: String
    var text = ""
    var size = 0
    var error: String?

    /// Reads a file the user attached: text/code as-is, PDFs via PDFKit.
    static func load(_ url: URL) -> Attachment {
        let name = url.lastPathComponent
        let size = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
        var a = Attachment(name: name, path: url.path, size: size)
        if url.hasDirectoryPath {
            a.error = "Folders can't be attached. Use the folder button instead."
            return a
        }
        let type = UTType(filenameExtension: url.pathExtension.lowercased())
        if type?.conforms(to: .pdf) == true {
            let text = PDFDocument(url: url)?.string ?? ""
            if text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                a.error = "No text found in this PDF (it may be scanned)."
            } else {
                a.text = text
            }
            return a
        }
        if let t = type, t.conforms(to: .image) || t.conforms(to: .audiovisualContent) {
            a.error = "This model can't see images or media yet."
            return a
        }
        if size > 5_000_000 {
            a.error = "File is too large (max 5 MB)."
            return a
        }
        guard let data = try? Data(contentsOf: url) else {
            a.error = "Couldn't read this file."
            return a
        }
        if data.prefix(8000).contains(0) {
            a.error = "Binary file. Only text, code and PDF files work."
            return a
        }
        a.text = String(decoding: data, as: UTF8.self)
        return a
    }
}

/// Runs `engine.py` (Python + MLX) as a child process and talks JSON lines to it.
@MainActor
final class Engine: ObservableObject {
    @Published var chats: [ChatSummary] = []
    @Published var currentChatId: String?
    @Published var items: [ChatItem] = []
    @Published var busy = false
    @Published var state = "starting"      // starting | loading | ready | error
    @Published var detail = "Starting engine…"
    @Published var model = ""
    @Published var cwd = ""
    @Published var yolo = false
    @Published var errorMessage: String?
    @Published var scrollTick = 0
    @Published var pendingAttachments: [Attachment] = []
    @Published var todos: [TodoItem] = []
    @Published var undoFiles: [String] = []
    @Published var contextPct = 0
    @Published var context = ContextInfo()
    @Published var models: [ModelInfo] = []
    @Published var sshHosts: [String] = []
    @Published var probe: RemoteProbe?
    @Published var recommended: [RecommendedModel] = []
    @Published var memoryText = ""
    @Published var showBrowser = false          // the right-side panel is open
    @Published var sidePanel = "browser"        // "browser" or "terminal"
    let terminal = TerminalModel()

    func togglePanel(_ panel: String) {
        if showBrowser && sidePanel == panel { showBrowser = false } else { sidePanel = panel; showBrowser = true }
    }

    func addTerminalOutput(_ text: String) {
        pendingAttachments.removeAll { $0.path == "terminal" }
        pendingAttachments.append(Attachment(name: "Terminal output", path: "terminal", text: text,
                                             size: text.utf8.count))
    }
    let browser = BrowserModel()

    private var process: Process?
    private var stdinHandle: FileHandle?
    private var buffer = Data()
    private var heardFromEngine = false
    private var watchdogRestarts = 0
    let engineDir: String

    static let logPath = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Logs/MiniClaude-engine.log").path

    init() {
        engineDir = (Bundle.main.object(forInfoDictionaryKey: "EngineDir") as? String)
            ?? ProcessInfo.processInfo.environment["MINI_CLAUDE_DIR"]
            ?? FileManager.default.currentDirectoryPath
        start()
        NotificationCenter.default.addObserver(forName: .attachFiles, object: nil, queue: .main) { [weak self] note in
            let urls = note.object as? [URL] ?? []
            MainActor.assumeIsolated { self?.addFiles(urls) }
        }
        NotificationCenter.default.addObserver(forName: NSApplication.willTerminateNotification,
                                               object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.process?.terminate() }
        }
    }

    // MARK: process

    func start() {
        let python = engineDir + "/.venv/bin/python"
        guard FileManager.default.isExecutableFile(atPath: python) else {
            state = "error"
            detail = "Python not found at \(python). Run the setup in README.md."
            return
        }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: python)
        p.arguments = ["-u", engineDir + "/engine.py"]
        p.currentDirectoryURL = URL(fileURLWithPath: engineDir)
        var env = ProcessInfo.processInfo.environment
        env["PYTHONUNBUFFERED"] = "1"
        env["TOKENIZERS_PARALLELISM"] = "false"
        p.environment = env

        let inPipe = Pipe(), outPipe = Pipe()
        p.standardInput = inPipe
        p.standardOutput = outPipe
        FileManager.default.createFile(atPath: Self.logPath, contents: nil)
        p.standardError = FileHandle(forWritingAtPath: Self.logPath)

        outPipe.fileHandleForReading.readabilityHandler = { [weak self] h in
            let data = h.availableData
            if data.isEmpty { h.readabilityHandler = nil; return }
            DispatchQueue.main.async { MainActor.assumeIsolated { self?.receive(data) } }
        }
        p.terminationHandler = { [weak self] proc in
            DispatchQueue.main.async {
                MainActor.assumeIsolated {
                    self?.state = "error"
                    self?.busy = false
                    self?.detail = "Engine stopped (exit \(proc.terminationStatus)). Log: \(Engine.logPath)"
                }
            }
        }
        heardFromEngine = false
        do {
            try p.run()
            process = p
            stdinHandle = inPipe.fileHandleForWriting
            // Watchdog: the engine must say something within 20 s, or it gets restarted (once).
            DispatchQueue.main.asyncAfter(deadline: .now() + 20) { [weak self] in
                MainActor.assumeIsolated {
                    guard let self, !self.heardFromEngine, self.process === p else { return }
                    if self.watchdogRestarts < 1 {
                        self.watchdogRestarts += 1
                        self.restart()
                    } else {
                        self.state = "error"
                        self.detail = "The engine isn't responding. Log: \(Engine.logPath)"
                    }
                }
            }
        } catch {
            state = "error"
            detail = "Could not start engine: \(error.localizedDescription)"
        }
    }

    func restart() {
        process?.terminationHandler = nil
        process?.terminate()
        busy = false
        state = "starting"
        detail = "Restarting engine…"
        start()
    }

    private func send(_ obj: [String: Any]) {
        guard let h = stdinHandle, var data = try? JSONSerialization.data(withJSONObject: obj) else { return }
        data.append(0x0A)
        try? h.write(contentsOf: data)
    }

    private func receive(_ data: Data) {
        heardFromEngine = true
        buffer.append(data)
        while let nl = buffer.firstIndex(of: 0x0A) {
            let line = buffer[buffer.startIndex..<nl]
            buffer.removeSubrange(buffer.startIndex...nl)
            if let obj = try? JSONSerialization.jsonObject(with: line) as? [String: Any] {
                handle(obj)
            }
        }
    }

    // MARK: user actions

    func newChat() {
        guard !busy else { return }
        currentChatId = nil
        items = []
        todos = []
        contextPct = 0
    }

    func openChat(_ id: String?) {
        guard let id, id != currentChatId else { return }
        if busy { stop() }
        currentChatId = id
        items = []
        todos = []
        contextPct = 0
        send(["cmd": "open_chat", "id": id])
    }

    func deleteChat(_ id: String) {
        if id == currentChatId { newChat() }
        send(["cmd": "delete_chat", "id": id])
    }

    var readyAttachments: [Attachment] { pendingAttachments.filter { $0.error == nil } }

    func addFiles(_ urls: [URL]) {
        for url in urls where !pendingAttachments.contains(where: { $0.path == url.path }) {
            pendingAttachments.append(Attachment.load(url))
        }
    }

    func pickFiles() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = false
        panel.prompt = "Attach"
        if panel.runModal() == .OK { addFiles(panel.urls) }
    }

    /// "Add page to chat": attach the text of the page open in the built-in browser.
    func addCurrentPage() {
        let url = browser.urlText
        let title = browser.title.isEmpty ? (URL(string: url)?.host ?? "Web page") : browser.title
        browser.readPage { [weak self] text in
            guard let self else { return }
            var a = Attachment(name: "\(title) (page)", path: url, text: text, size: text.utf8.count)
            if text.hasPrefix("ERROR") || text.hasPrefix("No page") { a.error = text }
            self.pendingAttachments.removeAll { $0.path == url }
            self.pendingAttachments.append(a)
        }
    }

    func removeAttachment(_ id: UUID) { pendingAttachments.removeAll { $0.id == id } }

    func sendMessage(_ text: String) {
        let text = text.trimmingCharacters(in: .whitespacesAndNewlines)
        let files = readyAttachments
        guard !text.isEmpty || !files.isEmpty, !busy, state == "ready" else { return }
        if currentChatId == nil {
            currentChatId = String(UUID().uuidString.replacingOccurrences(of: "-", with: "").prefix(12)).lowercased()
        }
        undoFiles = []
        items.append(ChatItem(kind: .user, text: text, attachments: files.map(\.name)))
        pendingAttachments = []
        items.append(ChatItem(kind: .assistant))
        busy = true
        errorMessage = nil
        scrollTick += 1
        var cmd: [String: Any] = ["cmd": "send", "chat_id": currentChatId!, "text": text,
                                  "attachments": files.map { ["name": $0.name, "path": $0.path, "text": $0.text] }]
        if showBrowser, !browser.urlText.isEmpty {
            cmd["browser_page"] = ["url": browser.urlText, "title": browser.title]
        }
        send(cmd)
    }

    func stop() { send(["cmd": "stop"]) }

    func undoLastChanges() {
        guard let id = currentChatId, !busy else { return }
        send(["cmd": "undo", "chat_id": id])
    }

    func loadMemory() { send(["cmd": "get_memory"]) }
    func saveMemory(_ text: String) { send(["cmd": "set_memory", "text": text]) }

    func answerPermission(_ id: String, _ decision: String) {
        if let i = items.firstIndex(where: { $0.permissionId == id }) { items[i].permissionId = nil }
        send(["cmd": "permission", "id": id, "decision": decision])
    }

    func chooseFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.prompt = "Use Folder"
        panel.message = "The assistant can read, edit and run commands in this folder."
        if !cwd.isEmpty { panel.directoryURL = URL(fileURLWithPath: cwd) }
        if panel.runModal() == .OK, let url = panel.url {
            send(["cmd": "set_cwd", "path": url.path])
        }
    }

    /// 0 = automatic (the engine picks what fits this model and this Mac).
    func setContext(_ tokens: Int) { send(["cmd": "set_context", "tokens": tokens]) }

    func setYolo(_ on: Bool) { send(["cmd": "set_yolo", "value": on]) }
    func setModel(_ name: String) { send(["cmd": "set_model", "model": name]) }
    func refreshModels() { send(["cmd": "list_models"]) }

    /// Friendly name of the model in use (not a long file path).
    var modelLabel: String {
        if let m = models.first(where: { $0.current }) { return m.label }
        let last = model.split(separator: "/").last.map(String.init) ?? model
        return last.replacingOccurrences(of: ".gguf", with: "").replacingOccurrences(of: "-4bit", with: "")
            .replacingOccurrences(of: "-Instruct", with: "")
    }
    func forgetModel(_ path: String) { send(["cmd": "forget_model", "path": path]) }

    /// "Connect to a Server": list the models a server offers, through an SSH tunnel.
    func probeRemote(host: String, port: Int) {
        probe = nil
        send(["cmd": "probe_remote", "ssh_host": host, "remote_port": port])
    }

    func addRemote(name: String, host: String, port: Int, model: String, context: Int, use: Bool) {
        send(["cmd": "add_remote", "name": name, "ssh_host": host, "remote_port": port,
              "model": model, "context_tokens": context, "use": use])
    }

    func removeRemote(_ id: String) { send(["cmd": "remove_remote", "id": id]) }

    /// "Locate Model…": pick a model folder (or anything inside it) in Finder.
    func locateModel() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = true
        panel.allowsMultipleSelection = false
        panel.prompt = "Use This Model"
        panel.message = "Choose a model folder (it contains config.json and .safetensors files)."
        panel.directoryURL = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".cache/huggingface/hub")
        if panel.runModal() == .OK, let url = panel.url {
            setModel(url.path)
        }
    }

    // MARK: events from the engine

    private func handle(_ ev: [String: Any]) {
        let type = ev["type"] as? String ?? ""
        if let cid = ev["chat_id"] as? String, cid != currentChatId { return }   // other chat's stream
        switch type {
        case "status":
            state = ev["state"] as? String ?? state
            detail = ev["detail"] as? String ?? ""
            model = ev["model"] as? String ?? model
            cwd = ev["cwd"] as? String ?? cwd
            terminal.follow(workingFolder: cwd)
            yolo = ev["yolo"] as? Bool ?? yolo
            if let c = ev["context"] as? [String: Any], !c.isEmpty { context = ContextInfo(c) }
        case "chats":
            chats = (ev["chats"] as? [[String: Any]] ?? []).compactMap {
                guard let id = $0["id"] as? String else { return nil }
                return ChatSummary(id: id, title: $0["title"] as? String ?? "Untitled",
                                   updated: $0["updated"] as? Double ?? 0)
            }
        case "chat":
            guard ev["id"] as? String == currentChatId else { return }
            let msgs = ev["messages"] as? [[String: Any]] ?? []
            items = Self.buildItems(msgs)
            todos = Self.lastTodos(msgs)
            contextPct = ev["context_pct"] as? Int ?? 0
            scrollTick += 1
        case "browser":
            let id = ev["id"] as? String ?? ""
            showBrowser = true
            sidePanel = "browser"
            let reply: (String) -> Void = { [weak self] text in
                self?.send(["cmd": "browser_result", "id": id, "text": text])
            }
            if ev["action"] as? String == "open" {
                browser.openForAgent(ev["url"] as? String ?? "", completion: reply)
            } else {
                browser.readPage(completion: reply)
            }
        case "notice":
            // the harness rejected the last answer (made-up claim, unfinished plan, no search): hide it
            if ev["keep"] as? Bool != true,
               let i = items.lastIndex(where: { $0.kind == .assistant }), i == items.count - 1 {
                items.remove(at: i)
            }
            items.append(ChatItem(kind: .assistant))
        case "undo_done":
            undoFiles = []
            let files = ev["files"] as? [String] ?? []
            items.append(ChatItem(kind: .notice, text: files.isEmpty ? "Nothing to undo."
                : "Undid changes to \(files.count) file\(files.count == 1 ? "" : "s"): \(files.joined(separator: ", "))"))
        case "remote_probe":
            probe = RemoteProbe(ok: ev["ok"] as? Bool ?? false, host: ev["ssh_host"] as? String ?? "",
                                models: ev["models"] as? [String] ?? [], error: ev["error"] as? String ?? "")
        case "models":
            sshHosts = ev["ssh_hosts"] as? [String] ?? sshHosts
            models = (ev["models"] as? [[String: Any]] ?? []).map(ModelInfo.init)
            recommended = (ev["recommended"] as? [[String: Any]] ?? []).map(RecommendedModel.init)
        case "memory":
            memoryText = ev["text"] as? String ?? ""
        case "todos":
            todos = TodoItem.parse(ev["todos"])
        case "reasoning":
            appendToAssistant(reasoning: ev["text"] as? String ?? "")
        case "text":
            appendToAssistant(text: ev["text"] as? String ?? "")
        case "usage":
            contextPct = ev["context_pct"] as? Int ?? contextPct
            if let i = items.lastIndex(where: { $0.kind == .assistant }) {
                let out = ev["completion_tokens"] as? Int ?? 0
                let tps = ev["tps"] as? Double
                items[i].stats = "\(out) tokens" + (tps.map { String(format: " · %.0f tok/s", $0) } ?? "")
            }
        case "tool_start":
            if ev["name"] as? String == "bash",
               let raw = ev["args"] as? String,
               let obj = try? JSONSerialization.jsonObject(with: Data(raw.utf8)) as? [String: Any],
               let cmd = (obj["command"] ?? obj["cmd"]) as? String {
                terminal.assistantStarted(toolId: ev["id"] as? String ?? "", command: cmd, cwd: cwd)
            }
            items.removeAll { $0.kind == .assistant && $0.text.isEmpty && $0.reasoning.isEmpty }
            items.append(ChatItem(kind: .tool, toolId: ev["id"] as? String ?? "",
                                  toolName: ev["name"] as? String ?? "", toolArgs: ev["args"] as? String ?? ""))
        case "permission":
            if let i = items.lastIndex(where: { $0.kind == .tool && $0.result == nil }) {
                items[i].permissionId = ev["id"] as? String
                items[i].permissionReason = ev["reason"] as? String ?? ""
            }
        case "tool_end":
            terminal.assistantFinished(toolId: ev["id"] as? String ?? "", result: ev["result"] as? String ?? "")
            if let i = items.lastIndex(where: { $0.toolId == ev["id"] as? String }) {
                items[i].result = ev["result"] as? String ?? ""
                items[i].isError = ev["error"] as? Bool ?? false
                items[i].permissionId = nil
            }
        case "turn_end":
            busy = false
            undoFiles = ev["changed_files"] as? [String] ?? []
            items.removeAll { $0.kind == .assistant && $0.text.isEmpty && $0.reasoning.isEmpty }
        case "error":
            errorMessage = ev["message"] as? String
            if ev["chat_id"] == nil, busy, items.last?.kind == .assistant, items.last?.text.isEmpty == true {
                busy = false
                items.removeLast()
            }
        default:
            break
        }
        scrollTick += 1
    }

    private func appendToAssistant(text: String = "", reasoning: String = "") {
        if items.last?.kind != .assistant { items.append(ChatItem(kind: .assistant)) }
        items[items.count - 1].text += text
        items[items.count - 1].reasoning += reasoning
    }

    /// The checklist from the most recent todo_write call in a saved chat.
    static func lastTodos(_ messages: [[String: Any]]) -> [TodoItem] {
        for m in messages.reversed() {
            for tc in (m["tool_calls"] as? [[String: Any]] ?? []).reversed() {
                let fn = tc["function"] as? [String: Any] ?? [:]
                guard fn["name"] as? String == "todo_write",
                      let raw = fn["arguments"] as? String,
                      let obj = try? JSONSerialization.jsonObject(with: Data(raw.utf8)) as? [String: Any]
                else { continue }
                return TodoItem.parse(obj["todos"])
            }
        }
        return []
    }

    static func buildItems(_ messages: [[String: Any]]) -> [ChatItem] {
        var out: [ChatItem] = []
        for m in messages {
            switch m["role"] as? String {
            case "user":
                if let note = m["undo_note"] as? String {
                    out.append(ChatItem(kind: .notice, text: note))
                    continue
                }
                if m["hidden"] as? Bool == true { continue }   // harness-internal note
                out.append(ChatItem(kind: .user, text: m["display"] as? String ?? m["content"] as? String ?? "",
                                    attachments: m["attachments"] as? [String] ?? []))
            case "assistant":
                let content = (m["content"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                if !content.isEmpty, m["superseded"] as? Bool != true { out.append(ChatItem(kind: .assistant, text: content)) }
                for tc in m["tool_calls"] as? [[String: Any]] ?? [] {
                    let fn = tc["function"] as? [String: Any] ?? [:]
                    out.append(ChatItem(kind: .tool, toolId: tc["id"] as? String ?? "",
                                        toolName: fn["name"] as? String ?? "",
                                        toolArgs: fn["arguments"] as? String ?? ""))
                }
            case "tool":
                let id = m["tool_call_id"] as? String
                if let i = out.lastIndex(where: { $0.kind == .tool && $0.toolId == id }) {
                    let r = m["content"] as? String ?? ""
                    out[i].result = r
                    out[i].isError = r.hasPrefix("ERROR")
                }
            default:
                break
            }
        }
        return out
    }
}

