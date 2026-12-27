// Prints the text in a picture, one line of it per line: where its middle is, as
// parts of the picture's width and height from the top left, a tab, the text.
// Usage: read_text <picture>
import AppKit
import Vision

guard let path = CommandLine.arguments.dropFirst().first,
      let image = NSImage(contentsOfFile: path)?.cgImage(forProposedRect: nil, context: nil, hints: nil) else { exit(1) }
let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.usesLanguageCorrection = false
do { try VNImageRequestHandler(cgImage: image).perform([request]) } catch {
    FileHandle.standardError.write("\(error)\n".data(using: .utf8)!)
    exit(2)
}
for found in request.results ?? [] {
    if let best = found.topCandidates(1).first { print("\(found.boundingBox.midX) \(1 - found.boundingBox.midY)\t\(best.string)") }
}
