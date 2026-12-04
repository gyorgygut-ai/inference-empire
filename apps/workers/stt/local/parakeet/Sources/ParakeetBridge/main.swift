import Foundation
import FluidAudio
import Vapor

struct TranscriptionRequest: Content {
    let audio_base64: String
}

struct TranscriptionResponse: Content {
    let text: String
}

actor ParakeetTranscriber {
    private let manager = AsrManager()

    func load() async throws {
        let models = try await AsrModels.downloadAndLoad(version: .v3)
        try await manager.loadModels(models)
    }

    func transcribe(_ audio: Data) async throws -> String {
        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("parakeet-\(UUID().uuidString).wav")
        try audio.write(to: url, options: .atomic)
        defer { try? FileManager.default.removeItem(at: url) }
        var decoderState = TdtDecoderState.make()
        return try await manager.transcribe(url, decoderState: &decoderState).text
    }
}

@main
enum ParakeetBridgeApp {
    static func main() async throws {
        let transcriber = ParakeetTranscriber()
        try await transcriber.load()

        let app = try await Application.make(.production)
        app.routes.defaultMaxBodySize = "32mb"
        app.http.server.configuration.hostname = "127.0.0.1"
        app.http.server.configuration.port = Environment.get("PORT").flatMap(Int.init) ?? 18765

        app.get("health") { _ async -> [String: String] in
            ["status": "ok"]
        }
        app.post("transcribe") { request async throws -> TranscriptionResponse in
            let payload = try request.content.decode(TranscriptionRequest.self)
            guard let audio = Data(base64Encoded: payload.audio_base64), !audio.isEmpty else {
                throw Abort(.unprocessableEntity, reason: "Invalid audio payload")
            }
            let text = try await transcriber.transcribe(audio)
            guard !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                throw Abort(.unprocessableEntity, reason: "Transcription was empty")
            }
            return TranscriptionResponse(text: text)
        }

        do {
            try await app.execute()
        } catch {
            try? await app.asyncShutdown()
            throw error
        }
        try await app.asyncShutdown()
    }
}
