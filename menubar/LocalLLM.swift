// LocalLLM menu bar app: an icon next to the clock that keeps the offline AI services running
// in the background and jumps into the chat, library and control panel.
import AppKit

// Custom menu bar icon: a data cylinder (the offline library) with an AI sparkle.
// Drawn in code as an 18x18 pt template image, so macOS tints it for light/dark menu bars.
func makeIcon(filled: Bool) -> NSImage {
    let img = NSImage(size: NSSize(width: 18, height: 18), flipped: true) { _ in
        guard let ctx = NSGraphicsContext.current?.cgContext else { return false }
        ctx.setFillColor(NSColor.black.cgColor)
        ctx.setStrokeColor(NSColor.black.cgColor)
        ctx.setLineCap(.round)
        ctx.setLineJoin(.round)
        let k: CGFloat = 0.5523
        let cx: CGFloat = 7.0, rx: CGFloat = 5.0, ry: CGFloat = 1.9, top: CGFloat = 6.3, bot: CGFloat = 14.6
        let lw: CGFloat = 1.45
        func lowerHalf(_ p: CGMutablePath, _ y: CGFloat, _ rx: CGFloat, _ ry: CGFloat) {   // left -> bottom -> right
            p.addCurve(to: CGPoint(x: cx, y: y + ry), control1: CGPoint(x: cx - rx, y: y + k * ry), control2: CGPoint(x: cx - k * rx, y: y + ry))
            p.addCurve(to: CGPoint(x: cx + rx, y: y), control1: CGPoint(x: cx + k * rx, y: y + ry), control2: CGPoint(x: cx + rx, y: y + k * ry))
        }
        func upperHalfRL(_ p: CGMutablePath, _ y: CGFloat) {   // right -> top -> left
            p.addCurve(to: CGPoint(x: cx, y: y - ry), control1: CGPoint(x: cx + rx, y: y - k * ry), control2: CGPoint(x: cx + k * rx, y: y - ry))
            p.addCurve(to: CGPoint(x: cx - rx, y: y), control1: CGPoint(x: cx - k * rx, y: y - ry), control2: CGPoint(x: cx - rx, y: y - k * ry))
        }
        // body
        let body = CGMutablePath()
        body.move(to: CGPoint(x: cx - rx, y: top))
        body.addLine(to: CGPoint(x: cx - rx, y: bot))
        lowerHalf(body, bot, rx, ry)
        body.addLine(to: CGPoint(x: cx + rx, y: top))
        upperHalfRL(body, top)
        body.closeSubpath()
        ctx.setLineWidth(lw)
        if filled { ctx.addPath(body); ctx.fillPath() }
        ctx.addPath(body); ctx.strokePath()
        // top ellipse
        ctx.addEllipse(in: CGRect(x: cx - rx, y: top - ry, width: 2 * rx, height: 2 * ry))
        ctx.strokePath()
        if filled {   // cut a rim into the solid top
            let irx = rx - 1.6, iry = ry - 0.75
            ctx.setBlendMode(.clear)
            ctx.setLineWidth(0.9)
            ctx.addEllipse(in: CGRect(x: cx - irx, y: top + 0.15 - iry, width: 2 * irx, height: 2 * iry))
            ctx.strokePath()
            ctx.setBlendMode(.normal)
        }
        // middle band
        let band = CGMutablePath()
        let mid = (top + bot) / 2
        band.move(to: CGPoint(x: cx - rx, y: mid))
        lowerHalf(band, mid, rx, ry)
        if filled {
            ctx.setBlendMode(.clear); ctx.setLineWidth(1.1)
            ctx.addPath(band); ctx.strokePath()
            ctx.setBlendMode(.normal)
        } else {
            ctx.setLineWidth(lw * 0.85)
            ctx.addPath(band); ctx.strokePath()
        }
        // sparkle (4-point star)
        let sx: CGFloat = 14.0, sy: CGFloat = 4.2, R: CGFloat = 3.9, r: CGFloat = 0.95
        let star = CGMutablePath()
        for i in 0..<8 {
            let a = -CGFloat.pi / 2 + CGFloat(i) * CGFloat.pi / 4
            let rad = i % 2 == 0 ? R : r
            let pt = CGPoint(x: sx + rad * cos(a), y: sy + rad * sin(a))
            if i == 0 { star.move(to: pt) } else { star.addLine(to: pt) }
        }
        star.closeSubpath()
        ctx.addPath(star); ctx.fillPath()
        return true
    }
    img.isTemplate = true
    img.accessibilityDescription = "Offline LLM + Data"
    return img
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    let statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    let menu = NSMenu()
    var dir = ""
    var chatUp = false, libUp = false, ollamaUp = false, panelUp = false
    var tasks: [String] = []
    var updates = 0
    let chatLine = NSMenuItem(title: "Chat: checking…", action: nil, keyEquivalent: "")
    let libLine = NSMenuItem(title: "Library: checking…", action: nil, keyEquivalent: "")
    let aiLine = NSMenuItem(title: "AI engine: checking…", action: nil, keyEquivalent: "")
    let taskLine = NSMenuItem(title: "", action: nil, keyEquivalent: "")
    var updatesLine: NSMenuItem!
    var startStop: NSMenuItem!
    var loginItem: NSMenuItem!
    var timer: Timer?
    let iconOn = makeIcon(filled: true)
    let iconOff = makeIcon(filled: false)
    let loginPlist = NSString(string: "~/Library/LaunchAgents/com.localllm.menubar.plist").expandingTildeInPath

    func applicationDidFinishLaunching(_ notification: Notification) {
        dir = resolveDir()
        if let button = statusItem.button {
            button.image = makeIcon(filled: false)
            button.toolTip = "Offline LLM + Data"
        }
        buildMenu()
        statusItem.menu = menu
        menu.delegate = self
        run("panel.sh", ["--background"])
        if UserDefaults.standard.object(forKey: "startServicesOnLaunch") as? Bool ?? true {
            run("start.sh", [])
        }
        refresh()
        timer = Timer.scheduledTimer(withTimeInterval: 15, repeats: true) { [weak self] _ in self?.refresh() }
    }

    func resolveDir() -> String {
        if let d = Bundle.main.object(forInfoDictionaryKey: "LocalLLMDir") as? String,
           FileManager.default.fileExists(atPath: d + "/start.sh") { return d }
        return Bundle.main.bundleURL.deletingLastPathComponent().path
    }

    func add(_ title: String, _ action: Selector?, _ key: String = "") -> NSMenuItem {
        let item = NSMenuItem(title: title, action: action, keyEquivalent: key)
        item.target = self
        menu.addItem(item)
        return item
    }

    func buildMenu() {
        let header = NSMenuItem(title: "Offline LLM + Data", action: nil, keyEquivalent: "")
        header.attributedTitle = NSAttributedString(string: "Offline LLM + Data",
            attributes: [.font: NSFont.systemFont(ofSize: 13, weight: .bold)])
        header.isEnabled = false
        menu.addItem(header)
        menu.addItem(.separator())
        for line in [chatLine, libLine, aiLine, taskLine] { line.isEnabled = false; menu.addItem(line) }
        taskLine.isHidden = true
        updatesLine = add("Updates available…", #selector(openUpdates))
        updatesLine.isHidden = true
        menu.addItem(.separator())
        _ = add("Open Chat", #selector(openChat), "c")
        _ = add("Open Library", #selector(openLibrary), "l")
        _ = add("Open Control Panel", #selector(openPanel), "p")
        menu.addItem(.separator())
        _ = add("Code in Workspace…", #selector(codeWorkspace))
        _ = add("Terminal for Offline Installs", #selector(offlineTerminal))
        _ = add("Choose Folders for the AI…", #selector(openFolders))
        menu.addItem(.separator())
        startStop = add("Stop Services", #selector(toggleServices))
        loginItem = add("Start at Login", #selector(toggleLogin))
        menu.addItem(.separator())
        _ = add("Quit (keep services running)", #selector(quitKeep), "q")
        _ = add("Stop Services and Quit", #selector(quitStop))
    }

    func menuWillOpen(_ menu: NSMenu) { refresh() }

    func check(_ url: String, _ done: @escaping (Bool, Data?) -> Void) {
        guard let u = URL(string: url) else { return }
        var req = URLRequest(url: u)
        req.timeoutInterval = 2
        URLSession.shared.dataTask(with: req) { data, resp, err in
            let code = (resp as? HTTPURLResponse)?.statusCode ?? 500
            DispatchQueue.main.async { done(err == nil && code < 400, data) }
        }.resume()
    }

    func refresh() {
        check("http://127.0.0.1:3000/health") { ok, _ in self.chatUp = ok; self.update() }
        check("http://127.0.0.1:8090/") { ok, _ in self.libUp = ok; self.update() }
        check("http://127.0.0.1:11434/api/version") { ok, _ in self.ollamaUp = ok; self.update() }
        check("http://127.0.0.1:8899/api/status") { ok, data in
            self.panelUp = ok
            self.tasks = []
            if ok, let d = data,
               let obj = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
               let jobs = obj["jobs"] as? [[String: Any]] {
                self.tasks = jobs.compactMap { $0["title"] as? String }
            }
            if ok, let d = data,
               let obj = try? JSONSerialization.jsonObject(with: d) as? [String: Any] {
                self.updates = (obj["updates"] as? Int) ?? 0
            } else {
                self.updates = 0
            }
            self.update()
        }
        loginItem?.state = FileManager.default.fileExists(atPath: loginPlist) ? .on : .off
    }

    func update() {
        chatLine.title = "Chat: " + (chatUp ? "running" : "stopped")
        libLine.title = "Library: " + (libUp ? "running" : "stopped")
        aiLine.title = "AI engine: " + (ollamaUp ? "running" : "stopped")
        taskLine.isHidden = tasks.isEmpty
        taskLine.title = "Working: " + tasks.joined(separator: ", ")
        startStop.title = (chatUp || libUp) ? "Stop Services" : "Start Services"
        updatesLine.isHidden = updates == 0
        updatesLine.title = updates == 1 ? "1 library update available…" : "\(updates) library updates available…"
        statusItem.button?.title = updates > 0 ? " \(updates)" : ""
        statusItem.button?.imagePosition = .imageLeading
        let allUp = chatUp && libUp && ollamaUp
        statusItem.button?.image = allUp ? iconOn : iconOff
    }

    func open(_ url: String) { if let u = URL(string: url) { NSWorkspace.shared.open(u) } }

    @objc func openChat() {
        if chatUp { open("http://localhost:3000") } else { run("start.sh", []); waitThenOpen("http://127.0.0.1:3000/health", "http://localhost:3000") }
    }
    @objc func openLibrary() {
        if libUp { open("http://localhost:8090") } else { run("start.sh", []); waitThenOpen("http://127.0.0.1:8090/", "http://localhost:8090") }
    }
    @objc func openPanel() {
        if panelUp { open("http://127.0.0.1:8899/") } else { run("panel.sh", []) }
    }
    @objc func openUpdates() {
        if panelUp { open("http://127.0.0.1:8899/#library") } else { run("panel.sh", []) }
    }
    @objc func openFolders() {
        if panelUp { open("http://127.0.0.1:8899/#folders") } else { run("panel.sh", []) }
    }

    func waitThenOpen(_ probe: String, _ url: String, tries: Int = 90) {
        check(probe) { ok, _ in
            if ok { self.open(url); self.refresh() }
            else if tries > 0 { DispatchQueue.main.asyncAfter(deadline: .now() + 2) { self.waitThenOpen(probe, url, tries: tries - 1) } }
        }
    }

    @objc func codeWorkspace() {
        let cmd = dir + "/logs/.code-menubar.command"
        let script = "#!/bin/bash\nrm -f \"$0\"\nexec bash '\(dir.replacingOccurrences(of: "'", with: "'\\''"))/code.sh'\n"
        try? script.write(toFile: cmd, atomically: true, encoding: .utf8)
        _ = try? FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: cmd)
        NSWorkspace.shared.open(URL(fileURLWithPath: cmd))
    }

    @objc func offlineTerminal() {
        // A .command file opens in Terminal; it loads software/offline-env.sh for that window only.
        NSWorkspace.shared.open(URL(fileURLWithPath: dir + "/offline-terminal.command"))
    }

    @objc func toggleServices() {
        if chatUp || libUp {
            UserDefaults.standard.set(false, forKey: "startServicesOnLaunch")
            run("stop.sh", [])
        } else {
            UserDefaults.standard.set(true, forKey: "startServicesOnLaunch")
            run("start.sh", [])
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) { self.refresh() }
    }

    @objc func toggleLogin() {
        let fm = FileManager.default
        if fm.fileExists(atPath: loginPlist) {
            try? fm.removeItem(atPath: loginPlist)
        } else {
            let app = Bundle.main.bundlePath.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;")
            let plist = """
            <?xml version="1.0" encoding="UTF-8"?>
            <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
            <plist version="1.0"><dict>
              <key>Label</key><string>com.localllm.menubar</string>
              <key>ProgramArguments</key><array><string>/usr/bin/open</string><string>-a</string><string>\(app)</string></array>
              <key>RunAtLoad</key><true/>
            </dict></plist>
            """
            try? fm.createDirectory(atPath: (loginPlist as NSString).deletingLastPathComponent, withIntermediateDirectories: true)
            try? plist.write(toFile: loginPlist, atomically: true, encoding: .utf8)
        }
        refresh()
    }

    @objc func quitKeep() { NSApp.terminate(nil) }
    @objc func quitStop() {
        let p = run("stop.sh", [])
        p?.waitUntilExit()
        NSApp.terminate(nil)
    }

    @discardableResult
    func run(_ script: String, _ args: [String]) -> Process? {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/bash")
        p.arguments = [dir + "/" + script] + args
        p.currentDirectoryURL = URL(fileURLWithPath: dir)
        var env = ProcessInfo.processInfo.environment
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + (env["PATH"] ?? "/usr/bin:/bin:/usr/sbin:/sbin")
        env["LOCALLLM_NO_BROWSER"] = "1"
        p.environment = env
        let logPath = dir + "/logs/menubar.log"
        try? FileManager.default.createDirectory(atPath: dir + "/logs", withIntermediateDirectories: true)
        if !FileManager.default.fileExists(atPath: logPath) { FileManager.default.createFile(atPath: logPath, contents: nil) }
        if let h = FileHandle(forWritingAtPath: logPath) { h.seekToEndOfFile(); p.standardOutput = h; p.standardError = h }
        p.standardInput = FileHandle.nullDevice
        do { try p.run(); return p } catch { return nil }
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
