# RDNA 4 Sweet-Spot Tuner v3.5.32

**Download:** `<add download link>`

### Cold-boot check, SpawnItems logo and desktop shortcut – plus the v3.5.31 boot-crash fixes (Windows + Linux)
- **Cold-boot check (Windows):** after tuning, the next start with a cold card (hotspot ≤ 50 °C) runs a ~90 s check at your tuned values right after sign-in: boost trap, load jumps, hot-VRAM pattern, graphics burst. Wrong results or a hang → safer values at once (+10 mV, −25 MHz VRAM) and a message; checked again at the next cold start, 3 failures → factory voltage and memory clock. **After tuning: shut the PC down (not restart), let it cool ~10 minutes, start it again.**
- **Values per driver:** switching between AMD drivers this PC already ran restores that driver's own values instead of making them safer every time; only an unknown driver gets the safer values. Opening v3.5.32 updates the Windows-start script by itself.
- **SpawnItems logo:** title bar, taskbar and Alt+Tab show the SpawnItems logo instead of the Tk feather; all four exes carry it, the three C++ tools now also have version information.
- **`CREATE_DESKTOP_SHORTCUT.bat`:** one double-click puts "RDNA 4 Sweet-Spot Tuner" on the desktop and in the Start menu – the tuner folder can then live anywhere.
- **GitLab CI:** unit tests on every push, Windows build for each release tag. Code signing via SignPath Foundation is being set up – this release is still unsigned (SHA-256 + VirusTotal below).

**Also in this release (v3.5.31, not released on its own) – no more driver crashes at boot:**
- **Cold-boot VRAM reserve:** the AMD driver restores the tuned values itself at boot. A memory clock found on the hot card could blue-screen a cold boot (0x116, seen on the owner's RX 9070 XT at 2793 MHz). Every preset keeps 25 MHz more VRAM reserve: Safest 75, Standard 50, Maximum 25 MHz below the hot edge.
- **Full voltage reserve after a failed final soak:** errors at the final values now add the whole preset reserve (Standard +12 mV) instead of +5 mV.
- **Self-healing after GPU blue screens:** besides driver resets (event 4101), a GPU blue screen (0x116 / 0x117 / 0x141) now also triggers safer values (+10 mV, −15 MHz VRAM) and a message at the next sign-in.

**Just open v3.5.32 once as administrator** – the sign-in task updates itself (blue-screen self-healing, driver profiles). Tune once to arm the cold-boot check for the values found.

**SHA-256:**
```
<paste release/SHA256SUMS.txt>
```
**VirusTotal:** `<add VirusTotal link>`
