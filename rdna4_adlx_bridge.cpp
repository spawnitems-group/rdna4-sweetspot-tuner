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
    if (!forceLegacy && (ADLX_FAILED(res) || gpuCount() == 0)) {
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
            std::cout << "{\"status\": \"ok\", \"adlx_legacy_mode\": " << (legacyInit ? "true" : "false") << ", \"gpus\": [";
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

            IADLXGPUTuningServicesPtr tuningService;
            res = sys->GetGPUTuningServices(&tuningService);
            if (ADLX_FAILED(res) || tuningService == nullptr) {
                std::cout << "{\"error\": \"Failed to get ADLX GPU Tuning Services\", \"code\": " << res << "}" << std::endl;
                exitCode = 1;
            } else {
                if (cmd == "--monitor" && cmdArgc >= 2) {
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
                            manualGfx->GetGPUVoltageRange(&voltRange);
                            if (legacyAbs && voltRange.minValue > 0) {
                                // RDNA 2/3: absolute max voltage. Stock = driver default (ADLX 2_1) – the range maximum
                                // is only a fallback (on some cards the default sits below the maximum).
                                int stockMv = voltRange.maxValue;
                                IADLXManualGraphicsTuning2_1Ptr gfx21v(manualGfxIfc);
                                adlx_int defMv = 0;
                                if (gfx21v != nullptr && ADLX_SUCCEEDED(gfx21v->GetGPUVoltageDefault(&defMv)) && defMv >= voltRange.minValue && defMv <= voltRange.maxValue) stockMv = defMv;
                                int targetMv = stockMv + uvOffset;
                                if (targetMv < voltRange.minValue) {
                                    std::cout << "{\"error\": \"Target voltage below driver minimum\", \"min_mv\": " << voltRange.minValue << ", \"stock_mv\": " << stockMv << "}" << std::endl;
                                    exitCode = 1;
                                } else {
                                    res = manualGfx->SetGPUVoltage(targetMv);
                                    if (ADLX_SUCCEEDED(res)) {
                                        std::cout << "{\"status\": \"ok\", \"applied_uv_mv\": " << uvOffset << ", \"applied_abs_mv\": " << targetMv << ", \"stock_mv\": " << stockMv << "}" << std::endl;
                                    } else {
                                        std::cout << "{\"error\": \"SetGPUVoltage rejected by driver\", \"code\": " << res << "}" << std::endl;
                                        exitCode = 1;
                                    }
                                }
                            } else if (voltRange.minValue != 0 && uvOffset < voltRange.minValue) {
                                std::cout << "{\"error\": \"Voltage offset below driver minimum\", \"min_mv\": " << voltRange.minValue << "}" << std::endl;
                                exitCode = 1;
                            } else {
                                res = manualGfx->SetGPUVoltage(uvOffset);
                                if (ADLX_SUCCEEDED(res)) {
                                    std::cout << "{\"status\": \"ok\", \"applied_uv_mv\": " << uvOffset << "}" << std::endl;
                                } else {
                                    std::cout << "{\"error\": \"SetGPUVoltage rejected by driver\", \"code\": " << res << "}" << std::endl;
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
                else if (cmd == "--set-vram" && cmdArgc == 3) {
                    int vramFreq = 0, ftInt = 0;
                    if (!ParseIntSafe(cmdArgv[1], vramFreq) || !ParseIntSafe(cmdArgv[2], ftInt)) {
                        std::cout << "{\"error\": \"Invalid VRAM arguments\"}" << std::endl;
                        exitCode = 1;
                    } else {
                    bool fastTiming = (ftInt == 1);

                    IADLXInterfacePtr manualVramIfc;
                    if (ADLX_SUCCEEDED(tuningService->GetManualVRAMTuning(gpu, &manualVramIfc)) && manualVramIfc != nullptr) {
                        IADLXManualVRAMTuning2Ptr manualVram(manualVramIfc);
                        if (manualVram != nullptr) {
                            ADLX_IntRange freqRange = {0, 0, 0};
                            manualVram->GetMaxVRAMFrequencyRange(&freqRange);
                            if (freqRange.maxValue > 0 && vramFreq > freqRange.maxValue) {
                                std::cout << "{\"error\": \"VRAM clock exceeds driver maximum\", \"max_mhz\": " << freqRange.maxValue << "}" << std::endl;
                                exitCode = 1;
                            } else {
                                ADLX_MEMORYTIMING_DESCRIPTION desc = fastTiming ? MEMORYTIMING_FAST_TIMING : MEMORYTIMING_DEFAULT;
                                manualVram->SetMemoryTimingDescription(desc);
                                res = manualVram->SetMaxVRAMFrequency(vramFreq);
                                if (ADLX_SUCCEEDED(res)) {
                                    std::cout << "{\"status\": \"ok\", \"vram_mhz\": " << vramFreq << ", \"fast_timing\": " << fastTiming << "}" << std::endl;
                                } else {
                                    std::cout << "{\"error\": \"SetMaxVRAMFrequency rejected by driver\", \"code\": " << res << "}" << std::endl;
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
                            manualPower->GetPowerLimitRange(&plRange);
                            if ((plRange.minValue != 0 || plRange.maxValue != 0) && (powerPct < plRange.minValue || powerPct > plRange.maxValue)) {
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
                                if (pts.size() != count) {
                                    std::cout << "{\"error\": \"Fan curve needs exactly " << count << " points\"}" << std::endl;
                                    exitCode = 1;
                                } else {
                                    for (adlx_uint i = 0; i < count; ++i) {
                                        IADLXManualFanTuningStatePtr st;
                                        if (ADLX_SUCCEEDED(states->At(states->Begin() + i, &st)) && st != nullptr) {
                                            st->SetTemperature(pts[i].first);
                                            st->SetFanSpeed(pts[i].second);
                                        }
                                    }
                                    adlx_int errorIndex = -1;
                                    res = manualFan->IsValidFanTuningStates(states, &errorIndex);
                                    if (ADLX_SUCCEEDED(res)) res = manualFan->SetFanTuningStates(states);
                                    if (ADLX_SUCCEEDED(res)) {
                                        int zr = 0;
                                        if (zeroSupported && ParseIntSafe(cmdArgv[1], zr)) manualFan->SetZeroRPMState(zr == 1);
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
                    std::cout << "{\"status\": \"ok\"";
                    IADLXInterfacePtr gIfc;
                    if (ADLX_SUCCEEDED(tuningService->GetManualGFXTuning(gpu, &gIfc)) && gIfc != nullptr) {
                        IADLXManualGraphicsTuning2Ptr g2(gIfc);
                        if (g2 != nullptr) {
                            ADLX_IntRange vr = {0, 0, 0}; adlx_int vc = 0, vd = 0;
                            g2->GetGPUVoltageRange(&vr); g2->GetGPUVoltage(&vc);
                            IADLXManualGraphicsTuning2_1Ptr g21(gIfc);
                            bool hv = g21 != nullptr && ADLX_SUCCEEDED(g21->GetGPUVoltageDefault(&vd));
                            std::cout << ", \"volt_min\": " << vr.minValue << ", \"volt_max\": " << vr.maxValue << ", \"volt_cur\": " << vc
                                      << ", \"volt_default\": " << (hv ? vd : vc);
                        }
                    }
                    IADLXInterfacePtr mIfc;
                    if (ADLX_SUCCEEDED(tuningService->GetManualVRAMTuning(gpu, &mIfc)) && mIfc != nullptr) {
                        IADLXManualVRAMTuning2Ptr m2(mIfc);
                        if (m2 != nullptr) {
                            ADLX_IntRange mr = {0, 0, 0}; adlx_int mc = 0, md = 0;
                            m2->GetMaxVRAMFrequencyRange(&mr); m2->GetMaxVRAMFrequency(&mc);
                            IADLXManualVRAMTuning2_1Ptr m21(mIfc);
                            bool hm = m21 != nullptr && ADLX_SUCCEEDED(m21->GetMaxVRAMFrequencyDefault(&md));
                            std::cout << ", \"vram_min\": " << mr.minValue << ", \"vram_max\": " << mr.maxValue << ", \"vram_cur\": " << mc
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
                            manualGfx->GetGPUMaxFrequency(&cur);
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
                                if (!ParseIntSafe(cmdArgv[1], v)) {
                                    std::cout << "{\"error\": \"Invalid max frequency argument\"}" << std::endl;
                                    exitCode = 1;
                                } else if (v < r.minValue || v > r.maxValue) {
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
                    if (ADLX_SUCCEEDED(res)) {
                        std::cout << "{\"status\": \"ok\", \"action\": \"reset_to_factory\", \"gpu_name\": \"" << gpuName << "\"}" << std::endl;
                    } else {
                        std::cout << "{\"error\": \"ResetToFactory failed\", \"code\": " << res << "}" << std::endl;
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