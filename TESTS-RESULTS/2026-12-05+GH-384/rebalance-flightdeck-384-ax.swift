import AppKit
import ApplicationServices

let pid = Int32(CommandLine.arguments[1])!
let mode = CommandLine.arguments[2]
let app = AXUIElementCreateApplication(pid)
AXUIElementSetMessagingTimeout(app, 1)
func attr<T>(_ node: AXUIElement, _ key: String) -> T? {
    var value: CFTypeRef?
    guard AXUIElementCopyAttributeValue(node, key as CFString, &value) == .success else { return nil }
    return value as? T
}
func descendants(_ node: AXUIElement, depth: Int = 16) -> [AXUIElement] {
    if depth == 0 { return [node] }
    let children: [AXUIElement] = attr(node, kAXChildrenAttribute) ?? []
    return [node] + children.flatMap { descendants($0, depth: depth - 1) }
}
func value(_ node: AXUIElement, _ key: String) -> String { attr(node,key) ?? "" }
var readDone = false
for _ in 0..<30 {
    let windows: [AXUIElement] = attr(app,kAXWindowsAttribute) ?? []
    let nodes = windows.flatMap { descendants($0) }
    if mode == "unavailable" {
        if nodes.contains(where: { value($0,kAXValueAttribute).contains("Install Python 3") }) {
            print("PASS packaged app displays invalid-interpreter error")
            exit(0)
        }
    } else if nodes.contains(where: { value($0,kAXTitleAttribute).contains("Synthetic activity") ||
        value($0,kAXValueAttribute).contains("Synthetic activity") || value($0,kAXDescriptionAttribute).contains("Synthetic activity") }) {
        if mode == "link" {
            guard let card = nodes.first(where: {
                value($0,kAXRoleAttribute) == "AXButton" &&
                (value($0,kAXTitleAttribute) + value($0,kAXDescriptionAttribute)).contains("Synthetic activity")
            }) else { fatalError("Missing prompt card button") }
            precondition(AXUIElementPerformAction(card,kAXPressAction as CFString) == .success)
            Thread.sleep(forTimeInterval: 0.4)
            let detailNodes = windows.flatMap { descendants($0) }
            let link = detailNodes.first(where: {
                guard value($0,kAXRoleAttribute) == "AXLink" else { return false }
                let url: URL? = attr($0,kAXURLAttribute)
                return url?.path == "/example/flightdeck-fixture/issues/384"
            })
            guard let link else { fatalError("Missing synthetic evidence link") }
            precondition(AXUIElementPerformAction(link,kAXPressAction as CFString) == .success)
            print("PASS activated the synthetic target=_blank evidence link in WebKit")
            exit(0)
        }
        guard let menu: AXUIElement = attr(app,kAXMenuBarAttribute) else { fatalError("No menubar") }
        let all = descendants(menu)
        func readZoom() -> Double? {
            let command = Process()
            let pipe = Pipe()
            command.executableURL = URL(fileURLWithPath: "/usr/bin/defaults")
            command.arguments = ["read", "me.neochro.Flightdeck", "pageZoom"]
            command.standardOutput = pipe
            command.standardError = FileHandle.nullDevice
            try? command.run()
            command.waitUntilExit()
            return String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8)
                .flatMap { Double($0.trimmingCharacters(in: .whitespacesAndNewlines)) }
        }
        func press(_ title: String) {
            guard let item = all.first(where: { value($0,kAXTitleAttribute) == title }) else { fatalError("Missing \(title)") }
            precondition(AXUIElementPerformAction(item,kAXPressAction as CFString) == .success)
            Thread.sleep(forTimeInterval: 0.3)
        }
        let initial = readZoom()
        defer {
            let reset = Process()
            reset.executableURL = URL(fileURLWithPath: "/usr/bin/defaults")
            reset.arguments = initial.map { ["write", "me.neochro.Flightdeck", "pageZoom", "-float", String($0)] }
                ?? ["delete", "me.neochro.Flightdeck", "pageZoom"]
            try? reset.run()
            reset.waitUntilExit()
        }
        for (title, key) in [("Zoom In","+"),("Zoom Out","-"),("Actual Size","0")] {
            guard let item = all.first(where: { value($0,kAXTitleAttribute) == title }) else { fatalError("Missing \(title)") }
            let actualKey = value(item,kAXMenuItemCmdCharAttribute)
            precondition(actualKey == key, "\(title) shortcut: \(actualKey)")
        }
        press("Actual Size")
        precondition(abs((readZoom() ?? 0) - 1) < 0.001)
        press("Zoom In")
        precondition(abs((readZoom() ?? 0) - 1.1) < 0.001)
        press("Zoom Out")
        precondition(abs((readZoom() ?? 0) - 1) < 0.001)
        print("PASS native WebKit rendered a synthetic prompt card; all three zoom bindings and menu actions verified")
        readDone = true
        break
    }
    Thread.sleep(forTimeInterval: 0.25)
}
if mode == "timeline", readDone { exit(0) }
let windows: [AXUIElement] = attr(app,kAXWindowsAttribute) ?? []
for node in windows.flatMap({ descendants($0, depth: 5) }).prefix(50) {
    print(value(node,kAXRoleAttribute), value(node,kAXTitleAttribute), value(node,kAXValueAttribute).prefix(60))
}
exit(1)
