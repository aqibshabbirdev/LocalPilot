import SwiftUI

/// The model's plan (from todo_write), shown above the message box.
struct TodoCard: View {
    let todos: [TodoItem]
    @State private var collapsed = false

    private var done: Int { todos.filter { $0.status == "completed" }.count }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Button { withAnimation(.easeOut(duration: 0.15)) { collapsed.toggle() } } label: {
                HStack(spacing: 6) {
                    Image(systemName: "checklist").foregroundStyle(Theme.accent)
                    Text("Plan").font(.system(size: 12.5, weight: .semibold))
                    Text("\(done)/\(todos.count) done").font(.system(size: 12)).foregroundStyle(Theme.muted)
                    Spacer()
                    Image(systemName: "chevron.down")
                        .font(.system(size: 9, weight: .semibold))
                        .foregroundStyle(Theme.muted)
                        .rotationEffect(.degrees(collapsed ? -90 : 0))
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)

            if !collapsed {
                ForEach(todos) { t in
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Group {
                            switch t.status {
                            case "completed":
                                Image(systemName: "checkmark.circle.fill").foregroundStyle(Theme.success)
                            case "in_progress":
                                Image(systemName: "circle.dotted.circle").foregroundStyle(Theme.accent)
                            default:
                                Image(systemName: "circle").foregroundStyle(Theme.muted)
                            }
                        }
                        .font(.system(size: 12))
                        Text(t.content)
                            .font(.system(size: 13, weight: t.status == "in_progress" ? .medium : .regular))
                            .strikethrough(t.status == "completed", color: Theme.muted)
                            .foregroundStyle(t.status == "completed" ? Theme.muted : Theme.text)
                    }
                }
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(Theme.card, in: RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.border))
    }
}
