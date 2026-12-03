import SwiftUI

/// After an answer that changed files: "Changed 2 files · Undo".
struct UndoBar: View {
    let files: [String]
    let onUndo: () -> Void

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: "doc.badge.ellipsis").foregroundStyle(Theme.muted)
            Text("Changed \(files.count) file\(files.count == 1 ? "" : "s")")
                .font(.system(size: 12.5, weight: .medium))
            Text(files.map { ($0 as NSString).lastPathComponent }.joined(separator: ", "))
                .font(.system(size: 12))
                .foregroundStyle(Theme.muted)
                .lineLimit(1)
                .truncationMode(.tail)
            Spacer()
            Button(action: onUndo) {
                Label("Undo", systemImage: "arrow.uturn.backward")
                    .font(.system(size: 12, weight: .medium))
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .help("Put these files back to how they were before this answer")
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 7)
        .background(Theme.card, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.border))
        .help(files.joined(separator: "\n"))
    }
}
