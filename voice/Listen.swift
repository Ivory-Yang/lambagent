// macOS 26: Apple 本机中文听写。音频缓冲区只存在于本进程内。
@preconcurrency import AVFoundation
import CoreAudio
import AudioToolbox
import Speech
import Foundation

struct VoiceError: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

func line(_ message: String) {
    FileHandle.standardOutput.write(Data((message + "\n").utf8))
}

func transcribe(_ input: AVAudioPCMBuffer, using recognizer: DictationTranscriber) async throws -> String {
    let analyzer = SpeechAnalyzer(modules: [recognizer])
    guard let format = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [recognizer]),
          let converter = AVAudioConverter(from: input.format, to: format),
          let output = AVAudioPCMBuffer(pcmFormat: format, frameCapacity:
            AVAudioFrameCount(ceil(Double(input.frameLength) * format.sampleRate / input.format.sampleRate)) + 256)
    else { throw VoiceError("无法转换麦克风音频格式。") }
    var sent = false
    var error: NSError?
    let status = converter.convert(to: output, error: &error) { _, flag in
        if sent { flag.pointee = .endOfStream; return nil }
        sent = true
        flag.pointee = .haveData
        return input
    }
    if let error { throw error }
    guard status != .error && output.frameLength > 0 else { throw VoiceError("音频转换失败。") }

    let results = Task {
        var text = ""
        for try await result in recognizer.results where result.isFinal {
            text += String(result.text.characters)
        }
        return text.trimmingCharacters(in: .whitespacesAndNewlines)
    }
    defer { results.cancel() }
    let stream = AsyncStream<AnalyzerInput> { stream in
        stream.yield(AnalyzerInput(buffer: output))
        stream.finish()
    }
    try await analyzer.start(inputSequence: stream)
    try await analyzer.finalizeAndFinishThroughEndOfInput()
    return try await results.value
}

// 只在输入回调中写缓冲区；完成信号发出后不再修改。
final class Capture: NSObject, AVCaptureAudioDataOutputSampleBufferDelegate, @unchecked Sendable {
    let audio = AVAudioPCMBuffer(
        pcmFormat: AVAudioFormat(standardFormatWithSampleRate: 16000, channels: 1)!,
        frameCapacity: 20 * 16000)!
    let done = DispatchSemaphore(value: 0)
    var lastSpeech: Double = 0
    var voiced: Double = 0
    var stopped = false
    var failed = false
    var floor: Float = 0.003
    var ready = false

    func captureOutput(_ output: AVCaptureOutput, didOutput block: CMSampleBuffer,
                       from connection: AVCaptureConnection) {
        guard !stopped, let dst = audio.floatChannelData?[0] else { return }
        let n = min(block.numSamples, Int(audio.frameCapacity - audio.frameLength))
        guard n > 0 else { return }
        let start = dst.advanced(by: Int(audio.frameLength))
        var list = AudioBufferList(mNumberBuffers: 1, mBuffers: AudioBuffer(
            mNumberChannels: 1, mDataByteSize: UInt32(n * 4), mData: start))
        guard CMSampleBufferCopyPCMDataIntoAudioBufferList(block, at: 0, frameCount: Int32(n),
                                                            into: &list) == noErr else {
            stopped = true
            failed = true
            done.signal()
            return
        }
        detect(n, live: true)
    }

    // 文件自检和实时录音使用同一段停顿检测。
    func detect(_ n: Int, live: Bool) {
        let start = audio.floatChannelData![0].advanced(by: Int(audio.frameLength))
        audio.frameLength += AVAudioFrameCount(n)
        let seconds = Double(audio.frameLength) / audio.format.sampleRate
        var sum: Float = 0
        for i in 0..<n { sum += start[i] * start[i] }
        let rms = sqrt(sum / Float(n))
        // 先量环境底噪，再提示说话。保留开头音频以免切掉首字。
        if seconds < 0.30 {
            floor = 0.75 * floor + 0.25 * rms
        } else {
            if !ready {
                if live { line("READY") }
                ready = true
            }
            if rms > min(0.05, max(0.004, floor * 2.2)) {
                voiced += Double(n) / audio.format.sampleRate
                lastSpeech = seconds
            }
        }
        let ended = voiced >= 0.12 ? seconds - lastSpeech >= 1.1 : seconds >= 8
        if ended || audio.frameLength >= audio.frameCapacity {
            stopped = true
            done.signal()
        }
    }

    func simulate(_ sample: AVAudioPCMBuffer?) throws {
        guard let dst = audio.floatChannelData?[0] else { throw VoiceError("测试缓冲区不可用。") }
        dst.update(repeating: 0, count: Int(audio.frameCapacity))
        if let sample {
            guard sample.format.sampleRate == 16000, sample.format.channelCount == 1,
                  sample.frameLength < 16 * 16000, let src = sample.floatChannelData?[0]
            else { throw VoiceError("测试样本需要 16 kHz 单声道音频。") }
            dst.advanced(by: 8000).update(from: src, count: Int(sample.frameLength))
        }
        while !stopped { detect(320, live: false) }
    }
}

// 动态查找设备 ID，只切换本进程的音频路由。
func builtIn(_ scope: AudioObjectPropertyScope) throws -> AudioDeviceID {
    let system = AudioObjectID(kAudioObjectSystemObject)
    var addr = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDevices,
                                          mScope: kAudioObjectPropertyScopeGlobal, mElement: 0)
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(system, &addr, 0, nil, &size) == noErr else {
        throw VoiceError("无法枚举声音设备。")
    }
    var devices = [AudioDeviceID](repeating: 0, count: Int(size) / MemoryLayout<AudioDeviceID>.size)
    guard AudioObjectGetPropertyData(system, &addr, 0, nil, &size, &devices) == noErr else {
        throw VoiceError("无法读取声音设备。")
    }
    for id in devices {
        var transport: UInt32 = 0
        size = UInt32(MemoryLayout<UInt32>.size)
        addr.mScope = kAudioObjectPropertyScopeGlobal
        addr.mSelector = kAudioDevicePropertyTransportType
        guard AudioObjectGetPropertyData(id, &addr, 0, nil, &size, &transport) == noErr,
              transport == kAudioDeviceTransportTypeBuiltIn else { continue }
        addr.mScope = scope
        addr.mSelector = kAudioDevicePropertyStreams
        if AudioObjectGetPropertyDataSize(id, &addr, 0, nil, &size) == noErr && size > 0 {
            return id
        }
    }
    throw VoiceError("未发现内置声音设备。")
}

func record(builtin: Bool) async throws -> AVAudioPCMBuffer? {
    guard await AVCaptureDevice.requestAccess(for: .audio) else {
        throw VoiceError("请在系统设置 → 隐私与安全性 → 麦克风中允许当前终端或 VS Code 访问。")
    }
    let devices = AVCaptureDevice.DiscoverySession(deviceTypes: [.microphone],
                                                   mediaType: .audio, position: .unspecified)
    let selected = builtin ? devices.devices.first {
        $0.transportType == kAudioDeviceTransportTypeBuiltIn
    } : AVCaptureDevice.default(for: .audio)
    guard let mic = selected else { throw VoiceError("未找到指定麦克风。") }
    let session = AVCaptureSession()
    let input = try AVCaptureDeviceInput(device: mic)
    let output = AVCaptureAudioDataOutput()
    let capture = Capture()
    output.audioSettings = [
        AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: 16000,
        AVNumberOfChannelsKey: 1, AVLinearPCMBitDepthKey: 32,
        AVLinearPCMIsFloatKey: true, AVLinearPCMIsBigEndianKey: false,
    ]
    output.setSampleBufferDelegate(capture, queue: DispatchQueue(label: "com.lambagent.mic"))
    guard session.canAddInput(input) else { throw VoiceError("麦克风不可用。") }
    session.addInput(input)
    guard session.canAddOutput(output) else { throw VoiceError("无法采集声音。") }
    session.addOutput(output)
    session.startRunning()
    defer { session.stopRunning() }
    guard session.isRunning else { throw VoiceError("麦克风启动失败。") }
    let result = await withCheckedContinuation { continuation in
        DispatchQueue.global().async {
            continuation.resume(returning: capture.done.wait(timeout: .now() + 23))
        }
    }
    guard result == .success else { throw VoiceError("未收到麦克风数据，请检查输入设备。") }
    if capture.failed { throw VoiceError("录音采样格式错误。") }
    return capture.voiced >= 0.12 ? capture.audio : nil
}

@main struct Listen {
    static func main() async {
        do {
            let args = CommandLine.arguments
            if args.dropFirst().first == "--speaker" {
                line(String(try builtIn(kAudioDevicePropertyScopeOutput)))
                return
            }
            let locale = Locale(identifier: "zh_CN")
            let recognizer = DictationTranscriber(locale: locale, preset: .longDictation)
            guard await DictationTranscriber.installedLocales.contains(where: {
                $0.identifier.replacingOccurrences(of: "-", with: "_") == "zh_CN"
            }) else { throw VoiceError("请先在系统设置 → 键盘 → 听写中安装普通话（中国大陆）。") }
            let audio: AVAudioPCMBuffer
            if args.count == 2 && args[1] == "--pcm" {
                // Signed 16-bit little-endian mono from the paired ESP32, never open a Mac mic.
                let data = FileHandle.standardInput.readDataToEndOfFile()
                guard data.count >= 320, data.count <= 16 * 32000, data.count % 2 == 0,
                      let format = AVAudioFormat(standardFormatWithSampleRate: 16000, channels: 1),
                      let buffer = AVAudioPCMBuffer(pcmFormat: format,
                          frameCapacity: AVAudioFrameCount(data.count / 2)),
                      let dst = buffer.floatChannelData?[0] else {
                    throw VoiceError("主板音频长度或格式无效。")
                }
                buffer.frameLength = buffer.frameCapacity
                data.withUnsafeBytes { raw in
                    let samples = raw.bindMemory(to: Int16.self)
                    let peak = samples.reduce(1) { max($0, abs(Int($1))) }
                    let gain = min(32.0, 27000.0 / Float(peak))
                    for i in samples.indices {
                        dst[i] = Float(samples[i]) * gain / 32768.0
                    }
                }
                audio = buffer
            } else if args.count == 3 && args[1] == "--self-test" {
                let file = try AVAudioFile(forReading: URL(fileURLWithPath: args[2]))
                guard file.length > 0, Double(file.length) / file.processingFormat.sampleRate <= 30,
                      let buffer = AVAudioPCMBuffer(pcmFormat: file.processingFormat, frameCapacity: AVAudioFrameCount(file.length))
                else { throw VoiceError("测试音频需要在 30 秒以内。") }
                try file.read(into: buffer)
                let quiet = Capture()
                try quiet.simulate(nil)
                let spoken = Capture()
                try spoken.simulate(buffer)
                guard quiet.voiced == 0, quiet.audio.frameLength == 8 * 16000,
                      spoken.voiced >= 0.12, spoken.audio.frameLength < spoken.audio.frameCapacity
                else { throw VoiceError("静音或停顿检测未通过。") }
                audio = spoken.audio
            } else if args.count == 1 || Array(args.dropFirst()) == ["--builtin"] {
                guard let recorded = try await record(builtin: args.contains("--builtin")) else { line(""); return }
                audio = recorded
            } else {
                throw VoiceError("不支持的参数。")
            }
            line(try await transcribe(audio, using: recognizer))
        } catch {
            FileHandle.standardError.write(Data(("中文听写失败：" + error.localizedDescription + "\n").utf8))
            exit(1)
        }
    }
}
