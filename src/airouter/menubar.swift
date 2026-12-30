// The menu bar item and the shortcut. Hearth compiles this file on your Mac when you run: ask menu on
//
// It asks macOS for one key combination and is told when that is pressed. It never sees any other key, reads no other
// app, no clipboard and no screen, and needs no permission. The window shows Hearth's own page from 127.0.0.1 and nothing
// else. The only program it starts is Hearth's command, with the fixed words below.

import AppKit
import Carbon.HIToolbox
import WebKit

let KEEP: TimeInterval = 600  // a hidden page is let go after this, so that it holds no memory and Hearth can go to sleep

/// Hearth's own command, as given by the login item: Hearth KEYCODE MODIFIERS LABEL COMMAND...
struct Setup {
    let code: UInt32, modifiers: UInt32, label: String, command: [String]

    init?(_ args: [String]) {
        guard args.count >= 5, let c = UInt32(args[1]), let m = UInt32(args[2]), m != 0, args[4].hasPrefix("/") else { return nil }
        (code, modifiers, label, command) = (c, m, args[3], Array(args[4...]))
    }
}

/// A page of Hearth on this Mac, or nil for every other address.
func local(_ text: String) -> URL? {
    guard let u = URL(string: text), u.scheme == "http", u.host == "127.0.0.1", u.port != nil, u.user == nil else { return nil }
    return u
}

/// A window that takes typing without making its app the active one, so the app you were in gets the focus back.
final class Panel: NSPanel {
    override var canBecomeKey: Bool { true }

    // An app without a menu has no editing keys of its own
    override func performKeyEquivalent(with e: NSEvent) -> Bool {
        let flags = e.modifierFlags.intersection(.deviceIndependentFlagsMask).subtracting(.capsLock)
        let does: [String: Selector] = [
            "x": #selector(NSText.cut(_:)), "c": #selector(NSText.copy(_:)), "v": #selector(NSText.paste(_:)),
            "a": #selector(NSText.selectAll(_:)), "z": Selector(("undo:")), "w": #selector(NSWindow.performClose(_:)),
        ]
        if flags == .command, let s = does[e.charactersIgnoringModifiers ?? ""], NSApp.sendAction(s, to: nil, from: self) { return true }
        if flags == [.command, .shift], e.charactersIgnoringModifiers?.lowercased() == "z",
            NSApp.sendAction(Selector(("redo:")), to: nil, from: self) { return true }
        return super.performKeyEquivalent(with: e)
    }
}

@MainActor
final class Hearth: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    let setup: Setup
    var item: NSStatusItem!
    var panel: Panel!
    var page: WKWebView?
    var origin = ""
    var letGo: Timer?
    var hotKey: EventHotKeyRef?
    var browser: (URL) -> Void = { NSWorkspace.shared.open($0) }
    let note = NSTextField(wrappingLabelWithString: "")

    init(_ s: Setup) { setup = s }

    // MARK: Start

    func applicationDidFinishLaunching(_: Notification) {
        makePanel()
        let taken = !listen()
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.image = Self.mark()
        item.button?.toolTip = "Hearth"
        let menu = NSMenu()
        func add(_ title: String, _ what: Selector) { menu.addItem(withTitle: title, action: what, keyEquivalent: "").target = self }
        add(taken ? "Ask Hearth" : "Ask Hearth  \(setup.label)", #selector(show))
        if taken { menu.addItem(withTitle: "\(setup.label) is used by another app", action: nil, keyEquivalent: "") }
        add("Open Dashboard", #selector(dashboard))
        menu.addItem(.separator())
        add("Quit Until Next Login", #selector(quit))
        item.menu = menu
    }

    /// One key combination, by the call that needs no permission since it reports nothing else.
    func listen() -> Bool {
        var kind = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        InstallEventHandler(GetApplicationEventTarget(), { _, _, me in
            let me = Unmanaged<Hearth>.fromOpaque(me!).takeUnretainedValue()
            MainActor.assumeIsolated { me.toggle() }
            return noErr
        }, 1, &kind, Unmanaged.passUnretained(self).toOpaque(), nil)
        let id = EventHotKeyID(signature: 0x4852_5448, id: 1)
        return RegisterEventHotKey(setup.code, setup.modifiers, id, GetApplicationEventTarget(), 0, &hotKey) == noErr
    }

    func makePanel() {
        panel = Panel(contentRect: NSRect(x: 0, y: 0, width: 720, height: 540),
                      styleMask: [.titled, .closable, .resizable, .nonactivatingPanel], backing: .buffered, defer: true)
        panel.title = "Hearth"
        panel.titlebarAppearsTransparent = true
        panel.isFloatingPanel = true
        panel.hidesOnDeactivate = false
        panel.isReleasedWhenClosed = false
        panel.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        panel.minSize = NSSize(width: 480, height: 320)
        panel.backgroundColor = NSColor(name: nil) {
            $0.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? NSColor(white: 0.06, alpha: 1) : NSColor(white: 0.967, alpha: 1)
        }
        panel.delegate = self
        let new = NSButton(title: "New Chat", target: self, action: #selector(fresh)), bar = NSTitlebarAccessoryViewController()
        (new.bezelStyle, new.controlSize, new.keyEquivalent, new.keyEquivalentModifierMask) = (.accessoryBarAction, .small, "n", .command)
        new.sizeToFit()
        new.setFrameOrigin(NSPoint(x: 0, y: (28 - new.frame.height) / 2))
        bar.view = NSView(frame: NSRect(x: 0, y: 0, width: new.frame.width + 8, height: 28))
        bar.view.addSubview(new)
        bar.layoutAttribute = .right
        panel.addTitlebarAccessoryViewController(bar)
        note.alignment = .center
        note.textColor = .secondaryLabelColor
        note.frame = NSRect(x: 60, y: 240, width: 600, height: 60)
        note.autoresizingMask = [.width, .minYMargin, .maxYMargin]
        panel.contentView?.addSubview(note)
    }

    // MARK: Show and hide

    func toggle() { if panel.isVisible && panel.isKeyWindow { hide() } else { show() } }

    @objc func show() {
        letGo?.invalidate()
        if !panel.isVisible, let s = NSScreen.screens.first(where: { $0.frame.contains(NSEvent.mouseLocation) }) ?? NSScreen.main {
            let v = s.visibleFrame, f = panel.frame
            panel.setFrameOrigin(NSPoint(x: v.midX - f.width / 2, y: max(v.minY, v.maxY - f.height - v.height * 0.14)))
        }
        panel.makeKeyAndOrderFront(nil)
        guard let page else { return load() }
        focus()
        // Hearth may have been stopped since. Its command starts it, and the sign in still counts
        page.callAsyncJavaScript("await fetch('/static/theme.js', { cache: 'no-store' })", in: nil, in: .page) { [weak self] r in
            guard case .failure = r else { return }
            self?.link { if $0 != nil, self?.page === page { page.reload() } }
        }
    }

    func hide() { panel.orderOut(nil); hidden() }

    func windowWillClose(_: Notification) { hidden() }

    func hidden() {
        letGo?.invalidate()
        letGo = Timer.scheduledTimer(withTimeInterval: KEEP, repeats: false) { [weak self] _ in
            MainActor.assumeIsolated { self?.drop() }
        }
    }

    func drop(_ why: String = "") {
        page?.configuration.userContentController.removeAllScriptMessageHandlers()
        page?.removeFromSuperview()
        page = nil
        note.stringValue = why
    }

    func focus() {
        guard let page else { return }
        panel.makeFirstResponder(page)
        page.evaluateJavaScript("document.querySelector('#prompt')?.focus()")
    }

    // MARK: Hearth's page

    /// Hearth's command prints a link that works once, for a minute. It starts Hearth when it is not running.
    func link(_ then: @escaping @MainActor (URL?) -> Void) {
        let p = Process(), out = Pipe()
        p.executableURL = URL(fileURLWithPath: setup.command[0])
        p.arguments = Array(setup.command.dropFirst()) + ["dashboard", "--link"]
        (p.standardInput, p.standardOutput, p.standardError) = (FileHandle.nullDevice, out, FileHandle.nullDevice)
        DispatchQueue.global(qos: .userInitiated).async {
            var text = ""
            if (try? p.run()) != nil {
                text = String(decoding: out.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
                p.waitUntilExit()
            }
            let u = local(text.trimmingCharacters(in: .whitespacesAndNewlines))
            DispatchQueue.main.async { MainActor.assumeIsolated { then(u) } }
        }
    }

    func load() {
        note.stringValue = "Starting Hearth…"
        let c = WKWebViewConfiguration()
        c.websiteDataStore = .nonPersistent()  // the sign in stays in memory
        c.userContentController.add(self, name: "hearth")
        let w = WKWebView(frame: panel.contentView!.bounds, configuration: c)
        w.autoresizingMask = [.width, .height]
        w.navigationDelegate = self
        w.uiDelegate = self
        w.isHidden = true
        panel.contentView?.addSubview(w)
        page = w
        link { [weak self] u in
            guard let self, self.page === w else { return }
            guard let u, let go = URL(string: u.absoluteString + "&go=quick") else {
                return self.drop("Hearth did not start. In a terminal, run: ask doctor")
            }
            self.origin = "http://127.0.0.1:\(u.port!)"
            w.load(URLRequest(url: go))
        }
    }

    @objc func fresh() { if let page, let u = local(origin + "/quick") { page.load(URLRequest(url: u)) } else { show() } }

    @objc func dashboard() { link { [weak self] in if let u = $0 { self?.browser(u) } } }

    @objc func quit() { NSApp.terminate(nil) }

    func mine(_ u: URL?) -> Bool { u.flatMap { local($0.absoluteString) }.map { "http://127.0.0.1:\($0.port!)" == origin } ?? false }

    /// The page may say one word: hide.
    func userContentController(_: WKUserContentController, didReceive m: WKScriptMessage) {
        if m.frameInfo.isMainFrame, mine(m.frameInfo.request.url), m.body as? String == "hide" { hide() }
    }

    /// Only Hearth's own pages open here. A link that you click to a website opens in your browser.
    func webView(_: WKWebView, decidePolicyFor a: WKNavigationAction, decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
        let u = a.request.url
        if mine(u), !a.shouldPerformDownload { return decisionHandler(.allow) }
        decisionHandler(.cancel)
        if let u, a.navigationType == .linkActivated, ["https", "http"].contains(u.scheme), local(u.absoluteString) == nil { browser(u) }
    }

    func webView(_ w: WKWebView, didFinish _: WKNavigation!) {
        guard w === page else { return }
        w.isHidden = false
        note.stringValue = ""
        if panel.isKeyWindow { focus() }
    }

    func webView(_: WKWebView, didFailProvisionalNavigation _: WKNavigation!, withError e: Error) {
        if (e as NSError).domain == NSURLErrorDomain, (e as NSError).code != NSURLErrorCancelled { drop("Hearth stopped. Close this window and open it again.") }
    }

    func webViewWebContentProcessDidTerminate(_: WKWebView) { drop("The page stopped. Close this window and open it again.") }

    // MARK: What a page may ask you

    func webView(_: WKWebView, runJavaScriptConfirmPanelWithMessage text: String, initiatedByFrame _: WKFrameInfo, completionHandler: @escaping @MainActor (Bool) -> Void) {
        let a = NSAlert()
        a.messageText = text
        a.addButton(withTitle: "OK")
        a.addButton(withTitle: "Cancel")
        a.beginSheetModal(for: panel) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    func webView(_: WKWebView, runOpenPanelWith p: WKOpenPanelParameters, initiatedByFrame _: WKFrameInfo, completionHandler: @escaping @MainActor ([URL]?) -> Void) {
        let o = NSOpenPanel()
        o.allowsMultipleSelection = p.allowsMultipleSelection
        o.beginSheetModal(for: panel) { completionHandler($0 == .OK ? o.urls : nil) }
    }

    /// The H of the logo with its arch, in the color of the menu bar.
    static func mark() -> NSImage {
        let i = NSImage(size: NSSize(width: 18, height: 18), flipped: false) { _ in
            NSColor.black.setFill()
            NSBezierPath(rect: NSRect(x: 2.5, y: 2.5, width: 3.5, height: 13)).fill()
            NSBezierPath(rect: NSRect(x: 12, y: 2.5, width: 3.5, height: 13)).fill()
            let arch = NSBezierPath()
            arch.move(to: NSPoint(x: 6, y: 7))
            arch.appendArc(withCenter: NSPoint(x: 9, y: 7), radius: 3, startAngle: 180, endAngle: 0, clockwise: true)
            arch.close()
            arch.fill()
            return true
        }
        i.isTemplate = true
        i.accessibilityDescription = "Hearth"
        return i
    }
}

guard let setup = Setup(CommandLine.arguments) else {
    FileHandle.standardError.write(Data("Hearth starts this itself. In a terminal, run: ask menu on\n".utf8))
    exit(0)  // 0, so that macOS does not start it again
}
let app = NSApplication.shared
let hearth = MainActor.assumeIsolated { Hearth(setup) }
app.setActivationPolicy(.accessory)
app.delegate = hearth
#if HEARTH_TEST
startTest()
#endif
app.run()
