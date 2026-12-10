import AppKit
import Foundation

guard CommandLine.arguments.count > 1 else {
    fputs("Usage: make_icon.swift <iconset_dir>\n", stderr)
    exit(1)
}

let iconsetURL = URL(fileURLWithPath: CommandLine.arguments[1])
try FileManager.default.createDirectory(at: iconsetURL, withIntermediateDirectories: true)

func renderIcon(size: Int) -> NSImage {
    let img = NSImage(size: NSSize(width: size, height: size))
    img.lockFocus()
    let ctx = NSGraphicsContext.current!.cgContext
    let rect = CGRect(x: 0, y: 0, width: size, height: size)
    let s = CGFloat(size)

    // Rounded squircle background
    let pad = s * 0.06
    let bgRect = rect.insetBy(dx: pad, dy: pad)
    let corner = s * 0.22
    let bgPath = CGPath(roundedRect: bgRect, cornerWidth: corner, cornerHeight: corner, transform: nil)
    ctx.saveGState()
    ctx.addPath(bgPath)
    ctx.clip()

    let colorSpace = CGColorSpaceCreateDeviceRGB()
    let colors = [
        CGColor(red: 0.11, green: 0.14, blue: 0.24, alpha: 1.0),
        CGColor(red: 0.07, green: 0.09, blue: 0.16, alpha: 1.0),
    ] as CFArray
    let grad = CGGradient(colorsSpace: colorSpace, colors: colors, locations: [0.0, 1.0])!
    ctx.drawLinearGradient(grad, start: CGPoint(x: 0, y: s), end: CGPoint(x: s, y: 0), options: [])

    // Subtle timeline tracks at bottom
    let trackColors = [
        CGColor(red: 0.25, green: 0.62, blue: 0.98, alpha: 0.95),
        CGColor(red: 0.96, green: 0.56, blue: 0.22, alpha: 0.95),
        CGColor(red: 0.26, green: 0.82, blue: 0.55, alpha: 0.95),
    ]

    let barH = s * 0.085
    let yBase = s * 0.22
    let gapY = s * 0.12

    // Top row: staggered multicam clips -> flattened into one clean flat track below
    ctx.setFillColor(CGColor(red: 0.45, green: 0.52, blue: 0.72, alpha: 0.45))
    let r1 = CGRect(x: s * 0.16, y: yBase + gapY * 2.2, width: s * 0.26, height: barH * 0.78)
    let r2 = CGRect(x: s * 0.44, y: yBase + gapY * 1.4, width: s * 0.22, height: barH * 0.78)
    let r3 = CGRect(x: s * 0.68, y: yBase + gapY * 2.2, width: s * 0.16, height: barH * 0.78)
    for r in [r1, r2, r3] {
        ctx.addPath(CGPath(roundedRect: r, cornerWidth: s * 0.025, cornerHeight: s * 0.025, transform: nil))
        ctx.fillPath()
    }

    // Flattened clean DI track (3 bright color-coded clips)
    let segs: [(CGFloat, CGFloat, CGColor)] = [
        (0.16, 0.25, trackColors[0]),
        (0.43, 0.21, trackColors[1]),
        (0.66, 0.18, trackColors[2]),
    ]
    for (xFrac, wFrac, col) in segs {
        ctx.setFillColor(col)
        let r = CGRect(x: s * xFrac, y: yBase, width: s * wFrac, height: barH * 1.15)
        ctx.addPath(CGPath(roundedRect: r, cornerWidth: s * 0.03, cornerHeight: s * 0.03, transform: nil))
        ctx.fillPath()
    }

    // Center bold label: OTIO
    let paragraph = NSMutableParagraphStyle()
    paragraph.alignment = .center
    let attrs: [NSAttributedString.Key: Any] = [
        .font: NSFont.systemFont(ofSize: s * 0.24, weight: .heavy),
        .foregroundColor: NSColor.white,
        .paragraphStyle: paragraph,
    ]
    let str = NSAttributedString(string: "OTIO", attributes: attrs)
    str.draw(in: CGRect(x: 0, y: s * 0.56, width: s, height: s * 0.28))

    ctx.restoreGState()

    // Crisp outer border
    ctx.setStrokeColor(CGColor(red: 1, green: 1, blue: 1, alpha: 0.16))
    ctx.setLineWidth(max(1, s * 0.015))
    ctx.addPath(bgPath)
    ctx.strokePath()

    img.unlockFocus()
    return img
}

let specs: [(String, Int)] = [
    ("icon_16x16.png", 16),
    ("icon_16x16@2x.png", 32),
    ("icon_32x32.png", 32),
    ("icon_32x32@2x.png", 64),
    ("icon_128x128.png", 128),
    ("icon_128x128@2x.png", 256),
    ("icon_256x256.png", 256),
    ("icon_256x256@2x.png", 512),
    ("icon_512x512.png", 512),
    ("icon_512x512@2x.png", 1024),
]

for (name, px) in specs {
    let image = renderIcon(size: px)
    guard let tiff = image.tiffRepresentation,
          let rep = NSBitmapImageRep(data: tiff),
          let png = rep.representation(using: .png, properties: [:]) else {
        continue
    }
    try png.write(to: iconsetURL.appendingPathComponent(name))
}
