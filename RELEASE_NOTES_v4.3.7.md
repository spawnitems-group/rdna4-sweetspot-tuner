# SweetSpot Tuner v4.3.7

**Download:** `<add download link>`

### First public release of SweetSpot 4 with a new app, checked results and supervised startup
SweetSpot 4 is a rewrite of the RDNA 4 Sweet-Spot Tuner. It replaces v3.5.34.

- **New app:** a beginner view with three goals (Balanced, Quiet and efficient, Maximum performance) and an expert view with search limits, history, profiles, fan curve and single tests. Dark and light mode, 10 languages. The app itself runs without administrator rights.
- **Results you can check:** the result is compared several times with your previous settings under the same load, or with factory settings if yours are too hot or too close to the error limit. SweetSpot only recommends a change when the measurements agree. Otherwise it tells you to keep your values.
- **AI load included:** with AMD's optional test package (about 90 MB, downloaded only after a click) the search also runs matrix tests through ROCm. If a suitable PyTorch installation is found, it adds a test with filled graphics memory.
- **Heat handling:** at 94 °C hotspot for three seconds the test pauses and cools down, at 100 °C the load stops at once. A card that stays too hot is searched with a lower power limit.
- **Your settings come back:** the search restores your previous settings. An applied profile stays active while SweetSpot is open and is monitored the whole time. Closing the app restores your previous settings.
- **Start at sign-in:** SweetSpot waits until Windows and other programs have settled, tests the profile under load and then keeps it active. A crash or a failed test disables the automatic start. Enabling it also switches off the old v3 logon task, Windows asks once for permission.
- **Shutting down Windows with an active profile** now counts as a normal end. The next start restores the original settings and checks the profile again.

### Measured on a real RX 9070 XT
Goal Quiet and efficient, 27 minutes of search: -47 mV, 2698 MHz memory, -150 MHz clock limit, -20 % power limit. 316 W down to 253 W at 2.8 % less compute throughput. Both AI tests and the final check passed without an error.

### Please note
- **Real hardware so far is one RX 9070 XT on Windows.** Other RDNA 2, 3 and 4 cards and Linux have only been tested in simulation. Reports are welcome.
- Extract the whole ZIP and keep the folder together. `SweetSpot.exe` needs the `_internal` folder next to it.
- v3 profiles can be imported as a draft and need a new check. Close other tuning tools before the search.
- On Linux, close SweetSpot before you sign out.
- A passed test does not guarantee stability in every game or workload.

### Checksums & VirusTotal
- **VirusTotal:** `<add VirusTotal link>`
- **SHA-256:** `<paste release/SHA256SUMS.txt>`
