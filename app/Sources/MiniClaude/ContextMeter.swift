import SwiftUI

/// Small ring showing how much of the context this chat uses.
struct ContextMeter: View {
    let percent: Int
    var label: String = ""

    private var color: Color { percent >= 85 ? Theme.danger : percent >= 60 ? Theme.accent : Theme.muted }

    var body: some View {
        HStack(spacing: 5) {
            ZStack {
                Circle().stroke(Theme.border, lineWidth: 2.5)
                Circle()
                    .trim(from: 0, to: CGFloat(min(percent, 100)) / 100)
                    .stroke(color, style: StrokeStyle(lineWidth: 2.5, lineCap: .round))
                    .rotationEffect(.degrees(-90))
            }
            .frame(width: 13, height: 13)
            Text("\(percent)%" + (label.isEmpty ? "" : " · \(label)"))
                .font(.system(size: 11.5).monospacedDigit())
                .foregroundStyle(color)
        }
    }
}

/// The meter in the message box; clicking it lets you pick the context size.
struct ContextMenu: View {
    @EnvironmentObject var engine: Engine
    let percent: Int

    var body: some View {
        Menu {
            Section("Context size") {
                Button { engine.setContext(0) } label: {
                    choiceLabel("Auto (\(ContextInfo.k(engine.context.auto)))", selected: engine.context.setting == 0)
                }
                ForEach(engine.context.options) { o in
                    Button { engine.setContext(o.tokens) } label: {
                        choiceLabel("\(ContextInfo.k(o.tokens))"
                                    + (!o.fits ? "  — \(o.why)" : o.gb > 0 ? "  · \(String(format: "%.1f", o.gb)) GB" : ""),
                                    selected: engine.context.setting == o.tokens)
                    }
                    .disabled(!o.fits || engine.busy)
                }
            }
        } label: {
            ContextMeter(percent: percent, label: ContextInfo.k(engine.context.tokens))
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .fixedSize()
        .help("Context: \(percent)% of \(ContextInfo.k(engine.context.tokens)) tokens used. Click to change the size. "
              + "When it fills up, older messages are summarized automatically.")
    }

    @ViewBuilder private func choiceLabel(_ text: String, selected: Bool) -> some View {
        if selected { Label(text, systemImage: "checkmark") } else { Text(text) }
    }
}

/// Context size choices for the Settings window.
struct ContextChoices: View {
    @EnvironmentObject var engine: Engine

    var body: some View {
        let c = engine.context
        VStack(alignment: .leading, spacing: 6) {
            row(title: "Auto", detail: "\(ContextInfo.k(c.auto)) for this model on this Mac", tokens: 0, fits: true)
            ForEach(c.options) { o in
                row(title: ContextInfo.k(o.tokens),
                    detail: !o.fits ? o.why : o.gb > 0 ? "uses about \(String(format: "%.1f", o.gb)) GB of memory"
                        : "llama.cpp fits it to memory",
                    tokens: o.tokens, fits: o.fits)
            }
            Text("Bigger context = the model remembers more of the chat, but uses more memory and gets slower. "
                 + "This Mac can hold up to about \(ContextInfo.k(c.safe)) with this model"
                 + (c.modelMax > 0 ? " (the model itself supports \(ContextInfo.k(c.modelMax)))." : "."))
                .font(.caption).foregroundStyle(.secondary)
                .padding(.top, 4)
            if !c.note.isEmpty {
                Text(c.note).font(.caption).foregroundStyle(Theme.danger)
            }
        }
    }

    private func row(title: String, detail: String, tokens: Int, fits: Bool) -> some View {
        let selected = engine.context.setting == tokens
        return Button { engine.setContext(tokens) } label: {
            HStack(spacing: 8) {
                Image(systemName: selected ? "largecircle.fill.circle" : "circle")
                    .foregroundStyle(selected ? Theme.accent : .secondary)
                Text(title).fontWeight(selected ? .semibold : .regular).frame(width: 44, alignment: .leading)
                Text(detail).font(.caption).foregroundStyle(fits ? Color.secondary : Theme.danger)
                Spacer()
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(!fits || engine.busy)
        .opacity(fits ? 1 : 0.55)
    }
}
