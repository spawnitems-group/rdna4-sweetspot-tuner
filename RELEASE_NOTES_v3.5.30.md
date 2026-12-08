# RDNA 4 Sweet-Spot Tuner v3.5.30

**Download:** `<add download link>`

### Safety & robustness: stale-telemetry thermal guard fix, Linux boot service fix, admin-only logon files, SHA-256-verified AI test pack (Windows + Linux)
- **Thermal guard:** a stalled or exited telemetry stream is detected (sample older than 1 s or bridge exited) and the tuner falls back to direct sensor reads – the 94/100 °C cutoff never watches a frozen value.
- **Linux:** the boot service had an ordering cycle and could be skipped by systemd – fixed. Its files now live in root-owned `/var/lib/rdna4-sweetspot/`. **Re-run the tuner once** (or `sudo python3 autotuner_linux.py ...`) so the service is rewritten.
- **Windows:** the logon task (admin rights) now runs its script and bridge from `C:\Program Files\SpawnItems\RDNA4 SweetSpot Tuner\` instead of the tuner folder, so no other program can change what runs at sign-in. **Run the tuner once (or *Keep these values*)** to move an existing task.
- **AI test pack:** every file is checked against the SHA-256 list in AMD's wheels and re-checked before each use. Packs from older versions are downloaded once more (one click).
- **AI test checks every result:** the native hipBLASLt test now compares every single matrix result bit for bit (before: only the last one of each batch, so most runs were unchecked). The GPU load stays the same.
- **Older / special AMD drivers:** if AMD's ADLX does not list the card with the normal start-up, the tuner retries in ADLX's legacy-driver mode (tested on driver 32.0.31044) – otherwise it says clearly that the driver gives no tuning access.
- **Stress engine 1.8.5:** Vulkan barriers are now spec-correct (verified with the Khronos validation layer) – no false VRAM/ALU errors from mis-ordered memory on stricter drivers.
- Crash-safe state and value files, header shows the selected card, tests no longer touch your real log/state files.

**SHA-256:**
```
<paste release/SHA256SUMS.txt>
```
**VirusTotal:** `<add VirusTotal link>`
