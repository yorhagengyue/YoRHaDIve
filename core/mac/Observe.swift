// Private, session-scoped JSON lines for the Rust host. The only change this
// worker can make is a confirmed insertion into one new, empty TextEdit view.
import Foundation
import ApplicationServices
import AppKit
import Security

private typealias Reply = [String: Any]

private enum Failure: String, Error {
    case invalidRequest = "invalid_request"
    case unavailable = "app_unavailable"
    case ambiguous = "ambiguous_app"
    case denied = "app_not_allowed"
    case permission = "accessibility_required"
    case noWindow = "no_standard_window"
    case changed = "window_changed"
    case sensitive = "private_context"
    case ax = "ax_unavailable"
    case timeout = "ax_timeout"
    case badTarget = "empty_new_document_required"
    case unsupported = "insertion_not_supported"
    case declined = "declined_or_stopped"
    case uncertain = "inspect_before_retry"
    case test = "self_test_failed"

    var reply: Reply { ["ok": false, "reason": rawValue] }
}

private struct Request {
    let app: String
    let limit: Int

    init(_ data: Data) throws {
        guard data.count <= 2048,
              let obj = (try? JSONSerialization.jsonObject(with: data)) as? Reply,
              obj.keys.allSatisfy({ $0 == "app" || $0 == "limit" }),
              let name = obj["app"] as? String, (1...192).contains(name.utf8.count),
              name == name.trimmingCharacters(in: .whitespacesAndNewlines),
              name.rangeOfCharacter(from: .controlCharacters) == nil else { throw Failure.invalidRequest }
        app = name
        if let n = obj["limit"] {
            guard let number = n as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID(),
                  (1...100).contains(number.intValue), number.doubleValue == Double(number.intValue)
            else { throw Failure.invalidRequest }
            limit = number.intValue
        } else {
            limit = 100
        }
    }
}

// Restrict by the resolved app's actual bundle identifier, never by a display
// name alone. Unreviewed apps, browsers, shells, IDEs, vaults and chat are out.
private let supported: Set<String> = [
    "com.apple.calculator", "com.apple.TextEdit", "com.apple.Preview",
    "com.apple.iWork.Pages", "com.apple.iWork.Numbers", "com.apple.iWork.Keynote",
    "com.microsoft.Word", "com.microsoft.Excel", "com.microsoft.Powerpoint"
]

// Only compile requirements for fixed identifiers from the allowlist.
// Preserve the Mac App Store distribution case as well as Developer ID.
private func signingRule(_ bundle: String) throws -> SecRequirement {
    guard supported.contains(bundle) else { throw Failure.denied }
    let anchor: String
    if bundle.hasPrefix("com.microsoft.") || bundle.hasPrefix("com.apple.iWork.") {
        let team = bundle.hasPrefix("com.microsoft.") ? "UBF8T346G9" : "K36BKF7T3D"
        anchor = #"anchor apple generic and (certificate leaf[field.1.2.840.113635.100.6.1.9] exists or (certificate 1[field.1.2.840.113635.100.6.2.6] exists and certificate leaf[field.1.2.840.113635.100.6.1.13] exists and certificate leaf[subject.OU] = "\#(team)"))"#
    } else {
        anchor = "anchor apple"
    }
    let expression = #"identifier "\#(bundle)" and (\#(anchor))"#
    var requirement: SecRequirement?
    guard SecRequirementCreateWithString(expression as CFString, [], &requirement) == errSecSuccess,
          let rule = requirement else { throw Failure.denied }
    return rule
}

private func identify(_ app: NSRunningApplication) throws {
    let rule = try signingRule(app.bundleIdentifier ?? "")
    let attrs = [kSecGuestAttributePid as String: NSNumber(value: app.processIdentifier)]
    var guest: SecCode?
    guard SecCodeCopyGuestWithAttributes(nil, attrs as CFDictionary, [], &guest) == errSecSuccess,
          let code = guest, SecCodeCheckValidity(code, [], rule) == errSecSuccess else { throw Failure.denied }
}

private struct Candidate {
    let name: String
    let bundle: String
}

private func choose(_ wanted: String, _ apps: [Candidate]) throws -> Int {
    let matches = apps.indices.filter { apps[$0].name == wanted || apps[$0].bundle == wanted }
    guard let only = matches.first else { throw Failure.unavailable }
    guard matches.count == 1 else { throw Failure.ambiguous }
    guard supported.contains(apps[only].bundle) else { throw Failure.denied }
    return only
}

private let containers: Set<String> = [
    "AXGroup", "AXToolbar", "AXSplitGroup", "AXRadioGroup", "AXTabGroup", "AXScrollArea"
]
private let controls: Set<String> = [
    "AXButton", "AXMenuButton", "AXCheckBox", "AXRadioButton", "AXSwitch",
    "AXPopUpButton", "AXDisclosureTriangle", "AXIncrementor", "AXSlider"
]
private let buttonLabels = [
    "AXCloseButton": "Close", "AXMinimizeButton": "Minimize",
    "AXZoomButton": "Zoom", "AXFullScreenButton": "Full Screen"
]
// Labels often contain private file names or user text. Only emit known words.
private let labels: Set<String> = [
    "OK", "Cancel", "Close", "Done", "Delete", "Save", "Save As", "Open", "New", "Print",
    "Back", "Forward", "Undo", "Redo", "Copy", "Cut", "Paste", "Find", "Search", "Replace",
    "Share", "Insert", "Format", "View", "Edit", "Bold", "Italic", "Underline", "Zoom",
    "Zoom In", "Zoom Out", "Help", "Settings", "Add", "Remove", "Next", "Previous",
    "确定", "取消", "关闭", "完成", "删除", "保存", "另存为", "打开", "新建", "打印",
    "返回", "前进", "撤销", "重做", "拷贝", "复制", "剪切", "粘贴", "查找", "搜索", "替换",
    "共享", "分享", "插入", "格式", "显示", "编辑", "粗体", "斜体", "下划线", "缩放",
    "放大", "缩小", "帮助", "设置", "添加", "移除", "下一项", "上一项",
    "0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "=", "+", "-", "−",
    "÷", "×", "%", "AC", "C", ".", "±"
]

private protocol Tree {
    associatedtype Node
    func roles(_ node: Node) throws -> (String, String)
    func title(_ node: Node) throws -> String?
    func children(_ node: Node, upTo: Int) throws -> ([Node], Bool)
}

// Traverse from exactly one already-validated window. Bound work separately
// from output size. A skipped private role never has its title or children read.
private func project<T: Tree>(_ tree: T, root: T.Node, limit: Int) throws -> (String, Bool) {
    let maxNodes = 384
    var (queue, complete) = try tree.children(root, upTo: maxNodes)
    var lines: [String] = []
    var i = 0
    while i < queue.count {
        let node = queue[i]
        i += 1
        let (role, sub) = try tree.roles(node)
        if ["AXWebArea", "AXSheet", "AXDialog", "AXSecureTextField"].contains(role)
            || ["AXSecureTextField", "AXDialog", "AXSystemDialog"].contains(sub) {
            throw Failure.sensitive
        }
        if containers.contains(role) {
            let (items, all) = try tree.children(node, upTo: maxNodes - queue.count)
            queue += items
            complete = complete && all
        } else if controls.contains(role) {
            if lines.count >= limit { complete = false; break }
            var line = role
            if let label = buttonLabels[sub] {
                line += " " + label
            } else if sub.isEmpty, let title = try tree.title(node),
                      title.utf8.count <= 48, labels.contains(title) {
                line += " " + title
            }
            lines.append(line)
        }
    }
    return (lines.isEmpty ? "AXWindow (no eligible controls)" : lines.joined(separator: "\n"), complete)
}

private func checked(_ status: AXError) throws {
    if status == .apiDisabled { throw Failure.permission }
    if status == .cannotComplete { throw Failure.timeout }
    if status != .success { throw Failure.ax }
}

private func asElement(_ value: CFTypeRef?) throws -> AXUIElement {
    guard let value = value, CFGetTypeID(value) == AXUIElementGetTypeID() else { throw Failure.ax }
    return value as! AXUIElement
}

private struct AXTree: Tree {
    let pid: pid_t
    let deadline = ProcessInfo.processInfo.systemUptime + 2

    func check(_ element: AXUIElement) throws {
        guard ProcessInfo.processInfo.systemUptime < deadline else { throw Failure.timeout }
        try checked(AXUIElementSetMessagingTimeout(element, 0.25))
        var owner: pid_t = 0
        try checked(AXUIElementGetPid(element, &owner))
        guard owner == pid else { throw Failure.changed }
    }

    func read(_ node: AXUIElement, _ key: String) throws -> CFTypeRef? {
        var value: CFTypeRef?
        let status = AXUIElementCopyAttributeValue(node, key as CFString, &value)
        if status == .noValue || status == .attributeUnsupported { return nil }
        try checked(status)
        return value
    }

    func window(_ app: AXUIElement) throws -> AXUIElement {
        try check(app)
        guard let focused = try read(app, "AXFocusedWindow") else { throw Failure.noWindow }
        let win = try asElement(focused)
        let (role, sub) = try roles(win)
        guard role == "AXWindow", sub == "AXStandardWindow",
              (try read(win, "AXMinimized") as? Bool) == false,
              (try read(win, "AXModal") as? Bool) != true else { throw Failure.noWindow }
        return win
    }

    func roles(_ node: AXUIElement) throws -> (String, String) {
        try check(node)
        guard let role = try read(node, "AXRole") as? String else { throw Failure.ax }
        let subrole = try read(node, "AXSubrole") as? String
        return (role, subrole ?? "")
    }

    func title(_ node: AXUIElement) throws -> String? {
        try read(node, "AXTitle") as? String
    }

    func children(_ node: AXUIElement, upTo: Int) throws -> ([AXUIElement], Bool) {
        var count: CFIndex = 0
        let status = AXUIElementGetAttributeValueCount(node, "AXChildren" as CFString, &count)
        if status == .noValue || status == .attributeUnsupported { return ([], true) }
        try checked(status)
        guard count > 0 && upTo > 0 else { return ([], count == 0) }
        var raw: CFArray?
        try checked(AXUIElementCopyAttributeValues(node, "AXChildren" as CFString, 0, min(count, upTo), &raw))
        guard let raw = raw, CFArrayGetCount(raw) <= upTo else { throw Failure.ax }
        var items: [AXUIElement] = []
        for i in 0..<CFArrayGetCount(raw) {
            guard let pointer = CFArrayGetValueAtIndex(raw, i) else { throw Failure.ax }
            let object = Unmanaged<CFTypeRef>.fromOpaque(pointer).takeUnretainedValue()
            items.append(try asElement(object))
        }
        return (items, items.count == count)
    }
}

// Random tokens encode no PID, bundle name, title or document information.
// They expire on worker exit or eviction and cannot be used for actions.
private struct Tokens<Key: Equatable> {
    private var recent: [(Key, String)] = []

    mutating func token(_ key: Key) -> String {
        let id: String
        if let index = recent.firstIndex(where: { $0.0 == key }) {
            id = recent.remove(at: index).1
        } else {
            id = UUID().uuidString
        }
        recent.append((key, id))
        if recent.count > 8 { recent.removeFirst() }
        return id
    }
}

private struct WindowKey: Equatable {
    let app: NSRunningApplication
    let window: AXUIElement

    static func == (a: Self, b: Self) -> Bool {
        a.app.isEqual(b.app) && CFEqual(a.window, b.window)
    }
}

private final class Session {
    private var ids = Tokens<WindowKey>()

    func inspect(_ request: Request) throws -> Reply {
        guard AXIsProcessTrusted() else { throw Failure.permission }
        // NSWorkspace refreshes its process list on the main run loop.
        RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.001))
        let apps = NSWorkspace.shared.runningApplications.filter { !$0.isTerminated }
        let candidates = apps.map { Candidate(name: $0.localizedName ?? "", bundle: $0.bundleIdentifier ?? "") }
        let app = apps[try choose(request.app, candidates)]
        guard app.activationPolicy == .regular, !app.isHidden, app.processIdentifier > 0,
              app.processIdentifier != getpid() else { throw Failure.unavailable }
        try identify(app)
        let tree = AXTree(pid: app.processIdentifier)
        let handle = AXUIElementCreateApplication(tree.pid)
        let window = try tree.window(handle)
        let (text, complete) = try project(tree, root: window, limit: request.limit)
        guard AXIsProcessTrusted(), !app.isTerminated, !app.isHidden,
              CFEqual(window, try tree.window(handle)) else { throw Failure.changed }
        return ["ok": true, "text": text, "complete": complete,
                "identity": ids.token(WindowKey(app: app, window: window))]
    }

    func reply(_ data: Data) -> Reply {
        if let obj = (try? JSONSerialization.jsonObject(with: data)) as? Reply, obj["op"] != nil {
            return writeReply(obj)
        }
        do { return try inspect(Request(data)) }
        catch let error as Failure { return error.reply }
        catch { return Failure.ax.reply }
    }
}


private struct Draft {
    let title: String
    let text: String

    init(_ obj: Reply) throws {
        func plain(_ s: String, limit: Int, lines: Bool) -> Bool {
            !s.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
            s.unicodeScalars.count <= limit && s.unicodeScalars.allSatisfy { ch in
                if lines && ch == "\n" { return true }
                switch ch.properties.generalCategory {
                case .control, .format, .lineSeparator, .paragraphSeparator, .surrogate: return false
                default: return true
                }
            }
        }
        guard obj.count == 5, obj["op"] as? String == "write_text",
              obj["app"] as? String == "com.apple.TextEdit",
              let mode = obj["mode"] as? String, ["preview", "apply"].contains(mode),
              let name = obj["title"] as? String, plain(name, limit: 128, lines: false),
              let content = obj["text"] as? String, plain(content, limit: 2048, lines: true),
              content.utf8.count <= 8192 else { throw Failure.invalidRequest }
        title = name
        text = content
    }

    func result(_ verified: Bool) -> Reply {
        ["ok": true, "verified": verified, "status": verified ? "verified" : "ready",
         "characters": text.unicodeScalars.count]
    }
}

private func writeFailure(_ reason: Failure) -> Reply {
    ["ok": false, "verified": false, "status": reason == .uncertain ? "uncertain" : "not_run",
     "reason": reason.rawValue]
}

private protocol Insertion {
    associatedtype Target: Equatable
    func empty(_ title: String) throws -> Target
    func insert(_ target: Target, _ text: String) throws
    func matches(_ target: Target, _ text: String) throws -> Bool
}

private func write<E: Insertion>(_ editor: E, _ draft: Draft, consent: (Draft) -> Bool) -> Reply {
    var attempted = false
    do {
        let target = try editor.empty(draft.title)
        guard consent(draft) else { return writeFailure(.declined) }
        guard try editor.empty(draft.title) == target else { return writeFailure(.changed) }
        attempted = true
        try editor.insert(target, draft.text)
        guard try editor.matches(target, draft.text) else { return writeFailure(.uncertain) }
        return draft.result(true)
    } catch {
        return writeFailure(attempted ? .uncertain : (error as? Failure ?? .ax))
    }
}

private struct Destination: Equatable {
    let key: WindowKey
    let body: AXUIElement
    static func == (a: Self, b: Self) -> Bool {
        a.key == b.key && CFEqual(a.body, b.body)
    }
}

private struct TextEditInsertion: Insertion {
    let baseline: [Data?]

    // The Rust host performs the access decision for this client. Bind that
    // decision to the policy files for the lifetime of the confirmation.
    static func policy() throws -> [Data?] {
        guard let home = ProcessInfo.processInfo.environment["HOME"], home.hasPrefix("/") else {
            throw Failure.declined
        }
        let dir = URL(fileURLWithPath: home).appendingPathComponent("Library/Application Support/spacedive")
        return try ["access.json", "agents.json"].map { name -> Data? in
            let path = dir.appendingPathComponent(name).path
            let fd = open(path, O_RDONLY | O_NONBLOCK | O_NOFOLLOW | O_CLOEXEC)
            if fd < 0 && errno == ENOENT { return nil }
            guard fd >= 0 else { throw Failure.declined }
            defer { close(fd) }
            var info = stat()
            guard fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFREG,
                  (0...65536).contains(info.st_size) else { throw Failure.declined }
            let file = FileHandle(fileDescriptor: fd, closeOnDealloc: false)
            let bytes = try file.read(upToCount: 65537) ?? Data()
            guard bytes.count == info.st_size else { throw Failure.declined }
            return bytes
        }
    }

    // Bundle IDs alone are not proof of origin. Resolve and authenticate the
    // actual live process. Do this anew on both sides of local authorization.
    private func application() throws -> NSRunningApplication {
        guard AXIsProcessTrusted() else { throw Failure.permission }
        RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.001))
        let apps = NSRunningApplication.runningApplications(withBundleIdentifier: "com.apple.TextEdit")
            .filter { !$0.isTerminated }
        guard let app = apps.first else { throw Failure.unavailable }
        guard apps.count == 1 else { throw Failure.ambiguous }
        guard app.activationPolicy == .regular, !app.isHidden, app.processIdentifier > 0,
              app.bundleURL?.standardizedFileURL.path == "/System/Applications/TextEdit.app"
        else { throw Failure.denied }
        try identify(app)
        return app
    }

    private func locate(_ title: String?) throws -> (Destination, AXTree) {
        let app = try application()
        let tree = AXTree(pid: app.processIdentifier)
        let root = AXUIElementCreateApplication(tree.pid)
        let win = try tree.window(root)
        var count: CFIndex = 0
        try checked(AXUIElementGetAttributeValueCount(root, "AXWindows" as CFString, &count))
        guard count == 1, try tree.read(win, "AXDocument") == nil else { throw Failure.badTarget }
        if let wanted = title {
            guard let shown = try tree.title(win), shown.utf8.elementsEqual(wanted.utf8),
                  (try tree.read(win, "AXEdited") as? Bool) != true else { throw Failure.badTarget }
        }
        var pending = [win]
        var index = 0
        var body: AXUIElement?
        while index < pending.count {
            let node = pending[index]
            index += 1
            let (items, all) = try tree.children(node, upTo: 128 - pending.count)
            guard all else { throw Failure.badTarget }
            for item in items {
                let (role, sub) = try tree.roles(item)
                if ["AXSecureTextField", "AXDialog", "AXSystemDialog"].contains(sub) { throw Failure.sensitive }
                switch role {
                case "AXGroup", "AXScrollArea", "AXSplitGroup":
                    pending.append(item)
                case "AXTextArea":
                    guard sub.isEmpty, body == nil, try tree.read(item, "AXEnabled") as? Bool == true,
                          CFEqual(try asElement(tree.read(item, "AXWindow")), win) else { throw Failure.badTarget }
                    body = item
                case "AXButton", "AXStaticText", "AXToolbar", "AXScrollBar", "AXGrowArea", "AXImage":
                    break // No title, value, action or child read for these nodes.
                default:
                    // Includes tab groups, sheets, secure fields and web areas.
                    throw Failure.sensitive
                }
            }
        }
        guard let node = body, !app.isTerminated, !app.isHidden,
              CFEqual(win, try tree.window(root)) else { throw Failure.changed }
        return (Destination(key: WindowKey(app: app, window: win), body: node), tree)
    }

    func empty(_ title: String) throws -> Destination {
        let (dest, tree) = try locate(title)
        let node = dest.body
        var settable = DarwinBoolean(false)
        try checked(AXUIElementIsAttributeSettable(node, "AXSelectedText" as CFString, &settable))
        guard settable.boolValue else { throw Failure.unsupported }
        var range = CFRange(location: -1, length: -1)
        guard try tree.read(node, "AXNumberOfCharacters") as? Int == 0,
              let raw = try tree.read(node, "AXSelectedTextRange"), CFGetTypeID(raw) == AXValueGetTypeID(),
              AXValueGetValue(raw as! AXValue, .cfRange, &range), range.location == 0, range.length == 0,
              try tree.read(node, "AXValue") as? String == "" else { throw Failure.badTarget }
        return dest
    }

    func insert(_ target: Destination, _ text: String) throws {
        // Insert at the checked empty selection. Never set AXValue, use the
        // clipboard, post keystrokes, run a script, press Return, or save.
        guard AXIsProcessTrusted(), !target.key.app.isTerminated,
              !target.key.app.isHidden, try Self.policy() == baseline else { throw Failure.changed }
        try checked(AXUIElementSetAttributeValue(target.body, "AXSelectedText" as CFString, text as CFString))
    }

    func matches(_ target: Destination, _ text: String) throws -> Bool {
        let (dest, tree) = try locate(nil)
        guard dest == target, try tree.read(dest.body, "AXNumberOfCharacters") as? Int == text.utf16.count,
              let observed = try tree.read(dest.body, "AXValue") as? String,
              AXIsProcessTrusted(), !target.key.app.isTerminated else { return false }
        return text.utf8.elementsEqual(observed.utf8)
    }
}

private func confirmInsertion(_ draft: Draft) -> Bool {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let alert = NSAlert()
    alert.messageText = "允许向「文本编辑」中的新文档插入文字吗？"
    alert.informativeText = "目标 \(draft.title)\n仅下方的 \(draft.text.unicodeScalars.count) 个字符。不会发送或保存。60 秒后自动拒绝。"
    let box = NSScrollView(frame: NSRect(x: 0, y: 0, width: 430, height: 180))
    box.hasVerticalScroller = true
    let view = NSTextView(frame: box.bounds)
    view.isEditable = false
    view.isRichText = false
    view.isSelectable = true
    view.font = .systemFont(ofSize: 14)
    view.string = draft.text
    view.isVerticallyResizable = true
    view.autoresizingMask = [.width]
    view.textContainer?.widthTracksTextView = true
    view.textContainerInset = NSSize(width: 8, height: 6)
    box.documentView = view
    alert.accessoryView = box
    alert.addButton(withTitle: "拒绝").keyEquivalent = "\r"
    alert.addButton(withTitle: "允许一次").keyEquivalent = ""
    let timer = Timer(timeInterval: 60, repeats: false) { _ in NSApplication.shared.abortModal() }
    RunLoop.main.add(timer, forMode: .modalPanel)
    defer { timer.invalidate() }
    alert.window.level = .floating
    return alert.runModal() == .alertSecondButtonReturn
}

private func writeReply(_ obj: Reply) -> Reply {
    guard let draft = try? Draft(obj) else { return writeFailure(.invalidRequest) }
    if obj["mode"] as? String == "preview" { return draft.result(false) }
    guard AXIsProcessTrusted() else { return writeFailure(.permission) }
    guard let snapshot = try? TextEditInsertion.policy() else { return writeFailure(.declined) }
    // One approval dialog and insertion at a time per installed worker. A
    // read-only advisory lock never creates a file or touches the document.
    guard let own = Bundle.main.executableURL else { return writeFailure(.declined) }
    let fd = open(own.path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC)
    guard fd >= 0 else { return writeFailure(.declined) }
    defer { close(fd) }
    guard flock(fd, LOCK_EX | LOCK_NB) == 0 else { return writeFailure(.declined) }
    let target = TextEditInsertion(baseline: snapshot)
    return write(target, draft) { request in
        confirmInsertion(request) && (try? TextEditInsertion.policy()) == snapshot
    }
}

private final class SampleInsertion: Insertion {
    var target = 1
    var value = ""
    var calls = 0
    var faulty = false
    func empty(_ title: String) throws -> Int {
        guard title == "Untitled", value.isEmpty else { throw Failure.badTarget }
        return target
    }
    func insert(_ target: Int, _ text: String) throws {
        calls += 1
        value = text
        if faulty { throw Failure.timeout }
    }
    func matches(_ target: Int, _ text: String) throws -> Bool { target == self.target && value == text }
}

private func testWriting() throws -> Int {
    var checks = 0
    func expect(_ value: Bool) throws {
        guard value else { throw Failure.test }
        checks += 1
    }
    let data: Reply = ["op": "write_text", "app": "com.apple.TextEdit", "mode": "apply",
                       "title": "Untitled", "text": "One\n另一个"]
    let draft = try Draft(data)
    for change: Reply in [["yes": true], ["app": "com.apple.Terminal"], ["app": "TextEdit"], ["title": ""],
                          ["text": "\u{202e}danger"], ["text": " "], ["mode": "force"], ["op": "send"],
                          ["text": String(repeating: "A", count: 2049)], ["title": "x\ny"]] {
        try expect((try? Draft(data.merging(change) { _, new in new })) == nil)
    }
    let editor = SampleInsertion()
    try expect(write(editor, draft, consent: { _ in false })["status"] as? String == "not_run")
    try expect(write(editor, draft, consent: { _ in editor.target = 2; return true })["reason"] as? String == "window_changed")
    try expect(write(editor, draft, consent: { _ in editor.value = "user"; return true })["status"] as? String == "not_run")
    try expect(editor.calls == 0 && editor.value == "user")
    editor.value = ""
    try expect(write(editor, draft, consent: { _ in true })["verified"] as? Bool == true)
    try expect(editor.calls == 1 && editor.value == draft.text)
    try expect(write(editor, draft, consent: { _ in true })["status"] as? String == "not_run")
    editor.value = ""
    editor.faulty = true
    try expect(write(editor, draft, consent: { _ in true })["status"] as? String == "uncertain")
    try expect(editor.calls == 2 && editor.value == draft.text)
    return checks
}

// A real Cocoa text view owned by this test process. No external AX calls,
// ordering, other app's windows, clipboard contents, desktop or documents.
private final class LocalEditor: Insertion {
    let view = NSTextView(frame: NSRect(x: 0, y: 0, width: 320, height: 140))
    let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 320, height: 140),
                          styleMask: [.titled], backing: .buffered, defer: true)
    init() {
        window.title = "Spacedive isolated draft"
        window.isReleasedWhenClosed = false
        window.isRestorable = false
        view.isRichText = false
        view.isAutomaticSpellingCorrectionEnabled = false
        view.isAutomaticTextReplacementEnabled = false
        window.contentView = view
    }
    func empty(_ title: String) throws -> ObjectIdentifier {
        guard !window.isVisible, title == window.title, view.string.isEmpty,
              view.selectedRange().length == 0 else { throw Failure.badTarget }
        return ObjectIdentifier(view)
    }
    func insert(_ target: ObjectIdentifier, _ text: String) throws {
        guard !window.isVisible, target == ObjectIdentifier(view) else { throw Failure.changed }
        view.setAccessibilitySelectedText(text)
    }
    func matches(_ target: ObjectIdentifier, _ text: String) throws -> Bool {
        !window.isVisible && target == ObjectIdentifier(view) && view.string == text
    }
}

private func testWindow() throws -> Reply {
    NSApplication.shared.setActivationPolicy(.prohibited)
    let local = LocalEditor()
    defer { local.window.close() }
    let draft = try Draft(["op":"write_text", "app":"com.apple.TextEdit", "mode":"apply",
                           "title":local.window.title, "text":"Spacedive\n自有离线窗口 123"])
    let deny = write(local, draft) { _ in false }
    guard deny["status"] as? String == "not_run", local.view.string.isEmpty else { throw Failure.test }
    let allow = write(local, draft) { _ in true }
    guard allow["verified"] as? Bool == true else { throw Failure.test }
    let retry = write(local, draft) { _ in true }
    guard retry["status"] as? String == "not_run", local.view.string == draft.text, !local.window.isVisible
    else { throw Failure.test }
    return ["ok":true, "own_hidden_nswindow":true, "external_ax":false, "checks":3]
}

private struct Sample: Tree {
    let roles: [String]
    let names: [Int: String]

    func roles(_ i: Int) -> (String, String) { (roles[i], "") }
    func title(_ i: Int) throws -> String? {
        guard let name = names[i] else { throw Failure.test }
        return name
    }
    func children(_ i: Int, upTo: Int) throws -> ([Int], Bool) {
        if i != -1 { throw Failure.test }
        return (Array(roles.indices.prefix(upTo)), roles.count <= upTo)
    }
}

private func selfTest() throws -> Reply {
    var checks = 0
    func expect(_ condition: Bool) throws {
        if !condition { throw Failure.test }
        checks += 1
    }
    let valid = try Request(Data(#"{"app":"TextEdit","limit":42}"#.utf8))
    try expect(valid.app == "TextEdit" && valid.limit == 42)
    for input in ["", "{}", #"{"app":" "}"#, #"{"app":"X","limit":true}"#,
                  #"{"app":"X","limit":0}"#, #"{"app":"X","limit":101}"#,
                  #"{"app":"X","action":"press"}"#] {
        try expect((try? Request(Data(input.utf8))) == nil)
    }
    let a = Candidate(name: "TextEdit", bundle: "com.apple.TextEdit")
    for bundle in supported { try expect((try? signingRule(bundle)) != nil) }
    try expect((try? signingRule("com.apple.Terminal")) == nil)
    try expect(try choose(a.bundle, [a]) == 0)
    try expect((try? choose("Text", [a])) == nil)
    try expect((try? choose("TextEdit", [a, a])) == nil)
    for bundle in ["com.apple.Safari", "com.apple.Terminal", "com.apple.Passwords", "com.openai.codex", ""] {
        try expect((try? choose("TextEdit", [Candidate(name: "TextEdit", bundle: bundle)])) == nil)
    }
    let sample = Sample(roles: ["AXButton", "AXTextField", "AXTextArea", "AXStaticText", "AXButton"],
                        names: [0: "Save", 4: "private-file.txt"])
    let full = try project(sample, root: -1, limit: 2)
    try expect(full.0 == "AXButton Save\nAXButton" && full.1)
    let short = try project(sample, root: -1, limit: 1)
    try expect(short.0 == "AXButton Save" && !short.1)
    for role in ["AXWebArea", "AXSecureTextField", "AXSheet"] {
        let sensitive = Sample(roles: [role], names: [:])
        do {
            _ = try project(sensitive, root: -1, limit: 10)
            throw Failure.test
        } catch Failure.sensitive { checks += 1 }
    }
    var ids = Tokens<Int>()
    let first = ids.token(1)
    try expect(first != ids.token(2))
    try expect(first == ids.token(1))
    return ["ok": true, "checks": checks + (try testWriting())]
}

private func emit(_ reply: Reply) {
    var data = (try? JSONSerialization.data(withJSONObject: reply, options: [.sortedKeys]))
        ?? Data(#"{"ok":false,"reason":"ax_unavailable"}"#.utf8)
    data.append(10)
    FileHandle.standardOutput.write(data)
}

private func serve() {
    let session = Session()
    var line = Data()
    var over = false
    func send() {
        autoreleasepool { emit(over ? Failure.invalidRequest.reply : session.reply(line)) }
        line.removeAll(keepingCapacity: true)
        over = false
    }
    while true {
        let bytes = FileHandle.standardInput.availableData
        if bytes.isEmpty { break }
        for byte in bytes {
            if byte == 10 { send() }
            else if line.count < 32768 { line.append(byte) }
            else { over = true }
        }
    }
    if over || !line.isEmpty { send() }
}

switch Array(CommandLine.arguments.dropFirst()) {
case ["--check"]:
    emit(["ok": true, "platform": "macos", "backend": "ax", "supported": true,
          "accessibility": AXIsProcessTrusted(), "read_only": false, "max_limit": 100,
          "write_text": "confirmed_new_empty_textedit_only",
          "bundles": supported.sorted()])
case ["--self-test"]:
    do { emit(try selfTest()) }
    catch { emit(Failure.test.reply); exit(1) }
case ["--self-test-window"]:
    do { emit(try testWindow()) }
    catch { emit(Failure.test.reply); exit(1) }
case []:
    serve()
default:
    emit(Failure.invalidRequest.reply)
    exit(2)
}
