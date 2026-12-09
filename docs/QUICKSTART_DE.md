# RDNA 4 Sweet-Spot Tuner – Kurzanleitung

**Was er macht:** Deine Grafikkarte bekommt mehr Spannung, als sie braucht. Der Tuner sucht die niedrigste Spannung, bei der die Karte noch jedes Ergebnis richtig berechnet, legt eine Sicherheitsreserve drauf und testet alles heiß. Ergebnis: gleiches Tempo mit weniger Strom, Wärme und Lärm.

**Gemacht für:** AMD Radeon RX 9070 XT, RX 9070, RX 9060 XT (Windows 10/11). Linux und RX 6000/7000 sind experimentell.

## Windows in 5 Schritten

1. **ZIP herunterladen** unter [Releases](https://gitlab.com/spawnitems-group/sweetspot-tuner/-/releases) und den **ganzen** Ordner entpacken (`_internal` und die `.exe`-Dateien zusammen lassen).
2. Einmal **`CREATE_DESKTOP_SHORTCUT.bat`** doppelklicken. Danach den Tuner über das Desktop-Symbol starten. Windows fragt nach Administratorrechten – die braucht der Tuner, um die GPU-Einstellungen zu ändern.
3. **1 (Ziel)** und **2 (Wie vorsichtig)** so lassen – die empfohlene Auswahl ist schon gesetzt. (Max FPS = am schnellsten, Quiet & cool = am wenigsten Strom und Lärm.)
4. **Start** drücken und den PC etwa **20 Minuten** nicht benutzen. Der Bildschirm kann kurz flackern oder schwarz werden – das gehört zum Test.
5. Fertig: Die App zeigt, wie viele Watt deine Karte spart. Die Werte kommen bei jedem Windows-Start automatisch wieder.

**Jederzeit rückgängig:** **Werkseinstellung** drücken. Dann ist alles genau wie ab Werk.

## Gut zu wissen

* **Ist meine Karte noch stabil?** *Stabilität …* prüft deine getunten Werte (oder die Werkseinstellung) so lange du willst und speichert einen Bericht mit jedem Test, der Fehlerzahl und den Temperaturen im Ordner `stability_reports`.
* **Nach einem Absturz** macht der Tuner seine Werte beim nächsten Start von selbst sicherer und sagt dir Bescheid. Nach dem ersten Tuning den PC einmal ~10 Minuten ausschalten: Der nächste Start prüft die Werte mit kalter Karte.
* **KI-Apps (ComfyUI, LLMs)?** In der App den **KI-Test** einrichten (ein Klick, ~90 MB von AMD) – er prüft genau die Rechnungen, die KI-Apps nutzen.
* Probleme? Siehe [Probleme & Antworten](FAQ.md) (Englisch). Wenn du um Hilfe bittest, drück **Protokoll kopieren** und füge es ein – es enthält keine persönlichen Daten.

## Linux (experimentell)

```sh
sh build_linux.sh                                   # einmal – baut die Test-Engine (braucht g++)
python3 autotuner_linux.py --diagnose               # prüft Treiber, OverDrive, Sensoren – sagt zu jedem Problem die Lösung
sudo python3 autotuner_linux.py --preset standard   # tunen
sudo python3 autotuner_linux.py --reset             # zurück auf Werkseinstellung
```

*Getunte Werte laufen außerhalb von AMDs Werkseinstellungen – AMDs Garantie deckt dadurch verursachte Schäden nicht ab.*
