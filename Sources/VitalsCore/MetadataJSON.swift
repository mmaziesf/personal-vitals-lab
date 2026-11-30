import Foundation

public enum JSONValue: Equatable, Sendable {
    case string(String)
    case double(Double)
    case int(Int)
    case bool(Bool)
}

public enum MetadataJSON {
    /// JSON object text with keys sorted. Nil when `pairs` is empty.
    public static func string(from pairs: [String: JSONValue]) throws -> String? {
        guard !pairs.isEmpty else { return nil }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        let data = try encoder.encode(Object(pairs: pairs))
        return String(decoding: data, as: UTF8.self)
    }

    private struct Object: Encodable {
        var pairs: [String: JSONValue]

        func encode(to encoder: Encoder) throws {
            var container = encoder.container(keyedBy: AnyKey.self)
            for key in pairs.keys.sorted() {
                try container.encode(pairs[key]!, forKey: AnyKey(key))
            }
        }
    }

    private struct AnyKey: CodingKey {
        var stringValue: String
        var intValue: Int? { nil }
        init?(stringValue: String) { self.stringValue = stringValue }
        init?(intValue: Int) { nil }
        init(_ value: String) { self.stringValue = value }
    }
}

extension JSONValue: Encodable {
    public func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case .string(let value):
            try container.encode(value)
        case .double(let value):
            try container.encode(value)
        case .int(let value):
            try container.encode(value)
        case .bool(let value):
            try container.encode(value)
        }
    }
}
