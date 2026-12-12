import Foundation

struct ClipRow: Identifiable, Codable, Hashable, Sendable {
    let index: Int
    let track: String
    let name: String
    let reel: String
    let startFrame: Double
    let durationFrames: Double
    let speed: String
    let hasTransform: Bool
    let mediaFound: Bool

    var id: Int { index }
}

struct ConversionReport: Codable, Identifiable, Sendable {
    let id = UUID()
    let timelineName: String
    let fps: Double
    let width: Int
    let height: Int
    let trackCount: Int
    let audioTrackCount: Int
    let totalItems: Int
    let clipCount: Int
    let titleCount: Int
    let disabledTitleCount: Int
    let leadingGapFrames: Double
    let gapCount: Int
    let transitionCount: Int
    let smoothCutCount: Int
    let opticalFlowCount: Int
    let nestedStackCount: Int
    let mcFlattenedCount: Int
    let compoundUnwrappedCount: Int
    let linearSpeedCount: Int
    let rampSpeedCount: Int
    let transformCount: Int
    let reelOkCount: Int
    let mediaFoundCount: Int
    let outputPath: String
    let totalFrames: Double
    let clips: [ClipRow]

    enum CodingKeys: String, CodingKey {
        case timelineName, fps, width, height, trackCount, audioTrackCount, totalItems, clipCount, titleCount, disabledTitleCount, leadingGapFrames, gapCount
        case transitionCount, smoothCutCount, opticalFlowCount
        case nestedStackCount, mcFlattenedCount, compoundUnwrappedCount
        case linearSpeedCount, rampSpeedCount, transformCount, reelOkCount
        case mediaFoundCount, outputPath, totalFrames, clips
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        timelineName = try c.decode(String.self, forKey: .timelineName)
        fps = try c.decode(Double.self, forKey: .fps)
        width = try c.decode(Int.self, forKey: .width)
        height = try c.decode(Int.self, forKey: .height)
        trackCount = try c.decode(Int.self, forKey: .trackCount)
        audioTrackCount = try c.decodeIfPresent(Int.self, forKey: .audioTrackCount) ?? 0
        totalItems = try c.decode(Int.self, forKey: .totalItems)
        clipCount = try c.decode(Int.self, forKey: .clipCount)
        titleCount = try c.decodeIfPresent(Int.self, forKey: .titleCount) ?? 0
        disabledTitleCount = try c.decodeIfPresent(Int.self, forKey: .disabledTitleCount) ?? 0
        leadingGapFrames = try c.decodeIfPresent(Double.self, forKey: .leadingGapFrames) ?? 0.0
        gapCount = try c.decode(Int.self, forKey: .gapCount)
        transitionCount = try c.decodeIfPresent(Int.self, forKey: .transitionCount) ?? 0
        smoothCutCount = try c.decodeIfPresent(Int.self, forKey: .smoothCutCount) ?? 0
        opticalFlowCount = try c.decodeIfPresent(Int.self, forKey: .opticalFlowCount) ?? 0
        nestedStackCount = try c.decode(Int.self, forKey: .nestedStackCount)
        mcFlattenedCount = try c.decode(Int.self, forKey: .mcFlattenedCount)
        compoundUnwrappedCount = try c.decode(Int.self, forKey: .compoundUnwrappedCount)
        linearSpeedCount = try c.decode(Int.self, forKey: .linearSpeedCount)
        rampSpeedCount = try c.decode(Int.self, forKey: .rampSpeedCount)
        transformCount = try c.decode(Int.self, forKey: .transformCount)
        reelOkCount = try c.decode(Int.self, forKey: .reelOkCount)
        mediaFoundCount = try c.decode(Int.self, forKey: .mediaFoundCount)
        outputPath = try c.decode(String.self, forKey: .outputPath)
        totalFrames = try c.decode(Double.self, forKey: .totalFrames)
        clips = try c.decode([ClipRow].self, forKey: .clips)
    }

    var totalRetimedCount: Int {
        linearSpeedCount + rampSpeedCount
    }

    var isCompoundFree: Bool {
        nestedStackCount == 0
    }

    var isReelComplete: Bool {
        reelOkCount == clipCount
    }
}

enum ConversionError: LocalizedError {
    case pythonNotFound
    case scriptNotFound
    case invalidInput(String)
    case processFailed(String)
    case invalidOutput(String)

    var errorDescription: String? {
        switch self {
        case .pythonNotFound:
            return "未找到可用的 Python 3 环境，请确认系统已安装 Python 3。"
        case .scriptNotFound:
            return "应用内部缺少核心转换脚本 fcpxml_to_otio.py。"
        case .invalidInput(let msg):
            return msg
        case .processFailed(let msg):
            return "转换脚本执行失败：\n\(msg)"
        case .invalidOutput(let msg):
            return "无法解析转换报告：\n\(msg)"
        }
    }
}
