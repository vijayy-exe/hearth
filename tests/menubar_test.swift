// Added to menubar.swift by test_menubar.py. It presses the key and types, inside the app only, and prints what happened.

@MainActor
func say(_ k: String, _ v: Any) {
    let d = try! JSONSerialization.data(withJSONObject: [k, v], options: [.fragmentsAllowed, .withoutEscapingSlashes])
    print(String(decoding: d, as: UTF8.self))
}

@MainActor
func until(_ what: String, _ ok: @MainActor () async -> Bool) async {
    for _ in 0..<400 {
        if await ok() { return }
        try? await Task.sleep(nanoseconds: 20_000_000)
    }
    say("error", "waited for \(what)")
    say("page", await js("document.querySelector('#log').innerText + ' | ' + document.querySelector('#prompt').value + ' | ' + document.activeElement.id") ?? "")
    exit(0)
}

@MainActor
func js(_ code: String) async -> Any? { try? await hearth.page?.evaluateJavaScript(code) }

func links() -> Int {  // how often Hearth's command was run
    let f = ProcessInfo.processInfo.environment["HEARTH_ARGS"]!
    return (try? String(contentsOfFile: f, encoding: .utf8))?.split(separator: "\n").count ?? 0
}

@MainActor
func press() {  // what macOS sends when the shortcut is pressed
    var e: EventRef?
    CreateEvent(nil, OSType(kEventClassKeyboard), UInt32(kEventHotKeyPressed), 0, 0, &e)
    SendEventToEventTarget(e, GetApplicationEventTarget())
}

@MainActor
func type(_ text: String, code: UInt16 = 0, flags: NSEvent.ModifierFlags = []) {
    for kind in [NSEvent.EventType.keyDown, .keyUp] {
        let e = NSEvent.keyEvent(with: kind, location: .zero, modifierFlags: flags, timestamp: ProcessInfo.processInfo.systemUptime,
                                 windowNumber: hearth.panel.windowNumber, context: nil, characters: text, charactersIgnoringModifiers: text,
                                 isARepeat: false, keyCode: code)!
        if !(kind == .keyDown && hearth.panel.performKeyEquivalent(with: e)) { hearth.panel.sendEvent(e) }
    }
}

@MainActor
func startTest() {
    var outside: [String] = []
    hearth.browser = { outside.append($0.absoluteString) }
    Task { @MainActor in
        await until("start") { hearth.item != nil }
        say("registered", hearth.hotKey != nil)
        var t = Date()
        press()
        say("ms to a window", Int(Date().timeIntervalSince(t) * 1000))
        await until("the page") { await js("document.activeElement?.id") as? String == "prompt" }
        say("ms to typing", Int(Date().timeIntervalSince(t) * 1000))
        say("focused", hearth.panel.isKeyWindow && hearth.panel.isVisible)
        say("path", await js("location.pathname") ?? "")
        type("h", code: 4)
        type("i", code: 34)
        await until("typing") { (await js("document.querySelector('#prompt').value") as? String ?? "").count == 2 }
        say("typed", await js("document.querySelector('#prompt').value") ?? "")
        type("a", flags: .command)
        try? await Task.sleep(nanoseconds: 200_000_000)
        say("selected", await js("(p => p.value.slice(p.selectionStart, p.selectionEnd))(document.querySelector('#prompt'))") ?? "")
        type("\r", code: 36)
        await until("an answer") { await js("!!document.querySelector('.reply .tools')") as? Bool == true }
        say("answer", await js("document.querySelector('.reply .body').textContent") ?? "")
        // Ways out of the page
        for code in ["location.href = 'https://example.com/script'", "window.open('https://example.com/open')", "location.href = 'file:///etc/passwd'",
                     "location.href = 'http://127.0.0.1:1/other'", "const f = document.createElement('iframe'); f.src = 'https://example.com/frame'; document.body.append(f)"] {
            _ = await js(code + "; 1")
            try? await Task.sleep(nanoseconds: 100_000_000)
        }
        _ = await js("const a = document.createElement('a'); a.id = 'out'; a.href = 'https://example.com/x'; a.textContent = 'out'; a.style = 'position:fixed;top:60px;left:0;width:300px;height:60px;z-index:99'; document.body.append(a); 1")
        try? await Task.sleep(nanoseconds: 200_000_000)
        let h = hearth.panel.contentView!.bounds.height
        for kind in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
            hearth.panel.sendEvent(NSEvent.mouseEvent(with: kind, location: NSPoint(x: 100, y: h - 90), modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime,
                                                      windowNumber: hearth.panel.windowNumber, context: nil, eventNumber: 1, clickCount: 1, pressure: 1)!)
        }
        try? await Task.sleep(nanoseconds: 400_000_000)
        say("outside", outside)
        say("still", await js("location.pathname") ?? "")
        say("frames", await js("[...document.querySelectorAll('iframe')].filter((f) => { try { return f.contentDocument === null && f.contentWindow.length > 0 } catch { return true } }).length") ?? -1)
        if let folder = ProcessInfo.processInfo.environment["HEARTH_SHOTS"], let img = try? await hearth.page!.takeSnapshot(configuration: nil) {
            try? NSBitmapImageRep(data: img.tiffRepresentation!)!.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: folder + "/quick.png"))
            try? NSBitmapImageRep(data: Hearth.mark().tiffRepresentation!)!.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: folder + "/mark.png"))
        }
        let look = hearth.panel.contentView!.superview!  // the window with its title bar
        if let folder = ProcessInfo.processInfo.environment["HEARTH_SHOTS"], let b = look.bitmapImageRepForCachingDisplay(in: look.bounds) {
            look.cacheDisplay(in: look.bounds, to: b)
            try? b.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: folder + "/window.png"))
        }
        _ = await js("document.querySelectorAll('iframe, #out').forEach((x) => x.remove()); 1")
        say("fits", await js("document.documentElement.scrollHeight <= innerHeight && document.querySelector('#ask').getBoundingClientRect().bottom <= innerHeight") ?? false)
        type("n", flags: .command)
        await until("a new chat") { await js("!!document.querySelector('#empty') && document.activeElement?.id === 'prompt'") as? Bool == true }
        say("new", await js("location.pathname + location.search") ?? "")
        // The question before a paid model
        for (n, want) in [(0, true), (1, false)] {
            _ = await js("setTimeout(() => { window.said = confirm('Charged to your account') }, 0); 1")
            await until("a question") { hearth.panel.attachedSheet != nil }
            let buttons = hearth.panel.attachedSheet!.contentView!.subviews.flatMap { [$0] + $0.subviews }.compactMap { $0 as? NSButton }
            buttons.first { $0.title == ["OK", "Cancel"][n] }?.performClick(nil)
            await until("the reply") { await js("window.said") as? Bool == want }
        }
        say("asks first", true)
        // Away and back
        let same = hearth.page
        _ = await js("document.querySelector('#prompt').focus(); 1")
        type("\u{1b}", code: 53)
        await until("Esc") { !hearth.panel.isVisible }
        say("escape hides", true)
        t = Date()
        press()
        say("comes back", hearth.panel.isVisible && hearth.panel.isKeyWindow)
        say("ms to come back", Int(Date().timeIntervalSince(t) * 1000))
        say("same page", hearth.page === same)
        try? await Task.sleep(nanoseconds: 300_000_000)
        say("links while it runs", links())
        press()
        _ = await js("window.old = 1; window.fetch = () => Promise.reject(new Error('stopped')); 1")  // as if Hearth was stopped
        press()
        await until("a start after a stop") { links() == 2 }
        await until("the page again") { await js("window.old === undefined && document.activeElement?.id === 'prompt'") as? Bool == true }
        say("starts it again", true)
        press()
        say("key hides", !hearth.panel.isVisible)
        say("will let go", hearth.letGo?.isValid == true)
        hearth.letGo?.fire()
        say("let go", hearth.page == nil)
        exit(0)
    }
}
