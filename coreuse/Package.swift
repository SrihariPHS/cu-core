// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "coreuse",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(
            name: "Coreuse",
            path: "Sources/Coreuse",
            linkerSettings: [
                .linkedFramework("AppKit"),
                .linkedFramework("ApplicationServices"),
                .linkedFramework("CoreGraphics"),
                .linkedFramework("ScreenCaptureKit"),
                .linkedFramework("ImageIO"),
            ]
        )
    ]
)
