// swift-tools-version: 6.1

import PackageDescription

// Core is the Linux-testable half of Personal Vitals Lab.
// HealthKit calls live behind `#if canImport(HealthKit)` and are not part of `swift test` on Linux.
// Swift language mode is v5 so HealthKit's callback-based APIs stay buildable; GRDB 7 supplies the database.
let package = Package(
    name: "VitalsCore",
    platforms: [
        .iOS(.v17),
        .watchOS(.v10),
        .macOS(.v14),
    ],
    products: [
        .library(name: "VitalsCore", targets: ["VitalsCore"]),
    ],
    dependencies: [
        .package(url: "https://github.com/groue/GRDB.swift.git", exact: "7.12.1"),
    ],
    targets: [
        .target(
            name: "VitalsCore",
            dependencies: [
                .product(name: "GRDB", package: "GRDB.swift"),
            ],
            swiftSettings: [
                .swiftLanguageMode(.v5),
            ]
        ),
        .testTarget(
            name: "VitalsCoreTests",
            dependencies: ["VitalsCore"],
            swiftSettings: [
                .swiftLanguageMode(.v5),
            ]
        ),
    ]
)
