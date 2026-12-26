// Build-time vector drawing. No app launch, fonts, downloads or external assets.
import AppKit

let dir = URL(fileURLWithPath: CommandLine.arguments[1])
for side in [16,32,128,256,512] {
    for scale in [1,2] {
        let px = side * scale
        let image = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: px, pixelsHigh: px,
            bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
            bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: image)
        let context = NSGraphicsContext.current!.cgContext
        context.scaleBy(x: CGFloat(px)/1024, y: CGFloat(px)/1024)
        let plate = NSBezierPath(roundedRect: NSRect(x:74,y:74,width:876,height:876), xRadius:196,yRadius:196)
        let twilight = NSColor(srgbRed: 0.15,green: 0.18,blue: 0.37,alpha: 1)
        let midnight = NSColor(srgbRed: 0.02,green: 0.04,blue: 0.11,alpha: 1)
        NSGradient(starting:twilight,ending:midnight)!.draw(in:plate,angle:-75)
        let cyan = NSColor(srgbRed:0.25,green:0.86,blue:1,alpha:1)
        let ice = NSColor(srgbRed:0.93,green:1,blue:1,alpha:1)
        let orbit = NSBezierPath()
        orbit.move(to: NSPoint(x:770,y:681))
        orbit.curve(to:NSPoint(x:248,y:361), controlPoint1:NSPoint(x:485,y:747),controlPoint2:NSPoint(x:110,y:450))
        orbit.curve(to:NSPoint(x:675,y:444), controlPoint1:NSPoint(x:323,y:311),controlPoint2:NSPoint(x:547,y:358))
        orbit.lineWidth = 54
        orbit.lineCapStyle = .round
        cyan.setStroke()
        orbit.stroke()
        let jet = NSBezierPath()
        jet.move(to:NSPoint(x:260,y:778))
        jet.line(to:NSPoint(x:805,y:567))
        jet.line(to:NSPoint(x:562,y:494))
        jet.line(to:NSPoint(x:491,y:243))
        jet.close()
        NSGradient(starting:ice,ending:cyan)!.draw(in: jet, angle:-64)
        ice.setFill()
        NSBezierPath(ovalIn:NSRect(x:708,y:321,width:86,height:86)).fill()
        NSGraphicsContext.restoreGraphicsState()
        let file = "icon_\(side)x\(side)" + (scale == 2 ? "@2x" : "") + ".png"
        try image.representation(using:.png, properties:[:])!.write(to:dir.appendingPathComponent(file))
    }
}
