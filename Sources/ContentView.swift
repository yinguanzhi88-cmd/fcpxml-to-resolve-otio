import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct ContentView: View {
    @ObservedObject var state: AppState
    @State private var isDropTargeted = false
    @State private var isMediaDropTargeted = false

    var body: some View {
        VStack(spacing: 14) {
            headerBar

            HStack(alignment: .top, spacing: 14) {
                inputDropCard
                mediaAndOutputCard
            }

            actionBar

            if let errorMessage = state.errorMessage {
                errorBanner(errorMessage)
            }

            if !state.reports.isEmpty {
                reportSection
            } else {
                emptyHintSection
            }
        }
        .padding(18)
        .frame(minWidth: 900, minHeight: 640)
        .background(Color(nsColor: .windowBackgroundColor))
    }

    private var headerBar: some View {
        HStack(alignment: .center, spacing: 12) {
            Image(systemName: "film.stack")
                .font(.system(size: 26, weight: .semibold))
                .foregroundStyle(.tint)
                .frame(width: 42, height: 42)
                .background(Color.accentColor.opacity(0.12), in: RoundedRectangle(cornerRadius: 10))

            VStack(alignment: .leading, spacing: 2) {
                Text("FCPXML → DaVinci Resolve 原生 OTIO")
                    .font(.title3.weight(.semibold))
                Text("扁平化多机位 · 解包复合容器 · 字幕与平滑剪接 · 光流 / ML 变速映射（免复合片段 · 支持远程调色）")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }

            Spacer()

            if let kofiURL = URL(string: "https://ko-fi.com/skymusiclee") {
                Link(destination: kofiURL) {
                    Label("Ko-fi 赞赏", systemImage: "cup.and.saucer.fill")
                        .font(.caption.weight(.medium))
                        .foregroundStyle(.pink)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 5)
                        .background(Color.pink.opacity(0.1), in: Capsule())
                        .overlay(Capsule().stroke(Color.pink.opacity(0.25), lineWidth: 1))
                }
                .help("开源免费工具，欢迎通过 Ko-fi 支持作者")
            }

            HStack(spacing: 6) {
                Circle()
                    .fill(state.ffprobeAvailable ? Color.green : Color.orange)
                    .frame(width: 8, height: 8)
                Text(state.ffprobeAvailable ? "ffprobe 就绪" : "未检测到 ffprobe（回退 XML 元数据）")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 5)
            .background(Color(nsColor: .controlBackgroundColor), in: Capsule())
            .overlay(Capsule().stroke(Color.primary.opacity(0.08), lineWidth: 1))
        }
    }

    private var inputDropCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Label("1. 输入 FCPXML / FCPXMLD", systemImage: "doc.badge.arrow.up")
                    .font(.headline)
                Spacer()
                if !state.inputURLs.isEmpty {
                    Button("清空") {
                        state.clearInputs()
                    }
                    .buttonStyle(.borderless)
                    .font(.caption)
                }
                Button("选择文件...") {
                    state.chooseInputFiles()
                }
                .controlSize(.small)
            }

            ZStack {
                RoundedRectangle(cornerRadius: 10)
                    .strokeBorder(
                        isDropTargeted ? Color.accentColor : Color.secondary.opacity(0.3),
                        style: StrokeStyle(lineWidth: isDropTargeted ? 2 : 1.2, dash: [6, 4])
                    )
                    .background(
                        RoundedRectangle(cornerRadius: 10)
                            .fill(isDropTargeted ? Color.accentColor.opacity(0.08) : Color(nsColor: .controlBackgroundColor).opacity(0.6))
                    )

                if state.inputURLs.isEmpty {
                    VStack(spacing: 6) {
                        Image(systemName: "arrow.down.doc")
                            .font(.system(size: 26))
                            .foregroundStyle(isDropTargeted ? Color.accentColor : Color.secondary)
                        Text("将 .fcpxmld 包或 .fcpxml 文件拖放到此处")
                            .font(.subheadline.weight(.medium))
                        Text("支持多文件批量拖入，也可直接拖到程序坞图标")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    .padding(.vertical, 16)
                } else {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 6) {
                            ForEach(state.inputURLs, id: \.path) { url in
                                HStack(spacing: 8) {
                                    Image(systemName: url.pathExtension.lowercased() == "fcpxmld" ? "shippingbox.fill" : "doc.text.fill")
                                        .foregroundStyle(.tint)
                                    VStack(alignment: .leading, spacing: 1) {
                                        Text(url.lastPathComponent)
                                            .font(.callout.weight(.medium))
                                            .lineLimit(1)
                                        Text(url.deletingLastPathComponent().path)
                                            .font(.caption2)
                                            .foregroundStyle(.secondary)
                                            .lineLimit(1)
                                            .truncationMode(.middle)
                                    }
                                    Spacer()
                                }
                                .padding(.horizontal, 8)
                                .padding(.vertical, 5)
                                .background(Color(nsColor: .windowBackgroundColor), in: RoundedRectangle(cornerRadius: 6))
                            }
                        }
                        .padding(8)
                    }
                }
            }
            .frame(height: 112)
            .onDrop(of: [.fileURL], isTargeted: $isDropTargeted) { providers in
                extractDroppedURLs(from: providers) { urls in
                    state.handleIncomingURLs(urls)
                }
                return true
            }
        }
        .padding(12)
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.45), in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.primary.opacity(0.07), lineWidth: 1))
    }

    private var mediaAndOutputCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Label("2. 原片目录（可选）与输出", systemImage: "folder.badge.gearshape")
                    .font(.headline)
                Spacer()
                if state.mediaRootURL != nil {
                    Button("清除") {
                        state.clearMediaRoot()
                    }
                    .buttonStyle(.borderless)
                    .font(.caption)
                }
                Button("选择原片目录...") {
                    state.chooseMediaRoot()
                }
                .controlSize(.small)
            }

            mediaDropBox
            outputPathRow
        }
        .padding(12)
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.45), in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.primary.opacity(0.07), lineWidth: 1))
    }

    private var mediaDropBox: some View {
        let borderColor: Color = isMediaDropTargeted ? Color.accentColor : Color.secondary.opacity(0.25)
        let fillColor: Color = isMediaDropTargeted ? Color.accentColor.opacity(0.08) : Color(nsColor: .controlBackgroundColor).opacity(0.6)
        let iconName = state.mediaRootURL == nil ? "externaldrive.badge.questionmark" : "externaldrive.fill.badge.checkmark"
        let iconColor: Color = state.mediaRootURL == nil ? Color.secondary : Color.green

        return ZStack {
            RoundedRectangle(cornerRadius: 8)
                .strokeBorder(borderColor, style: StrokeStyle(lineWidth: isMediaDropTargeted ? 2 : 1, dash: [5, 3]))
                .background(RoundedRectangle(cornerRadius: 8).fill(fillColor))

            HStack(spacing: 8) {
                Image(systemName: iconName)
                    .font(.title3)
                    .foregroundStyle(iconColor)

                VStack(alignment: .leading, spacing: 2) {
                    if let media = state.mediaRootURL {
                        Text(media.lastPathComponent)
                            .font(.callout.weight(.medium))
                            .lineLimit(1)
                        Text(media.path)
                            .font(.caption2)
                            .foregroundStyle(Color.secondary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    } else {
                        Text("未指定原片目录（可拖入素材文件夹）")
                            .font(.callout)
                        Text("连着原片硬盘时建议指定，可自动 ffprobe 校验真实帧率与时间码")
                            .font(.caption2)
                            .foregroundStyle(Color.secondary)
                    }
                }
                Spacer()
            }
            .padding(.horizontal, 10)
        }
        .frame(height: 54)
        .onDrop(of: [.fileURL], isTargeted: $isMediaDropTargeted) { providers in
            extractDroppedURLs(from: providers) { urls in
                if let first = urls.first {
                    var isDir: ObjCBool = false
                    if FileManager.default.fileExists(atPath: first.path, isDirectory: &isDir), isDir.boolValue,
                       ConverterRunner.normalizeInputURL(first) == nil {
                        state.mediaRootURL = first
                        state.statusText = "已设置原片目录：\(first.lastPathComponent)"
                    } else {
                        state.handleIncomingURLs(urls)
                    }
                }
            }
            return true
        }
    }

    private var outputPathRow: some View {
        HStack(spacing: 8) {
            Text("输出路径：")
                .font(.caption)
                .foregroundStyle(Color.secondary)
            if state.inputURLs.isEmpty {
                Text("默认在输入文件同目录生成 <工程名>_扁平化.otio")
                    .font(.caption)
                    .foregroundStyle(Color.secondary)
            } else if state.isSingleInput {
                Text(state.effectiveSingleOutputPath)
                    .font(.caption.monospaced())
                    .lineLimit(1)
                    .truncationMode(.middle)
                Spacer()
                Button("更改...") {
                    state.chooseCustomOutput()
                }
                .controlSize(.small)
            } else {
                Text("批量输出到各自所在目录（<工程名>_扁平化.otio）")
                    .font(.caption)
                Spacer()
            }
        }
        .frame(height: 48)
    }

    private var actionBar: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 14) {
                Toggle("包含字幕/标题", isOn: $state.includeTitles)
                    .toggleStyle(.checkbox)
                    .font(.caption)
                    .help("开启后把 FCPXML 字幕与文本标题按原轨道转为 DaVinci Rich Text，保证视频镜头位置完全不变")

                Toggle("保留隐藏字幕条", isOn: $state.includeDisabledTitles)
                    .toggleStyle(.checkbox)
                    .font(.caption)
                    .disabled(!state.includeTitles)
                    .help("保留 Final Cut 中已禁用隐藏（enabled=\"0\"）的字幕与文本占位条")

                Toggle("删除音频轨道", isOn: $state.stripAudio)
                    .toggleStyle(.checkbox)
                    .font(.caption)
                    .help("开启后仅导出视频轨道（推荐远程调色）；取消勾选则同时保留音频轨道，且视频轨保持不动")

                Toggle("拖入 XML 后自动转换", isOn: $state.autoConvertOnDrop)
                    .toggleStyle(.checkbox)
                    .font(.caption)

                Spacer()
            }

            HStack(spacing: 12) {
                Text(state.statusText)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.middle)

                Spacer()

                if state.isConverting {
                    ProgressView()
                        .controlSize(.small)
                }

                Button(action: { state.startConversion() }) {
                    Label(state.isConverting ? "正在转换..." : "开始转换生成 .otio", systemImage: "play.fill")
                        .padding(.horizontal, 10)
                        .padding(.vertical, 3)
                }
                .buttonStyle(.borderedProminent)
                .disabled(state.inputURLs.isEmpty || state.isConverting)
                .keyboardShortcut(.return, modifiers: .command)
            }
        }
        .padding(.horizontal, 4)
    }

    private func errorBanner(_ message: String) -> some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: "exclamationmark.triangle.fill")
                .foregroundStyle(.red)
            Text(message)
                .font(.callout)
                .textSelection(.enabled)
            Spacer()
        }
        .padding(10)
        .background(Color.red.opacity(0.1), in: RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.red.opacity(0.3), lineWidth: 1))
    }

    private var reportSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            if state.reports.count > 1 {
                reportSwitcherBar
            }

            if let report = state.selectedReport {
                HStack(spacing: 10) {
                    Image(systemName: "checkmark.seal.fill")
                        .font(.title2)
                        .foregroundStyle(.green)

                    VStack(alignment: .leading, spacing: 2) {
                        Text("\(report.timelineName) · \(String(format: "%.2f", report.fps)) fps · \(report.width)×\(report.height) · 总时长 \(Int(round(report.totalFrames))) 帧")
                            .font(.subheadline.weight(.semibold))
                        Text(report.outputPath)
                            .font(.caption2.monospaced())
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                            .textSelection(.enabled)
                    }

                    Spacer()

                    Button("复制路径") {
                        state.copyToClipboard(report.outputPath)
                    }
                    .controlSize(.small)

                    Button("在访达中显示") {
                        state.revealInFinder(report.outputPath)
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                }
                .padding(10)
                .background(Color.green.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
                .overlay(RoundedRectangle(cornerRadius: 10).stroke(Color.green.opacity(0.25), lineWidth: 1))

                HStack(spacing: 10) {
                    metricCard(
                        "多轨 / 镜头",
                        "\(report.trackCount)V \(report.audioTrackCount > 0 ? "· \(report.audioTrackCount)A " : "")· \(report.clipCount) 镜",
                        "字幕 \(report.titleCount) · Gap \(report.gapCount)",
                        .blue
                    )
                    metricCard("多机位 / 复合", "\(report.mcFlattenedCount) / \(report.compoundUnwrappedCount)", "全量扁平化解包", .purple)
                    metricCard("平滑剪接 / 转场", "\(report.smoothCutCount) / \(report.transitionCount)", "光流转场 → 平滑剪接", .indigo)
                    metricCard("变速 / 光流", "\(report.totalRetimedCount) / \(report.opticalFlowCount)", "曲线变速 \(report.rampSpeedCount) 个", .orange)
                    metricCard(
                        "复合包装校验",
                        report.isCompoundFree ? "0 个 ✓" : "\(report.nestedStackCount) 个 !",
                        report.isCompoundFree ? "支持直接远程调色" : "存在嵌套容器",
                        report.isCompoundFree ? Color.green : Color.red
                    )
                    metricCard(
                        "卷号 / 原片",
                        "\(report.reelOkCount)/\(report.clipCount) 卷号",
                        "原片匹配 \(report.mediaFoundCount)/\(report.clipCount)",
                        report.isReelComplete ? Color.green : Color.orange
                    )
                }

                clipsTable(clips: report.clips)
            }
        }
    }

    private func clipsTable(clips: [ClipRow]) -> some View {
        Table(clips) {
                    TableColumn("#") { row in
                        Text("\(row.index)")
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(.secondary)
                    }
                    .width(34)

                    TableColumn("轨") { row in
                        Text(row.track)
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(row.track == "V1" ? Color.secondary : Color.accentColor)
                    }
                    .width(34)

                    TableColumn("片段文件名") { row in
                        Text(row.name)
                            .font(.caption)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                    .width(min: 140, ideal: 185)

                    TableColumn("卷号 (Reel)") { row in
                        Text(row.reel.isEmpty ? "—" : row.reel)
                            .font(.caption)
                            .foregroundStyle(row.reel.isEmpty ? Color.orange : Color.primary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                    .width(min: 90, ideal: 115)

                    TableColumn("入点 (Timeline 帧)") { row in
                        Text(String(format: "%.3f", row.startFrame))
                            .font(.caption.monospacedDigit())
                    }
                    .width(114)

                    TableColumn("时长 (帧)") { row in
                        Text(String(format: "%.1f", row.durationFrames))
                            .font(.caption.monospacedDigit())
                    }
                    .width(64)

                    TableColumn("变速") { row in
                        Text(row.speed)
                            .font(.caption)
                            .foregroundStyle(row.speed == "100%" ? Color.secondary : Color.orange)
                    }
                    .width(min: 72, ideal: 95)

                    TableColumn("变换") { row in
                        Text(row.hasTransform ? "Transform" : "—")
                            .font(.caption)
                            .foregroundStyle(row.hasTransform ? Color.blue : Color.secondary)
                    }
                    .width(70)

                    TableColumn("原片") { row in
                        Text(row.mediaFound ? "已匹配" : "XML元数据")
                            .font(.caption)
                            .foregroundStyle(row.mediaFound ? Color.green : Color.secondary)
                    }
                    .width(70)
                }
                .clipShape(RoundedRectangle(cornerRadius: 8))
                .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.primary.opacity(0.08), lineWidth: 1))
    }

    private var emptyHintSection: some View {
        VStack(spacing: 10) {
            Spacer()
            Image(systemName: "slider.horizontal.3")
                .font(.system(size: 30))
                .foregroundStyle(.secondary.opacity(0.7))
            Text("把 Final Cut Pro 导出的 .fcpxmld / .fcpxml 拖到上方即可生成达芬奇原生 .otio")
                .font(.subheadline)
                .foregroundStyle(.secondary)
            Text("在达芬奇中选择「文件 → 导入 → 时间线...」导入生成的 .otio，无需再次套底复合片段")
                .font(.caption)
                .foregroundStyle(.secondary.opacity(0.8))
            Spacer()
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.3), in: RoundedRectangle(cornerRadius: 12))
    }

    private func shortReportLabel(for report: ConversionReport) -> String {
        let filename = URL(fileURLWithPath: report.outputPath).lastPathComponent
        if filename.hasSuffix("_扁平化.otio") {
            return String(filename.dropLast("_扁平化.otio".count))
        }
        return URL(fileURLWithPath: report.outputPath).deletingPathExtension().lastPathComponent
    }

    private var selectedReportIndex: Int {
        guard let selected = state.selectedReport,
              let idx = state.reports.firstIndex(where: { $0.id == selected.id }) else {
            return 0
        }
        return idx
    }

    private var reportSwitcherBar: some View {
        let idx = selectedReportIndex
        let selectionBinding = Binding<UUID>(
            get: { state.selectedReport?.id ?? state.reports[0].id },
            set: { state.selectedReportID = $0 }
        )

        return HStack(spacing: 8) {
            HStack(spacing: 4) {
                Button {
                    if idx > 0 {
                        state.selectedReportID = state.reports[idx - 1].id
                    }
                } label: {
                    Image(systemName: "chevron.left")
                        .font(.caption.weight(.semibold))
                        .frame(width: 22, height: 24)
                }
                .buttonStyle(.bordered)
                .disabled(idx <= 0)
                .help("上一条报告")

                Picker("切换报告", selection: selectionBinding) {
                    ForEach(Array(state.reports.enumerated()), id: \.element.id) { i, r in
                        Text("\(i + 1)/\(state.reports.count) · \(shortReportLabel(for: r))")
                            .tag(r.id)
                    }
                }
                .labelsHidden()
                .pickerStyle(.menu)
                .frame(minWidth: 185, maxWidth: 240)
                .help("直接下拉选择任意时间线报告")

                Button {
                    if idx + 1 < state.reports.count {
                        state.selectedReportID = state.reports[idx + 1].id
                    }
                } label: {
                    Image(systemName: "chevron.right")
                        .font(.caption.weight(.semibold))
                        .frame(width: 22, height: 24)
                }
                .buttonStyle(.bordered)
                .disabled(idx + 1 >= state.reports.count)
                .help("下一条报告")
            }

            ScrollViewReader { proxy in
                ScrollView(.horizontal, showsIndicators: true) {
                    HStack(spacing: 6) {
                        ForEach(Array(state.reports.enumerated()), id: \.element.id) { i, r in
                            let isSelected = state.selectedReport?.id == r.id
                            Button {
                                state.selectedReportID = r.id
                            } label: {
                                Text("\(i + 1). \(shortReportLabel(for: r))")
                                    .font(.caption.weight(isSelected ? .semibold : .medium))
                                    .padding(.horizontal, 10)
                                    .padding(.vertical, 5)
                                    .background(
                                        isSelected ? Color.accentColor : Color(nsColor: .controlBackgroundColor),
                                        in: Capsule()
                                    )
                                    .foregroundStyle(isSelected ? Color.white : Color.primary)
                            }
                            .buttonStyle(.plain)
                            .id(r.id)
                            .help(URL(fileURLWithPath: r.outputPath).lastPathComponent)
                        }
                    }
                    .padding(.vertical, 2)
                }
                .onChange(of: state.selectedReportID) { newID in
                    if let newID {
                        withAnimation(.easeInOut(duration: 0.2)) {
                            proxy.scrollTo(newID, anchor: .center)
                        }
                    }
                }
            }
        }
    }

    private func metricCard(_ title: String, _ value: String, _ detail: String, _ color: Color) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title)
                .font(.caption2)
                .foregroundStyle(.secondary)
            Text(value)
                .font(.callout.weight(.semibold))
                .foregroundStyle(color)
            Text(detail)
                .font(.caption2)
                .foregroundStyle(.secondary)
                .lineLimit(1)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(9)
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.65), in: RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.primary.opacity(0.07), lineWidth: 1))
    }

    private func extractDroppedURLs(from providers: [NSItemProvider], completion: @escaping @MainActor ([URL]) -> Void) {
        let group = DispatchGroup()
        let lock = NSLock()
        var urls: [URL] = []

        for provider in providers where provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
            group.enter()
            provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
                defer { group.leave() }
                var resolved: URL?
                if let data = item as? Data {
                    resolved = URL(dataRepresentation: data, relativeTo: nil)
                } else if let url = item as? URL {
                    resolved = url
                } else if let str = item as? String {
                    resolved = URL(string: str)
                }
                if let resolved {
                    lock.lock()
                    urls.append(resolved)
                    lock.unlock()
                }
            }
        }

        group.notify(queue: .main) {
            completion(urls)
        }
    }
}
