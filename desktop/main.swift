// GPU Terminal: a native macOS shell around the local price server.
// Built on your Mac by "Build Mac App.command" (uses the free Xcode command line tools).
//
// - Starts `python3 -m gpuprices app` (the one background fetcher + local server).
// - Shows the terminal in native windows (no browser). Panels popped out with ⧉
//   become their own windows, which you can drag to any monitor; they reopen
//   where you left them next time.
import Cocoa
import WebKit

let BASE = "http://127.0.0.1:8777"

final class TermWindow: NSObject, NSWindowDelegate, WKNavigationDelegate {
    let id: String
    let path: String
    let window: NSWindow
    let web: WKWebView
    weak var app: AppDelegate?
    var retries = 0

    init(id: String, path: String, title: String, app: AppDelegate, config: WKWebViewConfiguration) {
        self.id = id
        self.path = path
        self.app = app
        let isMain = id == "1"
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: isMain ? 1500 : 760, height: isMain ? 940 : 540),
                         styleMask: [.titled, .closable, .miniaturizable, .resizable],
                         backing: .buffered, defer: false)
        let wv = WKWebView(frame: w.contentView!.bounds, configuration: config)
        window = w
        web = wv
        super.init()
        window.title = title
        window.backgroundColor = .black
        window.appearance = NSAppearance(named: .darkAqua)
        window.isReleasedWhenClosed = false
        window.collectionBehavior = [.fullScreenPrimary]
        window.delegate = self
        web.autoresizingMask = [.width, .height]
        web.navigationDelegate = self
        web.setValue(false, forKey: "drawsBackground")   // no white flash while loading
        if #available(macOS 13.3, *) { web.isInspectable = true }
        window.contentView!.addSubview(web)
        if !window.setFrameUsingName("gpuwin-" + id) {
            if isMain {
                window.center()
            } else if let key = NSApp.keyWindow {
                window.setFrameTopLeftPoint(NSPoint(x: key.frame.minX + 40, y: key.frame.maxY - 60))
            } else {
                window.center()
            }
        }
        window.setFrameAutosaveName("gpuwin-" + id)
        load()
        window.makeKeyAndOrderFront(nil)
    }

    func load() {
        web.load(URLRequest(url: URL(string: BASE + path)!))
    }

    // The server takes a moment to start: keep retrying, then explain.
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        retries += 1
        if retries > 60 {
            webView.loadHTMLString("""
                <body style="background:#000;color:#ffa028;font:13px Menlo;padding:24px">
                The price server did not start.<br><br>
                Details are in ~/.gpu-price-terminal/app.log<br>
                Then press ⌘R to try again.</body>
                """, baseURL: nil)
            retries = 0
            return
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { [weak self] in self?.load() }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        retries = 0
    }

    func windowWillClose(_ notification: Notification) {
        app?.closed(self)
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, WKScriptMessageHandler {
    var server: Process?
    var wins: [String: TermWindow] = [:]
    let config = WKWebViewConfiguration()
    var quitting = false

    var saved: [[String: String]] {
        get { UserDefaults.standard.array(forKey: "windows") as? [[String: String]] ?? [] }
        set { UserDefaults.standard.set(newValue, forKey: "windows") }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        startServer()
        config.userContentController.add(self, name: "term")
        config.websiteDataStore = WKWebsiteDataStore.default()   // keeps your layouts between launches
        buildMenu()
        openWindow(id: "1", path: "/?ws=1", title: "GPU Price Terminal", persist: false)
        for w in saved {
            if let id = w["id"], let path = w["path"] {
                openWindow(id: id, path: path, title: w["title"] ?? "GPU Terminal", persist: false)
            }
        }
        wins["1"]?.window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func startServer() {
        let repo = Bundle.main.object(forInfoDictionaryKey: "GPURepoPath") as? String ?? ""
        let logDir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".gpu-price-terminal")
        try? FileManager.default.createDirectory(at: logDir, withIntermediateDirectories: true)
        let logURL = logDir.appendingPathComponent("app.log")
        FileManager.default.createFile(atPath: logURL.path, contents: nil)
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        p.arguments = ["-m", "gpuprices", "app"]
        p.currentDirectoryURL = URL(fileURLWithPath: repo)
        var env = ProcessInfo.processInfo.environment
        env["GPUPRICES_NO_BROWSER"] = "1"
        env["GPUPRICES_WATCH_PARENT"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        p.environment = env
        if let h = try? FileHandle(forWritingTo: logURL) {
            p.standardOutput = h
            p.standardError = h
        }
        do {
            try p.run()
            server = p
        } catch {
            NSLog("GPU Terminal: could not start python3: \(error)")
        }
    }

    func openWindow(id: String, path: String, title: String, persist: Bool) {
        if let w = wins[id] {
            w.window.makeKeyAndOrderFront(nil)
            return
        }
        wins[id] = TermWindow(id: id, path: path, title: title, app: self, config: config)
        if persist && id != "1" {
            saved = saved.filter { $0["id"] != id } + [["id": id, "path": path, "title": title]]
        }
    }

    func closed(_ w: TermWindow) {
        wins[w.id] = nil
        if w.id != "1" && !quitting {
            saved = saved.filter { $0["id"] != w.id }
        }
    }

    // Messages from the page: {action: "open", ws, url, title} when a panel is popped out.
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let b = message.body as? [String: Any], (b["action"] as? String) == "open",
              let ws = b["ws"] as? String, let url = b["url"] as? String else { return }
        openWindow(id: ws, path: url, title: (b["title"] as? String) ?? "GPU Terminal", persist: true)
    }

    func keyWin() -> TermWindow? {
        return wins.values.first { $0.window.isKeyWindow }
    }

    @objc func newWorkspace(_ sender: Any?) {
        let id = "w" + String(Int(Date().timeIntervalSince1970))
        openWindow(id: id, path: "/?ws=" + id, title: "GPU Price Terminal (workspace)", persist: true)
    }
    @objc func reloadKey(_ sender: Any?) { keyWin()?.web.reload() }
    @objc func zoomIn(_ sender: Any?) { if let w = keyWin() { w.web.pageZoom = min(2.0, w.web.pageZoom + 0.1) } }
    @objc func zoomOut(_ sender: Any?) { if let w = keyWin() { w.web.pageZoom = max(0.5, w.web.pageZoom - 0.1) } }
    @objc func zoomReset(_ sender: Any?) { keyWin()?.web.pageZoom = 1.0 }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        quitting = true
        return .terminateNow
    }

    func applicationWillTerminate(_ notification: Notification) {
        server?.terminate()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return true
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { openWindow(id: "1", path: "/?ws=1", title: "GPU Price Terminal", persist: false) }
        return true
    }

    func buildMenu() {
        let main = NSMenu()

        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "About GPU Terminal", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "Hide GPU Terminal", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "Quit GPU Terminal", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        main.addItem(appItem)

        let editItem = NSMenuItem()
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        main.addItem(editItem)

        let viewItem = NSMenuItem()
        let view = NSMenu(title: "View")
        view.addItem(withTitle: "Reload", action: #selector(reloadKey(_:)), keyEquivalent: "r").target = self
        view.addItem(NSMenuItem.separator())
        view.addItem(withTitle: "Bigger Text", action: #selector(zoomIn(_:)), keyEquivalent: "+").target = self
        view.addItem(withTitle: "Smaller Text", action: #selector(zoomOut(_:)), keyEquivalent: "-").target = self
        view.addItem(withTitle: "Actual Size", action: #selector(zoomReset(_:)), keyEquivalent: "0").target = self
        view.addItem(NSMenuItem.separator())
        let fs = view.addItem(withTitle: "Enter Full Screen", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
        fs.keyEquivalentModifierMask = [.command, .control]
        viewItem.submenu = view
        main.addItem(viewItem)

        let winItem = NSMenuItem()
        let win = NSMenu(title: "Window")
        win.addItem(withTitle: "New Workspace Window", action: #selector(newWorkspace(_:)), keyEquivalent: "n").target = self
        win.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        win.addItem(withTitle: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        winItem.submenu = win
        main.addItem(winItem)
        NSApp.windowsMenu = win

        NSApp.mainMenu = main
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
