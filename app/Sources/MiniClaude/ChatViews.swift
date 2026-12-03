import AppKit
import SwiftUI
import UniformTypeIdentifiers

// MARK: - Window layout

struct ContentView: View {
    @EnvironmentObject var engine: Engine

    var body: some View {
        NavigationSplitView {
            SidebarView()
                .navigationSplitViewColumnWidth(min: 210, ideal: 250, max: 340)
        } detail: {
            ChatView()
                .inspector(isPresented: $engine.showBrowser) {
                    VStack(spacing: 0) {
                        Picker("", selection: $engine.sidePanel) {
                            Label("Browser", systemImage: "globe").tag("browser")
                            Label("Terminal", systemImage: "terminal").tag("terminal")
                        }
                        .pickerStyle(.segmented)
                        .labelsHidden()
                        .padding(.horizontal, 8)
                        .padding(.top, 8)
                        if engine.sidePanel == "terminal" {
                            TerminalPane(terminal: engine.terminal, onAddToChat: engine.addTerminalOutput)
                        } else {
                            BrowserPane(browser: engine.browser, onAddToChat: engine.addCurrentPage)
                        }
                    }
                    .inspectorColumnWidth(min: 340, ideal: 460, max: 1100)
                }
                .toolbar {
                    ToolbarItemGroup(placement: .primaryAction) {
                        Button { engine.togglePanel("terminal") } label: {
                            Label("Terminal", systemImage: "terminal")
                        }
                        .help("Show or hide the terminal (⌃`)")
                        Button { engine.togglePanel("browser") } label: {
                            Label("Browser", systemImage: "globe")
                        }
                        .help("Show or hide the built-in browser (⇧⌘B)")
                    }
                }
        }
        .tint(Theme.accent)
    }
}

struct SidebarView: View {
    @EnvironmentObject var engine: Engine

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Button(action: engine.newChat) {
                HStack(spacing: 10) {
                    Image(systemName: "plus")
                        .font(.system(size: 12, weight: .bold))
                        .foregroundStyle(.white)
                        .frame(width: 24, height: 24)
                        .background(Theme.accent, in: Circle())
                    Text("New chat").font(.system(size: 14, weight: .medium))
                    Spacer()
                }
                .contentShape(Rectangle())
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
            }
            .buttonStyle(.plain)
            .disabled(engine.busy)
            .padding(.horizontal, 8)
            .padding(.top, 6)

            Text("Recents")
                .font(.system(size: 11.5, weight: .medium))
                .foregroundStyle(Theme.muted)
                .padding(.horizontal, 20)
                .padding(.top, 14)
                .padding(.bottom, 4)

            List(selection: Binding(get: { engine.currentChatId }, set: { engine.openChat($0) })) {
                ForEach(engine.chats) { chat in
                    Text(chat.title)
                        .lineLimit(1)
                        .font(.system(size: 13.5))
                        .tag(chat.id)
                        .contextMenu {
                            Button("Delete", role: .destructive) { engine.deleteChat(chat.id) }
                        }
                }
            }
            .listStyle(.sidebar)
            .scrollContentBackground(.hidden)

            Divider().overlay(Theme.border)
            ProfileButton()
                .padding(.horizontal, 8)
                .padding(.vertical, 6)
        }
        .background(Theme.sidebar)
    }
}

// MARK: - Chat

struct ChatView: View {
    @EnvironmentObject var engine: Engine
    @State private var dropTargeted = false

    var body: some View {
        VStack(spacing: 0) {
            if engine.state != "ready" { StatusBanner() }
            if let err = engine.errorMessage { ErrorBanner(message: err) { engine.errorMessage = nil } }
            if engine.items.isEmpty {
                EmptyChatView()
            } else {
                ScrollViewReader { proxy in
                    ScrollView {
                        VStack(alignment: .leading, spacing: 18) {
                            ForEach(DisplayRow.rows(engine.items)) { row in
                                switch row.content {
                                case .message(let item, let isLast):
                                    ItemView(item: item, isLast: isLast)
                                case .activity(let tools):
                                    ActivityGroup(tools: tools)
                                }
                            }
                            Color.clear.frame(height: 1).id("bottom")
                        }
                        .frame(maxWidth: 740)
                        .padding(.horizontal, 28)
                        .padding(.vertical, 24)
                        .frame(maxWidth: .infinity)
                    }
                    .onChange(of: engine.scrollTick) { proxy.scrollTo("bottom", anchor: .bottom) }
                    .onAppear { proxy.scrollTo("bottom", anchor: .bottom) }
                }
                if !engine.undoFiles.isEmpty && !engine.busy {
                    UndoBar(files: engine.undoFiles, onUndo: engine.undoLastChanges)
                        .frame(maxWidth: 740)
                        .padding(.horizontal, 28)
                        .padding(.bottom, 6)
                }
                if !engine.todos.isEmpty {
                    TodoCard(todos: engine.todos)
                        .frame(maxWidth: 740)
                        .padding(.horizontal, 28)
                        .padding(.bottom, 8)
                }
                Composer()
                    .frame(maxWidth: 740)
                    .padding(.horizontal, 28)
                    .padding(.bottom, 18)
            }
        }
        .foregroundStyle(Theme.text)
        .background(Theme.background)
        .overlay {
            if dropTargeted {
                RoundedRectangle(cornerRadius: 16)
                    .strokeBorder(Theme.accent, style: StrokeStyle(lineWidth: 2, dash: [8]))
                    .background(Theme.accent.opacity(0.06), in: RoundedRectangle(cornerRadius: 16))
                    .overlay(Label("Drop files to attach", systemImage: "paperclip")
                        .font(.system(size: 15, weight: .medium)).foregroundStyle(Theme.accent))
                    .padding(12)
                    .allowsHitTesting(false)
            }
        }
        .onDrop(of: [.fileURL], isTargeted: $dropTargeted) { providers in
            for p in providers {
                _ = p.loadObject(ofClass: URL.self) { url, _ in
                    if let url { DispatchQueue.main.async { engine.addFiles([url]) } }
                }
            }
            return true
        }
        .navigationTitle(engine.chats.first(where: { $0.id == engine.currentChatId })?.title ?? "Mini Claude")
    }
}

struct StatusBanner: View {
    @EnvironmentObject var engine: Engine

    var body: some View {
        HStack(spacing: 10) {
            if engine.state == "error" {
                Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(Theme.danger)
            } else {
                ProgressView().controlSize(.small)
            }
            Text(engine.detail.isEmpty ? "Loading model…" : engine.detail)
                .font(.system(size: 12.5))
                .lineLimit(2)
            Spacer()
            if engine.state == "error" {
                Button("Restart engine") { engine.restart() }
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 9)
        .background(Theme.sidebar)
        .overlay(alignment: .bottom) { Divider() }
    }
}

struct EmptyChatView: View {
    var greeting: String {
        let h = Calendar.current.component(.hour, from: Date())
        return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening"
    }

    var body: some View {
        VStack(spacing: 28) {
            Spacer()
            HStack(spacing: 14) {
                Image(systemName: "sparkle")
                    .font(.system(size: 30, weight: .medium))
                    .foregroundStyle(Theme.accent)
                Text(greeting)
                    .font(.system(size: 36, weight: .regular, design: .serif))
            }
            Composer(placeholder: "How can I help you today?")
                .frame(maxWidth: 680)
            Text("Runs fully on this Mac · nothing leaves your computer")
                .font(.system(size: 12))
                .foregroundStyle(Theme.muted)
            Spacer()
            Spacer()
        }
        .padding(.horizontal, 28)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

// MARK: - Messages

struct ItemView: View {
    @EnvironmentObject var engine: Engine
    let item: ChatItem
    let isLast: Bool
    @State private var hovering = false

    var body: some View {
        switch item.kind {
        case .user:
            VStack(alignment: .trailing, spacing: 6) {
                if !item.attachments.isEmpty {
                    HStack(spacing: 6) {
                        ForEach(item.attachments, id: \.self) { name in
                            FileChip(name: name)
                        }
                    }
                }
                if !item.text.isEmpty {
                    Text(item.text)
                        .font(.system(size: 14.5))
                        .textSelection(.enabled)
                        .padding(.horizontal, 15)
                        .padding(.vertical, 10)
                        .background(Theme.userBubble, in: RoundedRectangle(cornerRadius: 16))
                }
            }
            .padding(.leading, 80)
            .frame(maxWidth: .infinity, alignment: .trailing)
        case .assistant:
            VStack(alignment: .leading, spacing: 8) {
                if !item.reasoning.isEmpty {
                    DisclosureGroup {
                        Text(item.reasoning)
                            .font(.system(size: 13))
                            .foregroundStyle(Theme.muted)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    } label: {
                        Label("Thinking", systemImage: "brain").font(.system(size: 13)).foregroundStyle(Theme.muted)
                    }
                }
                if item.text.isEmpty && engine.busy && isLast {
                    TypingIndicator()
                } else {
                    MarkdownView(text: item.text)
                        .font(Theme.reading)
                        .textSelection(.enabled)
                }
                Text(item.stats.isEmpty ? " " : item.stats)
                    .font(.system(size: 11))
                    .foregroundStyle(Theme.muted)
                    .opacity(hovering && !item.stats.isEmpty && !(engine.busy && isLast) ? 1 : 0)
            }
            .contentShape(Rectangle())
            .onHover { hovering = $0 }
        case .tool:
            ToolCard(item: item)
        case .notice:
            HStack(spacing: 6) {
                Image(systemName: "arrow.uturn.backward.circle")
                Text(item.text)
            }
            .font(.system(size: 12.5))
            .foregroundStyle(Theme.muted)
            .frame(maxWidth: .infinity, alignment: .center)
        }
    }
}

struct TypingIndicator: View {
    @State private var on = false
    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: "sparkle")
                .foregroundStyle(Theme.accent)
                .rotationEffect(.degrees(on ? 180 : 0))
                .scaleEffect(on ? 1.1 : 0.85)
            Text("Thinking…").font(.system(size: 13)).foregroundStyle(Theme.muted)
        }
        .onAppear {
            withAnimation(.easeInOut(duration: 1.1).repeatForever(autoreverses: true)) { on = true }
        }
    }
}

// MARK: - Activity (tool steps folded into one line, like Claude)

struct DisplayRow: Identifiable {
    enum Content {
        case message(ChatItem, isLast: Bool)
        case activity([ChatItem])
    }
    let id: UUID
    let content: Content

    /// Groups back-to-back tool calls into one row.
    static func rows(_ items: [ChatItem]) -> [DisplayRow] {
        var rows: [DisplayRow] = []
        var tools: [ChatItem] = []
        func flush() {
            if let first = tools.first { rows.append(DisplayRow(id: first.id, content: .activity(tools))) }
            tools = []
        }
        for (i, item) in items.enumerated() {
            if item.kind == .tool {
                tools.append(item)
            } else {
                flush()
                rows.append(DisplayRow(id: item.id, content: .message(item, isLast: i == items.count - 1)))
            }
        }
        flush()
        return rows
    }
}

struct ActivityGroup: View {
    let tools: [ChatItem]
    @State private var expanded = false

    private var running: Bool { tools.contains { $0.result == nil } }
    private var failed: Int { tools.filter { $0.isError || $0.result?.hasPrefix("The user denied") == true }.count }
    private var pending: [ChatItem] { tools.filter { $0.permissionId != nil } }

    static let phrases: [String: (String, String)] = [
        "read_file": ("read a file", "read %d files"),
        "list_dir": ("listed a folder", "listed %d folders"),
        "grep": ("searched the code", "searched %d times"),
        "glob": ("found files", "looked for files %d times"),
        "todo_write": ("updated the plan", "updated the plan %d times"),
        "web_search": ("searched the web", "searched the web %d times"),
        "remember": ("saved a memory", "saved %d memories"),
        "web_fetch": ("read a web page", "read %d web pages"),
        "bash": ("ran a command", "ran %d commands"),
        "write_file": ("wrote a file", "wrote %d files"),
        "edit_file": ("edited a file", "made %d edits"),
        "browser_open": ("opened a page", "opened %d pages"),
        "browser_read": ("read the page", "read the page %d times"),
    ]

    private var summary: String {
        var order: [String] = []
        var counts: [String: Int] = [:]
        for t in tools {
            if counts[t.toolName] == nil { order.append(t.toolName) }
            counts[t.toolName, default: 0] += 1
        }
        let parts = order.map { name -> String in
            let n = counts[name] ?? 1
            let (one, many) = Self.phrases[name] ?? ("used \(name)", "used \(name) %d times")
            return n == 1 ? one : String(format: many, n)
        }
        var text = parts.count > 1
            ? parts.dropLast().joined(separator: ", ") + " and " + parts.last!
            : (parts.first ?? "")
        text = text.prefix(1).uppercased() + text.dropFirst()
        return text
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Button { withAnimation(.easeOut(duration: 0.15)) { expanded.toggle() } } label: {
                HStack(spacing: 7) {
                    if running && pending.isEmpty {
                        ProgressView().controlSize(.mini)
                    }
                    Text(summary)
                    if failed > 0 {
                        Text("· \(failed) failed").foregroundStyle(Theme.danger)
                    }
                    Image(systemName: "chevron.right")
                        .font(.system(size: 9, weight: .semibold))
                        .rotationEffect(.degrees(expanded ? 90 : 0))
                }
                .font(.system(size: 13.5))
                .foregroundStyle(Theme.muted)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)

            if expanded {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(tools) { ToolCard(item: $0) }
                }
                .transition(.opacity)
            } else {
                // a step waiting for your OK is always shown
                ForEach(pending) { ToolCard(item: $0) }
            }
        }
    }
}

// MARK: - Tool cards

struct ToolCard: View {
    @EnvironmentObject var engine: Engine
    let item: ChatItem
    @State private var expanded = false

    private var args: [String: Any] {
        (try? JSONSerialization.jsonObject(with: Data(item.toolArgs.utf8)) as? [String: Any]) ?? [:]
    }

    private var icon: String {
        switch item.toolName {
        case "bash": return "terminal"
        case "read_file": return "doc.text"
        case "write_file": return "square.and.pencil"
        case "edit_file": return "pencil.line"
        case "list_dir": return "folder"
        case "grep": return "magnifyingglass"
        case "glob": return "doc.text.magnifyingglass"
        case "todo_write": return "checklist"
        case "web_search": return "magnifyingglass.circle"
        case "remember": return "bookmark"
        case "web_fetch": return "network"
        case "browser_open": return "globe"
        case "browser_read": return "doc.richtext"
        default: return "wrench.and.screwdriver"
        }
    }

    private var title: String {
        if item.result?.hasPrefix("The user denied") == true { return "Denied" }
        switch item.toolName {
        case "bash": return "Ran command"
        case "read_file": return "Read"
        case "write_file": return "Wrote"
        case "edit_file": return "Edited"
        case "list_dir": return "Listed"
        case "grep": return "Searched"
        case "glob": return "Found files"
        case "todo_write": return "Plan"
        case "web_search": return "Searched the web"
        case "remember": return "Remembered"
        case "web_fetch": return "Read"
        case "browser_open": return "Opened"
        case "browser_read": return "Read page"
        default: return item.toolName
        }
    }

    private var subject: String {
        let a = args
        if item.toolName == "browser_read" { return "current page" }
        for key in ["command", "path", "pattern", "url", "query", "fact"] {
            if let v = a[key] as? String { return v }
        }
        return item.toolName == "list_dir" ? "." : ""
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Button { withAnimation(.easeOut(duration: 0.15)) { expanded.toggle() } } label: {
                HStack(spacing: 9) {
                    Image(systemName: icon).foregroundStyle(Theme.muted).frame(width: 16)
                    Text(title).font(.system(size: 13, weight: .medium))
                    Text(subject)
                        .font(Theme.mono)
                        .foregroundStyle(Theme.muted)
                        .lineLimit(1)
                        .truncationMode(.middle)
                    Spacer(minLength: 8)
                    statusIcon
                    Image(systemName: "chevron.right")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(Theme.muted)
                        .rotationEffect(.degrees(expanded ? 90 : 0))
                }
                .contentShape(Rectangle())
                .padding(.horizontal, 12)
                .padding(.vertical, 9)
            }
            .buttonStyle(.plain)

            if expanded || item.permissionId != nil {
                Divider().overlay(Theme.border)
                VStack(alignment: .leading, spacing: 10) {
                    preview
                    if let result = item.result, expanded {
                        Text("Result").font(.system(size: 11.5, weight: .medium)).foregroundStyle(Theme.muted)
                        ScrollView {
                            Text(result)
                                .font(Theme.mono)
                                .foregroundStyle(item.isError ? Theme.danger : Theme.text)
                                .textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                        .frame(maxHeight: 220)
                    }
                }
                .padding(12)
            }

            if let pid = item.permissionId {
                Divider().overlay(Theme.border)
                HStack(spacing: 8) {
                    Image(systemName: item.permissionReason.isEmpty ? "hand.raised" : "exclamationmark.triangle.fill")
                        .foregroundStyle(item.permissionReason.isEmpty ? Theme.accent : Theme.danger)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Allow this action?").font(.system(size: 13, weight: .medium))
                        if !item.permissionReason.isEmpty {
                            Text(item.permissionReason).font(.system(size: 12)).foregroundStyle(Theme.danger)
                        }
                    }
                    Spacer()
                    Button("Deny") { engine.answerPermission(pid, "no") }
                        .keyboardShortcut(.escape, modifiers: [])
                    Button("Always allow") { engine.answerPermission(pid, "always") }
                    Button("Allow") { engine.answerPermission(pid, "yes") }
                        .buttonStyle(.borderedProminent)
                        .keyboardShortcut(.return, modifiers: [.command])
                }
                .padding(12)
                .background(Theme.accent.opacity(0.07))
            }
        }
        .background(Theme.card, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12)
            .stroke(item.permissionId != nil ? Theme.accent.opacity(0.6) : Theme.border))
    }

    @ViewBuilder private var statusIcon: some View {
        if item.permissionId != nil {
            Image(systemName: "questionmark.circle.fill").foregroundStyle(Theme.accent)
        } else if item.result == nil {
            ProgressView().controlSize(.mini)
        } else if item.isError || item.result?.hasPrefix("The user denied") == true {
            Image(systemName: "xmark.circle.fill").foregroundStyle(Theme.danger)
        } else {
            Image(systemName: "checkmark.circle.fill").foregroundStyle(Theme.success)
        }
    }

    @ViewBuilder private var preview: some View {
        let a = args
        switch item.toolName {
        case "bash":
            codeBox("$ " + (a["command"] as? String ?? ""))
        case "write_file":
            codeBox(String((a["content"] as? String ?? "").prefix(3000)))
        case "edit_file":
            VStack(alignment: .leading, spacing: 0) {
                diffLines(a["old_string"] as? String ?? "", sign: "-", color: Theme.danger)
                diffLines(a["new_string"] as? String ?? "", sign: "+", color: Theme.success)
            }
            .padding(10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Theme.codeBg, in: RoundedRectangle(cornerRadius: 8))
        default:
            codeBox(item.toolArgs)
        }
    }

    private func codeBox(_ s: String) -> some View {
        ScrollView {
            Text(s)
                .font(Theme.mono)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(10)
        }
        .frame(maxHeight: 220)
        .fixedSize(horizontal: false, vertical: true)
        .background(Theme.codeBg, in: RoundedRectangle(cornerRadius: 8))
    }

    private func diffLines(_ s: String, sign: String, color: Color) -> some View {
        VStack(alignment: .leading, spacing: 1) {
            ForEach(Array(s.components(separatedBy: "\n").enumerated()), id: \.offset) { _, line in
                Text(sign + " " + line)
                    .font(Theme.mono)
                    .foregroundStyle(color)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(color.opacity(0.08))
            }
        }
    }
}

// MARK: - Composer

struct Composer: View {
    @EnvironmentObject var engine: Engine
    var placeholder = "Reply…"
    @State private var text = ""
    @FocusState private var focused: Bool

    private var canSend: Bool {
        (!text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !engine.readyAttachments.isEmpty)
            && engine.state == "ready" && !engine.busy
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if !engine.pendingAttachments.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(engine.pendingAttachments) { a in
                            AttachmentChip(attachment: a) { engine.removeAttachment(a.id) }
                        }
                    }
                }
            }
            TextField(placeholder, text: $text, axis: .vertical)
                .textFieldStyle(.plain)
                .font(.system(size: 15))
                .lineLimit(1...12)
                .focused($focused)
                .onSubmit(submit)
                .padding(.top, 2)

            HStack(spacing: 12) {
                Button(action: engine.pickFiles) {
                    Image(systemName: "paperclip").font(.system(size: 14, weight: .medium))
                }
                .buttonStyle(.plain)
                .foregroundStyle(Theme.muted)
                .help("Attach files (or drag them into the window)")

                Button(action: engine.chooseFolder) {
                    Label(engine.cwd.isEmpty ? "Choose folder" : (engine.cwd as NSString).lastPathComponent,
                          systemImage: "folder")
                        .font(.system(size: 12.5))
                        .lineLimit(1)
                }
                .buttonStyle(.plain)
                .foregroundStyle(Theme.muted)
                .help(engine.cwd.isEmpty ? "Working folder" : engine.cwd)

                if engine.yolo {
                    Button { engine.setYolo(false) } label: {
                        Label("Auto-approve on", systemImage: "bolt.fill").font(.system(size: 12, weight: .medium))
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(Theme.accent)
                    .help("Edits and commands run without asking. Click to turn off.")
                }

                Spacer()

                if engine.context.tokens > 0 {
                    ContextMenu(percent: engine.contextPct)
                }

                ModelMenu(title: shortModel)

                if engine.busy {
                    Button(action: engine.stop) {
                        Image(systemName: "stop.fill")
                            .font(.system(size: 11, weight: .bold))
                            .foregroundStyle(.white)
                            .frame(width: 30, height: 30)
                            .background(Theme.text.opacity(0.85), in: RoundedRectangle(cornerRadius: 9))
                    }
                    .buttonStyle(.plain)
                    .keyboardShortcut(".", modifiers: .command)
                    .help("Stop (⌘.)")
                } else {
                    Button(action: submit) {
                        Image(systemName: "arrow.up")
                            .font(.system(size: 14, weight: .bold))
                            .foregroundStyle(.white)
                            .frame(width: 30, height: 30)
                            .background(canSend ? Theme.accent : Theme.accent.opacity(0.35),
                                        in: RoundedRectangle(cornerRadius: 9))
                    }
                    .buttonStyle(.plain)
                    .disabled(!canSend)
                }
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 13)
        .background(Theme.card, in: RoundedRectangle(cornerRadius: 20))
        .overlay(RoundedRectangle(cornerRadius: 20).stroke(Theme.border))
        .shadow(color: .black.opacity(0.05), radius: 10, y: 3)
        .onAppear { focused = true }
    }

    private var shortModel: String { engine.modelLabel }

    private func submit() {
        guard canSend else { return }
        engine.sendMessage(text)
        text = ""
    }
}

// MARK: - Attachments

struct FileChip: View {
    let name: String
    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: FileChip.icon(for: name)).foregroundStyle(Theme.accent)
            Text(name).font(.system(size: 12.5)).lineLimit(1)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(Theme.card, in: RoundedRectangle(cornerRadius: 9))
        .overlay(RoundedRectangle(cornerRadius: 9).stroke(Theme.border))
    }

    static func icon(for name: String) -> String {
        switch (name as NSString).pathExtension.lowercased() {
        case "pdf": return "doc.richtext"
        case "swift", "py", "js", "ts", "java", "kt", "c", "cpp", "h", "cs", "go", "rs", "rb", "php", "html", "css":
            return "chevron.left.forwardslash.chevron.right"
        case "json", "yaml", "yml", "xml", "csv", "toml": return "tablecells"
        case "png", "jpg", "jpeg", "gif", "heic", "webp": return "photo"
        default: return "doc.text"
        }
    }
}

struct AttachmentChip: View {
    let attachment: Attachment
    let onRemove: () -> Void

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: attachment.error == nil ? FileChip.icon(for: attachment.name) : "exclamationmark.triangle")
                .foregroundStyle(attachment.error == nil ? Theme.accent : Theme.danger)
            VStack(alignment: .leading, spacing: 1) {
                Text(attachment.name).font(.system(size: 12.5, weight: .medium)).lineLimit(1)
                Text(attachment.error ?? ByteCountFormatter.string(fromByteCount: Int64(attachment.size), countStyle: .file))
                    .font(.system(size: 11))
                    .foregroundStyle(attachment.error == nil ? Theme.muted : Theme.danger)
                    .lineLimit(1)
            }
            .frame(maxWidth: 220, alignment: .leading)
            Button(action: onRemove) {
                Image(systemName: "xmark").font(.system(size: 9, weight: .bold))
            }
            .buttonStyle(.plain)
            .foregroundStyle(Theme.muted)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 7)
        .background(Theme.codeBg, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10)
            .stroke(attachment.error == nil ? Theme.border : Theme.danger.opacity(0.5)))
        .help(attachment.error ?? attachment.path)
    }
}
