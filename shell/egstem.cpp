// egstem: splits a song into stems with Demucs (htdemucs), through demucs.cpp (MIT, Sevag H; shell\demucs holds it, made
// faster for Lyrelight). Lyrelight runs it as a separate process at low priority, as it does whisper-cli.
//
//   egstem.exe <model file> <input> <output> [parts at once] [maths threads]
//
// input: raw little-endian float32, stereo interleaved, 44100 Hz: a file, or "-" for what comes in (read whole first).
// output: "-": the stems go out as one raw float32 stream of 8 channels (drums, bass, other, vocals, each left and right;
//         12 with a six-stem model, which adds guitar and piano), in order as the song goes; anything else is a folder
//         that gets one 32-bit float WAV per stem, each written as .part and renamed when whole.
// stderr: "progress 0.123" lines, then "done" - or "error <what>" and a non-zero exit code.
// parts at once: 1 unless asked (more is barely faster and needs another 600 MB each); maths threads: half the
// processor's unless asked.
//
// The song is cut into parts of about 30 seconds that overlap by 1.5 seconds. The threads take parts from a queue, and
// the parts are crossfaded back together over their overlap (as demucs.cpp's own threaded driver does with one part per
// thread). The stems go out as soon as the parts they need are ready, so a long song never has to be in memory whole
// as stems.
#include "fastops.hpp"
#include "model.hpp"
#include "tensor.hpp"
#include <Eigen/Dense>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <condition_variable>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#include <fcntl.h>
#include <io.h>
#include <windows.h> // before psapi.h, which needs its types
#include <psapi.h>
#include <xmmintrin.h>

namespace
{
// tiny numbers (denormals) are flushed to zero: the processor is many times slower with them, and they make no
// difference to the sound
void flush_denormals() { _mm_setcsr(_mm_getcsr() | 0x8040); }
const int RATE = 44100;
const int64_t PART = 30 * RATE;       // samples of song in one part
const int64_t OVERLAP = RATE * 3 / 4; // 0.75 s each side: neighbours share 1.5 s
const char *NAMES[] = {"drums", "bass", "other", "vocals", "guitar", "piano"};

std::mutex say_lock;

void say(const char *text)
{
    std::lock_guard<std::mutex> g(say_lock);
    std::fputs(text, stderr);
    std::fflush(stderr);
}

int fail(const std::string &what, int code)
{
    say(("error " + what + "\n").c_str());
    return code;
}

std::wstring wide(const char *s)
{
    int n = MultiByteToWideChar(CP_UTF8, 0, s, -1, nullptr, 0);
    std::wstring w(n > 0 ? n - 1 : 0, L'\0');
    if (n > 1)
        MultiByteToWideChar(CP_UTF8, 0, s, -1, &w[0], n);
    return w;
}

// a path as it is from where this started: the model is opened from its own folder, which changes where "here" is
std::wstring full(const std::wstring &path)
{
    if (path == L"-")
        return path;
    DWORD n = GetFullPathNameW(path.c_str(), 0, nullptr, nullptr);
    if (!n)
        return path;
    std::wstring out(n, L'\0');
    n = GetFullPathNameW(path.c_str(), n, &out[0], nullptr);
    out.resize(n);
    return out;
}

void put32(std::FILE *f, uint32_t v) { std::fwrite(&v, 4, 1, f); }
void put16(std::FILE *f, uint16_t v) { std::fwrite(&v, 2, 1, f); }

void wav_head(std::FILE *f, int64_t frames)
{
    const uint64_t bytes = (uint64_t)frames * 8;
    const uint32_t data = bytes > 0xFFFFFFF0u ? 0xFFFFFFF0u : (uint32_t)bytes; // over 4 GB: readers go by the file
    std::fwrite("RIFF", 1, 4, f);
    put32(f, data > 0xFFFFFFF0u - 36 ? 0xFFFFFFF0u : 36 + data);
    std::fwrite("WAVEfmt ", 1, 8, f);
    put32(f, 16);
    put16(f, 3); // IEEE float
    put16(f, 2);
    put32(f, RATE);
    put32(f, RATE * 8);
    put16(f, 8);
    put16(f, 32);
    std::fwrite("data", 1, 4, f);
    put32(f, data);
}

struct Part
{
    int64_t start = 0, end = 0, from = 0, to = 0; // its own samples, and those it reads
    std::atomic<float> done{0.f};
    std::atomic<bool> ready{false};
    Eigen::Tensor3dXf out;
};

// how much part p counts at song sample x (it rises over its first overlap and falls over its last)
float weight_of(const Part &p, int64_t x, int64_t total)
{
    float w = 1.f;
    if (p.from > 0 && x < p.from + 2 * OVERLAP)
        w = (x - p.from + 0.5f) / (2 * OVERLAP);
    if (p.to < total && x >= p.to - 2 * OVERLAP)
        w = std::min(w, (p.to - x - 0.5f) / (2 * OVERLAP));
    return w;
}
} // namespace

int main()
{
    int argc = 0;
    wchar_t **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!argv || argc < 4 || argc > 6)
        return fail("usage: egstem <model file> <input> <output> [parts at once] [maths threads]", 2);
    std::wstring model_path = full(argv[1]), input = full(argv[2]), output = full(argv[3]);
    int threads = argc >= 5 ? _wtoi(argv[4]) : 0;
    if (threads <= 0)
        threads = 1;
    int maths = argc >= 6 ? _wtoi(argv[5]) : 0;
    if (maths <= 0)
        maths = (int)std::max(1u, std::thread::hardware_concurrency() / 2);
    maths = std::min(maths, 256);
    const bool piped_in = input == L"-", piped_out = output == L"-";
    if (piped_in)
        _setmode(_fileno(stdin), _O_BINARY);
    if (piped_out)
        _setmode(_fileno(stdout), _O_BINARY);

    // the song: read whole when it's piped in; from a file, part by part as it's needed
    std::vector<float> song;
    std::FILE *in = nullptr;
    int64_t total = 0;
    if (piped_in)
    {
        std::vector<char> buf(1 << 20);
        std::vector<char> bytes;
        size_t got;
        while ((got = std::fread(buf.data(), 1, buf.size(), stdin)) > 0)
            bytes.insert(bytes.end(), buf.data(), buf.data() + got);
        total = (int64_t)(bytes.size() / 8);
        song.resize((size_t)total * 2);
        if (total)
            std::memcpy(song.data(), bytes.data(), (size_t)total * 8);
    }
    else
    {
        in = _wfopen(input.c_str(), L"rb");
        if (!in)
            return fail("input not found", 4);
        _fseeki64(in, 0, SEEK_END);
        total = _ftelli64(in) / 8;
    }
    if (total < RATE)
        return fail("the input is shorter than a second", 4);
    std::mutex in_lock;
    auto read_song = [&](int64_t from, int64_t n, float *to) -> bool
    {
        if (piped_in)
        {
            std::memcpy(to, song.data() + from * 2, (size_t)n * 8);
            return true;
        }
        std::lock_guard<std::mutex> g(in_lock);
        return _fseeki64(in, from * 8, SEEK_SET) == 0 && std::fread(to, 8, (size_t)n, in) == (size_t)n;
    };

    // the maths is shared out among a pool of threads (fastops.hpp); the part threads help
    flush_denormals();
    egfast::Pool pool(maths, flush_denormals);
    egfast::use_pool(&pool);

    // demucs.cpp opens the model with fopen and a narrow path, which can't spell every folder name:
    // go to the model's folder and open it by its own (plain) file name.
    size_t cut = model_path.find_last_of(L"\\/");
    std::wstring model_name = model_path;
    if (cut != std::wstring::npos)
    {
        std::wstring there = model_path.substr(0, cut + 1);
        if (!SetCurrentDirectoryW(there.c_str()))
            return fail("model folder not found", 3);
        model_name = model_path.substr(cut + 1);
    }
    std::string narrow;
    for (wchar_t c : model_name)
    {
        if (c < 32 || c > 126)
            return fail("the model's file name must be plain", 3);
        narrow.push_back((char)c);
    }

    // the library tells its every step on std::cout: nobody's listening (and the stems may be going out there)
    std::cout.setstate(std::ios_base::badbit);

    std::unique_ptr<demucscpp::demucs_model> model(new demucscpp::demucs_model());
    if (!demucscpp::load_demucs_model(narrow, model.get()))
        return fail("the model could not be read", 3);
    const int sources = model->is_4sources ? 4 : 6;

    const int64_t count = std::max<int64_t>(1, (total + PART / 2) / PART);
    std::unique_ptr<Part[]> parts(new Part[count]);
    double whole = 0;
    for (int64_t i = 0; i < count; ++i)
    {
        Part &p = parts[i];
        p.start = total * i / count;
        p.end = total * (i + 1) / count;
        p.from = std::max<int64_t>(0, p.start - OVERLAP);
        p.to = std::min<int64_t>(total, p.end + OVERLAP);
        whole += (double)(p.to - p.from);
    }
    threads = (int)std::min<int64_t>(threads, count);

    std::atomic<int64_t> next{0};
    std::atomic<bool> broken{false};
    std::atomic<int> shown{-1};
    std::mutex ready_lock;
    std::condition_variable ready_bell;
    auto tell = [&]()
    {
        double sum = 0;
        for (int64_t i = 0; i < count; ++i)
            sum += (double)(parts[i].to - parts[i].from) * parts[i].done.load();
        int now = (int)(1000 * sum / whole);
        int was = shown.load();
        if (now > was && shown.compare_exchange_strong(was, now))
        {
            char line[32];
            std::snprintf(line, sizeof line, "progress %.3f\n", now / 1000.0);
            say(line);
        }
    };
    auto finish = [&](Part &p)
    {
        {
            std::lock_guard<std::mutex> g(ready_lock);
            p.ready = true;
        }
        ready_bell.notify_all();
    };
    auto work = [&]()
    {
        flush_denormals();
        for (;;)
        {
            int64_t i = next.fetch_add(1);
            if (i >= count)
                return;
            Part &p = parts[i];
            if (broken)
            {
                finish(p);
                continue;
            }
            const int64_t n = p.to - p.from;
            std::vector<float> pcm((size_t)n * 2);
            if (!read_song(p.from, n, pcm.data()))
            {
                broken = true;
                finish(p);
                continue;
            }
            Eigen::MatrixXf audio(2, n);
            for (int64_t j = 0; j < n; ++j)
            {
                audio(0, j) = pcm[2 * j];
                audio(1, j) = pcm[2 * j + 1];
            }
            pcm = std::vector<float>();
            try
            {
                p.out = demucscpp::demucs_inference(*model, audio,
                                                     [&](float v, const std::string &)
                                                     {
                                                         p.done = std::min(1.f, std::max(0.f, v));
                                                         tell();
                                                     });
            }
            catch (...)
            {
                broken = true;
            }
            if (!broken && (p.out.dimension(0) < sources || p.out.dimension(1) != 2 || p.out.dimension(2) != n))
                broken = true;
            p.done = 1.f;
            tell();
            finish(p);
        }
    };

    // where the stems go: one stream, or a file each
    std::vector<std::wstring> finals, partials;
    std::vector<std::FILE *> outs;
    auto close_all = [&](bool keep)
    {
        bool ok = true;
        for (std::FILE *f : outs)
            ok = (std::fclose(f) == 0) && ok;
        outs.clear();
        for (size_t s = 0; s < partials.size(); ++s)
        {
            if (keep && ok)
                ok = MoveFileExW(partials[s].c_str(), finals[s].c_str(), MOVEFILE_REPLACE_EXISTING) != 0;
            else
                DeleteFileW(partials[s].c_str());
        }
        return ok;
    };
    if (!piped_out)
    {
        std::wstring dir = output;
        if (!dir.empty() && dir.back() != L'\\' && dir.back() != L'/')
            dir += L'\\';
        CreateDirectoryW(dir.c_str(), nullptr);
        for (int s = 0; s < sources; ++s)
        {
            finals.push_back(dir + wide(NAMES[s]) + L".wav");
            partials.push_back(finals.back() + L".part");
            std::FILE *f = _wfopen(partials.back().c_str(), L"wb");
            if (!f)
            {
                close_all(false);
                return fail(std::string("can't write ") + NAMES[s], 6);
            }
            outs.push_back(f);
            wav_head(f, total);
        }
    }

    say("progress 0.000\n");
    std::vector<std::thread> crew;
    for (int t = 0; t < threads; ++t)
        crew.emplace_back(work);

    // the song goes out in order: step k covers [from of part k, from of part k+1) and needs parts k-1 and k (the first
    // overlap of part k is shared with part k-1)
    bool write_ok = true;
    std::vector<float> block;
    for (int64_t k = 0; k < count && write_ok; ++k)
    {
        {
            std::unique_lock<std::mutex> g(ready_lock);
            ready_bell.wait(g, [&] { return parts[k].ready.load(); });
        }
        if (broken)
            break;
        const int64_t a = k == 0 ? 0 : parts[k].from;
        const int64_t b = k + 1 < count ? parts[k + 1].from : total;
        // the stem's sample at x: the parts that have it, weighed
        auto at = [&](int s, int c, int64_t x)
        {
            const Part &p = parts[k];
            float w = weight_of(p, x, total);
            float v = w * p.out(s, c, x - p.from), sum = w;
            if (k > 0 && x < parts[k - 1].to)
            {
                const Part &q = parts[k - 1];
                float u = weight_of(q, x, total);
                v += u * q.out(s, c, x - q.from);
                sum += u;
            }
            return v / sum;
        };
        if (piped_out)
        {
            block.resize((size_t)(b - a) * sources * 2);
            float *o = block.data();
            for (int64_t x = a; x < b; ++x)
                for (int s = 0; s < sources; ++s)
                {
                    *o++ = at(s, 0, x);
                    *o++ = at(s, 1, x);
                }
            write_ok = std::fwrite(block.data(), sizeof(float), block.size(), stdout) == block.size();
        }
        else
            for (int s = 0; s < sources && write_ok; ++s)
            {
                block.clear();
                for (int64_t x = a; x < b; ++x)
                {
                    block.push_back(at(s, 0, x));
                    block.push_back(at(s, 1, x));
                }
                write_ok = std::fwrite(block.data(), sizeof(float), block.size(), outs[s]) == block.size();
            }
        if (k > 0)
            parts[k - 1].out = Eigen::Tensor3dXf(); // done with it
    }
    if (!write_ok)
        broken = true;
    for (auto &t : crew)
        t.join();
    if (in)
        std::fclose(in);
    if (piped_out && !broken && std::fflush(stdout) != 0)
        write_ok = false, broken = true;
    if (broken)
    {
        close_all(false);
        return fail(write_ok ? "separating failed" : "writing the stems failed", 5);
    }
    if (!close_all(true))
        return fail("writing the stems failed", 6);
    if (std::getenv("EG_MEM"))
    {
        PROCESS_MEMORY_COUNTERS m{};
        m.cb = sizeof m;
        if (GetProcessMemoryInfo(GetCurrentProcess(), &m, sizeof m))
        {
            char line[120];
            std::snprintf(line, sizeof line, "memory peak %.0f MB (working set %.0f MB)\n", m.PeakPagefileUsage / 1048576.0,
                          m.PeakWorkingSetSize / 1048576.0);
            say(line);
        }
    }
    say("done\n");
    return 0;
}
