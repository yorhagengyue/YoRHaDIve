// Encode the recorder's BGRA frames to MP4 with Windows Media Foundation.
// Input rows are top-down. Media Foundation RGB32 buffers default to bottom-up.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mfreadwrite.h>
#include <wrl/client.h>
#include <algorithm>
#include <cstdio>
#include <fcntl.h>
#include <io.h>
#include <vector>

using Microsoft::WRL::ComPtr;

static void checked(HRESULT hr) {
    if (FAILED(hr)) throw hr;
}

static ComPtr<IMFMediaType> video(const GUID& format, UINT32 w, UINT32 h, UINT32 fps) {
    ComPtr<IMFMediaType> type;
    checked(MFCreateMediaType(&type));
    checked(type->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video));
    checked(type->SetGUID(MF_MT_SUBTYPE, format));
    checked(type->SetUINT32(MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive));
    checked(MFSetAttributeSize(type.Get(), MF_MT_FRAME_SIZE, w, h));
    checked(MFSetAttributeRatio(type.Get(), MF_MT_FRAME_RATE, fps, 1));
    checked(MFSetAttributeRatio(type.Get(), MF_MT_PIXEL_ASPECT_RATIO, 1, 1));
    return type;
}

static void record(const wchar_t* file, UINT32 w, UINT32 h, UINT32 fps) {
    ComPtr<IMFSinkWriter> writer;
    checked(MFCreateSinkWriterFromURL(file, nullptr, nullptr, &writer));
    auto out = video(MFVideoFormat_H264, w, h, fps);
    checked(out->SetUINT32(MF_MT_AVG_BITRATE, std::clamp<UINT32>(w * h * 3, 800000, 16000000)));
    DWORD stream = 0;
    checked(writer->AddStream(out.Get(), &stream));
    auto in = video(MFVideoFormat_RGB32, w, h, fps);
    checked(writer->SetInputMediaType(stream, in.Get(), nullptr));
    checked(writer->BeginWriting());

    const DWORD row = w * 4, bytes = row * h;
    const LONGLONG duration = 10000000 / fps;
    LONGLONG start = -1, last = -1;
    std::vector<BYTE> frame(bytes);
    _setmode(_fileno(stdin), _O_BINARY);
    std::puts("ready");
    std::fflush(stdout);
    while (std::fread(frame.data(), 1, bytes, stdin) == bytes) {
        const auto now = MFGetSystemTime();
        if (start < 0) start = now;
        const auto pts = std::max(now - start, last + 1);
        ComPtr<IMFMediaBuffer> buf;
        checked(MFCreateMemoryBuffer(bytes, &buf));
        BYTE* dst = nullptr;
        checked(buf->Lock(&dst, nullptr, nullptr));
        const auto copied = MFCopyImage(dst, row, frame.data() + bytes - row, -LONG(row), row, h);
        checked(buf->Unlock());
        checked(copied);
        checked(buf->SetCurrentLength(bytes));
        ComPtr<IMFSample> sample;
        checked(MFCreateSample(&sample));
        checked(sample->AddBuffer(buf.Get()));
        checked(sample->SetSampleTime(pts));
        checked(sample->SetSampleDuration(duration));
        checked(writer->WriteSample(stream, sample.Get()));
        last = pts;
    }
    checked(writer->Finalize());
    if (last < 0) throw E_FAIL;
}

int wmain(int argc, wchar_t** argv) {
    if (argc != 5) return 1;
    const int w = _wtoi(argv[2]), h = _wtoi(argv[3]), fps = _wtoi(argv[4]);
    if (w < 2 || w > 8192 || h < 2 || h > 8192 || (w % 2) || (h % 2) || fps < 1 || fps > 120)
        return 1;
    if (FAILED(CoInitializeEx(nullptr, COINIT_MULTITHREADED))) return 2;
    int code = 3;
    if (SUCCEEDED(MFStartup(MF_VERSION))) {
        try {
            record(argv[1], w, h, fps);
            code = 0;
        } catch (...) {
            code = 4;
        }
        MFShutdown();
    }
    CoUninitialize();
    return code;
}
