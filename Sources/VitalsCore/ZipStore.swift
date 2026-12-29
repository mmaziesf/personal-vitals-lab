import Foundation

/// ZIP archive using the store method (no compression).
///
/// iOS has no Parquet writer worth adding for a personal export, and a single zip
/// is what the share sheet can hand to Files or a computer. Python's `zipfile`
/// reads this format.
public enum ZipStore {
    public static func archive(files: [(name: String, data: Data)]) throws -> Data {
        var locals = Data()
        var central = Data()
        var entries: UInt16 = 0
        for file in files {
            let name = file.name.replacingOccurrences(of: "\\", with: "/")
            guard !name.isEmpty, !name.hasPrefix("/"), !name.contains("..") else {
                throw VitalsError.message("Refusing zip entry \(file.name).")
            }
            let nameData = Data(name.utf8)
            guard nameData.count <= Int(UInt16.max), file.data.count <= Int(UInt32.max) else {
                throw VitalsError.message("Zip entry \(name) is too large.")
            }
            let crc = CRC32.checksum(file.data)
            let offset = UInt32(locals.count)
            appendLocalHeader(
                to: &locals,
                name: nameData,
                crc: crc,
                size: UInt32(file.data.count)
            )
            locals.append(file.data)
            appendCentralHeader(
                to: &central,
                name: nameData,
                crc: crc,
                size: UInt32(file.data.count),
                offset: offset
            )
            entries += 1
        }
        var archive = locals
        let centralOffset = UInt32(archive.count)
        archive.append(central)
        appendEnd(
            to: &archive,
            entries: entries,
            centralSize: UInt32(central.count),
            centralOffset: centralOffset
        )
        return archive
    }

    public static func write(files: [(name: String, data: Data)], to url: URL) throws {
        let data = try archive(files: files)
        try data.write(to: url, options: .atomic)
    }

    /// Streams a zip from files on disk. Each entry is read twice in small chunks (once for the
    /// CRC and size, once to copy), so memory stays bounded no matter how large the export is.
    /// The byte layout matches `archive(files:)` exactly (store method, UTF-8 names).
    public static func writeArchive(entries: [(name: String, url: URL)], to url: URL, checkCancellation: () throws -> Void = {}) throws {
        let fm = FileManager.default
        try? fm.removeItem(at: url)
        guard fm.createFile(atPath: url.path, contents: nil) else {
            throw VitalsError.message("Could not create the export zip.")
        }
        let output = try FileHandle(forWritingTo: url)
        var finished = false
        defer {
            try? output.close()
            if !finished { try? fm.removeItem(at: url) }
        }
        var central = Data()
        var offset: UInt64 = 0
        var count: UInt16 = 0
        for entry in entries {
            try checkCancellation()
            let name = entry.name.replacingOccurrences(of: "\\", with: "/")
            guard !name.isEmpty, !name.hasPrefix("/"), !name.contains("..") else {
                throw VitalsError.message("Refusing zip entry \(entry.name).")
            }
            let nameData = Data(name.utf8)
            guard nameData.count <= Int(UInt16.max) else {
                throw VitalsError.message("Zip entry \(name) is too large.")
            }
            var crc: UInt32 = 0xFFFF_FFFF
            var size: UInt64 = 0
            try forEachChunk(of: entry.url) { chunk in
                CRC32.update(&crc, chunk)
                size += UInt64(chunk.count)
            }
            crc ^= 0xFFFF_FFFF
            guard size <= UInt64(UInt32.max), offset + size <= UInt64(UInt32.max) else {
                throw VitalsError.message("Zip entry \(name) is too large.")
            }
            var header = Data()
            appendLocalHeader(to: &header, name: nameData, crc: crc, size: UInt32(size))
            try output.write(contentsOf: header)
            try forEachChunk(of: entry.url) { chunk in
                try checkCancellation()
                try output.write(contentsOf: chunk)
            }
            appendCentralHeader(to: &central, name: nameData, crc: crc, size: UInt32(size), offset: UInt32(offset))
            offset += UInt64(header.count) + size
            count += 1
        }
        let centralOffset = offset
        guard centralOffset + UInt64(central.count) <= UInt64(UInt32.max) else {
            throw VitalsError.message("The export zip is too large.")
        }
        var tail = central
        appendEnd(to: &tail, entries: count, centralSize: UInt32(central.count), centralOffset: UInt32(centralOffset))
        try output.write(contentsOf: tail)
        try output.synchronize()
        finished = true
    }

    private static let chunkSize = 1 << 20

    private static func forEachChunk(of url: URL, _ body: (Data) throws -> Void) throws {
        let input = try FileHandle(forReadingFrom: url)
        defer { try? input.close() }
        while true {
            let done: Bool = try exportAutoreleasePool {
                guard let chunk = try input.read(upToCount: chunkSize), !chunk.isEmpty else { return true }
                try body(chunk)
                return false
            }
            if done { break }
        }
    }

    private static func appendLocalHeader(to data: inout Data, name: Data, crc: UInt32, size: UInt32) {
        data.appendLE(UInt32(0x0403_4B50))
        data.appendLE(UInt16(20))
        data.appendLE(UInt16(1 << 11))
        data.appendLE(UInt16(0))
        data.appendLE(UInt16(0))
        data.appendLE(UInt16(0))
        data.appendLE(crc)
        data.appendLE(size)
        data.appendLE(size)
        data.appendLE(UInt16(name.count))
        data.appendLE(UInt16(0))
        data.append(name)
    }

    private static func appendCentralHeader(
        to data: inout Data,
        name: Data,
        crc: UInt32,
        size: UInt32,
        offset: UInt32
    ) {
        data.appendLE(UInt32(0x0201_4B50))
        data.appendLE(UInt16(20))
        data.appendLE(UInt16(20))
        data.appendLE(UInt16(1 << 11))
        data.appendLE(UInt16(0))
        data.appendLE(UInt16(0))
        data.appendLE(UInt16(0))
        data.appendLE(crc)
        data.appendLE(size)
        data.appendLE(size)
        data.appendLE(UInt16(name.count))
        data.appendLE(UInt16(0))
        data.appendLE(UInt16(0))
        data.appendLE(UInt16(0))
        data.appendLE(UInt16(0))
        data.appendLE(UInt32(0))
        data.appendLE(offset)
        data.append(name)
    }

    private static func appendEnd(to data: inout Data, entries: UInt16, centralSize: UInt32, centralOffset: UInt32) {
        data.appendLE(UInt32(0x0605_4B50))
        data.appendLE(UInt16(0))
        data.appendLE(UInt16(0))
        data.appendLE(entries)
        data.appendLE(entries)
        data.appendLE(centralSize)
        data.appendLE(centralOffset)
        data.appendLE(UInt16(0))
    }
}

enum CRC32 {
    static func checksum(_ data: Data) -> UInt32 {
        var crc: UInt32 = 0xFFFF_FFFF
        update(&crc, data)
        return crc ^ 0xFFFF_FFFF
    }

    static func update(_ crc: inout UInt32, _ data: Data) {
        for byte in data {
            let index = Int((crc ^ UInt32(byte)) & 0xFF)
            crc = table[index] ^ (crc >> 8)
        }
    }

    private static let table: [UInt32] = (0..<256).map { index in
        var value = UInt32(index)
        for _ in 0..<8 {
            if value & 1 == 1 {
                value = (value >> 1) ^ 0xEDB8_8320
            } else {
                value >>= 1
            }
        }
        return value
    }
}

private extension Data {
    mutating func appendLE(_ value: UInt16) {
        append(UInt8(value & 0xFF))
        append(UInt8((value >> 8) & 0xFF))
    }

    mutating func appendLE(_ value: UInt32) {
        append(UInt8(value & 0xFF))
        append(UInt8((value >> 8) & 0xFF))
        append(UInt8((value >> 16) & 0xFF))
        append(UInt8((value >> 24) & 0xFF))
    }
}

/// `autoreleasepool` where the Objective-C runtime exists (Apple platforms); a plain call on Linux.
@inline(__always)
func exportAutoreleasePool<T>(_ body: () throws -> T) rethrows -> T {
    #if canImport(ObjectiveC)
    return try autoreleasepool { try body() }
    #else
    return try body()
    #endif
}
