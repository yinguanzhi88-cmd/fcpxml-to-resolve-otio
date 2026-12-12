import Foundation

struct ConverterRunner {
    static let searchPaths = [
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/Library/Frameworks/Python.framework/Versions/3.11/bin",
        "/Library/Frameworks/Python.framework/Versions/3.12/bin",
        "/usr/bin",
        "/bin",
        "/usr/sbin",
        "/sbin",
    ]

    static func findPython() -> String? {
        let candidates = [
            "/Library/Frameworks/Python.framework/Versions/3.11/bin/python3",
            "/Library/Frameworks/Python.framework/Versions/3.12/bin/python3",
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
            "/usr/bin/python3",
        ]
        let fm = FileManager.default
        return candidates.first { fm.isExecutableFile(atPath: $0) }
    }

    static func findFFprobe() -> String? {
        let candidates = [
            "/opt/homebrew/bin/ffprobe",
            "/usr/local/bin/ffprobe",
            "/opt/homebrew/opt/ffmpeg/bin/ffprobe",
            "/usr/local/opt/ffmpeg/bin/ffprobe",
        ]
        let fm = FileManager.default
        return candidates.first { fm.isExecutableFile(atPath: $0) }
    }

    static func findScriptURL() -> URL? {
        if let bundled = Bundle.main.url(forResource: "fcpxml_to_otio", withExtension: "py") {
            return bundled
        }
        let fm = FileManager.default
        let cwdScript = URL(fileURLWithPath: fm.currentDirectoryPath)
            .appendingPathComponent("Resources/fcpxml_to_otio.py")
        if fm.fileExists(atPath: cwdScript.path) {
            return cwdScript
        }
        let repoRelative = Bundle.main.bundleURL
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Resources/fcpxml_to_otio.py")
        if fm.fileExists(atPath: repoRelative.path) {
            return repoRelative
        }
        return nil
    }

    static func normalizeInputURL(_ url: URL) -> URL? {
        let fm = FileManager.default
        var isDir: ObjCBool = false
        guard fm.fileExists(atPath: url.path, isDirectory: &isDir) else {
            return nil
        }
        let ext = url.pathExtension.lowercased()
        if ext == "fcpxmld", isDir.boolValue {
            let info = url.appendingPathComponent("Info.fcpxml")
            return fm.fileExists(atPath: info.path) ? url : nil
        }
        if ext == "fcpxml", !isDir.boolValue {
            if url.lastPathComponent == "Info.fcpxml",
               url.deletingLastPathComponent().pathExtension.lowercased() == "fcpxmld" {
                return url.deletingLastPathComponent()
            }
            return url
        }
        if isDir.boolValue {
            let info = url.appendingPathComponent("Info.fcpxml")
            if fm.fileExists(atPath: info.path) {
                return url
            }
        }
        return nil
    }

    static func suggestedOutputURL(for inputURL: URL) -> URL {
        let parent = inputURL.deletingLastPathComponent()
        let base = inputURL.deletingPathExtension().lastPathComponent
        return parent.appendingPathComponent("\(base)_扁平化.otio")
    }

    static func convert(
        inputURL: URL,
        outputURL: URL,
        mediaRootURL: URL?,
        includeTitles: Bool = true,
        includeDisabledTitles: Bool = false,
        stripAudio: Bool = true
    ) throws -> ConversionReport {
        guard let pythonPath = findPython() else {
            throw ConversionError.pythonNotFound
        }
        guard let scriptURL = findScriptURL() else {
            throw ConversionError.scriptNotFound
        }
        guard let normalizedInput = normalizeInputURL(inputURL) else {
            throw ConversionError.invalidInput("请选择有效的 .fcpxmld 包或 .fcpxml 文件。")
        }

        let process = Process()
        process.executableURL = URL(fileURLWithPath: pythonPath)

        var args = [
            scriptURL.path,
            normalizedInput.path,
            outputURL.path,
            includeTitles ? "--include-titles" : "--no-titles",
            includeDisabledTitles ? "--include-disabled-titles" : "--no-disabled-titles",
            stripAudio ? "--strip-audio" : "--keep-audio",
            "--json-report",
        ]
        if let mediaRoot = mediaRootURL, !mediaRoot.path.isEmpty {
            args.append(contentsOf: ["--media-root", mediaRoot.path])
        }
        process.arguments = args

        var env = ProcessInfo.processInfo.environment
        let existingPath = env["PATH"] ?? ""
        env["PATH"] = (searchPaths + [existingPath]).filter { !$0.isEmpty }.joined(separator: ":")
        env["PYTHONIOENCODING"] = "utf-8"
        process.environment = env

        let stdoutPipe = Pipe()
        let stderrPipe = Pipe()
        process.standardOutput = stdoutPipe
        process.standardError = stderrPipe

        try process.run()
        let outData = stdoutPipe.fileHandleForReading.readDataToEndOfFile()
        let errData = stderrPipe.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()

        let outStr = String(data: outData, encoding: .utf8) ?? ""
        let errStr = String(data: errData, encoding: .utf8) ?? ""

        guard process.terminationStatus == 0 else {
            let detail = errStr.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                ? outStr
                : errStr
            throw ConversionError.processFailed(detail)
        }

        let lastLine = outStr
            .split(whereSeparator: \.isNewline)
            .last
            .map(String.init) ?? outStr

        guard let jsonData = lastLine.data(using: .utf8) else {
            throw ConversionError.invalidOutput(outStr)
        }

        do {
            return try JSONDecoder().decode(ConversionReport.self, from: jsonData)
        } catch {
            throw ConversionError.invalidOutput("\(error.localizedDescription)\n原始输出：\(outStr)")
        }
    }
}
