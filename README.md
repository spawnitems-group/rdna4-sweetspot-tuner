# SweetSpot Tuner · RDNA 2, 3 und 4

[![SpawnItems · SweetSpot Tuner · RDNA 2, 3 und 4](docs/brand/banner.png)](BRAND.md)

**Version 4.3.7 · Windows und Linux**  
Patrik Mozejko (SpawnItems) · [MIT-Lizenz](LICENSE) · [GitLab](https://gitlab.com/spawnitems-group/sweetspot-tuner) · [GitHub-Spiegel](https://github.com/spawnitems-group/rdna4-sweetspot-tuner)

SweetSpot stimmt Spannung, GPU-Takt, Speicher und Leistungsgrenze einer diskreten Radeon auf dein Ziel ab. Für den Einstieg genügt ein Ziel. **Ausgewogen** ist voreingestellt. Klicke auf **Meinen Sweet Spot finden** und bestätige den Lasttest. Nach der Suche sind deine bisherigen Einstellungen wieder aktiv. Du entscheidest anhand der Messwerte, ob du das Ergebnis übernehmen möchtest.

**Für den ersten Blick** öffne `Simulation.bat` oder `./Simulation.sh`. Alle Zahlen in diesem Modus sind Beispiele. Für 4.3 umfasst der [Simulationsvergleich](docs/SIMULATIONS.md) 200.000 Modellfälle. Dazu kommen 20.000 Wiederherstellungen und 10.000 simulierte Bedienabläufe. Auf echter Hardware gibt es bisher einen vollständigen Durchlauf mit Übernahme und Anmeldestart auf einer RX 9070 XT unter Windows. Andere Karten und Linux sind nur simuliert geprüft. Eine [vollständige Hardwareabnahme](docs/VALIDATION.md) steht aus.

![Einsteigermodus und empfohlene Einstellungen in der Simulation](docs/sweetspot-dark.png)

Alle Bildschirmaufnahmen in dieser Anleitung stammen aus der Simulation. Auch die Beispiele für Lüfter und Verlauf verwenden nur fiktive Daten.

## Erster Start

1. Unter Windows das vollständige Paket entpacken und `SweetSpot.exe` starten. Im Arbeitsordner startet `Start_Tuner.bat` den Build in `dist\SweetSpot`. Den Ordner `_internal` und die drei Hilfsprogramme beim Verschieben mitnehmen. Alte EXE-Dateien aus v3 bleiben eigenständig.
2. Unter Linux das Archiv entpacken und `./SweetSpot.sh` starten. Der Einrichtungsassistent hilft beim ersten Einrichten des Dienstes. Der [Linux-Leitfaden](backends/linux/README.md) beschreibt den isolierten Dienst für echte Änderungen. Die Oberfläche läuft mit normalen Benutzerrechten.
3. Zum Ausprobieren `Simulation.bat` unter Windows oder `./Simulation.sh` unter Linux starten. Oben im Fenster steht dann **Simulation**. Im Hardwaremodus zeigen **Protokoll** und **Diagnose speichern** die erkannten Grenzen und fehlenden Funktionen.
4. Vor realer Last offene Dateien sichern, andere Tuner und GPU-intensive Anwendungen schließen und alte Autostart-Profile auf Konflikte prüfen. Tests können das System zum Absturz bringen. Eine bestandene Prüfung garantiert keine Stabilität in jedem Spiel oder Rechenjob.

[Kurzanleitung](docs/QUICKSTART_DE.md) · [English quick start](docs/QUICKSTART.md) · [FAQ](docs/FAQ.md) · [Architektur](ARCHITECTURE.md) · [Wartung und Build](MAINTENANCE.md) · [Änderungen](CHANGELOG.md)

## Vom Start zum Ergebnis

Wähle **Ausgewogen**, **Leise und effizient** oder **Maximale Leistung**. Vor dem Start siehst du die geschätzte Dauer. Wenn du unsicher bist, öffne **Weitere Einstellungen → Nur Vorprüfung**. Die App prüft die bisherigen Einstellungen unter Last, ohne Regler zu verändern. Danach kannst du die **Standardsuche starten**. **Erweitert** verlängert die Abschlussprüfung. Die Sicherheitsreserve bleibt im Einsteigermodus auf Standard.

Die Suche wärmt die Karte auf, vergleicht wiederholt mit den bisherigen Einstellungen und prüft das Ergebnis unter Last. Bei starken Schwankungen gibt es keine Empfehlung. Unter **Prüfdetails** siehst du, was geprüft wurde und welche Daten fehlen. Angeschlossene Sensoren liefern Watt, Hotspot und Lüfterdrehzahl. Die [Ergebnisansicht](docs/sweetspot-result.png) vergleicht dieselbe Rechenlast vor und nach der Anpassung. Sie zeigt Änderungen in Watt und Rechenleistung. Eine bereits veränderte Karte wird anhand der bekannten Einzelwerte erkannt.

Die Ampel erklärt die Entscheidung in Worten. Bei **Übernahme empfohlen** kannst du das Ergebnis aktivieren. Bei **Bisherige Werte behalten** oder **Kein verlässliches Ergebnis** bleiben die bisherigen Werte gesetzt. Fehlende Daten oder zu starke Schwankungen können die Entscheidung verhindern. **Stromkosten schätzen** rechnet die Wattdifferenz mit deinem Strompreis und deinen täglichen Stunden unter vergleichbarer Last auf ein Jahr hoch.

- **Ergebnis übernehmen** bestätigt den gerade geprüften Vorschlag mit einer kurzen Nachprüfung. Lass das Fenster geöffnet, solange das Profil gelten soll.
- **Profil speichern** legt einen lokalen Namen für diese Karte an. Du kannst mehrere Profile verwalten.
- **Ausgangswerte wiederherstellen** verwirft den Vorschlag oder beendet das aktive Profil.

## Expertenmodus

| Bereich | Was geschieht |
|---|---|
| Suche | Unter **Suchoptionen** lassen sich Bereiche, Grenzen, Sicherheitsreserve, Prüfdauer, ein Verbrauchsziel, eine Mindestleistung und bis zu acht zusätzliche Tests einstellen. Die Pflichtprüfungen bleiben erhalten. Für reines Undervolting nur den Spannungsversatz auswählen. |
| [Verlauf & Vergleich](docs/sweetspot-history.png) | Im **Suchverlauf** Messpunkte, Pareto-Diagramm, Stabilitätskarte, Kandidaten und Streuung untersuchen. Sensoren vergrößern, Profile vergleichen und die Diagnose ansehen. CSV und JSON enthalten Messreihen, HTML fasst den letzten gespeicherten Lauf zusammen. |
| Einzeltest | Prüft eine ausgewählte Last für 5 bis 600 Sekunden mit den aktuellen Einstellungen. |
| Feintuning | Bietet ausschließlich erkannte Regler und bei sicherer Wiederherstellung eine [Lüfterkurve](docs/sweetspot-fan.png). **Nur prüfen** setzt die Werte anschließend zurück. **Prüfen & aktivieren** hält sie bis zur Rücknahme oder zum Beenden aktiv. |
| Profile | Behält bis zu zehn frühere Versionen pro Namen. Unter **Verlauf & Vergleich → Versionen → Als Entwurf laden** kannst du eine Fassung zum erneuten Prüfen öffnen. Export als JSON ist möglich. Ein Import lädt die Werte zur Vorschau. Die Treibergrenzen gelten auch für importierte Dateien. **Werkseinstellungen** ersetzt deine bisherigen Werte. |
| Protokoll | Zeigt Prüfschritte, Messungen und Fehler an. **Diagnose speichern** exportiert Gerätemerkmale, Verlauf und Prüfbericht. |

Die Oberfläche bietet Deutsch, Englisch, Französisch, Spanisch, Portugiesisch, Ukrainisch, Hindi, Japanisch, Chinesisch und Arabisch. Die Sprachwahl bleibt lokal. Einzelne technische Detailfehler und die CLI bleiben in der Originalsprache. Für komplexe Schriften werden passende Systemschriften benötigt. Der dunkle Modus ist voreingestellt. **Hell** wechselt zur [hellen Ansicht](docs/sweetspot-light.png). Strg+1 bis Strg+4 wechselt den Bereich. Esc bricht eine laufende Prüfung ab. Warte die Bestätigung der Wiederherstellung ab.

Mit dem Pfeil **In den Infobereich** lässt sich das Fenster während der Überwachung ausblenden. Über das Symbol öffnest du es wieder. Ohne unterstützten Infobereich minimiert SweetSpot normal. Die Simulation verwendet kein echtes Symbol.

## Optionaler Start bei der Anmeldung

**Bei der Anmeldung** setzt deine ausdrückliche Freigabe und ein erfolgreich aktiviertes Profil voraus. Es gibt einen Startplatz pro Benutzerkonto. Der Desktop startet die sichtbare App für die gebundene Karte. Beim Start prüft sie Karte und Treiber und testet den Lastwechsel. Unter Linux kann Polkit nachfragen. Bei Treiberwechsel, individuellen Watt- oder Leistungszielen und eigenen Testfolgen folgt eine vollständige Wiederholungsprüfung. Ein Abbruch durch einen Absturz oder ein Überwachungsfehler sperrt die automatische Wiederholung. Für passende Einstellungen schlägt die App eine konservativere Variante zur erneuten Prüfung vor. Im **Expertenmodus → Profile → Bei der Anmeldung** lässt sich der Autostart abschalten. Die laufende Sitzung bleibt aktiv, bis du sie beendest oder zurücknimmst.

## Reproduzierbarer Test ohne GPU

Im Quellordner mit Python ab 3.10 ausführen. Für die grafische Oberfläche wird Tk benötigt. Windows-Nutzer können `python sweetspot.py` durch `.\dist\SweetSpot\SweetSpot.exe` ersetzen, Linux-Nutzer verwenden `python3`.

```text
python sweetspot.py --dry-run --rdna 2
python sweetspot.py --dry-run --rdna 3 search --output mock.json
python sweetspot.py --dry-run --rdna 3 check --profile mock.json
python sweetspot.py --dry-run --rdna 4 status
python sweetspot.py --dry-run --voltage-only search
python sweetspot.py --dry-run --goal quiet --safety stable search
python sweetspot.py --dry-run --no-clock --duration-pct 125 search
python sweetspot.py --dry-run --stage alu --seconds 30 single
python sweetspot.py --dry-run --depth quick search
python sweetspot.py --dry-run --depth extended --min-rate-pct 98 --max-watts 250 search
python tools/simulate_users.py --partition development --count 100
```

Die [Simulationswerkzeuge](docs/SIMULATIONS.md) liegen im Quellpaket und im Linux-Archiv. `--sequence` liest eine JSON-Liste wie `[["gfx",30],["alu",25]]`. Das Wattziel gilt für den gemessenen ALU-Test. Es begrenzt keine kurzzeitigen Lastspitzen. `--min-rate-pct` kann die Mindestleistung des gewählten Ziels erhöhen. `--bounds` erwartet eine JSON-Zuordnung wie `{"uv":[-80,0]}`. Die Grenzen müssen den Referenzwert einschließen und auf dem Treiberraster liegen. `history` zeigt den Verlauf. `measurements --output werte.csv` oder `measurements --output werte.json` exportiert ihn. `measurements --output bericht.html` erstellt den lokalen Bericht. Jede Simulation startet mit einem eigenen temporären Verlauf. Für den Export simulierter Messungen im selben Fenster bleiben.

Die Konsole unterstützt `--goal balanced|performance|quiet` und `--safety standard|stable|aggressive` für Suchläufe. Bei einem Profiltest gelten das gewählte Leistungsziel und die Prüfdauer. `--list` gibt Geräte-IDs aus. Bei mehreren GPUs die genaue ID mit `--gpu` übergeben. `status` liest die Karte aus. `diagnose --output bericht.json` speichert lokal. **Ohne `--dry-run` ändern `search`, `check`, `apply`, `restore` und `reset` echte Einstellungen.** Auch `single` erzeugt ohne `--dry-run` reale Last. Die Konsole schreibt strukturierte Ereignisse als JSON-Zeilen. `apply --profile profil.json` prüft das Profil und bleibt zur Überwachung aktiv. Strg+C beendet die Sitzung mit Wiederherstellung.

## Was Treiber und Hardware entscheiden

Die gemeinsame [Capability-Matrix](ARCHITECTURE.md) erkennt Desktop-SKUs. Eine Funktion braucht zusätzlich einen passenden Treiberbereich und lesbare Einstellungen. Spannung wird als Offset in mV angegeben, auch wenn ADLX intern absolute Werte braucht. Ein 1-mV-Raster steht nur bei entsprechender Treiberauflösung zur Verfügung. Linux zeigt die nativen Speichercontroller-MHz. Die aktuellen Timing-Einstellungen bleiben erhalten.

Bei **Leise und effizient** müssen die gemessenen Wattwerte sinken. Hotspot und Drehzahl werden mitverglichen, soweit verfügbar. Eine Lautstärkemessung in dB findet nicht statt. Die Kurven zeigen reale Sensorwerte oder klar markierte Simulationswerte. Ein Strich bedeutet fehlende Messdaten. Ein VRAM-Bandbreitenverlust kann verschiedene Ursachen haben. Ohne verwertbare Fehlerzähler lässt sich keine ECC-Freiheit nachweisen. Die Software behauptet auch dann keine Fehlerfreiheit, wenn alle Prüfstufen erfolgreich waren.

## Lokale Daten und Schutz

Die Abstimmung funktioniert offline. Der optionale Link **Updates** öffnet nach einem Klick den Browser. Sie lädt keine Modelle, Treiber oder Programme herunter. Kein Onlinekonto, keine Nutzungsstatistik, kein Versand von Diagnoseinformationen. Die letzten zwölf Läufe, die Rückfallprofile, bekannte Fehlkombinationen und der Wiederherstellungsstatus liegen unter `%LOCALAPPDATA%\SweetSpot` oder `$XDG_STATE_HOME/sweetspot`, standardmäßig `~/.local/state/sweetspot`. Vor Weitergabe eines Exports Geräte-ID, PCI-Bus und Messzeiten prüfen.

Bei Abbruch oder Treiberfehler versucht der Überwachungsprozess, das Originalprofil wiederherzustellen. Ein bestätigter Werksreset als letzter Ausweg wird gesondert gemeldet. Bei Stromverlust oder Ausfall des gesamten Systems ist sofortiges Zurückschreiben unmöglich. Eine offene Sicherung blockiert neue Läufe. Der nächste Start wendet keine Testwerte automatisch an. Die [FAQ](docs/FAQ.md) erklärt die Wiederherstellung.

Die bisherige v3-Dokumentation liegt im Quellpaket unter `docs/v3/README.md`. **Autostart aktivieren** ersetzt einen alten v3-Autostart. Windows oder Polkit fragt dafür einmal nach. Die alte Aufgabe wird abgeschaltet und nicht gelöscht. Bei einer abgelehnten Abfrage bleibt alles unverändert. Die früheren optionalen Online-AI-Pakete und die separate OpenGL-Suche sind keine Bestandteile des v4-Programmpakets.
