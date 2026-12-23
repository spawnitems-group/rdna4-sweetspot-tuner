# Problems & answers

Short answers to what people ask most. Still stuck? Open an [issue](https://gitlab.com/spawnitems-group/sweetspot-tuner/-/issues) or ask on Reddit and paste the log (**Copy log** in the app – it contains no personal data). On Linux also paste the output of `python3 autotuner_linux.py --diagnose`.

### Windows or my antivirus warns about the download
The tool is new, needs administrator rights and changes GPU settings – that alone triggers some heuristics (e.g. Malwarebytes "Malware.AI"). Every release has SHA-256 checksums and a VirusTotal link, the source code is public, and you can run it from source (`python app_ui.py` as administrator). Code signing via SignPath Foundation has been applied for.

### "No AMD Radeon graphics card found"
* Start the tuner as administrator (the desktop shortcut does that).
* On PCs with a Ryzen iGPU the tuner picks the discrete card by itself; with two Radeon cards use **Switch GPU**.
* Some special or very old drivers give no tuning access at all – the app then says so. Check that Adrenalin's own *Performance → Tuning* page works with your driver.

### The screen went black / the PC restarted during tuning
That can happen at the memory or voltage edge of some cards – it is the test finding the limit. Just start the tuner again: it remembers the value under test and stays below it. A restart at a mild value (−44 mV or less) usually means the power supply switched off on fast load jumps; check *Stability check → Factory*.

### A game crashes after tuning
1. Run *Stability check → Tuned values* (10–30 min). The report in `stability_reports` shows which test failed.
2. Tune again with **Safest** (biggest reserve).
3. Crashes only in menus, loading screens or cutscenes? *More options → Trim the top boost clock*.
4. Still crashing? *Stability check → Own values*: try 10 mV closer to 0 and keep the values that pass.

### My PC crashed at a cold start (blue screen 0x116 or a driver reset)
Nothing to do: the sign-in task sees the crash, makes the values safer and tells you. After every tuning the next start with a cold card runs a short check by itself; three failures there put voltage and memory back to factory.

### "Too hot to verify"
The hotspot reached the tuner's 94 °C limit even with the fans at full speed. Improve the airflow, use a steeper fan curve (*Edit fan curve … → Cool*) or choose **Quiet & cool** – that lowers the power limit.

### My values are gone after a restart
*More options → Apply when Windows starts* must be on. Moved the tuner folder? Run `CREATE_DESKTOP_SHORTCUT.bat` again and run the tuner once. After a crash right after sign-in the next start uses factory values on purpose (crash canary).

### The AI test setup fails
It downloads ~90 MB from AMD (`stable.repo.amd.com`) – check the internet connection and a firewall. The AI test is optional: without it the tuner keeps a larger reserve.

### How do I undo everything?
**Back to factory**: resets voltage, memory clock, power limit and clock limit and removes the Windows-start task. Linux: `sudo python3 autotuner_linux.py --reset`.

### Linux: "No AMD GPU with enabled OverDrive found"
Add `amdgpu.ppfeaturemask=0xffffffff` to the kernel command line (GRUB or systemd-boot) and reboot. RDNA 4 needs Linux 6.13 or newer. `python3 autotuner_linux.py --diagnose` checks everything and names the fix for each problem.

### Does it void my warranty?
Tuned values run outside AMD's factory settings – AMD's warranty does not cover damage caused by that. The tuner only lowers voltage and keeps every value inside the limits the driver allows; *Back to factory* undoes everything.
