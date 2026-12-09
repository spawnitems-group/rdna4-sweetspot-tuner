# RDNA 4 Sweet-Spot Tuner v3.5.33

**Download:** `<add download link>`

### Help in the app, stability reports and a Linux self-check – plus a cleaner, better-tested code base (Windows + Linux)
- **Help in the app:** new **? Help** button (or **F1**) with a 3-step quick start, how to undo, and links to the new [short guide](https://gitlab.com/spawnitems-group/sweetspot-tuner/-/blob/main/docs/QUICKSTART.md) ([German](https://gitlab.com/spawnitems-group/sweetspot-tuner/-/blob/main/docs/QUICKSTART_DE.md)) and [problems & answers](https://gitlab.com/spawnitems-group/sweetspot-tuner/-/blob/main/docs/FAQ.md). Opens once by itself on the very first start.
- **Stability report:** every stability check saves `stability_reports/stability_<date>.txt` – result, GPU and driver, the checked values and every test with runs, wrong results, hottest hotspot, highest clock, power and memory bandwidth. Good after a driver update, to compare summer and winter, or for an RMA. The app links it right in the result.
- **Clear messages for typos:** a voltage of `+60`, a memory clock of `27000` or `0` minutes is named with the allowed range and an example instead of being changed silently.
- **Linux self-check:** `python3 autotuner_linux.py --diagnose` checks driver, OverDrive, sensors, power and fan control, test engine and Vulkan without changing anything – and says how to fix each problem. Safe to paste into a bug report.
- **Better tested:** the search engine is split into focused modules (moved byte for byte, simulated tuning runs give identical results), Windows and Linux share one copy of the test shaders, and every push now runs a code check, the tests on Python 3.10–3.13, 18 Linux tests against a simulated amdgpu driver, a full simulated tuning run per preset and a PowerShell syntax check of the Windows sign-in script.

Tuning results and safety nets are unchanged – no need to re-tune after updating.

**SHA-256:**
```
<paste release/SHA256SUMS.txt>
```
**VirusTotal:** `<add VirusTotal link>`
