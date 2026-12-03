import AppKit
import SwiftUI

/// Small Markdown renderer: code fences, headings, bullet/numbered lists, quotes, inline styles.
struct MarkdownView: View {
    let text: String

    enum Block {
        case code(lang: String, body: String)
        case heading(level: Int, text: String)
        case bullet(text: String, indent: Int)
        case numbered(num: String, text: String)
        case quote(text: String)
        case paragraph(text: String)
        case rule
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(Array(Self.parse(text).enumerated()), id: \.offset) { _, block in
                view(for: block)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private func view(for block: Block) -> some View {
        switch block {
        case .code(let lang, let body):
            CodeBlockView(lang: lang, code: body)
        case .heading(let level, let t):
            Text(Self.inline(t))
                .font(.system(size: level == 1 ? 22 : level == 2 ? 19 : 16.5, weight: .semibold, design: .serif))
                .padding(.top, 4)
        case .bullet(let t, let indent):
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text("•").foregroundStyle(Theme.muted)
                Text(Self.inline(t))
            }
            .padding(.leading, CGFloat(indent) * 16 + 4)
        case .numbered(let n, let t):
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(n + ".").foregroundStyle(Theme.muted).monospacedDigit()
                Text(Self.inline(t))
            }
            .padding(.leading, 4)
        case .quote(let t):
            Text(Self.inline(t))
                .foregroundStyle(Theme.muted)
                .padding(.leading, 12)
                .overlay(alignment: .leading) { Rectangle().fill(Theme.border).frame(width: 3) }
        case .paragraph(let t):
            Text(Self.inline(t)).lineSpacing(3)
        case .rule:
            Divider()
        }
    }

    static func inline(_ s: String) -> AttributedString {
        var a = (try? AttributedString(
            markdown: s,
            options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace))) ?? AttributedString(s)
        for run in a.runs where run.inlinePresentationIntent?.contains(.code) == true {
            a[run.range].font = Theme.mono
            a[run.range].backgroundColor = Theme.codeBg
        }
        return a
    }

    static func parse(_ text: String) -> [Block] {
        var blocks: [Block] = []
        var para: [String] = []
        func flush() {
            if !para.isEmpty { blocks.append(.paragraph(text: para.joined(separator: "\n"))); para = [] }
        }
        let lines = text.components(separatedBy: "\n")
        var i = 0
        while i < lines.count {
            let line = lines[i]
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix("```") {
                flush()
                let lang = String(trimmed.dropFirst(3)).trimmingCharacters(in: .whitespaces)
                var body: [String] = []
                i += 1
                while i < lines.count, !lines[i].trimmingCharacters(in: .whitespaces).hasPrefix("```") {
                    body.append(lines[i]); i += 1
                }
                blocks.append(.code(lang: lang, body: body.joined(separator: "\n")))
                i += 1
                continue
            }
            if trimmed.isEmpty {
                flush()
            } else if let m = trimmed.firstMatch(of: #/^(#{1,6})\s+(.*)$/#) {
                flush(); blocks.append(.heading(level: m.1.count, text: String(m.2)))
            } else if trimmed == "---" || trimmed == "***" {
                flush(); blocks.append(.rule)
            } else if let m = line.firstMatch(of: #/^(\s*)[-*+]\s+(.*)$/#) {
                flush(); blocks.append(.bullet(text: String(m.2), indent: m.1.count / 2))
            } else if let m = trimmed.firstMatch(of: #/^(\d+)[.)]\s+(.*)$/#) {
                flush(); blocks.append(.numbered(num: String(m.1), text: String(m.2)))
            } else if trimmed.hasPrefix(">") {
                flush(); blocks.append(.quote(text: String(trimmed.dropFirst()).trimmingCharacters(in: .whitespaces)))
            } else {
                para.append(line)
            }
            i += 1
        }
        flush()
        return blocks
    }
}

struct CodeBlockView: View {
    let lang: String
    let code: String
    @State private var copied = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(lang.isEmpty ? "code" : lang).font(.system(size: 11.5)).foregroundStyle(Theme.muted)
                Spacer()
                Button {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(code, forType: .string)
                    copied = true
                    DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { copied = false }
                } label: {
                    Label(copied ? "Copied" : "Copy", systemImage: copied ? "checkmark" : "doc.on.doc")
                        .font(.system(size: 11.5))
                }
                .buttonStyle(.plain)
                .foregroundStyle(Theme.muted)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 7)
            Divider().overlay(Theme.border)
            ScrollView(.horizontal, showsIndicators: false) {
                Text(code)
                    .font(Theme.mono)
                    .textSelection(.enabled)
                    .padding(12)
            }
        }
        .background(Theme.codeBg, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(Theme.border))
    }
}
