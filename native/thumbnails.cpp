// Explorer thumbnail provider for HEIC files.
//
// Windows loads this DLL in an isolated process (dllhost.exe) and hands it the
// file as a stream. Decoding is done by the libheif DLL shipped next to it.
#include <windows.h>
#include <shlwapi.h>
#include <thumbcache.h>

#include <algorithm>
#include <atomic>
#include <memory>
#include <new>
#include <string>
#include <vector>

// {7D3B0C52-6E0F-4C58-9A41-2F6C1B8E5D17}, also written in yahv/shell.py.
static const CLSID CLSID_HeicThumbnails =
    {0x7d3b0c52, 0x6e0f, 0x4c58, {0x9a, 0x41, 0x2f, 0x6c, 0x1b, 0x8e, 0x5d, 0x17}};

static const ULONGLONG kMaxFileSize = 512ull << 20;

static HMODULE g_module;
static std::atomic<long> g_references{0};

// ----- libheif, loaded at run time --------------------------------------------
//
// Loaded for each thumbnail and freed right after. The host process can live for
// days, and would otherwise keep the program folder locked.

struct HeifError { int code; int subcode; const char* message; };
struct HeifContext;
struct HeifHandle;
struct HeifImage;

enum { kColorspaceRgb = 1, kChromaInterleavedRgb = 10, kChannelInterleaved = 10 };

struct Heif {
    HeifContext* (*context_alloc)();
    void (*context_free)(HeifContext*);
    HeifError (*read_memory)(HeifContext*, const void*, size_t, const void*);
    HeifError (*primary_handle)(HeifContext*, HeifHandle**);
    void (*handle_release)(const HeifHandle*);
    int (*width)(const HeifHandle*);
    int (*height)(const HeifHandle*);
    int (*thumbnail_ids)(const HeifHandle*, unsigned*, int);
    HeifError (*thumbnail)(const HeifHandle*, unsigned, HeifHandle**);
    HeifError (*decode)(const HeifHandle*, HeifImage**, int, int, const void*);
    void (*image_release)(const HeifImage*);
    int (*image_width)(const HeifImage*, int);
    int (*image_height)(const HeifImage*, int);
    const unsigned char* (*plane)(const HeifImage*, int, int*);
    HMODULE dll = nullptr;
    bool ready = false;

    Heif(const Heif&) = delete;
    ~Heif() { if (dll) FreeLibrary(dll); }
    Heif() {
        wchar_t path[MAX_PATH];
        DWORD length = GetModuleFileNameW(g_module, path, MAX_PATH);
        if (!length || length == MAX_PATH) return;
        std::wstring folder(path, length);
        folder.resize(folder.find_last_of(L'\\') + 1);

        // The packaged file name contains a hash, e.g. libheif-4b43c3b6.dll.
        WIN32_FIND_DATAW found;
        HANDLE search = FindFirstFileW((folder + L"libheif*.dll").c_str(), &found);
        if (search == INVALID_HANDLE_VALUE) return;
        FindClose(search);
        // Look for its dependencies in our folder and System32 only.
        dll = LoadLibraryExW((folder + found.cFileName).c_str(), nullptr,
            LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
        if (!dll) return;

        ready = get(dll, "heif_context_alloc", context_alloc)
            && get(dll, "heif_context_free", context_free)
            && get(dll, "heif_context_read_from_memory_without_copy", read_memory)
            && get(dll, "heif_context_get_primary_image_handle", primary_handle)
            && get(dll, "heif_image_handle_release", handle_release)
            && get(dll, "heif_image_handle_get_width", width)
            && get(dll, "heif_image_handle_get_height", height)
            && get(dll, "heif_image_handle_get_list_of_thumbnail_IDs", thumbnail_ids)
            && get(dll, "heif_image_handle_get_thumbnail", thumbnail)
            && get(dll, "heif_decode_image", decode)
            && get(dll, "heif_image_release", image_release)
            && get(dll, "heif_image_get_width", image_width)
            && get(dll, "heif_image_get_height", image_height)
            && get(dll, "heif_image_get_plane_readonly", plane);
    }

    template <typename F>
    static bool get(HMODULE dll, const char* name, F& function) {
        function = reinterpret_cast<F>(GetProcAddress(dll, name));
        return function != nullptr;
    }
};

// ----- Drawing ----------------------------------------------------------------

// Shrink RGB pixels into a 32-bit bitmap by averaging the covered source pixels.
static HBITMAP shrink(const unsigned char* source, int stride, int sw, int sh, UINT size) {
    double scale = (std::min)(1.0, double(size) / (std::max)(sw, sh));
    int dw = (std::max)(1, int(sw * scale + 0.5)), dh = (std::max)(1, int(sh * scale + 0.5));

    BITMAPINFO info = {};
    info.bmiHeader.biSize = sizeof(info.bmiHeader);
    info.bmiHeader.biWidth = dw;
    info.bmiHeader.biHeight = -dh;  // Top-down rows.
    info.bmiHeader.biPlanes = 1;
    info.bmiHeader.biBitCount = 32;
    void* bits = nullptr;
    HBITMAP bitmap = CreateDIBSection(nullptr, &info, DIB_RGB_COLORS, &bits, nullptr, 0);
    if (!bitmap) return nullptr;

    auto out = static_cast<unsigned char*>(bits);
    for (int y = 0; y < dh; ++y) {
        int y0 = int(long long(y) * sh / dh), y1 = (std::max)(y0 + 1, int(long long(y + 1) * sh / dh));
        for (int x = 0; x < dw; ++x, out += 4) {
            int x0 = int(long long(x) * sw / dw), x1 = (std::max)(x0 + 1, int(long long(x + 1) * sw / dw));
            unsigned long long r = 0, g = 0, b = 0, n = 0;
            for (int sy = y0; sy < y1; ++sy) {
                const unsigned char* p = source + size_t(sy) * stride + size_t(x0) * 3;
                for (int sx = x0; sx < x1; ++sx, p += 3, ++n) { r += p[0]; g += p[1]; b += p[2]; }
            }
            out[0] = static_cast<unsigned char>((b + n / 2) / n);
            out[1] = static_cast<unsigned char>((g + n / 2) / n);
            out[2] = static_cast<unsigned char>((r + n / 2) / n);
            out[3] = 255;
        }
    }
    return bitmap;
}

static HBITMAP render(const std::vector<unsigned char>& file, UINT size) {
    const Heif h;  // Declared first: must outlive every object below.
    if (!h.ready) return nullptr;

    std::unique_ptr<HeifContext, void (*)(HeifContext*)> context(h.context_alloc(), h.context_free);
    if (!context || h.read_memory(context.get(), file.data(), file.size(), nullptr).code) return nullptr;

    using Handle = std::unique_ptr<HeifHandle, void (*)(const HeifHandle*)>;
    HeifHandle* raw = nullptr;
    if (h.primary_handle(context.get(), &raw).code) return nullptr;
    Handle handle(raw, h.handle_release);

    // Prefer the small preview stored in the file when it is large enough.
    UINT full = (std::max)(h.width(raw), h.height(raw));
    unsigned id = 0;
    if (h.thumbnail_ids(handle.get(), &id, 1) == 1) {
        HeifHandle* stored = nullptr;
        if (!h.thumbnail(handle.get(), id, &stored).code) {
            Handle preview(stored, h.handle_release);
            if (UINT((std::max)(h.width(stored), h.height(stored))) >= (std::min)(size, full))
                handle = std::move(preview);
        }
    }

    // libheif applies the photo orientation while decoding.
    HeifImage* decoded = nullptr;
    if (h.decode(handle.get(), &decoded, kColorspaceRgb, kChromaInterleavedRgb, nullptr).code)
        return nullptr;
    std::unique_ptr<HeifImage, void (*)(const HeifImage*)> image(decoded, h.image_release);
    int stride = 0;
    const unsigned char* pixels = h.plane(decoded, kChannelInterleaved, &stride);
    int w = h.image_width(decoded, kChannelInterleaved), ht = h.image_height(decoded, kChannelInterleaved);
    return pixels && w > 0 && ht > 0 ? shrink(pixels, stride, w, ht, size) : nullptr;
}

// ----- COM objects ------------------------------------------------------------

class Provider : public IInitializeWithStream, public IThumbnailProvider {
public:
    Provider() { ++g_references; }

    IFACEMETHODIMP QueryInterface(REFIID id, void** result) override {
        static const QITAB table[] = {
            QITABENT(Provider, IInitializeWithStream), QITABENT(Provider, IThumbnailProvider), {}};
        return QISearch(this, table, id, result);
    }
    IFACEMETHODIMP_(ULONG) AddRef() override { return ++count_; }
    IFACEMETHODIMP_(ULONG) Release() override {
        long count = --count_;
        if (!count) delete this;
        return count;
    }

    IFACEMETHODIMP Initialize(IStream* stream, DWORD) override {
        if (stream_) return HRESULT_FROM_WIN32(ERROR_ALREADY_INITIALIZED);
        if (!stream) return E_POINTER;
        stream_ = stream;
        stream_->AddRef();
        return S_OK;
    }

    IFACEMETHODIMP GetThumbnail(UINT size, HBITMAP* bitmap, WTS_ALPHATYPE* alpha) override {
        if (!bitmap || !alpha) return E_POINTER;
        *bitmap = nullptr;
        *alpha = WTSAT_RGB;
        if (!stream_) return E_UNEXPECTED;
        if (!size) return E_INVALIDARG;
        try {  // Exceptions must not cross the COM boundary.
            STATSTG info = {};
            HRESULT hr = stream_->Stat(&info, STATFLAG_NONAME);
            if (FAILED(hr)) return hr;
            if (!info.cbSize.QuadPart || info.cbSize.QuadPart > kMaxFileSize) return E_FAIL;
            LARGE_INTEGER start = {};
            hr = stream_->Seek(start, STREAM_SEEK_SET, nullptr);
            if (FAILED(hr)) return hr;

            std::vector<unsigned char> file(size_t(info.cbSize.QuadPart));
            for (size_t done = 0; done < file.size();) {
                ULONG got = 0;
                hr = stream_->Read(file.data() + done, ULONG(file.size() - done), &got);
                if (FAILED(hr)) return hr;
                if (!got) return E_FAIL;
                done += got;
            }
            *bitmap = render(file, size);
            return *bitmap ? S_OK : E_FAIL;
        } catch (const std::bad_alloc&) {
            return E_OUTOFMEMORY;
        } catch (...) {
            return E_FAIL;
        }
    }

private:
    virtual ~Provider() {
        if (stream_) stream_->Release();
        --g_references;
    }
    std::atomic<long> count_{1};
    IStream* stream_ = nullptr;
};

class Factory : public IClassFactory {  // One static instance, never freed.
public:
    IFACEMETHODIMP QueryInterface(REFIID id, void** result) override {
        static const QITAB table[] = {QITABENT(Factory, IClassFactory), {}};
        return QISearch(this, table, id, result);
    }
    IFACEMETHODIMP_(ULONG) AddRef() override { return ++g_references; }
    IFACEMETHODIMP_(ULONG) Release() override { return --g_references; }
    IFACEMETHODIMP CreateInstance(IUnknown* outer, REFIID id, void** result) override {
        if (!result) return E_POINTER;
        *result = nullptr;
        if (outer) return CLASS_E_NOAGGREGATION;
        auto provider = new (std::nothrow) Provider;
        if (!provider) return E_OUTOFMEMORY;
        HRESULT hr = provider->QueryInterface(id, result);
        provider->Release();
        return hr;
    }
    IFACEMETHODIMP LockServer(BOOL lock) override {
        lock ? ++g_references : --g_references;
        return S_OK;
    }
};

STDAPI DllGetClassObject(REFCLSID clsid, REFIID id, void** result) {
    static Factory factory;
    if (!result) return E_POINTER;
    *result = nullptr;
    return clsid == CLSID_HeicThumbnails ? factory.QueryInterface(id, result) : CLASS_E_CLASSNOTAVAILABLE;
}

STDAPI DllCanUnloadNow() { return g_references ? S_FALSE : S_OK; }

BOOL APIENTRY DllMain(HMODULE module, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        g_module = module;
        DisableThreadLibraryCalls(module);
    }
    return TRUE;
}
