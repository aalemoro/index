//
//  ModelClient.swift
//  Index
//
//  Talking to an OpenAI-compatible chat-completions endpoint.
//
//  NVIDIA NIM, together with most other hosted inference providers, speaks this
//  protocol, so one client covers all of them and switching provider is a
//  setting rather than a rewrite. That matters beyond convenience: a colleague
//  without an NVIDIA key can re-run the same schema against a different
//  endpoint and compare.
//
//  Structured output is negotiated rather than assumed. Providers differ in
//  which of `response_format: json_schema`, `response_format: json_object` and
//  NVIDIA's `nvext.guided_json` they accept, and a rejected request returns an
//  unhelpful 400. The client tries them in decreasing order of strictness,
//  remembers which one the endpoint accepted, and falls back to prompt-only.
//

import Foundation

/// Everything needed to identify the model that produced a run.
struct BackendInfo: Codable, Hashable {
    var provider: String
    var model: String
    var temperature: Double
    var topP: Double
    var seed: Int?
    var maxTokens: Int
    var endpoint: String

    var summary: String {
        "\(provider):\(model) (T=\(temperature), seed=\(seed.map(String.init) ?? "none"))"
    }

    enum CodingKeys: String, CodingKey {
        case provider, model, temperature, endpoint, seed
        case topP = "top_p"
        case maxTokens = "max_tokens"
    }
}

/// A single model response.
struct Completion {
    let text: String
    let promptTokens: Int
    let completionTokens: Int
    let finishReason: String

    /// True when the model ran out of budget mid-answer. Worth surfacing: a
    /// truncated response is the most common cause of a JSON parse failure, and
    /// raising the token limit fixes it.
    var wasTruncated: Bool {
        finishReason == "length" || finishReason == "max_tokens"
    }
}

enum ModelError: LocalizedError {
    case missingKey
    case http(status: Int, body: String)
    case transport(String)
    case malformedResponse(String)

    var errorDescription: String? {
        switch self {
        case .missingKey:
            return "No API key. Add one in Settings. Keys from build.nvidia.com start with 'nvapi-'."
        case .http(let status, let body):
            return "The provider returned \(status): \(body)"
        case .transport(let message):
            return "Could not reach the provider: \(message)"
        case .malformedResponse(let detail):
            return "The provider's response could not be read: \(detail)"
        }
    }
}

/// Presets for the providers Index knows about.
struct Provider: Identifiable, Hashable {
    let id: String
    let label: String
    let baseURL: String
    let keychainHint: String
    let defaultModel: String

    static let nim = Provider(
        id: "nvidia-nim",
        label: "NVIDIA NIM",
        baseURL: "https://integrate.api.nvidia.com/v1",
        keychainHint: "Get a key at build.nvidia.com. Keys start with 'nvapi-'.",
        defaultModel: "meta/llama-3.3-70b-instruct"
    )

    static let openAICompatible = Provider(
        id: "openai-compatible",
        label: "Other OpenAI-compatible",
        baseURL: "",
        keychainHint: "Any endpoint exposing /v1/chat/completions.",
        defaultModel: ""
    )

    static let all: [Provider] = [.nim, .openAICompatible]
}

/// Models on build.nvidia.com that behave well on long-context, JSON-constrained
/// extraction. Availability changes over time; `refreshModels()` asks the
/// endpoint what it actually serves today.
enum RecommendedModels {
    static let notes: [String: String] = [
        "nvidia/llama-3.3-nemotron-super-49b-v1": "Strong default. Long context, reliable JSON.",
        "meta/llama-3.3-70b-instruct": "Widely replicated baseline, good for robustness checks.",
        "qwen/qwen2.5-7b-instruct": "Cheap first pass over a large corpus.",
        "mistralai/mistral-small-24b-instruct": "Fast, good on European-language filings.",
    ]
}

actor ModelClient {

    private enum JSONMode: String, CaseIterable {
        case jsonSchema, jsonObject, nvext, prompt
    }

    private let apiKey: String
    private let baseURL: URL
    private let session: URLSession
    private var negotiatedMode: JSONMode?

    let info: BackendInfo

    init(provider: Provider,
         model: String,
         apiKey: String,
         baseURL: String? = nil,
         temperature: Double = 0,
         seed: Int? = 0,
         maxTokens: Int = 1536,
         timeout: TimeInterval = 120) throws {
        guard !apiKey.isEmpty else { throw ModelError.missingKey }
        let root = (baseURL?.isEmpty == false ? baseURL! : provider.baseURL)
            .trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard let url = URL(string: root) else {
            throw ModelError.transport("'\(root)' is not a valid endpoint URL.")
        }
        self.apiKey = apiKey
        self.baseURL = url

        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = timeout
        configuration.waitsForConnectivity = true
        self.session = URLSession(configuration: configuration)

        self.info = BackendInfo(provider: provider.id, model: model,
                                temperature: temperature, topP: 1, seed: seed,
                                maxTokens: maxTokens, endpoint: root)
    }

    /// Which structured-output mechanism this endpoint accepted, once known.
    var structuredOutputMode: String? { negotiatedMode?.rawValue }

    // MARK: - Completions

    /// Send one request.
    ///
    /// The JSON Schema is built here from `fields` rather than passed in, so
    /// nothing crosses the actor boundary except `Sendable` value types. A
    /// `[String: Any]` argument compiles today and becomes an error the moment
    /// strict concurrency is switched on.
    func complete(system: String, user: String, fields: [FieldSpec]) async throws -> Completion {
        let jsonSchema: [String: Any]? = fields.isEmpty ? nil : Prompts.jsonSchema(for: fields)
        let modes: [JSONMode] = negotiatedMode.map { [$0] }
            ?? (jsonSchema == nil ? [.prompt] : JSONMode.allCases)

        var lastError: Error?
        for mode in modes {
            do {
                let payload = body(system: system, user: user, mode: mode, jsonSchema: jsonSchema)
                let completion = try await post(payload)
                negotiatedMode = mode
                return completion
            } catch ModelError.http(let status, let body) where status >= 400 && status < 500 {
                // A 4xx here means the endpoint rejected the structured-output
                // mechanism, not the prompt. Step down and try the next one.
                lastError = ModelError.http(status: status, body: body)
                continue
            }
        }
        throw lastError ?? ModelError.transport("no structured-output mode was accepted")
    }

    /// Model identifiers the endpoint currently offers, sorted.
    func availableModels() async throws -> [String] {
        var request = URLRequest(url: baseURL.appendingPathComponent("models"))
        request.setValue("Bearer \(apiKey)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Accept")

        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else {
            throw ModelError.transport("no HTTP response")
        }
        guard http.statusCode < 400 else {
            throw ModelError.http(status: http.statusCode, body: Self.shorten(data))
        }
        guard let root = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              let entries = root["data"] as? [[String: Any]] else {
            throw ModelError.malformedResponse("no 'data' array in the models response")
        }
        return entries.compactMap { $0["id"] as? String }.sorted()
    }

    // MARK: - Requests

    private func body(system: String,
                      user: String,
                      mode: JSONMode,
                      jsonSchema: [String: Any]?) -> [String: Any] {
        var payload: [String: Any] = [
            "model": info.model,
            "messages": [
                ["role": "system", "content": system],
                ["role": "user", "content": user],
            ],
            "temperature": info.temperature,
            "top_p": info.topP,
            "max_tokens": info.maxTokens,
            "stream": false,
        ]
        if let seed = info.seed { payload["seed"] = seed }

        guard let schema = jsonSchema, mode != .prompt else { return payload }
        switch mode {
        case .jsonSchema:
            payload["response_format"] = [
                "type": "json_schema",
                "json_schema": ["name": "extraction", "strict": true, "schema": schema],
            ]
        case .jsonObject:
            payload["response_format"] = ["type": "json_object"]
        case .nvext:
            payload["nvext"] = ["guided_json": schema]
        case .prompt:
            break
        }
        return payload
    }

    /// POST with retries for rate limits and transient server errors.
    private func post(_ payload: [String: Any], attempt: Int = 0) async throws -> Completion {
        var request = URLRequest(url: baseURL.appendingPathComponent("chat/completions"))
        request.httpMethod = "POST"
        request.setValue("Bearer \(apiKey)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("index-macos/1.0", forHTTPHeaderField: "User-Agent")
        request.httpBody = try JSONSerialization.data(withJSONObject: payload)

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            guard attempt < 4 else { throw ModelError.transport(error.localizedDescription) }
            try await Task.sleep(nanoseconds: UInt64(pow(2.0, Double(attempt))) * 1_000_000_000)
            return try await post(payload, attempt: attempt + 1)
        }

        guard let http = response as? HTTPURLResponse else {
            throw ModelError.transport("no HTTP response")
        }

        if http.statusCode == 429 || http.statusCode >= 500 {
            guard attempt < 4 else {
                throw ModelError.http(status: http.statusCode, body: Self.shorten(data))
            }
            let retryAfter = (http.value(forHTTPHeaderField: "Retry-After")
                .flatMap(Double.init)) ?? pow(2.0, Double(attempt))
            try await Task.sleep(nanoseconds: UInt64(min(retryAfter, 30)) * 1_000_000_000)
            return try await post(payload, attempt: attempt + 1)
        }
        guard http.statusCode < 400 else {
            throw ModelError.http(status: http.statusCode, body: Self.shorten(data))
        }

        return try Self.parse(data)
    }

    private static func parse(_ data: Data) throws -> Completion {
        guard let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let choices = root["choices"] as? [[String: Any]],
              let first = choices.first,
              let message = first["message"] as? [String: Any] else {
            throw ModelError.malformedResponse(shorten(data))
        }
        let usage = root["usage"] as? [String: Any] ?? [:]
        return Completion(
            text: message["content"] as? String ?? "",
            promptTokens: usage["prompt_tokens"] as? Int ?? 0,
            completionTokens: usage["completion_tokens"] as? Int ?? 0,
            finishReason: first["finish_reason"] as? String ?? ""
        )
    }

    private static func shorten(_ data: Data, limit: Int = 400) -> String {
        let text = String(data: data, encoding: .utf8) ?? "<binary>"
        let flat = text.split(whereSeparator: \.isWhitespace).joined(separator: " ")
        return flat.count <= limit ? flat : String(flat.prefix(limit)) + "..."
    }
}
