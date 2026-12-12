import AppKit
import Foundation
import SwiftUI
import UniformTypeIdentifiers

@MainActor
final class AppState: ObservableObject {
    static let shared = AppState()

    private enum DefaultsKey {
        static let mediaRootPath = "FCPXML2OTIO.lastMediaRootPath"
        static let autoConvertOnDrop = "FCPXML2OTIO.autoConvertOnDrop"
        static let includeTitles = "FCPXML2OTIO.includeTitles"
        static let includeDisabledTitles = "FCPXML2OTIO.includeDisabledTitles"
        static let stripAudio = "FCPXML2OTIO.stripAudio"
    }

    @Published var inputURLs: [URL] = []
    @Published var customOutputURL: URL?
    @Published var mediaRootURL: URL? {
        didSet {
            UserDefaults.standard.set(mediaRootURL?.path, forKey: DefaultsKey.mediaRootPath)
        }
    }
    @Published var autoConvertOnDrop: Bool {
        didSet {
            UserDefaults.standard.set(autoConvertOnDrop, forKey: DefaultsKey.autoConvertOnDrop)
        }
    }
    @Published var includeTitles: Bool {
        didSet {
            UserDefaults.standard.set(includeTitles, forKey: DefaultsKey.includeTitles)
        }
    }
    @Published var includeDisabledTitles: Bool {
        didSet {
            UserDefaults.standard.set(includeDisabledTitles, forKey: DefaultsKey.includeDisabledTitles)
        }
    }
    @Published var stripAudio: Bool {
        didSet {
            UserDefaults.standard.set(stripAudio, forKey: DefaultsKey.stripAudio)
        }
    }

    @Published var isConverting = false
    @Published var statusText = "等待选择或拖入 .fcpxmld / .fcpxml"
    @Published var errorMessage: String?
    @Published var reports: [ConversionReport] = []
    @Published var selectedReportID: UUID?

    let ffprobeAvailable: Bool
    let pythonPath: String?

    private init() {
        self.ffprobeAvailable = ConverterRunner.findFFprobe() != nil
        self.pythonPath = ConverterRunner.findPython()
        if let saved = UserDefaults.standard.string(forKey: DefaultsKey.mediaRootPath),
           FileManager.default.fileExists(atPath: saved) {
            self.mediaRootURL = URL(fileURLWithPath: saved)
        }
        self.autoConvertOnDrop = UserDefaults.standard.bool(forKey: DefaultsKey.autoConvertOnDrop)
        self.includeTitles = UserDefaults.standard.object(forKey: DefaultsKey.includeTitles) == nil
            ? true
            : UserDefaults.standard.bool(forKey: DefaultsKey.includeTitles)
        self.includeDisabledTitles = UserDefaults.standard.bool(forKey: DefaultsKey.includeDisabledTitles)
        self.stripAudio = UserDefaults.standard.object(forKey: DefaultsKey.stripAudio) == nil
            ? true
            : UserDefaults.standard.bool(forKey: DefaultsKey.stripAudio)
    }

    var selectedReport: ConversionReport? {
        reports.first { $0.id == selectedReportID } ?? reports.first
    }

    var isSingleInput: Bool {
        inputURLs.count == 1
    }

    var effectiveSingleOutputPath: String {
        guard let first = inputURLs.first else { return "" }
        if isSingleInput, let custom = customOutputURL {
            return custom.path
        }
        return ConverterRunner.suggestedOutputURL(for: first).path
    }

    func handleIncomingURLs(_ urls: [URL], fromExternalOpen: Bool = false) {
        var validInputs: [URL] = []
        var candidateMediaDir: URL?

        for url in urls {
            if let norm = ConverterRunner.normalizeInputURL(url) {
                if !validInputs.contains(norm) {
                    validInputs.append(norm)
                }
            } else {
                var isDir: ObjCBool = false
                if FileManager.default.fileExists(atPath: url.path, isDirectory: &isDir), isDir.boolValue {
                    candidateMediaDir = url
                }
            }
        }

        if let mediaDir = candidateMediaDir, validInputs.isEmpty {
            mediaRootURL = mediaDir
            errorMessage = nil
            statusText = "已设置原片目录：\(mediaDir.lastPathComponent)"
            return
        }

        guard !validInputs.isEmpty else {
            errorMessage = "未识别到有效的 .fcpxmld 包或 .fcpxml 文件。"
            return
        }

        inputURLs = validInputs
        customOutputURL = validInputs.count == 1 ? ConverterRunner.suggestedOutputURL(for: validInputs[0]) : nil
        errorMessage = nil
        statusText = validInputs.count == 1
            ? "已就绪：\(validInputs[0].lastPathComponent)"
            : "已添加 \(validInputs.count) 个工程文件，等待转换"

        if autoConvertOnDrop || fromExternalOpen {
            startConversion()
        }
    }

    func chooseInputFiles() {
        let panel = NSOpenPanel()
        panel.title = "选择 Final Cut Pro XML (.fcpxmld / .fcpxml)"
        panel.message = "可选择单个或多个 .fcpxmld 包或 .fcpxml 文件"
        panel.canChooseFiles = true
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = true
        panel.treatsFilePackagesAsDirectories = false

        if panel.runModal() == .OK {
            handleIncomingURLs(panel.urls)
        }
    }

    func chooseMediaRoot() {
        let panel = NSOpenPanel()
        panel.title = "选择原片素材根目录（可选）"
        panel.message = "用于通过 ffprobe 自动校验原片真实帧率与时间码"
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false

        if panel.runModal() == .OK, let url = panel.url {
            mediaRootURL = url
        }
    }

    func chooseCustomOutput() {
        guard let first = inputURLs.first, isSingleInput else { return }
        let suggested = customOutputURL ?? ConverterRunner.suggestedOutputURL(for: first)
        let panel = NSSavePanel()
        panel.title = "选择输出 .otio 文件位置"
        panel.directoryURL = suggested.deletingLastPathComponent()
        panel.nameFieldStringValue = suggested.lastPathComponent
        panel.allowedContentTypes = [UTType(filenameExtension: "otio") ?? .json]

        if panel.runModal() == .OK, let url = panel.url {
            customOutputURL = url
        }
    }

    func clearMediaRoot() {
        mediaRootURL = nil
    }

    func clearInputs() {
        inputURLs = []
        customOutputURL = nil
        reports = []
        selectedReportID = nil
        errorMessage = nil
        statusText = "等待选择或拖入 .fcpxmld / .fcpxml"
    }

    func startConversion() {
        guard !inputURLs.isEmpty, !isConverting else { return }

        let targets: [(URL, URL)] = inputURLs.map { inURL in
            let outURL: URL
            if inputURLs.count == 1, let custom = customOutputURL {
                outURL = custom
            } else {
                outURL = ConverterRunner.suggestedOutputURL(for: inURL)
            }
            return (inURL, outURL)
        }
        let mediaDir = mediaRootURL
        let withTitles = includeTitles
        let withDisabledTitles = includeDisabledTitles
        let dropAudio = stripAudio

        isConverting = true
        errorMessage = nil
        reports = []
        selectedReportID = nil
        statusText = "正在解析并生成 Resolve 原生 OTIO..."

        Task.detached(priority: .userInitiated) {
            var produced: [ConversionReport] = []
            do {
                for (index, pair) in targets.enumerated() {
                    let filename = pair.0.lastPathComponent
                    await MainActor.run {
                        self.statusText = "正在转换 (\(index + 1)/\(targets.count))：\(filename)"
                    }
                    let report = try ConverterRunner.convert(
                        inputURL: pair.0,
                        outputURL: pair.1,
                        mediaRootURL: mediaDir,
                        includeTitles: withTitles,
                        includeDisabledTitles: withDisabledTitles,
                        stripAudio: dropAudio
                    )
                    produced.append(report)
                }

                let finalReports = produced
                await MainActor.run {
                    self.reports = finalReports
                    self.selectedReportID = finalReports.first?.id
                    self.isConverting = false
                    if finalReports.count == 1, let r = finalReports.first {
                        self.statusText = "转换完成：\(URL(fileURLWithPath: r.outputPath).lastPathComponent)（\(r.clipCount) 个镜头，\(r.nestedStackCount) 个复合片段）"
                    } else {
                        self.statusText = "全部 \(finalReports.count) 个文件转换完成"
                    }
                }
            } catch {
                await MainActor.run {
                    self.isConverting = false
                    self.errorMessage = error.localizedDescription
                    self.statusText = "转换失败"
                }
            }
        }
    }

    func revealInFinder(_ path: String) {
        let url = URL(fileURLWithPath: path)
        NSWorkspace.shared.activateFileViewerSelecting([url])
    }

    func copyToClipboard(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        statusText = "已复制输出路径到剪贴板"
    }
}
