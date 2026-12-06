// swift-tools-version:5.10
import PackageDescription

let package = Package(
    name: "Flightdeck",
    platforms: [.macOS(.v14)],
    targets: [.executableTarget(name: "Flightdeck")]
)
