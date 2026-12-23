#include <iostream>
#include <string>
#include <vector>
#include <utility>
#include <windows.h>

#include "SDK/ADLXHelper/Windows/Cpp/ADLXHelper.h"
#include "SDK/Include/IGPUTuning.h"
#include "SDK/Include/IGPUManualGFXTuning.h"
#include "SDK/Include/IGPUManualVRAMTuning.h"
#include "SDK/Include/IGPUManualPowerTuning.h"
#include "SDK/Include/IGPUManualFanTuning.h"
#include "SDK/Include/IPerformanceMonitoring.h"
#include "SDK/Include/IPerformanceMonitoring2.h"

using namespace adlx;

ADLXHelper g_ADLXHelp;

void PrintUsage() {
    std::cout << "Usage:\n"
              << "  rdna4_adlx_bridge.exe [--adlx-legacy] --list-gpus\n"
              << "  rdna4_adlx_bridge.exe [--adlx-legacy] [--gpu <unique_id|bus:N|idx:N>] --status\n"
              << "  rdna4_adlx_bridge.exe [--adlx-legacy] [--gpu <id>] --set-uv <offset_mv>\n"
              << "  rdna4_adlx_bridge.exe [--adlx-legacy] [--gpu <id>] --set-vram <freq_mhz> <fast_timing_0_or_1>\n"
              << "  rdna4_adlx_bridge.exe [--adlx-legacy] [--gpu <id>] --set-power <limit_percent>\n"
              << "  rdna4_adlx_bridge.exe [--adlx-legacy] [--gpu <id>] --get-fan\n"
              << "  rdna4_adlx_bridge.exe [--adlx-legacy] [--gpu <id>] --set-fan <zero_rpm_0_or_1> <temp:speed,temp:speed,...>\n"
              << "  rdna4_adlx_bridge.exe [--adlx-legacy] [--gpu <id>] --get-limits\n"
              << "  rdna4_adlx_bridge.exe [--adlx-legacy] [--gpu <id>] --monitor <seconds> [interval_ms]\n"
              << "  rdna4_adlx_bridge.exe [--adlx-legacy] [--gpu <id>] --get-clock\n"
              << "  rdna4_adlx_bridge.exe [--adlx-legacy] [--gpu <id>] --set-clock <max_frequency_value>\n"
              << "  rdna4_adlx_bridge.exe [--adlx-legacy] [--gpu <id>] --reset\n";
}

static bool ParseIntSafe(const char* s, int& out) {
    if (!s || !*s) return false;
    try {
        size_t pos = 0;
        std::string str(s);
        int v = std::stoi(str, &pos);
        if (pos != str.size()) return false;
        out = v;
        return true;
    } catch (...) {
        return false;
    }
}

// v3.5.34: Never unload & re-initialize amdadlx64.dll in the same process (FreeLibrary + reload crashes
// amdadlx64.dll with 0xC0000005 / 0xC0000374 heap corruption on mixed/legacy AMD drivers like 32.0.31044).
// Instead, re-exec a clean child instance of self with --adlx-legacy inheriting stdout/stderr.
static int ReexecLegacy(int argc, char* argv[]) {
    wchar_t exePath[MAX_PATH] = {};
    if (!GetModuleFileNameW(nullptr, exePath, MAX_PATH)) return -1;
    std::wstring cmd = L"\"";
    cmd += exePath;
    cmd += L"\" --adlx-legacy";
    for (int i = 1; i < argc; ++i) {
        if (std::string(argv[i]) == "--adlx-legacy") continue;
        std::string a(argv[i]);
        int wlen = MultiByteToWideChar(CP_UTF8, 0, a.c_str(), (int)a.size(), nullptr, 0);
        std::wstring wa(wlen, L'\0');
        MultiByteToWideChar(CP_UTF8, 0, a.c_str(), (int)a.size(), &wa[0], wlen);
        cmd += L" \"";
        for (wchar_t c : wa) {
            if (c == L'"') cmd += L"\\\"";
            else cmd += c;
        }
        cmd += L"\"";
    }
    STARTUPINFOW si = {};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
    si.hStdOutput = GetStdHandle(STD_OUTPUT_HANDLE);
    si.hStdError = GetStdHandle(STD_ERROR_HANDLE);
    PROCESS_INFORMATION pi = {};
    std::vector<wchar_t> buf(cmd.begin(), cmd.end());
    buf.push_back(L'\0');
    if (!CreateProcessW(exePath, buf.data(), nullptr, nullptr, TRUE, 0, nullptr, nullptr, &si, &pi)) {
        return -1;
    }
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD childCode = 1;
    GetExitCodeProcess(pi.hProcess, &childCode);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return (int)childCode;
}

static const char* GpuTypeName(ADLX_GPU_TYPE t) {
    if (t == GPUTYPE_DISCRETE) return "discrete";
    if (t == GPUTYPE_INTEGRATED) return "integrated";
    return "undefined";
}

static int PciBusFromUniqueId(adlx_int uid) {
    return (uid > 0) ? ((uid >> 8) & 0xFF) : -1;
}

// ADLX UniqueId is opaque. For the HAL use the official mapping, never a
// bit-shift guess. Older bridges retain their legacy bus hint for v3 callers.
static int MappedBus(IADLXGPU* gpu) {
    auto mapping = g_ADLXHelp.GetAdlMapping();
    adlx_int bus = -1, device = -1, function = -1;
    return mapping && ADLX_SUCCEEDED(mapping->BdfFromADLXGPU(gpu, &bus, &device, &function)) ? bus : -1;
}

static bool Within(const ADLX_IntRange& range, long long value) {
    return range.step > 0 && value >= range.minValue && value <= range.maxValue &&
           (value - range.minValue) % range.step == 0;
}

static void PrintRange(const char* name, const ADLX_IntRange& r) {
    std::cout << ", \"" << name << "_min\": " << r.minValue << ", \"" << name << "_max\": " << r.maxValue
              << ", \"" << name << "_step\": " << r.step;
}

static void PrintCurve(const char* key, IADLXManualFanTuningStateList* states) {
    std::cout << ", \"" << key << "\": [";
    for (adlx_uint i = states->Begin(); i != states->End(); ++i) {
        IADLXManualFanTuningStatePtr st;
        adlx_int t = 0, sp = 0;
        if (i != states->Begin()) std::cout << ", ";
        if (ADLX_SUCCEEDED(states->At(i, &st)) && st != nullptr &&
            ADLX_SUCCEEDED(st->GetTemperature(&t)) && ADLX_SUCCEEDED(st->GetFanSpeed(&sp)))
            std::cout << "[" << t << ", " << sp << "]";
        else std::cout << "null";
    }
    std::cout << "]";
}

// Report precisely which presets can be restored. Explicitly unsupported
// timing control differs from a supported control with missing readback.
static void PrintTimingSupport(IADLXManualVRAMTuning2* memory) {
    adlx_bool supported = false;
    ADLX_RESULT rc = memory->IsSupportedMemoryTiming(&supported);
    if (ADLX_FAILED(rc)) return;
    std::cout << ", \"timing_supported\": " << (supported ? "true" : "false");
    if (!supported) return;
    IADLXMemoryTimingDescriptionListPtr timings;
    rc = memory->GetSupportedMemoryTimingDescriptionList(&timings);
    if (ADLX_FAILED(rc) || timings == nullptr) return;
    std::cout << ", \"timings\": [";
    for (adlx_uint i = timings->Begin(); i != timings->End(); ++i) {
        IADLXMemoryTimingDescriptionPtr item;
        ADLX_MEMORYTIMING_DESCRIPTION timing = MEMORYTIMING_DEFAULT;
        if (i != timings->Begin()) std::cout << ", ";
        if (ADLX_SUCCEEDED(timings->At(i, &item)) && item != nullptr &&
                ADLX_SUCCEEDED(item->GetDescription(&timing))) std::cout << int(timing);
        else std::cout << "null";
    }
    std::cout << "]";
}

// Keys absent from this section are unavailable. A missing hotspot must
// never be synthesized from edge temperature for thermal checks.
static void PrintSensors(IADLXGPUMetrics* metrics, int uid, int bus, int request = 0) {
    adlx_double x = 0;
    adlx_int n = 0;
    std::cout << "{\"status\":\"ok\",\"unique_id\":" << uid << ",\"pci_bus\":" << bus;
    if (request) std::cout << ",\"request\":" << request;
    adlx_int64 stamp = 0;
    ADLX_RESULT stamped = metrics->TimeStamp(&stamp);
    if (ADLX_SUCCEEDED(stamped)) std::cout << ",\"sample_ms\":" << stamp;
    if (ADLX_SUCCEEDED(metrics->GPUHotspotTemperature(&x)) && x > 0) std::cout << ",\"hotspot_c\":" << x;
    if (ADLX_SUCCEEDED(metrics->GPUTemperature(&x)) && x > 0) std::cout << ",\"temp_c\":" << x;
    if (ADLX_SUCCEEDED(metrics->GPUTotalBoardPower(&x)) && x > 0) std::cout << ",\"power_w\":" << x;
    if (ADLX_SUCCEEDED(metrics->GPUUsage(&x))) std::cout << ",\"busy_pct\":" << x;
    if (ADLX_SUCCEEDED(metrics->GPUVRAM(&n))) std::cout << ",\"vram_used_mb\":" << n;
    if (ADLX_SUCCEEDED(metrics->GPUVRAMClockSpeed(&n))) std::cout << ",\"vram_mhz\":" << n;
    if (ADLX_SUCCEEDED(metrics->GPUClockSpeed(&n))) std::cout << ",\"gpu_mhz\":" << n;
    if (ADLX_SUCCEEDED(metrics->GPUFanSpeed(&n))) std::cout << ",\"fan_rpm\":" << n;
    if (ADLX_SUCCEEDED(metrics->GPUVoltage(&n))) std::cout << ",\"voltage_mv\":" << n;
    IADLXGPUMetrics1Ptr ext(metrics);
    if (ext != nullptr && ADLX_SUCCEEDED(ext->GPUMemoryTemperature(&x)) && x > 0) std::cout << ",\"memory_c\":" << x;
    std::cout << "}" << std::endl;
}

std::string EscapeJson(const char* s) {
    if (!s) return "AMD Radeon RDNA 4 GPU";
    std::string out;
    for (; *s; ++s) {
        if (*s == '"' || *s == '\\') out += '\\';
        out += *s;
    }
    return out;
}

int main(int argc, char* argv[]) {
    if (argc < 2) {
        PrintUsage();
        return 1;
    }

    std::string gpuSpec;
    bool forceLegacy = false;
    int requiredBus = -1;
    std::string requiredDevice;
    {
        char envBuf[16] = {};
        if (GetEnvironmentVariableA("RDNA4_ADLX_LEGACY", envBuf, sizeof(envBuf)) > 0 && std::string(envBuf) == "1") {
            forceLegacy = true;
        }
    }
    int argBase = 1;
    while (argBase < argc) {
        std::string a = argv[argBase];
        if (a == "--adlx-legacy") {
            forceLegacy = true;
            argBase += 1;
        } else if (a == "--bind" && argBase + 2 < argc) {
            if (!ParseIntSafe(argv[argBase + 1], requiredBus) || requiredBus < 0 || requiredBus > 255) return 1;
            requiredDevice = argv[argBase + 2];
            argBase += 3;
        } else if (a == "--gpu" && argBase + 1 < argc) {
            gpuSpec = argv[argBase + 1];
            argBase += 2;
        } else {
            break;
        }
    }
    if (argBase >= argc) {
        PrintUsage();
        return 1;
    }
    int cmdArgc = argc - argBase;
    char** cmdArgv = argv + argBase;
    std::string cmd = cmdArgv[0];

    auto gpuCount = []() -> adlx_uint {
        IADLXSystem* s = g_ADLXHelp.GetSystemServices();
        if (s == nullptr) return 0;
        IADLXGPUListPtr l;
        if (ADLX_FAILED(s->GetGPUs(&l)) || l == nullptr) return 0;
        return l->Size();
    };
    bool legacyInit = forceLegacy;
    ADLX_RESULT res = forceLegacy ? g_ADLXHelp.InitializeWithIncompatibleDriver() : g_ADLXHelp.Initialize();
    // v3.5.34: If normal init fails or lists 0 GPUs on an older/AI AMD driver, re-exec a clean child process
    // with --adlx-legacy rather than calling Terminate() + InitializeWithIncompatibleDriver() in-process
    // (unloading & reloading amdadlx64.dll in the same process crashes with 0xC0000005 / 0xC0000374).
    // A bound write must never escape a supervisor timeout via a child process.
    if (requiredBus < 0 && !forceLegacy && (ADLX_FAILED(res) || gpuCount() == 0)) {
        int childRc = ReexecLegacy(argc, argv);
        if (childRc >= 0) {
            std::cout.flush();
            std::cerr.flush();
            TerminateProcess(GetCurrentProcess(), (UINT)childRc);
        }
    }
    if (ADLX_FAILED(res)) {
        std::cout << "{\"error\": \"ADLX initialization failed on this driver (mode: "
                  << (legacyInit ? "legacy" : "normal") << ", code: " << res
                  << ") - the installed AMD driver has no usable ADLX\", \"code\": " << res << "}" << std::endl;
        std::cout.flush();
        TerminateProcess(GetCurrentProcess(), 1);
    }

    int exitCode = 0;
    {
        IADLXSystem* sys = g_ADLXHelp.GetSystemServices();
        IADLXGPUListPtr gpus;
        res = sys->GetGPUs(&gpus);
        if (ADLX_FAILED(res) || gpus == nullptr || gpus->Empty()) {
            const char* ver = g_ADLXHelp.QueryVersion();
            std::cout << "{\"error\": \"No AMD GPUs detected by ADLX (ADLX " << (ver ? ver : "?")
                      << ", tried normal and legacy-driver mode) - this AMD driver does not expose the card to ADLX\"}" << std::endl;
            exitCode = 1;
        } else if (cmd == "--list-gpus") {
            std::cout << "{\"status\": \"ok\", \"hal\": 3, \"adlx_legacy_mode\": " << (legacyInit ? "true" : "false") << ", \"gpus\": [";
            bool first = true;
            for (adlx_uint i = 0; i < gpus->Size(); ++i) {
                IADLXGPUPtr candidate;
                if (ADLX_SUCCEEDED(gpus->At(i, &candidate)) && candidate != nullptr) {
                    const char* rawName = nullptr;
                    const char* rawDevId = nullptr;
                    const char* rawPnp = nullptr;
                    ADLX_GPU_TYPE gpuType = GPUTYPE_UNDEFINED;
                    adlx_int uid = -1;
                    adlx_uint vramMb = 0;
                    candidate->Name(&rawName);
                    candidate->Type(&gpuType);
                    candidate->UniqueId(&uid);
                    candidate->TotalVRAM(&vramMb);
                    candidate->DeviceId(&rawDevId);
                    candidate->PNPString(&rawPnp);
                    if (!first) std::cout << ", ";
                    first = false;
                    std::cout << "{\"index\": " << i
                              << ", \"unique_id\": " << uid
                              << ", \"mapped_bus\": " << MappedBus(candidate)
                              << ", \"pci_bus\": " << PciBusFromUniqueId(uid)
                              << ", \"name\": \"" << EscapeJson(rawName) << "\""
                              << ", \"type\": \"" << GpuTypeName(gpuType) << "\""
                              << ", \"vram_mb\": " << vramMb
                              << ", \"device_id\": \"" << EscapeJson(rawDevId ? rawDevId : "") << "\""
                              << ", \"pnp\": \"" << EscapeJson(rawPnp ? rawPnp : "") << "\"}";
                }
            }
            std::cout << "]}" << std::endl;
        } else {
            IADLXGPUPtr gpu;
            if (!gpuSpec.empty()) {
                bool wantBus = gpuSpec.rfind("bus:", 0) == 0;
                bool wantUid = gpuSpec.rfind("uid:", 0) == 0;
                bool wantIdx = gpuSpec.rfind("idx:", 0) == 0;
                int targetVal = -1;
                try {
                    targetVal = std::stoi(wantBus || wantUid || wantIdx ? gpuSpec.substr(4) : gpuSpec);
                } catch (...) {
                    targetVal = -999999;
                }
                if (wantIdx) {
                    if (targetVal >= 0 && (adlx_uint)targetVal < gpus->Size()) {
                        gpus->At((adlx_uint)targetVal, &gpu);
                    }
                } else {
                    for (adlx_uint i = 0; i < gpus->Size(); ++i) {
                        IADLXGPUPtr candidate;
                        if (ADLX_SUCCEEDED(gpus->At(i, &candidate)) && candidate != nullptr) {
                            adlx_int uid = -1;
                            candidate->UniqueId(&uid);
                            if (wantBus) {
                                if (PciBusFromUniqueId(uid) == targetVal) { gpu = candidate; break; }
                            } else if (uid == targetVal) {
                                gpu = candidate;
                                break;
                            }
                        }
                    }
                    if (gpu == nullptr && !wantBus && !wantUid && targetVal >= 0 && (adlx_uint)targetVal < gpus->Size()) {
                        gpus->At((adlx_uint)targetVal, &gpu);
                    }
                }
                if (gpu == nullptr) {
                    std::cout << "{\"error\": \"Requested GPU not found (" << EscapeJson(gpuSpec.c_str()) << ")\"}" << std::endl;
                    exitCode = 1;
                }
            } else {
                adlx_uint bestVram = 0;
                for (adlx_uint i = 0; i < gpus->Size(); ++i) {
                    IADLXGPUPtr candidate;
                    if (ADLX_SUCCEEDED(gpus->At(i, &candidate)) && candidate != nullptr) {
                        ADLX_GPU_TYPE gpuType = GPUTYPE_UNDEFINED;
                        adlx_uint vramMb = 0;
                        candidate->Type(&gpuType);
                        candidate->TotalVRAM(&vramMb);
                        if (gpuType == GPUTYPE_DISCRETE) {
                            if (gpu == nullptr || vramMb > bestVram) {
                                gpu = candidate;
                                bestVram = vramMb;
                            }
                        } else if (gpu == nullptr) {
                            gpu = candidate;
                        }
                    }
                }
            }

            if (gpu != nullptr) {
            const char* rawName = nullptr;
            gpu->Name(&rawName);
            std::string gpuName = EscapeJson(rawName);
            adlx_int gpuUid = -1;
            gpu->UniqueId(&gpuUid);
            int gpuBus = PciBusFromUniqueId(gpuUid);
            if (requiredBus >= 0) {
                const char* dev = nullptr;
                ADLX_GPU_TYPE kind = GPUTYPE_UNDEFINED;
                gpuBus = MappedBus(gpu);
                if (gpuBus != requiredBus || gpuUid <= 0 || gpuSpec != "uid:" + std::to_string(gpuUid)
                        || ADLX_FAILED(gpu->DeviceId(&dev)) || !dev || requiredDevice != dev
                        || ADLX_FAILED(gpu->Type(&kind)) || kind != GPUTYPE_DISCRETE) {
                    std::cout << "{\"error\":\"GPU identity changed\"}" << std::endl;
                    return 1;
                }
            }

            IADLXGPUTuningServicesPtr tuningService;
            res = sys->GetGPUTuningServices(&tuningService);
            if (ADLX_FAILED(res) || tuningService == nullptr) {
                std::cout << "{\"error\": \"Failed to get ADLX GPU Tuning Services\", \"code\": " << res << "}" << std::endl;
                exitCode = 1;
            } else {
                if (cmd == "--sample-pipe" && requiredBus >= 0 && cmdArgc == 1) {
                    // Strictly demand-driven. No background samples to go stale.
                    // EOF on the parent-owned pipe ends the helper even on parent death.
                    IADLXPerformanceMonitoringServicesPtr perf;
                    res = sys->GetPerformanceMonitoringServices(&perf);
                    if (ADLX_FAILED(res) || perf == nullptr) {
                        std::cout << "{\"error\":\"ADLX monitoring unavailable\"}" << std::endl;
                        exitCode = 1;
                    } else {
                        IADLXGPUMetricsPtr warm;
                        perf->GetCurrentGPUMetrics(gpu, &warm);
                        Sleep(90);
                        std::string line;
                        while (std::getline(std::cin, line)) {
                            int request = 0;
                            IADLXGPUMetricsPtr metrics;
                            if (!ParseIntSafe(line.c_str(), request) || request <= 0 || MappedBus(gpu) != requiredBus) {
                                std::cout << "{\"error\":\"Invalid sensor request or GPU changed\"}" << std::endl;
                                exitCode = 1;
                                break;
                            }
                            res = perf->GetCurrentGPUMetrics(gpu, &metrics);
                            if (ADLX_FAILED(res) || metrics == nullptr) {
                                std::cout << "{\"error\":\"ADLX sensor error\"}" << std::endl;
                                exitCode = 1;
                                break;
                            }
                            PrintSensors(metrics, gpuUid, gpuBus, request);
                        }
                    }
                }
                else if (cmd == "--monitor" && cmdArgc >= 2) {
                    // --monitor <seconds> [interval_ms]: continuous low-overhead telemetry stream (one JSON line per sample)
                    // used by ADLXTelemetryStream (v3.5.29) to eliminate repeated --status process spawns & catch short boost peaks.
                    double secs = atof(cmdArgv[1]); int iv = cmdArgc >= 3 ? atoi(cmdArgv[2]) : 100;
                    if (iv < 20) iv = 20;
                    IADLXPerformanceMonitoringServicesPtr ps;
                    if (ADLX_SUCCEEDED(sys->GetPerformanceMonitoringServices(&ps)) && ps != nullptr) {
                        IADLXGPUMetricsPtr warm;
                        ps->GetCurrentGPUMetrics(gpu, &warm);
                        Sleep(40);
                        ULONGLONG t0 = GetTickCount64();
                        while ((GetTickCount64() - t0) < (ULONGLONG)(secs * 1000)) {
                            IADLXGPUMetricsPtr m;
                            if (ADLX_SUCCEEDED(ps->GetCurrentGPUMetrics(gpu, &m)) && m != nullptr) {
                                if (requiredBus >= 0) {
                                    PrintSensors(m, gpuUid, gpuBus);
                                    Sleep(iv);
                                    continue;
                                }
                                adlx_int clk = 0, mv = 0, vclk = 0, fan = 0;
                                adlx_double pw = 0, tbp = 0, hs = 0, edge = 0;
                                m->GPUClockSpeed(&clk); m->GPUVoltage(&mv); m->GPUVRAMClockSpeed(&vclk);
                                m->GPUPower(&pw); m->GPUTotalBoardPower(&tbp);
                                m->GPUHotspotTemperature(&hs); m->GPUTemperature(&edge); m->GPUFanSpeed(&fan);
                                double finalPower = (tbp > pw) ? tbp : pw;
                                double finalHotspot = (hs > 5.0) ? hs : edge;
                                std::cout << "{\"status\": \"ok\", \"t\": " << (GetTickCount64() - t0)
                                          << ", \"mhz\": " << clk << ", \"gpu_mhz\": " << clk << ", \"gfx_mhz\": " << clk
                                          << ", \"mv\": " << mv << ", \"vram_mhz\": " << vclk
                                          << ", \"w\": " << finalPower << ", \"power_w\": " << finalPower
                                          << ", \"hotspot\": " << finalHotspot << ", \"hotspot_c\": " << finalHotspot
                                          << ", \"temp_c\": " << edge << ", \"fan_rpm\": " << fan << "}" << std::endl;
                            }
                            Sleep(iv);
                        }
                    }
                }
                else if (cmd == "--status") {
                    IADLXPerformanceMonitoringServicesPtr perfService;
                    if (ADLX_SUCCEEDED(sys->GetPerformanceMonitoringServices(&perfService)) && perfService != nullptr) {
                        // Warm-up SMU 14 PMFW telemetry registers so clock & power counters are non-zero
                        IADLXGPUMetricsPtr warmupMetrics;
                        perfService->GetCurrentGPUMetrics(gpu, &warmupMetrics);
                        Sleep(90);

                        IADLXGPUMetricsPtr metrics;
                        if (ADLX_SUCCEEDED(perfService->GetCurrentGPUMetrics(gpu, &metrics)) && metrics != nullptr) {
                            if (requiredBus >= 0) {
                                PrintSensors(metrics, gpuUid, gpuBus);
                            } else {
                            adlx_double hotspot = 0.0;
                            adlx_double edgeTemp = 0.0;
                            adlx_double powerW = 0.0;
                            adlx_double tbpW = 0.0;
                            adlx_int vramClock = 0;
                            adlx_int gpuClock = 0;
                            adlx_int fanRpm = 0;

                            metrics->GPUHotspotTemperature(&hotspot);
                            metrics->GPUTemperature(&edgeTemp);
                            metrics->GPUPower(&powerW);
                            metrics->GPUTotalBoardPower(&tbpW);
                            metrics->GPUVRAMClockSpeed(&vramClock);
                            metrics->GPUClockSpeed(&gpuClock);
                            metrics->GPUFanSpeed(&fanRpm);

                            double finalPower = (tbpW > powerW) ? tbpW : powerW;
                            double finalHotspot = (hotspot > 5.0) ? hotspot : edgeTemp;

                            std::cout << "{\"status\": \"ok\", \"adlx_legacy_mode\": " << (legacyInit ? "true" : "false")
                                      << ", \"gpu_name\": \"" << gpuName << "\""
                                      << ", \"unique_id\": " << gpuUid
                                      << ", \"pci_bus\": " << gpuBus
                                      << ", \"temp_c\": " << edgeTemp
                                      << ", \"hotspot_c\": " << finalHotspot
                                      << ", \"power_w\": " << finalPower
                                      << ", \"gpu_mhz\": " << gpuClock
                                      << ", \"gfx_mhz\": " << gpuClock
                                      << ", \"vram_mhz\": " << vramClock
                                      << ", \"fan_rpm\": " << fanRpm << "}" << std::endl;
                            }
                        } else {
                            std::cout << "{\"error\": \"GetCurrentGPUMetrics failed on " << gpuName << "\"}" << std::endl;
                            exitCode = 1;
                        }
                    } else {
                        std::cout << "{\"error\": \"GetPerformanceMonitoringServices failed\"}" << std::endl;
                        exitCode = 1;
                    }
                }
                else if (cmd == "--set-uv" && (cmdArgc == 2 || (cmdArgc == 3 && std::string(cmdArgv[2]) == "--legacy-abs"))) {
                    int uvOffset = 0;
                    if (!ParseIntSafe(cmdArgv[1], uvOffset)) {
                        std::cout << "{\"error\": \"Invalid voltage argument\"}" << std::endl;
                        exitCode = 1;
                    } else {
                    bool legacyAbs = (cmdArgc == 3 && std::string(cmdArgv[2]) == "--legacy-abs");
                    IADLXInterfacePtr manualGfxIfc;
                    if (ADLX_SUCCEEDED(tuningService->GetManualGFXTuning(gpu, &manualGfxIfc)) && manualGfxIfc != nullptr) {
                        IADLXManualGraphicsTuning2Ptr manualGfx(manualGfxIfc);
                        if (manualGfx != nullptr) {
                            ADLX_IntRange voltRange = {0, 0, 0};
                            res = manualGfx->GetGPUVoltageRange(&voltRange);
                            bool absolute = voltRange.minValue > 0;
                            adlx_int stockMv = 0;
                            if (absolute) {
                                IADLXManualGraphicsTuning2_1Ptr gfx21v(manualGfxIfc);
                                if (!legacyAbs || gfx21v == nullptr || ADLX_FAILED(gfx21v->GetGPUVoltageDefault(&stockMv))
                                        || !Within(voltRange, stockMv)) res = ADLX_FAIL;
                            }
                            long long target = static_cast<long long>(stockMv) + uvOffset;
                            if (ADLX_FAILED(res) || legacyAbs != absolute || uvOffset > 0 || !Within(voltRange, target)) {
                                std::cout << "{\"error\":\"Unknown factory voltage, wrong voltage model or value outside driver range\"}" << std::endl;
                                exitCode = 1;
                            } else {
                                res = manualGfx->SetGPUVoltage(static_cast<adlx_int>(target));
                                if (ADLX_SUCCEEDED(res)) {
                                    std::cout << "{\"status\":\"ok\",\"applied_uv_mv\":" << uvOffset;
                                    if (absolute) std::cout << ",\"applied_abs_mv\":" << target << ",\"stock_mv\":" << stockMv;
                                    std::cout << "}" << std::endl;
                                } else {
                                    std::cout << "{\"error\":\"SetGPUVoltage rejected by driver\",\"code\":" << res << "}" << std::endl;
                                    exitCode = 1;
                                }
                            }
                        } else {
                            std::cout << "{\"error\": \"IADLXManualGraphicsTuning2 interface not supported on " << gpuName << "\"}" << std::endl;
                            exitCode = 1;
                        }
                    } else {
                        std::cout << "{\"error\": \"GetManualGFXTuning failed on " << gpuName << "\"}" << std::endl;
                        exitCode = 1;
                    }
                    }
                }
                else if (requiredBus >= 0 && cmd == "--set-timing" && cmdArgc == 2) {
                    // Used only when a GPU reset also changed the original timing.
                    // NEVER select a timing by list index: the supported enum set is device-specific.
                    int wanted = -1;
                    IADLXInterfacePtr iface;
                    bool applied = false;
                    if (ParseIntSafe(cmdArgv[1], wanted) && wanted >= 0 &&
                        ADLX_SUCCEEDED(tuningService->GetManualVRAMTuning(gpu, &iface)) && iface != nullptr) {
                        IADLXManualVRAMTuning2Ptr memory(iface);
                        IADLXMemoryTimingDescriptionListPtr timings;
                        if (memory != nullptr && ADLX_SUCCEEDED(memory->GetSupportedMemoryTimingDescriptionList(&timings))
                                && timings != nullptr) {
                            for (adlx_uint i = timings->Begin(); i != timings->End(); ++i) {
                                IADLXMemoryTimingDescriptionPtr item;
                                ADLX_MEMORYTIMING_DESCRIPTION timing = MEMORYTIMING_DEFAULT;
                                if (ADLX_SUCCEEDED(timings->At(i, &item)) && item != nullptr &&
                                        ADLX_SUCCEEDED(item->GetDescription(&timing)) && int(timing) == wanted) {
                                    // ADLX_SUCCEEDED is a macro and can evaluate a failed call repeatedly.
                                    res = memory->SetMemoryTimingDescription(timing);
                                    applied = ADLX_SUCCEEDED(res);
                                    break;
                                }
                            }
                        }
                    }
                    if (applied) std::cout << "{\"status\":\"ok\"}" << std::endl;
                    else {
                        std::cout << "{\"error\":\"Memory timing unsupported or rejected\"}" << std::endl;
                        exitCode = 1;
                    }
                }
                else if (cmd == "--set-vram" && cmdArgc == 3) {
                    int vramFreq = 0, ftInt = 0;
                    if (!ParseIntSafe(cmdArgv[1], vramFreq) || !ParseIntSafe(cmdArgv[2], ftInt) || ftInt < (requiredBus >= 0 ? -1 : 0) || ftInt > 1) {
                        std::cout << "{\"error\": \"Invalid VRAM arguments\"}" << std::endl;
                        exitCode = 1;
                    } else {
                    bool fastTiming = (ftInt == 1);

                    IADLXInterfacePtr manualVramIfc;
                    if (ADLX_SUCCEEDED(tuningService->GetManualVRAMTuning(gpu, &manualVramIfc)) && manualVramIfc != nullptr) {
                        IADLXManualVRAMTuning2Ptr manualVram(manualVramIfc);
                        if (manualVram != nullptr) {
                            ADLX_IntRange freqRange = {0, 0, 0};
                            res = manualVram->GetMaxVRAMFrequencyRange(&freqRange);
                            if (ADLX_FAILED(res) || !Within(freqRange, vramFreq)) {
                                std::cout << "{\"error\": \"VRAM clock outside driver range or step\", \"max_mhz\": " << freqRange.maxValue << "}" << std::endl;
                                exitCode = 1;
                            } else {
                                ADLX_MEMORYTIMING_DESCRIPTION desc = fastTiming ? MEMORYTIMING_FAST_TIMING : MEMORYTIMING_DEFAULT;
                                // -1 preserves the exact original timing (including non-standard presets).
                                if (ftInt != -1) res = manualVram->SetMemoryTimingDescription(desc);
                                if (ADLX_SUCCEEDED(res)) res = manualVram->SetMaxVRAMFrequency(vramFreq);
                                if (ADLX_SUCCEEDED(res)) {
                                    std::cout << "{\"status\": \"ok\", \"vram_mhz\": " << vramFreq << ", \"fast_timing\": " << fastTiming << "}" << std::endl;
                                } else {
                                    std::cout << "{\"error\": \"Memory timing or frequency rejected by driver\", \"code\": " << res << "}" << std::endl;
                                    exitCode = 1;
                                }
                            }
                        } else {
                            std::cout << "{\"error\": \"IADLXManualVRAMTuning2 interface not supported on " << gpuName << "\"}" << std::endl;
                            exitCode = 1;
                        }
                    } else {
                        std::cout << "{\"error\": \"GetManualVRAMTuning failed on " << gpuName << "\"}" << std::endl;
                        exitCode = 1;
                    }
                    }
                }
                else if (cmd == "--set-power" && cmdArgc == 2) {
                    int powerPct = 0;
                    if (!ParseIntSafe(cmdArgv[1], powerPct)) {
                        std::cout << "{\"error\": \"Invalid power limit argument\"}" << std::endl;
                        exitCode = 1;
                    } else {
                    IADLXInterfacePtr manualPowerIfc;
                    if (ADLX_SUCCEEDED(tuningService->GetManualPowerTuning(gpu, &manualPowerIfc)) && manualPowerIfc != nullptr) {
                        IADLXManualPowerTuningPtr manualPower(manualPowerIfc);
                        if (manualPower != nullptr) {
                            ADLX_IntRange plRange = {0, 0, 0};
                            res = manualPower->GetPowerLimitRange(&plRange);
                            if (ADLX_FAILED(res) || !Within(plRange, powerPct)) {
                                std::cout << "{\"error\": \"Power limit outside driver range\", \"min_pct\": " << plRange.minValue
                                          << ", \"max_pct\": " << plRange.maxValue << "}" << std::endl;
                                exitCode = 1;
                            } else {
                                res = manualPower->SetPowerLimit(powerPct);
                                if (ADLX_SUCCEEDED(res)) {
                                    std::cout << "{\"status\": \"ok\", \"power_limit_pct\": " << powerPct << "}" << std::endl;
                                } else {
                                    std::cout << "{\"error\": \"SetPowerLimit rejected by driver\", \"code\": " << res << "}" << std::endl;
                                    exitCode = 1;
                                }
                            }
                        } else {
                            std::cout << "{\"error\": \"IADLXManualPowerTuning interface not supported on " << gpuName << "\"}" << std::endl;
                            exitCode = 1;
                        }
                    } else {
                        std::cout << "{\"error\": \"GetManualPowerTuning failed on " << gpuName << "\"}" << std::endl;
                        exitCode = 1;
                    }
                    }
                }
                else if (cmd == "--get-fan" || (cmd == "--set-fan" && cmdArgc == 3)) {
                    IADLXInterfacePtr manualFanIfc;
                    if (ADLX_SUCCEEDED(tuningService->GetManualFanTuning(gpu, &manualFanIfc)) && manualFanIfc != nullptr) {
                        IADLXManualFanTuningPtr manualFan(manualFanIfc);
                        IADLXManualFanTuningStateListPtr states;
                        if (manualFan != nullptr && ADLX_SUCCEEDED(manualFan->GetFanTuningStates(&states)) && states != nullptr) {
                            adlx_bool zeroSupported = false;
                            adlx_bool zeroOn = false;
                            manualFan->IsSupportedZeroRPM(&zeroSupported);
                            if (zeroSupported) manualFan->GetZeroRPMState(&zeroOn);
                            if (cmd == "--get-fan") {
                                std::cout << "{\"status\": \"ok\", \"zero_rpm\": " << (zeroOn ? 1 : 0) << ", \"curve\": [";
                                for (adlx_uint i = states->Begin(); i != states->End(); ++i) {
                                    IADLXManualFanTuningStatePtr st;
                                    adlx_int t = 0, sp = 0;
                                    if (ADLX_SUCCEEDED(states->At(i, &st)) && st != nullptr) {
                                        st->GetTemperature(&t);
                                        st->GetFanSpeed(&sp);
                                    }
                                    if (i != states->Begin()) std::cout << ", ";
                                    std::cout << "[" << t << ", " << sp << "]";
                                }
                                std::cout << "]}" << std::endl;
                            } else {
                                // Parse "temp:speed,temp:speed,..." and write it into the driver's fan states in order.
                                std::vector<std::pair<int, int>> pts;
                                std::string spec = cmdArgv[2];
                                size_t pos = 0;
                                while (pos < spec.size()) {
                                    size_t comma = spec.find(',', pos);
                                    std::string item = spec.substr(pos, comma == std::string::npos ? std::string::npos : comma - pos);
                                    size_t colon = item.find(':');
                                    if (colon != std::string::npos) {
                                        int ptT = 0, ptS = 0;
                                        if (ParseIntSafe(item.substr(0, colon).c_str(), ptT) && ParseIntSafe(item.substr(colon + 1).c_str(), ptS)) {
                                            pts.push_back(std::make_pair(ptT, ptS));
                                        }
                                    }
                                    if (comma == std::string::npos) break;
                                    pos = comma + 1;
                                }
                                adlx_uint count = states->Size();
                                int zr = 0;
                                bool validZero = ParseIntSafe(cmdArgv[1], zr) && (zr == 0 || (zr == 1 && zeroSupported));
                                ADLX_IntRange speedRange = {}, tempRange = {};
                                bool validRanges = ADLX_SUCCEEDED(manualFan->GetFanTuningRanges(&speedRange, &tempRange));
                                if (pts.size() != count) {
                                    std::cout << "{\"error\": \"Fan curve needs exactly " << count << " points\"}" << std::endl;
                                    exitCode = 1;
                                } else {
                                    res = count && validZero && validRanges ? ADLX_OK : ADLX_FAIL;
                                    for (adlx_uint i = 0; i < count && ADLX_SUCCEEDED(res); ++i) {
                                        if (!Within(tempRange, pts[i].first) || !Within(speedRange, pts[i].second)
                                                || (i && (pts[i-1].first >= pts[i].first || pts[i-1].second > pts[i].second))) {
                                            res = ADLX_INVALID_ARGS;
                                            break;
                                        }
                                        IADLXManualFanTuningStatePtr st;
                                        res = states->At(states->Begin() + i, &st);
                                        if (st == nullptr) res = ADLX_FAIL;
                                        if (ADLX_SUCCEEDED(res)) res = st->SetTemperature(pts[i].first);
                                        if (ADLX_SUCCEEDED(res)) res = st->SetFanSpeed(pts[i].second);
                                    }
                                    adlx_int errorIndex = -1;
                                    if (ADLX_SUCCEEDED(res)) res = manualFan->IsValidFanTuningStates(states, &errorIndex);
                                    if (ADLX_SUCCEEDED(res)) res = manualFan->SetFanTuningStates(states);
                                    if (ADLX_SUCCEEDED(res) && zeroSupported) res = manualFan->SetZeroRPMState(zr == 1);
                                    if (ADLX_SUCCEEDED(res)) {
                                        std::cout << "{\"status\": \"ok\", \"fan_points\": " << count << "}" << std::endl;
                                    } else {
                                        std::cout << "{\"error\": \"Fan curve rejected by driver\", \"code\": " << res
                                                  << ", \"bad_point\": " << errorIndex << "}" << std::endl;
                                        exitCode = 1;
                                    }
                                }
                            }
                        } else {
                            std::cout << "{\"error\": \"Manual fan tuning not available on " << gpuName << "\"}" << std::endl;
                            exitCode = 1;
                        }
                    } else {
                        std::cout << "{\"error\": \"GetManualFanTuning failed on " << gpuName << "\"}" << std::endl;
                        exitCode = 1;
                    }
                }
                else if (cmd == "--get-limits") {
                    // Driver ranges + factory defaults, used by the tuner to (a) detect absolute-voltage cards (RDNA 2/3:
                    // volt min > 0), (b) take the real stock VRAM clock (idle telemetry reads ~100 MHz) and (c) never
                    // search above the driver's VRAM maximum.
                    std::cout << "{\"status\": \"ok\", \"unique_id\": " << gpuUid << ", \"pci_bus\": " << gpuBus;
                    if (requiredBus >= 0) {
                        IADLXInterfacePtr fIfc;
                        if (ADLX_SUCCEEDED(tuningService->GetManualFanTuning(gpu, &fIfc)) && fIfc != nullptr) {
                            IADLXManualFanTuningPtr fan(fIfc);
                            IADLXManualFanTuningStateListPtr states;
                            ADLX_IntRange speed = {}, temp = {};
                            adlx_bool zeroSupported = false, zero = false;
                            if (fan != nullptr && ADLX_SUCCEEDED(fan->GetFanTuningRanges(&speed, &temp))
                                    && ADLX_SUCCEEDED(fan->IsSupportedZeroRPM(&zeroSupported))
                                    && (!zeroSupported || ADLX_SUCCEEDED(fan->GetZeroRPMState(&zero)))
                                    && ADLX_SUCCEEDED(fan->GetFanTuningStates(&states)) && states != nullptr) {
                                PrintRange("fan_temp", temp);
                                PrintRange("fan_speed", speed);
                                std::cout << ", \"zero_rpm\": " << (zero ? 1 : 0);
                                PrintCurve("curve", states);
                                IADLXManualFanTuning1Ptr fan1(fIfc);
                                IADLXManualFanTuningStateListPtr defaults;
                                adlx_bool zeroDefault = false;
                                if (fan1 != nullptr &&
                                    (!zeroSupported || ADLX_SUCCEEDED(fan1->GetDefaultZeroRPMState(&zeroDefault))) &&
                                    ADLX_SUCCEEDED(fan1->GetDefaultFanTuningStates(&defaults)) && defaults != nullptr) {
                                    std::cout << ", \"zero_default\": " << (zeroDefault ? 1 : 0);
                                    PrintCurve("curve_default", defaults);
                                }
                            }
                        }
                    }
                    adlx_bool factory = false;
                    if (ADLX_SUCCEEDED(tuningService->IsAtFactory(gpu, &factory)))
                        std::cout << ", \"at_factory\": " << (factory ? "true" : "false");
                    IADLXInterfacePtr pIfc;
                    if (ADLX_SUCCEEDED(tuningService->GetManualPowerTuning(gpu, &pIfc)) && pIfc != nullptr) {
                        IADLXManualPowerTuningPtr power(pIfc);
                        adlx_int cur = 0;
                        if (power != nullptr && ADLX_SUCCEEDED(power->GetPowerLimit(&cur)))
                            std::cout << ", \"power_cur\": " << cur;
                        ADLX_IntRange pr = {};
                        if (power != nullptr && ADLX_SUCCEEDED(power->GetPowerLimitRange(&pr))) PrintRange("power", pr);
                        IADLXManualPowerTuning1Ptr power1(pIfc);
                        if (power1 != nullptr && ADLX_SUCCEEDED(power1->GetPowerLimitDefault(&cur)))
                            std::cout << ", \"power_default\": " << cur;
                    }
                    IADLXInterfacePtr gIfc;
                    if (ADLX_SUCCEEDED(tuningService->GetManualGFXTuning(gpu, &gIfc)) && gIfc != nullptr) {
                        IADLXManualGraphicsTuning2Ptr g2(gIfc);
                        if (g2 != nullptr) {
                            ADLX_IntRange vr = {0, 0, 0}; adlx_int vc = 0, vd = 0;
                            if (ADLX_FAILED(g2->GetGPUVoltageRange(&vr))) vr = {};
                            bool hasVolt = ADLX_SUCCEEDED(g2->GetGPUVoltage(&vc));
                            IADLXManualGraphicsTuning2_1Ptr g21(gIfc);
                            bool hv = g21 != nullptr && ADLX_SUCCEEDED(g21->GetGPUVoltageDefault(&vd));
                            ADLX_IntRange cr = {};
                            adlx_int clk = 0;
                            if (requiredBus >= 0 && ADLX_SUCCEEDED(g2->GetGPUMinFrequency(&clk)))
                                std::cout << ", \"clock_floor\": " << clk;
                            if (ADLX_SUCCEEDED(g2->GetGPUMaxFrequencyRange(&cr))) PrintRange("clock", cr);
                            if (ADLX_SUCCEEDED(g2->GetGPUMaxFrequency(&clk))) std::cout << ", \"clock_cur\": " << clk;
                            if (g21 != nullptr && ADLX_SUCCEEDED(g21->GetGPUMaxFrequencyDefault(&clk)))
                                std::cout << ", \"clock_default\": " << clk;
                            PrintRange("volt", vr);
                            std::cout << ", \"volt_cur\": " << (hasVolt ? std::to_string(vc) : "null")
                                      << ", \"volt_has_default\": " << (hv ? "true" : "false") << ", \"volt_default\": " << (hv ? vd : vc);
                        }
                    }
                    IADLXInterfacePtr mIfc;
                    if (ADLX_SUCCEEDED(tuningService->GetManualVRAMTuning(gpu, &mIfc)) && mIfc != nullptr) {
                        IADLXManualVRAMTuning2Ptr m2(mIfc);
                        if (m2 != nullptr) {
                            ADLX_IntRange mr = {0, 0, 0}; adlx_int mc = 0, md = 0;
                            if (ADLX_FAILED(m2->GetMaxVRAMFrequencyRange(&mr))) mr = {};
                            bool hasMem = ADLX_SUCCEEDED(m2->GetMaxVRAMFrequency(&mc));
                            if (requiredBus >= 0) PrintTimingSupport(m2);
                            ADLX_MEMORYTIMING_DESCRIPTION timing = MEMORYTIMING_DEFAULT;
                            if (ADLX_SUCCEEDED(m2->GetMemoryTimingDescription(&timing)))
                                std::cout << ", \"timing_cur\": " << int(timing);
                            IADLXManualVRAMTuning2_1Ptr m21(mIfc);
                            bool hm = m21 != nullptr && ADLX_SUCCEEDED(m21->GetMaxVRAMFrequencyDefault(&md));
                            PrintRange("vram", mr);
                            std::cout << ", \"vram_cur\": " << (hasMem ? std::to_string(mc) : "null")
                                      << ", \"vram_default\": " << (hm ? md : 0);
                        }
                    }
                    std::cout << "}" << std::endl;
                }
                else if (cmd == "--get-clock" || (cmd == "--set-clock" && cmdArgc == 2)) {
                    // Boost-clock cap (Adrenalin "Max Frequency"). RDNA 4 exposes it as an offset (range includes
                    // negative values), older generations as an absolute MHz value – the range tells the tuner which.
                    IADLXInterfacePtr manualGfxIfc;
                    if (ADLX_SUCCEEDED(tuningService->GetManualGFXTuning(gpu, &manualGfxIfc)) && manualGfxIfc != nullptr) {
                        IADLXManualGraphicsTuning2Ptr manualGfx(manualGfxIfc);
                        if (manualGfx != nullptr) {
                            ADLX_IntRange r = {0, 0, 0};
                            adlx_int cur = 0, def = 0;
                            res = manualGfx->GetGPUMaxFrequencyRange(&r);
                            if (ADLX_SUCCEEDED(res)) res = manualGfx->GetGPUMaxFrequency(&cur);
                            IADLXManualGraphicsTuning2_1Ptr gfx21(manualGfxIfc);
                            bool hasDef = (gfx21 != nullptr) && ADLX_SUCCEEDED(gfx21->GetGPUMaxFrequencyDefault(&def));
                            if (!ADLX_SUCCEEDED(res)) {
                                std::cout << "{\"error\": \"Max frequency not supported\", \"code\": " << res << "}" << std::endl;
                                exitCode = 1;
                            } else if (cmd == "--get-clock") {
                                std::cout << "{\"status\": \"ok\", \"min\": " << r.minValue << ", \"max\": " << r.maxValue
                                          << ", \"step\": " << r.step << ", \"current\": " << cur
                                          << ", \"default\": " << (hasDef ? def : cur) << ", \"has_default\": " << (hasDef ? "true" : "false") << "}" << std::endl;
                            } else {
                                int v = 0;
                                adlx_int floor = 0;
                                bool hasFloor = r.minValue > 0 && ADLX_SUCCEEDED(manualGfx->GetGPUMinFrequency(&floor));
                                if (!ParseIntSafe(cmdArgv[1], v)) {
                                    std::cout << "{\"error\": \"Invalid max frequency argument\"}" << std::endl;
                                    exitCode = 1;
                                } else if (!Within(r, v) || (hasFloor && v < floor)) {
                                    std::cout << "{\"error\": \"Max frequency outside driver range\", \"min\": " << r.minValue << ", \"max\": " << r.maxValue << "}" << std::endl;
                                    exitCode = 1;
                                } else {
                                    res = manualGfx->SetGPUMaxFrequency(v);
                                    if (ADLX_SUCCEEDED(res)) std::cout << "{\"status\": \"ok\", \"applied_max_freq\": " << v << "}" << std::endl;
                                    else { std::cout << "{\"error\": \"SetGPUMaxFrequency rejected by driver\", \"code\": " << res << "}" << std::endl; exitCode = 1; }
                                }
                            }
                        } else {
                            std::cout << "{\"error\": \"IADLXManualGraphicsTuning2 interface not supported on " << gpuName << "\"}" << std::endl;
                            exitCode = 1;
                        }
                    } else {
                        std::cout << "{\"error\": \"GetManualGFXTuning failed\"}" << std::endl;
                        exitCode = 1;
                    }
                }
                else if (cmd == "--reset") {
                    res = tuningService->ResetToFactory(gpu);
                    adlx_bool factory = false;
                    if (ADLX_SUCCEEDED(res)) res = tuningService->IsAtFactory(gpu, &factory);
                    if (ADLX_SUCCEEDED(res) && factory) {
                        std::cout << "{\"status\": \"ok\", \"action\": \"reset_to_factory\", \"at_factory\": true, \"gpu_name\": \"" << gpuName << "\"}" << std::endl;
                    } else {
                        std::cout << "{\"error\": \"Factory reset unconfirmed\", \"code\": " << res << "}" << std::endl;
                        exitCode = 1;
                    }
                }
                else {
                    PrintUsage();
                    exitCode = 1;
                }
            }
            }
        }
    }

    std::cout.flush();
    std::cerr.flush();
    TerminateProcess(GetCurrentProcess(), exitCode);
    return exitCode;
}
