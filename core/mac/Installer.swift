import AppKit
import Foundation

private typealias ResultMap = [String: Any]
private let appName = "Spacedive"
#if SPACEDIVE_LAYOUT_TEST
private let zh = CommandLine.arguments.last == "zh"
#else
private let zh = Locale.preferredLanguages.first?.hasPrefix("zh") ?? false
#endif
private func tr(_ chinese: String, _ english: String) -> String { zh ? chinese : english }
private let clients = [("codex","Codex"),("claude","Claude Code"),("claude-desktop","Claude Desktop"),("cursor","Cursor")]

private func runLinks(_ arguments: [String]) -> ResultMap {
    // A fixed, bundled executable and argv, never a shell or a command from a
    // client config. An ordinary GUI launch only performs the status check.
    let child = Process()
    let output = Pipe()
    child.executableURL = Bundle.main.bundleURL.appendingPathComponent("Contents/MacOS/spacedive-links")
    child.arguments = arguments
    child.standardOutput = output
    child.standardError = FileHandle.nullDevice
    child.standardInput = FileHandle.nullDevice
    let failed: ResultMap = ["ok": false, "reason": "installer_unavailable"]
    do { try child.run() } catch { return failed }
    let data = output.fileHandleForReading.readDataToEndOfFile()
    child.waitUntilExit()
    guard let reply = (try? JSONSerialization.jsonObject(with: data)) as? ResultMap else { return failed }
    return reply
}

private func describe(_ tag: String) -> String {
    switch tag {
    case "available": return tr("已检测到", "Detected")
    case "not_detected": return tr("未检测到", "Not found")
    case "managed": return tr("已配置", "Configured")
    case "missing_bundle": return tr("需要修复应用", "App missing or changed")
    case "name_conflict", "project_conflict", "skill_conflict":
        return tr("已有同名配置，已保留", "Existing entry left intact")
    case "skill_changed", "managed_entry_changed", "file_changed", "profile_changed":
        return tr("配置有变动，请核对后再试", "Settings changed. Review them first.")
    case "app_conflict", "different_version", "app_changed":
        return tr("已保留现有应用。请先用原来的版本断开和卸载。", "Existing app kept. Disconnect and uninstall with its original version first.")
    case "linked_path", "invalid_file", "invalid_path":
        return tr("路径为链接或文件不受支持", "Linked path or unsupported file")
    case "invalid_toml", "invalid_json", "duplicate_key", "invalid_mcp_group":
        return tr("配置格式异常，未覆盖", "Check the existing settings file")
    case "core_not_ready", "bad_handshake", "core_timeout":
        return tr("本地服务未通过检查，请重新获取完整安装包。", "The bundled service did not pass its check.")
    case "installer_busy": return tr("已有安装操作在运行。", "An installation is already in progress.")
    default: return tr("操作停止，错误码 ", "Stopped with code ") + tag
    }
}

private func label(_ text: String, _ size: CGFloat = 13, weight: NSFont.Weight = .regular,
                   color: NSColor = .labelColor) -> NSTextField {
    let field = NSTextField(wrappingLabelWithString: text)
    field.font = .systemFont(ofSize: size, weight: weight)
    field.textColor = color
    field.isSelectable = false
    return field
}

private final class Installer: NSObject, NSApplicationDelegate, NSWindowDelegate {
    private var window: NSWindow!
    private let route = NSPopUpButton()
    private let state = label("", 13, weight: .medium, color: .secondaryLabelColor)
    private let feedback = label("", 13, color: .secondaryLabelColor)
    private var checks: [String:NSButton] = [:]
    private var statuses: [String:NSTextField] = [:]
    private var controls: [NSControl] = []
    private var owned = Set<String>()
    private var adaptiveOnly = Set<String>()
    private var busy = false
    private var ready = false
    private var installed = false
    private let install = NSButton()
    private let remove = NSButton()
    private let disconnect = NSButton()

    func applicationDidFinishLaunching(_ notice: Notification) {
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 618, height: 536),
                         styleMask: [.titled,.closable,.miniaturizable], backing: .buffered, defer: false)
        window = w
        w.title = tr("Spacedive · 接入 AI 助手", "Spacedive · Connect agents")
        w.delegate = self
        w.isReleasedWhenClosed = false
        let content = w.contentView!
        #if SPACEDIVE_LAYOUT_TEST
        let plate = NSBox(frame: content.bounds)
        plate.boxType = .custom
        plate.fillColor = .windowBackgroundColor
        plate.borderWidth = 0
        content.addSubview(plate)
        #endif
        func place(_ view: NSView, _ x: CGFloat, _ y: CGFloat, _ width: CGFloat, _ height: CGFloat) {
            view.frame = NSRect(x: x, y: 536-y-height, width: width, height: height)
            content.addSubview(view)
        }
        let icon = NSImageView(image: NSApp.applicationIconImage)
        icon.imageScaling = .scaleProportionallyUpOrDown
        place(icon, 25, 18, 66, 66)
        place(label(appName, 25, weight: .semibold), 102, 25, 247, 34)
        place(state, 103, 59, 435, 22)
        place(label("2.3.0   /   Apple Silicon", 12, color: .secondaryLabelColor), 441, 35, 156, 24)
        place(label(tr("选择接入的助手", "Choose your agents"), 14, weight: .semibold), 32, 105, 250, 22)
        let background = NSBox()
        background.titlePosition = .noTitle
        background.boxType = .custom
        background.cornerRadius = 10
        background.borderColor = .separatorColor
        background.fillColor = .controlBackgroundColor
        place(background, 30, 133, 558, 150)
        for (i,pair) in clients.enumerated() {
            let (id,name) = pair
            let y = CGFloat(140 + 35*i)
            let checkbox = NSButton(checkboxWithTitle: name, target: self, action: #selector(changed))
            place(checkbox, 45, y, 207, 30)
            let status = label("", 12, color: .secondaryLabelColor)
            status.alignment = .right
            place(status, 259, y + 6, 309, 22)
            checks[id] = checkbox
            statuses[id] = status
        }
        place(label(tr("工具选择", "Tool preference"), 13, weight: .medium), 32, 299, 143, 25)
        route.addItems(withTitles: [tr("优先使用 Spacedive", "Prefer Spacedive"),tr("让助手自行选择", "Let the agent decide")])
        route.target = self
        route.action = #selector(routingChanged)
        place(route, 166, 294, 219, 32)
        let scope = tr("应用将安装到 ~/Applications/Spacedive.app。接入会修改所选助手的个人 MCP 配置。优先模式还会为支持的助手添加个人技能。窗口信息可能发给模型，文本写入每次都要在本机确认。",
                       "Installs in ~/Applications/Spacedive.app and updates personal MCP settings. Prefer mode also adds a skill where supported. Window information can reach your model. Each text insertion requires local approval.")
        place(label(scope, 12, color: .secondaryLabelColor), 32, 337, 550, 64)
        place(feedback, 32, 409, 550, 57)
        func button(_ b: NSButton, _ text: String, _ selector: Selector, _ x: CGFloat, _ width: CGFloat) {
            b.bezelStyle = .rounded
            b.title = text
            b.target = self
            b.action = selector
            controls.append(b)
            place(b, x, 476, width, 38)
        }
        button(remove, tr("卸载","Uninstall"), #selector(uninstall), 30, 98)
        button(NSButton(), tr("复查","Check"), #selector(recheck), 215, 79)
        button(disconnect, tr("断开","Disconnect"), #selector(unlink), 306, 106)
        button(install, tr("安装并接入","Install & connect"), #selector(link), 424, 164)
        install.bezelColor = .controlAccentColor
        #if SPACEDIVE_LAYOUT_TEST
        // Only in a separate, unbundled test executable. Render our own
        // offscreen AppKit view, without querying any host or other app.
        installed = CommandLine.arguments.contains("--configured")
        state.stringValue = installed ? tr("已安装到当前用户","Installed for this user") :
                                        tr("本地桌面工具","Local desktop tools")
        feedback.stringValue = tr("只接入你信任的助手。工具选择和客户端权限由各助手决定。",
                                  "Connect only trusted agents. The client controls permissions and tool choice.")
        let sample = installed ? ["managed", "name_conflict", "available", "not_detected"] :
                                 ["available", "available", "available", "available"]
        for ((id,_), status) in zip(clients, sample) {
            statuses[id]?.stringValue = describe(status)
            checks[id]?.state = !installed || status == "managed" ? .on : .off
            checks[id]?.isEnabled = status == "managed" || status == "available"
        }
        if installed { owned = ["codex"] }
        ready = true
        remove.isEnabled = installed
        changed()
        guard selected.count == (installed ? 1 : 4), disconnect.isEnabled == installed else { exit(2) }
        content.layoutSubtreeIfNeeded()
        guard !w.isVisible, let bitmap = content.bitmapImageRepForCachingDisplay(in: content.bounds) else { exit(2) }
        content.cacheDisplay(in: content.bounds, to: bitmap)
        guard !w.isVisible, let bytes = bitmap.representation(using: .png, properties: [:]) else { exit(2) }
        FileHandle.standardOutput.write(bytes)
        #else
        w.center()
        w.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        refresh()
        #endif
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func windowShouldClose(_ sender: NSWindow) -> Bool { !busy }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        busy ? .terminateCancel : .terminateNow
    }

    private var selected: [String] {
        clients.map(\.0).filter { checks[$0]?.state == .on && checks[$0]?.isEnabled == true }
    }
    @objc private func changed() {
        install.title = installed ? tr("接入所选助手","Connect selected") :
            (selected.isEmpty ? tr("只安装应用","Install app only") : tr("安装并接入","Install & connect"))
        install.isEnabled = ready && !busy && (!installed || !selected.isEmpty)
        disconnect.isEnabled = ready && !busy && selected.contains(where: owned.contains)
    }
    @objc private func routingChanged() {
        let canUse = route.indexOfSelectedItem == 1
        for id in adaptiveOnly {
            statuses[id]?.stringValue = canUse ? tr("只配置 MCP，保留原技能", "MCP only. Existing skill kept.") :
                tr("技能冲突，请改用助手自选模式", "Skill conflict. Let the agent decide.")
            checks[id]?.isEnabled = canUse
            if !canUse { checks[id]?.state = .off }
        }
        changed()
    }
    @objc private func recheck() { refresh(check: true) }
    @objc private func link() {
        let chosen = selected
        let routeName = route.indexOfSelectedItem == 0 ? "prefer" : "adaptive"
        perform(["--apply","install",routeName] + chosen,
                chosen.isEmpty ? tr("应用已安装。没有改动助手配置。","Installed without connecting agents.") :
                  tr("已接入。请重启所选助手或新开会话，确认工具列表。","Configured. Restart the selected agents or start a new session to check their tools."))
    }
    @objc private func unlink() {
        perform(["--apply","disconnect","prefer"] + selected.filter(owned.contains),
                tr("已断开所选助手。重启对应客户端后生效。","Disconnected. Restart the selected clients."))
    }
    @objc private func uninstall() {
        let alert = NSAlert()
        alert.messageText = tr("断开全部助手并卸载 Spacedive？","Disconnect all agents and uninstall Spacedive?")
        alert.informativeText = tr("仅移除本安装管理的服务、技能和 ~/Applications 中的应用。遇到修改过的内容会停止。",
                                    "Only managed connections, skills and the app in ~/Applications will be removed. Changes cause this action to stop.")
        alert.addButton(withTitle: tr("取消","Cancel"))
        alert.addButton(withTitle: tr("卸载","Uninstall"))
        if alert.runModal() == .alertSecondButtonReturn {
            perform(["--apply","uninstall","prefer"],tr("已卸载。请重启对应客户端。","Uninstalled. Restart clients to finish."), quit: true)
        }
    }
    private func locked(_ value: Bool) {
        busy = value
        controls.forEach { $0.isEnabled = !value }
        route.isEnabled = !value
        if value { checks.values.forEach { $0.isEnabled = false } }
    }
    private func perform(_ args: [String], _ success: String, quit: Bool = false) {
        guard !busy else { return }
        locked(true)
        feedback.stringValue = tr("正在核对应用和配置…","Checking the app and settings…")
        DispatchQueue.global(qos: .userInitiated).async {
            let result = runLinks(args)
            DispatchQueue.main.async {
                let ok = result["ok"] as? Bool == true
                self.locked(false)
                if ok && quit {
                    let alert = NSAlert()
                    alert.messageText = success
                    alert.runModal()
                    NSApp.terminate(nil)
                    return
                }
                self.refresh(message: ok ? success : describe(result["reason"] as? String ?? "unknown"))
            }
        }
    }
    private func refresh(message: String? = nil, check: Bool = false) {
        guard !busy else { return }
        locked(true)
        feedback.stringValue = tr("正在检查…","Checking…")
        DispatchQueue.global(qos: .userInitiated).async {
            let result = runLinks([check ? "--check" : "--status"])
            DispatchQueue.main.async {
                self.locked(false)
                self.ready = result["ok"] as? Bool == true
                let installed = result["installed"] as? Bool == true
                self.installed = installed
                self.state.stringValue = installed ? tr("已安装到当前用户","Installed for this user") : tr("本地桌面工具","Local desktop tools")
                self.owned = []
                self.adaptiveOnly = []
                let reports = result["clients"] as? [ResultMap] ?? []
                let modes = Set(reports.compactMap { $0["route"] as? String })
                if modes.count == 1 { self.route.selectItem(at: modes.contains("adaptive") ? 1 : 0) }
                for item in reports {
                    guard let id = item["id"] as? String, let status = item["status"] as? String else {continue}
                    if item["owned"] as? Bool == true { self.owned.insert(id) }
                    if item["adaptiveOnly"] as? Bool == true { self.adaptiveOnly.insert(id) }
                    self.checks[id]?.isEnabled = ["available","managed","missing_bundle"].contains(status)
                    self.checks[id]?.state = (status == "managed" || (status == "available" && !installed)) ? .on : .off
                    self.statuses[id]?.stringValue = describe(status)
                }
                self.remove.isEnabled = installed || !self.owned.isEmpty
                self.routingChanged()
                let normal = check ? tr("已核对配置并完成本地 MCP 握手。客户端是否加载和使用工具还需在会话中确认。",
                                        "Settings and local MCP handshake checked. Agent discovery and tool choice still depend on the client.") :
                                     tr("只接入你信任的助手。工具选择和客户端权限由各助手决定。","Connect only trusted agents. The client controls permissions and tool choice.")
                self.feedback.stringValue = message ?? (self.ready ? normal : describe(result["reason"] as? String ?? "unknown"))
            }
        }
    }
}

#if SPACEDIVE_LAYOUT_TEST
let test = NSApplication.shared
test.setActivationPolicy(.prohibited)
test.appearance = NSAppearance(named: CommandLine.arguments.contains("--dark") ? .darkAqua : .aqua)
test.applicationIconImage = NSImage(contentsOfFile: "Spacedive.icns")
Installer().applicationDidFinishLaunching(Notification(name: NSApplication.didFinishLaunchingNotification))
#else
if CommandLine.arguments.count != 1 { exit(2) }
let app = NSApplication.shared
private let delegate = Installer()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
#endif
