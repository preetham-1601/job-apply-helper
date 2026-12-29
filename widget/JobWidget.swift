// The what's-left card on the desktop. It asks `python -m jobhelper summary` every five minutes.
import SwiftUI
import AppKit

struct Row: Decodable { let company, role, link, status, date: String; let resume: Bool }
struct Group: Decodable { let count, with_resume: Int; let rows: [Row] }
struct Summary: Decodable { let error, note: String?; let drafts, today, earlier: Group? }

final class Model: ObservableObject {
    let root: URL
    @Published var summary: Summary?
    @Published var updated = ""
    @Published var loading = false
    init(root: URL) { self.root = root }

    func helper(_ args: [String]) -> Process {
        let p = Process()
        p.executableURL = root.appendingPathComponent(".venv/bin/python")
        p.arguments = ["-m", "jobhelper"] + args
        p.currentDirectoryURL = root
        return p
    }

    func refresh() {
        if loading { return }
        loading = true
        DispatchQueue.global().async {
            let p = self.helper(["summary"]), out = Pipe()
            p.standardOutput = out
            var result: Summary?
            if (try? p.run()) != nil {
                // a read that hangs must not freeze the card for good
                DispatchQueue.global().asyncAfter(deadline: .now() + 90) { if p.isRunning { p.terminate() } }
                let data = out.fileHandleForReading.readDataToEndOfFile()
                p.waitUntilExit()
                result = try? JSONDecoder().decode(Summary.self, from: data)
            }
            DispatchQueue.main.async {
                self.summary = result ?? Summary(error: "Couldn't read your list.", note: nil,
                                                 drafts: nil, today: nil, earlier: nil)
                let f = DateFormatter(); f.timeStyle = .short
                self.updated = f.string(from: Date())
                self.loading = false
            }
        }
    }
}

struct Section: View {
    let title: String
    let group: Group
    var open: (Row) -> Void
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("\(title): \(group.count)").font(.headline)
            ForEach(group.rows.indices, id: \.self) { i in
                let r = group.rows[i]
                Button { open(r) } label: {
                    VStack(alignment: .leading, spacing: 0) {
                        Text(r.company).font(.callout.weight(.medium)).lineLimit(1)
                        Text(detail(r)).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
            if group.count > group.rows.count {
                Text("and \(group.count - group.rows.count) more in your sheet").font(.caption).foregroundStyle(.secondary)
            }
        }
    }
    func detail(_ r: Row) -> String {
        let s = r.status.lowercased()
        let tag = s.hasPrefix("needs sign") ? "Needs sign-in · " : s.contains("needs you") ? "Needs you · " : ""
        return tag + r.role
    }
}

struct Card: View {
    @ObservedObject var model: Model
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("Job applications").font(.title3.weight(.semibold))
                Spacer()
                Button(model.loading ? "…" : "Refresh") { model.refresh() }
            }
            if let e = model.summary?.error { Text(e).foregroundStyle(.red) }
            if let n = model.summary?.note, !n.isEmpty { Text(n).font(.caption).foregroundStyle(.orange) }
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if let g = model.summary?.drafts, g.count > 0 {
                        Section(title: "Drafts to review", group: g) { _ in
                            try? model.helper(["show"]).run()
                        }
                    }
                    if let g = model.summary?.today { Section(title: "Left today", group: g, open: openLink) }
                    if let g = model.summary?.earlier { Section(title: "Earlier, still open", group: g, open: openLink) }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            Text(model.updated.isEmpty ? "Reading…" : "Updated \(model.updated)")
                .font(.caption2).foregroundStyle(.secondary)
        }
        .padding(14)
        .frame(width: 320, height: 520)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 18))
    }
    func openLink(_ r: Row) {
        if let u = URL(string: r.link), u.scheme == "https" || u.scheme == "http" { NSWorkspace.shared.open(u) }
    }
}

final class Delegate: NSObject, NSApplicationDelegate {
    var window: NSWindow!
    var timer: Timer?
    func applicationDidFinishLaunching(_ note: Notification) {
        let model = Model(root: URL(fileURLWithPath: CommandLine.arguments[1]))
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 320, height: 520),
                          styleMask: [.borderless], backing: .buffered, defer: false)
        window.isOpaque = false
        window.backgroundColor = .clear
        window.hasShadow = true
        window.isMovableByWindowBackground = true
        // on the desktop: above the icons, below every normal window, on every Space
        window.level = NSWindow.Level(rawValue: Int(CGWindowLevelForKey(.desktopIconWindow)) + 1)
        window.collectionBehavior = [.canJoinAllSpaces, .stationary, .ignoresCycle]
        window.contentView = NSHostingView(rootView: Card(model: model))
        if let screen = NSScreen.main?.visibleFrame {
            window.setFrameOrigin(NSPoint(x: screen.maxX - 340, y: screen.maxY - 540))
        }
        window.setFrameAutosaveName("JobWidget")
        window.orderFrontRegardless()
        model.refresh()
        timer = Timer.scheduledTimer(withTimeInterval: 300, repeats: true) { _ in model.refresh() }
    }
}

@main
struct Main {
    static func main() {
        let app = NSApplication.shared
        let delegate = Delegate()
        app.delegate = delegate
        app.setActivationPolicy(.accessory)  // no Dock icon
        app.run()
    }
}
