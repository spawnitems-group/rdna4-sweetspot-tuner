# RDNA 4 Sweet-Spot Tuner – short guide

**What it does:** your graphics card gets more voltage than it needs. The tuner finds the lowest voltage at which the card still calculates every result correctly, adds a safety margin and tests everything hot. Result: the same speed with less power, heat and noise.

**Made for:** AMD Radeon RX 9070 XT, RX 9070, RX 9060 XT (Windows 10/11). Linux and RX 6000/7000 are experimental.

## Windows in 5 steps

1. **Download** the ZIP from [Releases](https://gitlab.com/spawnitems-group/sweetspot-tuner/-/releases) and extract the **whole** folder (keep `_internal` and the `.exe` files together).
2. Double-click **`CREATE_DESKTOP_SHORTCUT.bat`** once. From now on start the tuner from the desktop icon. Windows asks for administrator rights – the tuner needs them to change the GPU settings.
3. Leave **1 (Goal)** and **2 (How careful)** as they are – the recommended choices are already set. (Max FPS = fastest, Quiet & cool = least power and noise.)
4. Press **Start** and don't use the PC for about **20 minutes**. The screen may flicker or go black for a second – that is part of the test.
5. Done: the app shows how many watts your card saves. With auto-apply enabled the tuner checks the profile at sign-in.

Use **Back to factory** to reset the card and remove auto-apply. If either fails, check your driver settings before any further load.

## Good to know

* **Stability check** gives a partial report for two to four minutes. A complete result requires at least five minutes, all seven stages and a verified return to the captured settings. See `stability_reports` for actual coverage.
* **At sign-in** the tuner checks a cold card in four stages. Auto-apply pauses on a tool failure or interrupted start. Read `watchdog.log` and verify the active settings before enabling it again.
* **AI apps (ComfyUI, LLMs)?** Set up the **AI test** in the app (one click, ~90 MB from AMD) – it checks the exact math AI apps use.
* Problems? See [Problems & answers](FAQ.md). When you ask for help, press **Copy log** and paste it – it contains no personal data.

## Linux (experimental)

```sh
sh build_linux.sh                                   # once – builds the test engine (needs g++)
python3 autotuner_linux.py --diagnose               # checks driver, OverDrive, sensors – says how to fix each problem
sudo python3 autotuner_linux.py --preset standard   # tune
sudo python3 autotuner_linux.py --reset             # back to factory
```

*Tuned values run outside AMD's factory settings – AMD's warranty does not cover damage caused by that.*
