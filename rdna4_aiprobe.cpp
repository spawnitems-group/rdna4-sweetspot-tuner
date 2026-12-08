// rdna4_aiprobe – the precise AI test of the RDNA 4 Sweet-Spot Tuner, without Python or PyTorch.
//
// Why it exists: in 7 diagnosis runs on an RX 9070 XT (2026-11-22) exactly one thing computed wrong under undervolt:
// PyTorch's small FP16 matrix multiply (768x768), which runs on AMD's hipBLASLt library (-113 mV: 26/4889 wrong,
// -100 mV: ~2-6/6000, -88 mV: ~1/5000, factory 0). Exact Vulkan re-implementations of the same math stayed clean.
// This program calls the very same library directly: amdhip64 + hipBLASLt from AMD's official ROCm wheels, which the
// tuner downloads on request into its own "ai_pack" folder (ai_pack.py). Nothing is installed system-wide.
//
// Libraries are loaded at run time (LoadLibrary / dlopen), so this file needs no ROCm headers or SDK to build:
//   Windows: cl /nologo /EHsc /O2 /std:c++17 rdna4_aiprobe.cpp /Fe:rdna4_aiprobe.exe
//   Linux:   g++ -O2 -std=c++17 rdna4_aiprobe.cpp -ldl -o rdna4_aiprobe
//
// v3.5.16: besides FP16 it also runs FP8 (E4M3 in, FP16 out) and INT8 (in, INT32 out) matrices on the same matrix cores
// (RDNA 4 WMMA) - ComfyUI's newer kernels and FP8/INT8 checkpoints use those paths (suggestion from r/ROCm). A data type
// whose kernels hipBLASLt cannot find (e.g. RDNA 3 has no FP8) is skipped, FP16 is required.
// v3.5.30: every single matmul result is compared bit for bit with the reference (before only the last one of each
// batch). Two output slot sets alternate; one is copied back on a second stream while the GPU computes the other.
// RDNA4_AIPROBE_SYNC=1 forces the synchronous path (same coverage, lower GPU duty) for comparison.
// Usage: rdna4_aiprobe --pack <ai_pack dir> [--seconds 60] [--out result.json] [--info]
// Output: one JSON line {"ok":..,"reason":..,"cycles":..,"seconds":..,"device":..}; exit 0 = clean, 2 = wrong result,
//         3 = not usable (library missing, no GPU, ...). Same contract as ai_stress.py.
// License: MIT (same as the tuner).
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <thread>
#include <vector>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#ifndef NOMINMAX
#define NOMINMAX   // windows.h min/max macros would break std::min / std::max
#endif
#include <windows.h>
typedef HMODULE lib_t;
static lib_t open_lib(const std::string& p) { return LoadLibraryExA(p.c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH); }
static void* sym(lib_t l, const char* n) { return (void*)GetProcAddress(l, n); }
static const char* SEP = "\\";
#else
#include <dlfcn.h>
typedef void* lib_t;
static lib_t open_lib(const std::string& p) { return dlopen(p.c_str(), RTLD_NOW | RTLD_GLOBAL); }
static void* sym(lib_t l, const char* n) { return dlsym(l, n); }
static const char* SEP = "/";
#endif

// ---- the few HIP / hipBLASLt declarations we need (values from hip/library_types.h, hipblas-common.h, hipblaslt.h)
typedef int hipError_t;
typedef int hipblasStatus_t;
typedef void* hipStream_t;
enum { HIP_R_32F = 0, HIP_R_16F = 2, HIP_R_8I = 3, HIP_R_32I = 10, HIP_R_8F_E4M3 = 28, HIP_R_8F_E4M3_FNUZ = 1000 };
enum { HIPBLAS_COMPUTE_32F = 2, HIPBLAS_COMPUTE_32I = 9 };
enum { HIPBLAS_OP_N = 111, HIPBLAS_OP_T = 112 };
enum { HIPBLASLT_MATMUL_DESC_TRANSA = 0, HIPBLASLT_MATMUL_DESC_TRANSB = 1 };
enum { HIPBLASLT_MATMUL_PREF_MAX_WORKSPACE_BYTES = 1 };
enum { hipMemcpyHostToDevice = 1, hipMemcpyDeviceToHost = 2 };
struct LtAlgo { uint8_t data[16]; size_t max_workspace_bytes; };
struct LtHeur { LtAlgo algo; size_t workspaceSize; hipblasStatus_t state; float wavesCount; int reserved[4]; };

static hipError_t (*hipInit_)(unsigned);
static hipError_t (*hipGetDeviceCount_)(int*);
static hipError_t (*hipSetDevice_)(int);
static hipError_t (*hipDeviceGetName_)(char*, int, int);
static hipError_t (*hipDeviceGetPCIBusId_)(char*, int, int);
static hipError_t (*hipDeviceTotalMem_)(size_t*, int);
static hipError_t (*hipMalloc_)(void**, size_t);
static hipError_t (*hipFree_)(void*);
static hipError_t (*hipMemcpy_)(void*, const void*, size_t, int);
static hipError_t (*hipDeviceSynchronize_)();
static const char* (*hipGetErrorString_)(hipError_t);
// v3.5.30 (optional): copy-back on a second stream while the next batch computes. Missing -> synchronous fallback.
typedef void* hipEvent_t;
enum { hipStreamNonBlocking = 1, hipEventDisableTiming = 2 };
static hipError_t (*hipStreamCreateWithFlags_)(hipStream_t*, unsigned);
static hipError_t (*hipEventCreateWithFlags_)(hipEvent_t*, unsigned);
static hipError_t (*hipEventRecord_)(hipEvent_t, hipStream_t);
static hipError_t (*hipEventSynchronize_)(hipEvent_t);
static hipError_t (*hipStreamWaitEvent_)(hipStream_t, hipEvent_t, unsigned);
static hipError_t (*hipMemcpyAsync_)(void*, const void*, size_t, int, hipStream_t);
static hipError_t (*hipHostMalloc_)(void**, size_t, unsigned);
static hipblasStatus_t (*ltCreate)(void**);
static hipblasStatus_t (*ltLayoutCreate)(void**, int, uint64_t, uint64_t, int64_t);
static hipblasStatus_t (*ltDescCreate)(void**, int, int);
static hipblasStatus_t (*ltDescSetAttr)(void*, int, const void*, size_t);
static hipblasStatus_t (*ltPrefCreate)(void**);
static hipblasStatus_t (*ltPrefSetAttr)(void*, int, const void*, size_t);
static hipblasStatus_t (*ltHeuristic)(void*, void*, void*, void*, void*, void*, void*, int, LtHeur*, int*);
static hipblasStatus_t (*ltMatmul)(void*, void*, const void*, const void*, void*, const void*, void*, const void*,
                                   const void*, void*, void*, void*, const LtAlgo*, void*, size_t, hipStream_t);

static std::string g_out;
static std::string g_extra;   // v3.5.30: extra JSON fields (verify mode, burst runs, CPU wait/compare share)
static auto g_t0 = std::chrono::steady_clock::now();
static std::string g_device;
static int g_pci_bus = -1;
static std::string g_modes = "FP16";

static std::string to_lower_ascii(std::string s) {
    for (char& c : s) if (c >= 'A' && c <= 'Z') c = (char)(c - 'A' + 'a');
    return s;
}
static int parse_pci_bus(const char* bdf) {
    if (!bdf || !bdf[0]) return -1;
    // Format "0000:03:00.0" or "03:00.0"
    const char* c1 = strchr(bdf, ':');
    if (!c1) return -1;
    const char* c2 = strchr(c1 + 1, ':');
    const char* bus_str = c2 ? (c1 + 1) : bdf;
    char* endp = nullptr;
    long v = strtol(bus_str, &endp, 16);
    return (endp && endp != bus_str && v >= 0 && v <= 255) ? (int)v : -1;
}
static bool looks_integrated(const std::string& name) {
    std::string lc = to_lower_ascii(name);
    if (lc.find(" rx ") != std::string::npos || lc.find("pro ") != std::string::npos ||
        lc.find("instinct") != std::string::npos || lc.find("w7") != std::string::npos || lc.find("w6") != std::string::npos)
        return false;
    return lc.find("radeon(tm) graphics") != std::string::npos || lc == "amd radeon graphics" ||
           lc.find("vega") != std::string::npos || lc.find("780m") != std::string::npos || lc.find("890m") != std::string::npos;
}

static std::string esc(const std::string& s) {
    std::string o;
    for (char c : s) { if (c == '"' || c == '\\') o += '\\'; if ((unsigned char)c >= 32) o += c; }
    return o;
}
static double elapsed() { return std::chrono::duration<double>(std::chrono::steady_clock::now() - g_t0).count(); }
[[noreturn]] static void finish(int code, bool ok, const std::string& reason, long long cycles) {
    char buf[1024];
    snprintf(buf, sizeof buf, "{\"ok\": %s, \"reason\": \"%s\", \"cycles\": %lld, \"seconds\": %.1f, \"device\": \"%s\", \"pci_bus\": %d, "
             "\"engine\": \"hipBLASLt (native)\", \"modes\": \"%s\"%s, \"vram_gb\": 0, \"checked_gb\": 0}",
             ok ? "true" : "false", esc(reason).c_str(), cycles, elapsed(), esc(g_device).c_str(), g_pci_bus, g_modes.c_str(), g_extra.c_str());
    printf("%s\n", buf);
    fflush(stdout);
    if (!g_out.empty()) { FILE* f = fopen(g_out.c_str(), "wb"); if (f) { fputs(buf, f); fclose(f); } }
    exit(code);
}
template <class F> static bool load(lib_t l, F& fp, const char* n) { fp = (F)sym(l, n); return fp != nullptr; }

static uint16_t f2h(float f) {   // float -> IEEE half, round to nearest even (inputs are small, no inf/nan)
    uint32_t x; memcpy(&x, &f, 4);
    uint32_t sign = (x >> 16) & 0x8000, mant = x & 0x7fffff; int exp = (int)((x >> 23) & 0xff) - 127 + 15;
    if (exp <= 0) {
        if (exp < -10) return (uint16_t)sign;
        mant |= 0x800000; int shift = 14 - exp; uint32_t h = mant >> shift; uint32_t rem = mant & ((1u << shift) - 1), half = 1u << (shift - 1);
        if (rem > half || (rem == half && (h & 1))) h++;
        return (uint16_t)(sign | h);
    }
    if (exp >= 31) return (uint16_t)(sign | 0x7bff);
    uint32_t h = sign | ((uint32_t)exp << 10) | (mant >> 13); uint32_t rem = mant & 0x1fff;
    if (rem > 0x1000 || (rem == 0x1000 && (h & 1))) h++;
    return (uint16_t)h;
}

int main(int argc, char** argv) {
    std::string pack, only, req_gpu; double seconds = 60; bool info = false; int req_pci_bus = -1;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--pack" && i + 1 < argc) pack = argv[++i];
        else if (a == "--seconds" && i + 1 < argc) seconds = atof(argv[++i]);
        else if (a == "--out" && i + 1 < argc) g_out = argv[++i];
        else if (a == "--info") info = true;
        else if (a == "--only" && i + 1 < argc) only = argv[++i];   // e.g. --only FP16 (diagnosis: the v3.5.15 pattern)
        else if (a == "--pci-bus" && i + 1 < argc) req_pci_bus = atoi(argv[++i]);
        else if (a == "--gpu" && i + 1 < argc) req_gpu = argv[++i];
    }
    if (pack.empty()) finish(3, false, "--pack missing", 0);
    {   // v3.5.30: LoadLibraryEx(LOAD_WITH_ALTERED_SEARCH_PATH) / SetDllDirectory need an absolute path ("--pack ai_pack" failed)
#ifdef _WIN32
        char full[4096]; DWORD n = GetFullPathNameA(pack.c_str(), sizeof full, full, nullptr);
        if (n > 0 && n < sizeof full) pack = full;
#else
        char* full = realpath(pack.c_str(), nullptr);
        if (full) { pack = full; free(full); }
#endif
        while (pack.size() > 3 && (pack.back() == '\\' || pack.back() == '/')) pack.pop_back();
    }
#ifdef _WIN32
    {   // v3.5.16: Windows sleeps in 15.6 ms steps by default - the "2 ms pause" was really ~16 ms (62 runs/s, the GPU
        // idled at ~800 MHz, owner test 20:33: clean even at -190 mV). 1 ms timer resolution = real 2 ms pauses.
        HMODULE wm = LoadLibraryA("winmm.dll");
        typedef unsigned (__stdcall *tbp_t)(unsigned);
        tbp_t tbp = wm ? (tbp_t)GetProcAddress(wm, "timeBeginPeriod") : nullptr;
        if (tbp) tbp(1);
    }
    std::string core = pack + SEP + "_rocm_sdk_core" + SEP + "bin", libs = pack + SEP + "_rocm_sdk_libraries" + SEP + "bin";
    SetDllDirectoryA(core.c_str());   // amdhip64 loads rocm_kpack / amd_comgr from here
    lib_t hip = open_lib(core + SEP + "amdhip64_7.dll");
    if (!hip) finish(3, false, "amdhip64_7.dll not loadable from the AI test pack", 0);
    SetDllDirectoryA(libs.c_str());   // libhipblaslt -> libtensilelite-host -> origami live here
    lib_t lt = open_lib(libs + SEP + "libhipblaslt.dll");
    if (!lt) {
        DWORD err = GetLastError();
        // error 126 = a dependency is missing: the Microsoft C++ runtime is the only one outside the pack
        if (!LoadLibraryA("MSVCP140.dll") || !LoadLibraryA("VCRUNTIME140_1.dll"))
            finish(3, false, "the Microsoft Visual C++ runtime is missing - install it from https://aka.ms/vs/17/release/vc_redist.x64.exe", 0);
        finish(3, false, "libhipblaslt.dll not loadable from the AI test pack (error " + std::to_string(err) + ") - set the AI test up again", 0);
    }
#else
    std::string core = pack + SEP + "_rocm_sdk_core" + SEP + "lib", libs = pack + SEP + "_rocm_sdk_libraries" + SEP + "lib";
    lib_t hip = open_lib(core + SEP + "libamdhip64.so.7");
    if (!hip) finish(3, false, std::string("libamdhip64.so.7 not loadable: ") + dlerror(), 0);
    lib_t lt = open_lib(libs + SEP + "libhipblaslt.so.1");
    if (!lt) finish(3, false, std::string("libhipblaslt.so.1 not loadable: ") + dlerror(), 0);
#endif
    bool okh = load(hip, hipInit_, "hipInit") && load(hip, hipGetDeviceCount_, "hipGetDeviceCount") && load(hip, hipSetDevice_, "hipSetDevice") &&
               load(hip, hipDeviceGetName_, "hipDeviceGetName") && load(hip, hipMalloc_, "hipMalloc") && load(hip, hipFree_, "hipFree") &&
               load(hip, hipMemcpy_, "hipMemcpy") && load(hip, hipDeviceSynchronize_, "hipDeviceSynchronize") &&
               load(hip, hipGetErrorString_, "hipGetErrorString");
    load(hip, hipDeviceGetPCIBusId_, "hipDeviceGetPCIBusId");
    load(hip, hipDeviceTotalMem_, "hipDeviceTotalMem");
    bool ok_async = load(hip, hipStreamCreateWithFlags_, "hipStreamCreateWithFlags") && load(hip, hipEventCreateWithFlags_, "hipEventCreateWithFlags") &&
                    load(hip, hipEventRecord_, "hipEventRecord") && load(hip, hipEventSynchronize_, "hipEventSynchronize") &&
                    load(hip, hipStreamWaitEvent_, "hipStreamWaitEvent") && load(hip, hipMemcpyAsync_, "hipMemcpyAsync") &&
                    (load(hip, hipHostMalloc_, "hipHostMalloc") || load(hip, hipHostMalloc_, "hipHostAlloc"));
    bool okl = load(lt, ltCreate, "hipblasLtCreate") && load(lt, ltLayoutCreate, "hipblasLtMatrixLayoutCreate") &&
               load(lt, ltDescCreate, "hipblasLtMatmulDescCreate") && load(lt, ltDescSetAttr, "hipblasLtMatmulDescSetAttribute") &&
               load(lt, ltPrefCreate, "hipblasLtMatmulPreferenceCreate") && load(lt, ltPrefSetAttr, "hipblasLtMatmulPreferenceSetAttribute") &&
               load(lt, ltHeuristic, "hipblasLtMatmulAlgoGetHeuristic") && load(lt, ltMatmul, "hipblasLtMatmul");
    if (!okh || !okl) finish(3, false, "a HIP / hipBLASLt function is missing in the AI test pack", 0);

    int n = 0;
    if (hipInit_(0) != 0 || hipGetDeviceCount_(&n) != 0 || n < 1) finish(3, false, "no AMD GPU visible to HIP", 0);
    int best_dev = -1, best_score = -1, best_bus = -1;
    size_t best_mem = 0;
    std::string req_gpu_lc = to_lower_ascii(req_gpu);
    for (int d = 0; d < n; d++) {
        char dname[256] = {0};
        hipDeviceGetName_(dname, sizeof dname, d);
        int bus = -1;
        if (hipDeviceGetPCIBusId_) {
            char bdf[64] = {0};
            if (hipDeviceGetPCIBusId_(bdf, sizeof bdf, d) == 0) bus = parse_pci_bus(bdf);
        }
        size_t mem = 0;
        if (hipDeviceTotalMem_) hipDeviceTotalMem_(&mem, d);
        if (req_pci_bus >= 0) {
            if (bus == req_pci_bus) { best_dev = d; best_bus = bus; break; }
            continue;
        }
        int score = looks_integrated(dname) ? 0 : 100;
        if (!req_gpu_lc.empty() && to_lower_ascii(dname).find(req_gpu_lc) != std::string::npos) score += 200;
        if (score > best_score || (score == best_score && mem > best_mem)) {
            best_dev = d; best_score = score; best_bus = bus; best_mem = mem;
        }
    }
    if (best_dev < 0) finish(3, false, "requested GPU (PCI bus " + std::to_string(req_pci_bus) + ") not visible to HIP", 0);
    hipSetDevice_(best_dev);
    char name[256] = {0};
    hipDeviceGetName_(name, sizeof name, best_dev);
    g_device = name;
    g_pci_bus = best_bus;

    // One "case" per data type. Same shape as ai_stress.py's probe: 768x768, D = S x S (alpha 1, beta 0).
    const int N = 768;
    const size_t ws_bytes = 32ull << 20;
    void* dW = nullptr;
    if (hipMalloc_(&dW, ws_bytes)) finish(3, false, "hipMalloc failed", 0);
    void* h = nullptr;
    if (ltCreate(&h)) finish(3, false, "hipblasLtCreate failed (kernel library for this GPU missing?)", 0);
    uint64_t ws = ws_bytes;

    struct Case {
        std::string name; size_t in_sz, out_sz; void *dS = nullptr, *dD = nullptr, *desc = nullptr, *la = nullptr, *lb = nullptr, *ld = nullptr;
        LtHeur heur[1]; std::vector<uint8_t> ref, out; void* slot_block[2] = {nullptr, nullptr}; int batch = 24; int dim = 768; int kdim = 0; bool ok = false; float af = 1, bf = 0; int32_t ai = 1, bi = 0; bool int_scale = false;
    };
    std::vector<Case> cases;
    uint64_t s = 7;
    auto lcg = [&]() { s = s * 6364136223846793005ULL + 1442695040888963407ULL; return s; };
    // try one configuration: in/out types, compute/scale type, op of A/B; true if hipBLASLt has a kernel and it computes
    auto setup = [&](Case& c, const std::vector<uint8_t>& host, int tin, int tout, int comp, int scale, int opa, int opb) -> bool {
        // D (M x M) = A (M x K) * B (K x M); A and B share one input buffer of M*K values. K = M for the PyTorch shape,
        // v3.5.30: the load burst uses a large K (more math per output byte, so every result can be checked cheaply).
        const int D = c.dim, K = c.kdim > 0 ? c.kdim : c.dim;
        if (!c.dS) { if (hipMalloc_(&c.dS, (size_t)D * K * c.in_sz) || hipMalloc_(&c.dD, (size_t)D * D * c.out_sz)) return false;
                     hipMemcpy_(c.dS, host.data(), host.size(), hipMemcpyHostToDevice); }
        void *desc = nullptr, *la = nullptr, *lb = nullptr, *ld = nullptr, *pref = nullptr;
        if (ltDescCreate(&desc, comp, scale) ||
            (opa == HIPBLAS_OP_N ? ltLayoutCreate(&la, tin, D, K, D) : ltLayoutCreate(&la, tin, K, D, K)) ||
            (opb == HIPBLAS_OP_N ? ltLayoutCreate(&lb, tin, K, D, K) : ltLayoutCreate(&lb, tin, D, K, D)) ||
            ltLayoutCreate(&ld, tout, D, D, D) || ltPrefCreate(&pref))
            return false;
        ltDescSetAttr(desc, HIPBLASLT_MATMUL_DESC_TRANSA, &opa, sizeof opa);
        ltDescSetAttr(desc, HIPBLASLT_MATMUL_DESC_TRANSB, &opb, sizeof opb);
        ltPrefSetAttr(pref, HIPBLASLT_MATMUL_PREF_MAX_WORKSPACE_BYTES, &ws, sizeof ws);
        memset(c.heur, 0, sizeof c.heur);
        int found = 0;
        if (ltHeuristic(h, desc, la, lb, ld, ld, pref, 1, c.heur, &found) || found < 1) return false;
        c.desc = desc; c.la = la; c.lb = lb; c.ld = ld; c.int_scale = (scale == HIP_R_32I);
        return true;
    };
    auto enqueue = [&](Case& c, void* d, hipStream_t stream = nullptr) -> int {
        const void* a = c.int_scale ? (const void*)&c.ai : (const void*)&c.af;
        const void* b = c.int_scale ? (const void*)&c.bi : (const void*)&c.bf;
        return ltMatmul(h, c.desc, a, c.dS, c.la, c.dS, c.lb, b, d, c.ld, d, c.ld, &c.heur[0].algo, dW, ws_bytes, stream);
    };
    auto run = [&](Case& c) -> int {
        int st = enqueue(c, c.dD);
        if (st) return st;
        return hipDeviceSynchronize_() ? -1 : 0;
    };
    auto first = [&](Case& c) -> bool {   // first run = reference; must not be all zero
        if (run(c) != 0) return false;
        size_t ob = (size_t)c.dim * c.dim * c.out_sz;
        c.ref.resize(ob); c.out.resize(ob);
        hipMemcpy_(c.ref.data(), c.dD, ob, hipMemcpyDeviceToHost);
        for (auto v : c.ref) if (v) return true;
        return false;
    };
    const int OPS[2][2] = {{HIPBLAS_OP_N, HIPBLAS_OP_N}, {HIPBLAS_OP_T, HIPBLAS_OP_N}};

    {   // FP16 in / FP16 out, FP32 accumulate: values ~N(0,1)*0.05 (Box-Muller from a fixed LCG) - required
        Case c; c.name = "FP16"; c.in_sz = 2; c.out_sz = 2;
        std::vector<uint8_t> host((size_t)N * N * 2);
        for (size_t k = 0; k < (size_t)N * N; k++) {
            double u1 = ((lcg() >> 11) + 1.0) / 9007199254740993.0, u2 = (lcg() >> 11) / 9007199254740992.0;
            uint16_t v = f2h((float)(sqrt(-2.0 * log(u1)) * cos(6.283185307179586 * u2) * 0.05));
            memcpy(&host[k * 2], &v, 2);
        }
        bool ok = false;
        for (auto& o : OPS) if (setup(c, host, HIP_R_16F, HIP_R_16F, HIPBLAS_COMPUTE_32F, HIP_R_32F, o[0], o[1])) { ok = true; break; }
        if (!ok) finish(3, false, "hipBLASLt found no FP16 kernel for this GPU (pack incomplete or GPU not supported)", 0);
        if (!first(c)) finish(3, false, "hipBLASLt FP16 matmul failed at the first run", 0);
        cases.push_back(std::move(c));
    }
    {   // FP8 E4M3 in / FP16 out, FP32 accumulate: |x| in [1/16, 1.9], random sign - never NaN (0x7F/0xFF) or Inf
        Case c; c.name = "FP8"; c.in_sz = 1; c.out_sz = 2;
        std::vector<uint8_t> host((size_t)N * N);
        for (auto& b : host) { uint64_t r = lcg() >> 33; b = (uint8_t)(((r & 1) << 7) | ((3 + (r >> 1) % 5) << 3) | ((r >> 4) & 7)); }
        bool ok = false;
        for (int t : {HIP_R_8F_E4M3, HIP_R_8F_E4M3_FNUZ}) { for (auto& o : OPS) if (setup(c, host, t, HIP_R_16F, HIPBLAS_COMPUTE_32F, HIP_R_32F, o[0], o[1])) { ok = true; break; } if (ok) break; }
        if (ok && first(c)) cases.push_back(std::move(c));
    }
    {   // INT8 in / INT32 out, INT32 accumulate: values -8..7
        Case c; c.name = "INT8"; c.in_sz = 1; c.out_sz = 4;
        std::vector<uint8_t> host((size_t)N * N);
        for (auto& b : host) b = (uint8_t)(int8_t)((int)((lcg() >> 33) % 16) - 8);
        bool ok = false;
        for (int sc : {HIP_R_32I, HIP_R_32F}) { for (auto& o : OPS) if (setup(c, host, HIP_R_8I, HIP_R_32I, HIPBLAS_COMPUTE_32I, sc, o[0], o[1])) { ok = true; break; } if (ok) break; }
        if (ok && first(c)) cases.push_back(std::move(c));
    }
    if (!only.empty()) { std::vector<Case> keep; for (auto& c : cases) if (c.name == only) keep.push_back(std::move(c)); if (!keep.empty()) cases.swap(keep); }
    g_modes.clear();
    for (auto& c : cases) g_modes += (g_modes.empty() ? "" : "+") + c.name;
    if (info) finish(0, true, "AI test pack works (hipBLASLt " + g_modes + " 768x768)", 1);

    // Heavy load for the bursts: v3.5.16 / v3.5.29 used 4096x4096 FP16 matmuls (32 MB result per 0.14 TFLOP - too much
    // data to check every result without starving the GPU). v3.5.30: 2048x2048 results with K = 16384 - the same
    // 0.14 TFLOP of matrix-core work per run, but only 8 MB to copy back and compare, so every single run is verified.
    // Values: fast deterministic 3-uniform CLT normal approximation (no log/sqrt/cos on 33.5M values).
    Case big; big.name = "FP16 GEMM (K=16384)"; big.in_sz = 2; big.out_sz = 2; big.dim = 2048; big.kdim = 16384; big.batch = 8;
    bool big_ok = false;
    {
        const size_t nv = (size_t)big.dim * big.kdim;
        std::vector<uint8_t> host(nv * 2);
        uint64_t s2 = 11;
        auto nxt_u = [&]() -> float {
            s2 = s2 * 6364136223846793005ULL + 1442695040888963407ULL;
            return (float)((int32_t)(s2 >> 40) - 8388608) * (1.0f / 8388608.0f);   // [-1, 1)
        };
        uint16_t* dst = reinterpret_cast<uint16_t*>(host.data());
        for (size_t k = 0; k < nv; k++) {
            float g = (nxt_u() + nxt_u() + nxt_u()) * 0.05f;
            dst[k] = f2h(g);
        }
        for (auto& o : OPS) if (setup(big, host, HIP_R_16F, HIP_R_16F, HIPBLAS_COMPUTE_32F, HIP_R_32F, o[0], o[1])) { big_ok = true; break; }
        if (big_ok) big_ok = first(big);
    }

    // v3.5.30: EVERY matmul result is compared bit for bit with the reference (before: only the last of each batch,
    // ~1 of 24 in the 768 phase and ~0.1 % in the 4096 burst). Each run of a batch writes its own output slot; two slot
    // sets alternate, so while the GPU computes batch n the CPU copies batch n-1 back (second stream, copy engine) and
    // compares it - the GPU queue stays full. Without the async HIP calls everything runs synchronously (same coverage).
    long long cycles = 1;   // the reference run
    std::vector<Case*> all;
    for (auto& c : cases) all.push_back(&c);
    if (big_ok) all.push_back(&big);
    size_t host_bytes = 0;
    for (Case* c : all) {
        size_t ob = c->ref.size();
        for (int k = 0; k < 2; k++)      // one contiguous block per slot set -> one copy per batch
            if (hipMalloc_(&c->slot_block[k], ob * c->batch)) finish(3, false, "hipMalloc failed for the " + c->name + " output slots (VRAM full?)", 0);
        host_bytes = std::max(host_bytes, ob * c->batch);
    }
    hipStream_t sc = nullptr, sx = nullptr;
    hipEvent_t ev_done[2] = {nullptr, nullptr};
    hipEvent_t ev_copy = nullptr;
    uint8_t* host = nullptr;
    std::vector<uint8_t> host_pageable;
    bool async = ok_async && !hipStreamCreateWithFlags_(&sc, hipStreamNonBlocking) && !hipStreamCreateWithFlags_(&sx, hipStreamNonBlocking) &&
                 !hipEventCreateWithFlags_(&ev_done[0], hipEventDisableTiming) && !hipEventCreateWithFlags_(&ev_done[1], hipEventDisableTiming);
    if (async && hipEventCreateWithFlags_(&ev_copy, hipEventDisableTiming)) async = false;
    if (async && (hipHostMalloc_((void**)&host, host_bytes, 0) || !host)) async = false;   // pinned host memory
    if (!async) { sc = nullptr; host_pageable.resize(host_bytes); host = host_pageable.data(); }
    if (getenv("RDNA4_AIPROBE_SYNC")) { async = false; sc = nullptr; host_pageable.resize(host_bytes); host = host_pageable.data(); }

    auto check = [&](Case& c, const uint8_t* got, const char* phase) {
        if (memcmp(got, c.ref.data(), c.ref.size()) == 0) return;
        size_t bad = 0, n = c.ref.size() / c.out_sz;
        for (size_t i = 0; i < n; i++) bad += memcmp(got + i * c.out_sz, &c.ref[i * c.out_sz], c.out_sz) != 0;
        char r[240];
        snprintf(r, sizeof r, "wrong result in the %d %s matrix (hipBLASLt, %s) after %.1f s / %lld runs (%zu of %zu values)",
                 c.dim, c.name.c_str(), phase, elapsed(), cycles, bad, n);
        finish(2, false, r, cycles);
    };
    // compare all results of a batch against the reference, slots spread over up to 4 CPU threads
    const unsigned hw = std::max(1u, std::min(4u, std::thread::hardware_concurrency()));
    double t_wait = 0, t_cmp = 0;                     // time the CPU spent waiting for copies / comparing (reported)
    auto now = []() { return std::chrono::steady_clock::now(); };
    auto secs = [](std::chrono::steady_clock::time_point a, std::chrono::steady_clock::time_point b) { return std::chrono::duration<double>(b - a).count(); };
    auto first_bad = [&](Case& c, int B) -> int {
        const size_t ob = c.ref.size();
        const unsigned nt = (B * ob < (2u << 20)) ? 1u : std::min<unsigned>(hw, (unsigned)B);
        if (nt == 1) { for (int i = 0; i < B; i++) if (memcmp(host + i * ob, c.ref.data(), ob) != 0) return i; return -1; }
        std::vector<int> bad(nt, -1); std::vector<std::thread> th;
        for (unsigned t = 0; t < nt; t++)
            th.emplace_back([&, t]() { for (int i = (int)t; i < B; i += (int)nt) if (memcmp(host + i * ob, c.ref.data(), ob) != 0) { bad[t] = i; return; } });
        for (auto& x : th) x.join();
        int r = -1; for (int b : bad) if (b >= 0 && (r < 0 || b < r)) r = b;
        return r;
    };
    // copy one finished slot set back and compare every run in it
    auto verify_set = [&](Case& c, int set, const char* phase) {
        const size_t ob = c.ref.size(); const int B = c.batch;
        auto t0 = now();
        if (async) {
            if (hipStreamWaitEvent_(sx, ev_done[set], 0) || hipMemcpyAsync_(host, c.slot_block[set], ob * B, hipMemcpyDeviceToHost, sx) ||
                hipEventRecord_(ev_copy, sx))
                finish(2, false, "GPU copy error during " + std::string(phase) + " (driver reset?)", cycles);
            if (hipEventSynchronize_(ev_copy)) finish(2, false, "GPU error during " + std::string(phase) + " (driver reset?)", cycles);
        } else if (hipMemcpy_(host, c.slot_block[set], ob * B, hipMemcpyDeviceToHost)) {
            finish(2, false, "GPU copy error during " + std::string(phase) + " (driver reset?)", cycles);
        }
        auto t1 = now();
        int bad = first_bad(c, B);
        t_wait += secs(t0, t1); t_cmp += secs(t1, now());
        if (bad >= 0) { cycles += bad; check(c, host + bad * ob, phase); }
        cycles += B;
    };
    // run batches of case c until run time `until`, double-buffered; gap: 1 ms idle every 6th batch (voltage transients)
    auto t_loop = std::chrono::steady_clock::now();
    auto run_sec = [&]() { return std::chrono::duration<double>(std::chrono::steady_clock::now() - t_loop).count(); };
    auto pump = [&](Case& c, double until, bool gap, const char* phase) {
        int cur = 0, pending = -1;
        do {
            const int set = cur & 1;
            for (int i = 0; i < c.batch; i++) {
                int st = enqueue(c, (uint8_t*)c.slot_block[set] + (size_t)i * c.ref.size(), sc);
                if (st) finish(2, false, "hipBLASLt " + c.name + " matmul error " + std::to_string(st) + " after " + std::to_string(cycles) + " runs (driver reset?)", cycles);
            }
            if (async ? (hipEventRecord_(ev_done[set], sc) != 0) : (hipDeviceSynchronize_() != 0))
                finish(2, false, "hipBLASLt " + c.name + " sync error after " + std::to_string(cycles) + " runs (driver reset?)", cycles);
            if (pending >= 0) verify_set(c, pending, phase);   // overlaps with the batch just queued
            pending = set; cur++;
            if (gap && cur % 6 == 0) {
                verify_set(c, pending, phase); pending = -1;
                std::this_thread::sleep_for(std::chrono::milliseconds(1));
            }
        } while (run_sec() < until);
        if (pending >= 0) verify_set(c, pending, phase);
    };

    // Load pattern (v3.5.29, 3.0 s period so AMD SMU 14's 1.0 s telemetry window sees real full boost & full power):
    //   1.50 s heavy burst: 2048x2048 (K=16384) FP16 matmuls in batches of 8 (fallback: 768 FP16 batches of 24),
    //   1.50 s high-clock 768x768 phase: batches of 24 with a 1 ms transient gap every 6th batch; every 3rd period it
    //          runs FP8 / INT8 instead of FP16. Every single result of both phases is verified bit for bit.
    size_t rr = 0;
    long long burst_runs = 0;
    while (run_sec() < seconds) {
        double t = run_sec(), phase_t = fmod(t, 3.0), period0 = t - phase_t;
        if (phase_t < 1.50) {
            long long c0 = cycles;
            pump(big_ok ? big : cases[0], std::min(seconds, period0 + 1.50), false, "load burst");
            burst_runs += cycles - c0;
            continue;
        }
        bool other = cases.size() > 1 && (((long long)floor(t / 3.0)) % 3 == 2);
        Case& c = other ? cases[1 + (rr++ % (cases.size() - 1))] : cases[0];
        pump(c, std::min(seconds, period0 + 3.0), true, "partial load");
    }
    {
        char x[200]; double run = std::max(run_sec(), 1e-3);
        snprintf(x, sizeof x, ", \"verify\": \"%s\", \"burst\": \"%s\", \"burst_runs\": %lld, \"cpu_wait_pct\": %.0f, \"cpu_compare_pct\": %.0f",
                 async ? "all-async" : "all-sync", big_ok ? "2048xK16384" : "768", burst_runs, 100 * t_wait / run, 100 * t_cmp / run);
        g_extra = x;
    }
    finish(0, true, "", cycles);
}
