import AppKit
import SwiftUI

/// Settings → Model: models on this Mac, servers on your network, Locate Model…, recommended downloads.
struct ModelManager: View {
    @EnvironmentObject var engine: Engine
    @State private var customName = ""
    @State private var showConnect = false

    private var local: [ModelInfo] { engine.models.filter { !$0.isRemote } }
    private var servers: [ModelInfo] { engine.models.filter { $0.isRemote } }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let err = engine.errorMessage {
                ErrorBanner(message: err) { engine.errorMessage = nil }
                    .clipShape(RoundedRectangle(cornerRadius: 8))
            }
            if engine.state == "loading" && !engine.detail.isEmpty {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text(engine.detail).font(.caption)
                }
            }

            // ── Servers (models running on another computer, reached over SSH) ──
            Text("Servers on your network").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
            if servers.isEmpty {
                Text("None yet. Connect to a computer that runs Ollama or llama.cpp.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            ForEach(servers) { m in
                HStack(spacing: 8) {
                    Image(systemName: m.current ? "checkmark.circle.fill" : "server.rack")
                        .foregroundStyle(m.current ? Theme.accent : .secondary)
                        .frame(width: 16)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(m.label).fontWeight(m.current ? .semibold : .regular).lineLimit(1)
                        Text(m.detail + " · over SSH").font(.caption).foregroundStyle(.secondary).lineLimit(1)
                    }
                    Spacer()
                    if m.current {
                        Text("In use").font(.caption).foregroundStyle(.secondary)
                    } else {
                        Button("Use") { engine.setModel(m.useKey) }
                            .disabled(engine.busy || engine.state == "loading")
                    }
                }
                .contextMenu {
                    Button("Remove Server", role: .destructive) { engine.removeRemote(m.remoteId) }
                }
            }
            Button { showConnect = true } label: { Label("Connect to a Server…", systemImage: "network") }
                .disabled(engine.busy)

            Divider().padding(.vertical, 4)

            // ── Models on this Mac ──
            Text("On this Mac").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
            if local.isEmpty {
                Text("No models found yet.").font(.caption).foregroundStyle(.secondary)
            }
            ForEach(local) { m in
                HStack(spacing: 8) {
                    Image(systemName: m.current ? "checkmark.circle.fill" : "cpu")
                        .foregroundStyle(m.current ? Theme.accent : .secondary)
                        .frame(width: 16)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(m.label).fontWeight(m.current ? .semibold : .regular).lineLimit(1)
                        HStack(spacing: 6) {
                            Text(String(format: "%.1f GB", m.sizeGB))
                            if m.source == "folder" { Text("· your folder") }
                            if m.source == "gguf" { Text("· GGUF via llama.cpp") }
                            if !m.tools { Text("· no tool support").foregroundStyle(Theme.danger) }
                            if !m.fits { Text("· \(m.why)").foregroundStyle(Theme.danger) }
                        }
                        .font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    if m.current {
                        Text("In use").font(.caption).foregroundStyle(.secondary)
                    } else {
                        Button("Use") { engine.setModel(m.useKey) }
                            .disabled(!m.fits || engine.busy || engine.state == "loading")
                    }
                }
                .contextMenu {
                    Button("Show in Finder") {
                        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: m.path)])
                    }
                    if m.source != "downloaded" {
                        Button("Remove from List") { engine.forgetModel(m.path) }
                    }
                }
            }

            HStack {
                Button { engine.locateModel() } label: { Label("Locate Model…", systemImage: "folder") }
                    .disabled(engine.busy || engine.state == "loading")
                Text("Pick a model folder anywhere on your Mac.").font(.caption).foregroundStyle(.secondary)
            }

            Divider().padding(.vertical, 4)

            Text("Get a model").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
            ForEach(engine.recommended.filter { !$0.downloaded }) { r in
                HStack(spacing: 8) {
                    Image(systemName: "arrow.down.circle").foregroundStyle(.secondary).frame(width: 16)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(r.name.components(separatedBy: "/").last ?? r.name).lineLimit(1)
                        Text("\(r.about) · ~\(String(format: "%.1f", r.sizeGB)) GB")
                            .font(.caption).foregroundStyle(r.fits ? Color.secondary : Theme.danger)
                    }
                    Spacer()
                    Button("Download & Use") { engine.setModel(r.name) }
                        .disabled(!r.fits || engine.busy || engine.state == "loading")
                }
            }
            HStack {
                TextField("Any Hugging Face name, e.g. mlx-community/…-4bit", text: $customName)
                    .textFieldStyle(.roundedBorder)
                Button("Download & Use") {
                    engine.setModel(customName.trimmingCharacters(in: .whitespaces))
                    customName = ""
                }
                .disabled(customName.trimmingCharacters(in: .whitespaces).isEmpty || engine.busy)
            }
            Link("Browse MLX models on Hugging Face",
                 destination: URL(string: "https://huggingface.co/mlx-community")!)
                .font(.caption)
        }
        .sheet(isPresented: $showConnect) { ConnectServerSheet().environmentObject(engine) }
    }
}

/// "Connect to a Server…": pick an SSH host from ~/.ssh/config, test it, pick a model, connect.
struct ConnectServerSheet: View {
    @EnvironmentObject var engine: Engine
    @Environment(\.dismiss) private var dismiss
    @State private var host = ""
    @State private var port = "11434"
    @State private var name = ""
    @State private var model = ""
    @State private var context = 32768
    @State private var testing = false

    private var portNumber: Int { Int(port) ?? 11434 }
    private var probeForHost: RemoteProbe? { engine.probe?.host == host ? engine.probe : nil }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Connect to a Server").font(.title3.weight(.semibold))
            Text("Use a model running on another computer (Ollama or llama.cpp). The app connects through "
                 + "an encrypted SSH tunnel, so the server doesn't need to be open on your network.")
                .font(.caption).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)

            Form {
                HStack {
                    TextField("SSH host", text: $host, prompt: Text("e.g. gpu-box or user@192.168.1.44"))
                    if !engine.sshHosts.isEmpty {
                        Menu("From SSH config") {
                            ForEach(engine.sshHosts, id: \.self) { h in Button(h) { host = h; testing = false } }
                        }
                        .fixedSize()
                    }
                }
                TextField("Server port", text: $port, prompt: Text("11434 for Ollama, 8080 for llama.cpp"))
                HStack {
                    Button(testing && probeForHost == nil ? "Testing…" : "Test Connection") {
                        testing = true
                        engine.probeRemote(host: host, port: portNumber)
                    }
                    .disabled(host.trimmingCharacters(in: .whitespaces).isEmpty || (testing && probeForHost == nil))
                    if let p = probeForHost {
                        if p.ok {
                            Label("Connected · \(p.models.count) model(s)", systemImage: "checkmark.circle.fill")
                                .foregroundStyle(Theme.success).font(.caption)
                        } else {
                            Label("Failed", systemImage: "xmark.circle.fill")
                                .foregroundStyle(Theme.danger).font(.caption)
                        }
                    }
                }
                if let p = probeForHost, !p.ok {
                    Text(p.error).font(.caption).foregroundStyle(Theme.danger)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let p = probeForHost, p.ok {
                    Picker("Model", selection: $model) {
                        ForEach(p.models, id: \.self) { Text($0).tag($0) }
                    }
                    Picker("Context", selection: $context) {
                        ForEach([8192, 16384, 32768, 65536], id: \.self) { Text("\($0 / 1024)K").tag($0) }
                    }
                    Text("Match the context the server uses for this model (Ollama: num_ctx).")
                        .font(.caption).foregroundStyle(.secondary)
                    TextField("Name", text: $name, prompt: Text("e.g. Home PC (RTX 4090)"))
                }
            }
            .formStyle(.grouped)

            HStack {
                Spacer()
                Button("Cancel") { dismiss() }
                Button("Connect & Use") {
                    engine.addRemote(name: name.isEmpty ? host : name, host: host, port: portNumber,
                                     model: model, context: context, use: true)
                    dismiss()
                }
                .buttonStyle(.borderedProminent)
                .disabled(!(probeForHost?.ok ?? false) || model.isEmpty)
            }
        }
        .padding(20)
        .frame(width: 520)
        .onAppear { host = engine.sshHosts.first ?? "" }
        .onChange(of: engine.probe) {
            if let p = probeForHost, p.ok, !p.models.contains(model) {
                model = p.models.first(where: { $0.contains("32k") }) ?? p.models.first ?? ""
                if model.contains("32k") { context = 32768 }
            }
        }
    }
}

/// The model name in the message box: click to switch models.
struct ModelMenu: View {
    @EnvironmentObject var engine: Engine
    @Environment(\.openSettings) private var openSettings
    let title: String

    var body: some View {
        Menu {
            let servers = engine.models.filter { $0.isRemote }
            if !servers.isEmpty {
                Section("Servers") {
                    ForEach(servers) { m in
                        Button { engine.setModel(m.useKey) } label: {
                            if m.current { Label(m.label, systemImage: "checkmark") } else { Text(m.label) }
                        }
                        .disabled(m.current || engine.busy)
                    }
                }
            }
            Section("On this Mac") {
                ForEach(engine.models.filter { !$0.isRemote }) { m in
                    Button { engine.setModel(m.useKey) } label: {
                        if m.current { Label(m.label, systemImage: "checkmark") }
                        else { Text(m.label + String(format: "  · %.1f GB", m.sizeGB) + (m.fits ? "" : " — too big")) }
                    }
                    .disabled(m.current || !m.fits || engine.busy)
                }
            }
            Divider()
            Button("Locate Model…") { engine.locateModel() }
            Button("Connect to a Server…") { openSettings() }
            Button("Get More Models…") { openSettings() }
        } label: {
            Text(title).font(.system(size: 12)).foregroundStyle(Theme.muted).lineLimit(1)
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .fixedSize()
        .disabled(engine.state == "loading")
        .help("Switch model")
    }
}
