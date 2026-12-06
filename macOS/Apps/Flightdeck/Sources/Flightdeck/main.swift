import AppKit
import AVFoundation
import Darwin
import WebKit

final class Flightdeck: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate,
                        WKScriptMessageHandlerWithReply, AVSpeechSynthesizerDelegate {
    private let webView = WKWebView()
    private let synthesizer = AVSpeechSynthesizer()
    private var speech: AVSpeechUtterance?
    private var speechReply: ((Any?, String?) -> Void)?
    private let window = NSWindow(
        contentRect: NSRect(x: 0, y: 0, width: 1200, height: 760),
        styleMask: [.titled, .closable, .miniaturizable, .resizable],
        backing: .buffered, defer: false
    )
    private var backend: Process?
    private var port: Int?
    private var quitSignals: [DispatchSourceSignal] = []

    func applicationDidFinishLaunching(_ notification: Notification) {
        installMenus()
        for number in [SIGTERM, SIGINT] {
            signal(number, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: number, queue: .main)
            source.setEventHandler { NSApp.terminate(nil) }
            source.resume()
            quitSignals.append(source)
        }
        synthesizer.delegate = self
        webView.configuration.userContentController.addScriptMessageHandler(self, contentWorld: .page, name: "storySpeech")
        webView.navigationDelegate = self
        webView.uiDelegate = self
        let savedZoom = UserDefaults.standard.double(forKey: "pageZoom")
        if (0.5...2.0).contains(savedZoom) { webView.pageZoom = savedZoom }
        window.contentView = webView
        window.title = "Flightdeck — Starting"
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        startBackend()
    }

    private func startBackend() {
        guard let runtime = Bundle.main.resourceURL?.appendingPathComponent("Runtime"),
              FileManager.default.fileExists(atPath: runtime.path) else {
            showFailure("The Flightdeck runtime is missing from this app bundle.")
            return
        }

        // Finder apps do not inherit an interactive shell's PATH.
        let home = NSHomeDirectory()
        var environment = ProcessInfo.processInfo.environment
        let paths = ["\(home)/.local/bin", "\(home)/bin", "/opt/homebrew/bin",
                     "/usr/local/bin", "/usr/bin", "/bin"]
        let path = (paths + [environment["PATH"] ?? ""]).joined(separator: ":")
        environment["PATH"] = path
        environment["USER"] = environment["USER"] ?? NSUserName()
        environment["LOGNAME"] = environment["LOGNAME"] ?? NSUserName()
        environment["TMPDIR"] = environment["TMPDIR"] ?? NSTemporaryDirectory()
        let python = environment["FLIGHTDECK_PYTHON"] ?? paths.map { $0 + "/python3" }
            .first(where: FileManager.default.isExecutableFile(atPath:))
        guard let python, FileManager.default.isExecutableFile(atPath: python) else {
            showFailure("Install Python 3 or set FLIGHTDECK_PYTHON to its executable path.")
            return
        }

        let process = Process()
        let output = Pipe()
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = ["-m", "src.flightdeck.server", "--port", "0", "--announce-port"]
        process.currentDirectoryURL = runtime
        environment["PYTHONPATH"] = runtime.appendingPathComponent("src").path
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        process.environment = environment
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = output
        process.terminationHandler = { [weak self] finished in
            DispatchQueue.main.async {
                guard let self, self.backend === finished else { return }
                self.showFailure("The Flightdeck backend exited (status \(finished.terminationStatus)).")
            }
        }
        do {
            try process.run()
            backend = process
        } catch {
            showFailure("Could not start the Flightdeck backend. \(error.localizedDescription)")
            return
        }
        DispatchQueue.global().async { [weak self] in
            var bytes = Data()
            for _ in 0..<6 {
                let byte = output.fileHandleForReading.readData(ofLength: 1)
                if byte.isEmpty { break }
                if byte.first == 10 {
                    let announcedPort = String(data: bytes, encoding: .ascii).flatMap(Int.init)
                    DispatchQueue.main.async { self?.loadTimeline(announcedPort, from: process) }
                    return
                }
                bytes.append(byte)
            }
            DispatchQueue.main.async { self?.loadTimeline(nil, from: process) }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 10) { [weak self] in
            guard let self, self.backend === process, self.port == nil else { return }
            self.showFailure("The Flightdeck backend did not announce a port.")
        }
    }

    private func loadTimeline(_ announcedPort: Int?, from process: Process) {
        guard backend === process else { return }
        guard let announcedPort, (1...65535).contains(announcedPort),
              let url = URL(string: "http://127.0.0.1:\(announcedPort)/flightdeck/timeline") else {
            showFailure("The Flightdeck backend returned an invalid port.")
            return
        }
        port = announcedPort
        webView.load(URLRequest(url: url))
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        window.title = "Flightdeck"
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                 withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled {
            showFailure("Could not load the Flightdeck timeline. \(error.localizedDescription)")
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { decisionHandler(.cancel); return }
        if action.targetFrame == nil {
            // WebKit forwards explicitly activated new windows to the UI delegate.
            decisionHandler(action.navigationType == .linkActivated && isWebURL(url) ? .allow : .cancel)
        } else if isLocal(url) {
            decisionHandler(.allow)
        } else {
            if action.navigationType == .linkActivated, isWebURL(url) { NSWorkspace.shared.open(url) }
            decisionHandler(.cancel)
        }
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if action.navigationType == .linkActivated, let url = action.request.url, isWebURL(url) {
            if isLocal(url) {
                webView.load(action.request)
            } else {
                NSWorkspace.shared.open(url)
            }
        }
        return nil
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping (Any?, String?) -> Void) {
        guard message.frameInfo.isMainFrame, let url = message.frameInfo.request.url, isLocal(url) else {
            replyHandler(nil, "Speech is available only in the Flightdeck window.")
            return
        }
        if message.body is NSNull {
            stopSpeech()
            replyHandler(true, nil)
            return
        }
        guard let text = message.body as? String, !text.isEmpty, text.utf16.count <= 2_000 else {
            replyHandler(nil, "Invalid story summary.")
            return
        }
        stopSpeech()
        let utterance = AVSpeechUtterance(string: text)
        speech = utterance
        speechReply = replyHandler
        synthesizer.speak(utterance)
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) {
        if speech === utterance { finishSpeech() }
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didCancel utterance: AVSpeechUtterance) {
        if speech === utterance { finishSpeech() }
    }

    private func finishSpeech() {
        let reply = speechReply
        speech = nil
        speechReply = nil
        reply?(true, nil)
    }

    private func stopSpeech() {
        finishSpeech()
        synthesizer.stopSpeaking(at: .immediate)
    }

    private func isWebURL(_ url: URL) -> Bool { url.scheme == "https" || url.scheme == "http" }

    private func isLocal(_ url: URL) -> Bool {
        guard let port else { return false }
        return url.scheme == "http" && url.host == "127.0.0.1" && url.port == port
    }

    private func showFailure(_ message: String) {
        stopBackend()
        window.title = "Flightdeck — Unavailable"
        let label = NSTextField(wrappingLabelWithString: message)
        label.frame = window.contentLayoutRect.insetBy(dx: 28, dy: 28)
        label.autoresizingMask = [.width, .height]
        window.contentView = NSView(frame: window.contentLayoutRect)
        window.contentView?.addSubview(label)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationWillTerminate(_ notification: Notification) { stopBackend() }

    private func stopBackend() {
        stopSpeech()
        let process = backend
        backend = nil
        port = nil
        if let process, process.isRunning { process.terminate() }
    }

    private func installMenus() {
        let main = NSMenu()
        let appItem = NSMenuItem()
        main.addItem(appItem)
        let appMenu = NSMenu(title: "Flightdeck")
        appItem.submenu = appMenu
        appMenu.addItem(withTitle: "Quit Flightdeck", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let viewItem = NSMenuItem()
        main.addItem(viewItem)
        let viewMenu = NSMenu(title: "View")
        viewItem.submenu = viewMenu
        for (title, action, key) in [("Zoom In", #selector(zoomIn), "+"),
                                     ("Zoom Out", #selector(zoomOut), "-"),
                                     ("Actual Size", #selector(resetZoom), "0")] {
            viewMenu.addItem(withTitle: title, action: action, keyEquivalent: key).target = self
        }
        NSApp.mainMenu = main
    }

    @objc private func zoomIn() { zoom(min(2, webView.pageZoom * 1.1)) }
    @objc private func zoomOut() { zoom(max(0.5, webView.pageZoom / 1.1)) }
    @objc private func resetZoom() { zoom(1) }

    private func zoom(_ value: CGFloat) {
        webView.pageZoom = value
        UserDefaults.standard.set(Double(value), forKey: "pageZoom")
    }
}

let app = NSApplication.shared
let flightdeck = Flightdeck()
app.setActivationPolicy(.regular)
app.delegate = flightdeck
app.run()
