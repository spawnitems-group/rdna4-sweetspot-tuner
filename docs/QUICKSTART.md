# RDNA 4 Sweet-Spot Tuner – short guide

**What it does:** your graphics card gets more voltage than it needs. The tuner finds the lowest voltage at which the card still calculates every result correctly, adds a safety margin and tests everything hot. Result: the same speed with less power, heat and noise.

**Made for:** AMD Radeon RX 9070 XT, RX 9070, RX 9060 XT (Windows 10/11). Linux and RX 6000/7000 are experimental.

## Windows in 5 steps

1. **Download** the ZIP from [Releases](https://gitlab.com/spawnitems-group/sweetspot-tuner/-/releases) and extract the **whole** folder (keep `_internal` and the `.exe` files together).
2. Double-click **`CREATE_DESKTOP_SHORTCUT.bat`** once. From now on start the tuner from the desktop icon. Windows asks for administrator rights – the tuner needs them to change the GPU settings.
3. Leave **1 (Goal)** and **2 (How careful)** as they are – the recommended choices are already set. (Max FPS = fastest, Quiet & cool = least power and noise.)
4. Press **Start** and don't use the PC for about **20 minutes**. The screen may flicker or go black for a second – that is part of the test.
5. Done: the app shows how many watts your card saves. The values come back automatically at every Windows start.

**Undo at any time:** press **Back to factory**. Everything is exactly as it came from the factory.

## Good to know

* **Is my card still stable?** *Stability check …* tests your tuned values (or the factory settings) for as long as you want and saves a report with every test, error count and temperature in the `stability_reports` folder.
* **After a crash** the tuner makes its values safer by itself at the next start and tells you. After the first tuning, shut the PC down for ~10 minutes once: the next start checks the values on a cold card.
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
