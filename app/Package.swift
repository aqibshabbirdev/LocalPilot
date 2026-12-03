// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "MiniClaude",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(name: "MiniClaude", path: "Sources/MiniClaude")
    ]
)
