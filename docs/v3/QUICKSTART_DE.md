# RDNA 4 Sweet-Spot Tuner – Kurzanleitung

**Was er macht:** Deine Grafikkarte bekommt mehr Spannung, als sie braucht. Der Tuner sucht die niedrigste Spannung, bei der die Karte noch jedes Ergebnis richtig berechnet, legt eine Sicherheitsreserve drauf und testet alles heiß. Ergebnis: gleiches Tempo mit weniger Strom, Wärme und Lärm.

**Gemacht für:** AMD Radeon RX 9070 XT, RX 9070, RX 9060 XT (Windows 10/11). Linux und RX 6000/7000 sind experimentell.

## Windows in 5 Schritten

1. **ZIP herunterladen** unter [Releases](https://gitlab.com/spawnitems-group/sweetspot-tuner/-/releases) und den **ganzen** Ordner entpacken (`_internal` und die `.exe`-Dateien zusammen lassen).
2. Einmal **`CREATE_DESKTOP_SHORTCUT.bat`** doppelklicken. Danach den Tuner über das Desktop-Symbol starten. Windows fragt nach Administratorrechten – die braucht der Tuner, um die GPU-Einstellungen zu ändern.
3. **1 (Ziel)** und **2 (Wie vorsichtig)** so lassen – die empfohlene Auswahl ist schon gesetzt. (Max FPS = am schnellsten, Quiet & cool = am wenigsten Strom und Lärm.)
4. **Start** drücken und den PC etwa **20 Minuten** nicht benutzen. Der Bildschirm kann kurz flackern oder schwarz werden – das gehört zum Test.
5. Fertig: Die App zeigt, wie viele Watt deine Karte spart. Bei aktiviertem Autostart prüft der Tuner das Profil nach der Anmeldung.

Mit **Werkseinstellung** setzt du die Karte zurück und entfernst den Autostart. Bei einer Fehlermeldung vor weiterer Last den Treiberzustand prüfen.

## Gut zu wissen

* **Stabilität prüfen** · Zwei bis vier Minuten liefern eine Teilprüfung. Für ein vollständiges Ergebnis sind mindestens fünf Minuten, alle sieben Pflichtabschnitte und die bestätigte Rückkehr zu den vorher erfassten Einstellungen nötig. Im Ordner `stability_reports` stehen Umfang und Messwerte.
* **Beim Start** prüft der Tuner die kalte Karte in vier Abschnitten. Ein technischer Fehler oder ein unterbrochener Start pausiert das automatische Anwenden. Vor einer erneuten Freigabe den Eintrag in `watchdog.log` und die aktiven Werte prüfen. [Details zum neuen Quellstand](P0_RDNA4.md)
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
