# SweetSpot 4 bauen und erweitern

## Windows

Für das entpackte Programm genügen Windows x64, ein passender Radeon-Treiber und Vulkan. Den gesamten Ordner zusammenhalten. Die Programmdatei heißt `SweetSpot.exe`. Die Anwendung fordert beim Start keine Administratorrechte an. Das Auslesen ist getrennt von der Schreibfreigabe durch den Treiber.

Für einen lokalen Neubau werden Python ab 3.10 mit Tk, PyInstaller 6.10 bis 6.x, MSVC x64 mit Windows SDK sowie das AMD ADLX SDK 2.0 im Unterordner `ADLX` benötigt. Der geprüfte lokale SDK-Stand ist `32b5a74`. Die vendorten Vulkan-Header und das bereits kompilierte Shader-Array liegen im Quellpaket. Ein vorbereiteter Build-Rechner braucht keinen Download.

```powershell
.\Build_Windows.bat
.\dist\SweetSpot\SweetSpot.exe --dry-run --rdna 4 search
.\dist\SweetSpot\SweetSpot.exe --dry-run --stage alu single
```

`SST_PYTHON` kann den Interpreter vorgeben. Die Batchdatei erstellt native Hilfsprogramme unter `build\native` und die Anwendung unter `dist\SweetSpot`. Der Build ersetzt den generierten Ausgabeordner. Eigene Profile deshalb außerhalb von `dist` speichern. Alte EXE-Dateien neben dem Quellcode werden nicht ersetzt. Fehler in der nativen Kompilierung stoppen den Build. Seit 4.3.1 gehört `rdna4_aiprobe.exe` immer zum Build. Das KI-Testpaket selbst liegt in `ai_pack` im Quellordner oder im Datenordner und wird nicht mitgeliefert.

## Linux

Vorausgesetzt sind Python ab 3.10, Tk für die Oberfläche, ein C++17-Compiler für den Neubau, ein AMDGPU-Treiber und eine funktionierende Vulkan-Implementierung. Die CLI kann ohne Tk laufen. Das Linux-Paket enthält einen für Ubuntu 24.04 x86-64 gebauten Prüfer. Bei abweichenden Systembibliotheken lokal neu bauen.

```sh
sh build_linux.sh
python3 sweetspot.py --dry-run --rdna 2 search
python3 sweetspot.py --dry-run --stage alu single
```

Für eine Erstinstallation `./SweetSpot.sh --setup` aus dem vertrauenswürdigen Paket verwenden. Bei einer manuellen Installation für Hardwareänderungen den [Dienst nach Anleitung](backends/linux/README.md) mit seinen eigenen rootgeschützten Modulen installieren. Nach Änderungen an `backends/linux`, `capabilities`, `profiles` oder der HAL das Dienstpaket gemeinsam mit dem Client aktualisieren. Laufende Sitzungen vorher regulär schließen. Mit `systemctl status sweetspot-amdgpu.socket` und `journalctl -b -u 'sweetspot-amdgpu@*'` die Inbetriebnahme prüfen. Der Dienst arbeitet über einen lokalen Unix-Socket.

## Prüfbefehle

```text
python -m compileall -q backends capabilities profiles engine startup ui tests
python -m unittest discover -s tests -v
python sweetspot.py --dry-run --rdna 2 search --output mock2.json
python sweetspot.py --dry-run --rdna 2 check --profile mock2.json
python sweetspot.py --dry-run --rdna 3 search
python sweetspot.py --dry-run --rdna 4 search
python sweetspot.py --dry-run --voltage-only search
python sweetspot.py --dry-run --goal quiet --safety stable search
python sweetspot.py --dry-run --duration-pct 125 --no-clock search
python sweetspot.py --dry-run --depth quick search
python sweetspot.py --dry-run --depth extended --min-rate-pct 98 --max-watts 250 search
python -B tools/simulate_fleet43.py --group cards --start 17803 --count 1
python -B tools/simulate_recovery.py --blocks 1
python -B tools/simulate_users.py --partition development --count 100 --output build/users-sample
ruff check .
```

`verify.ps1` fasst die Windows-Prüfungen einschließlich einer kleinen Flotte von 432 Karten zusammen. Für vollständig simulierte Prüfungen `SWEETSPOT_LIVE_TESTS` auf `0` setzen oder undefiniert lassen. Der bisherige Windows-Gerätetest benötigt ausdrücklich `1`. Die [Simulationsanleitung](docs/SIMULATIONS.md) erklärt Prüfkriterien und Wiederholung einzelner Grenzfälle. Auf Linux für die UI-Tests Tk und einen aktiven X-Server oder `xvfb-run -a` verwenden. Übersprungene Tests anhand der Gründe auswerten. `tests/run_sim.py` prüft separat die bisherige v3-Engine. Die Standalone-Tests in `tools/test_release_oneclick.py` benutzen lokale Testserver. Keine Veröffentlichung zum Testen auslösen.

### Vergleich von 4.2 und 4.3

Der Vergleich benutzt das unveränderte Quellarchiv `tools/baselines/SweetSpot-v4.2.0-source.zip`. Eine Kopie unter `dist` hat Vorrang, falls vorhanden. Der fest hinterlegte SHA-256-Wert muss passen. Der Simulator lädt nur die benannten Python-Module des früheren Suchkerns. Eine fehlende oder beschädigte Referenz bricht den Vergleich ab. Die [Aufteilung in Entwicklung und Schlussgruppe](docs/VALIDATION.md) und die [Befehle](docs/SIMULATIONS.md) gelten für die große Serie. Für die tägliche Arbeit genügen die begrenzten Beispiele oben.

## Bedienung, Anmeldung und Pakete

Die Oberfläche übersetzt die deutschen Ausgangstexte vor der Formatierung. Ergänzungen in `ui/translations` erhalten alle Spalten und die originalen Platzhalter. Für neue Suchparameter `engine/options.py`, `engine/search.py`, `engine/progress.py` und die Simulationstests gemeinsam aktualisieren. `tests/test_v43.py` prüft Freigaben, Sensorqualität, Zielgrenzen, Profilversionen und Berichte. `tests/test_fleet43.py`, `tests/test_recovery43.py` und `tests/test_ui43.py` sichern die Simulatoren und ihre Prüfkriterien ab. `tests/test_v42.py` deckt Messausreißer, Grenzfälle der Suche, Profilrücknahme und Exporte ab. `tests/test_fleet.py` prüft die synthetischen Karten und Störfälle. `tests/test_v41.py` prüft die Kombinationen aller Ziele, Reserven und Generationen. `tests/test_startup.py` verwendet isolierte Registrierungen, `tests/test_installer.py` temporäre Linux-Verzeichnisse. Niemals zum Testen den echten Autostart registrieren.

`tools/package_local.py` benötigt einen frischen Windows-Build und den zuvor unter Linux gebauten `rdna4_stress` im Projektordner. Es erstellt lokale Windows-, Linux- und Quellarchive mit Prüfsummen in `dist`. Nach Änderungen an Übersetzungen, Bildern oder Dokumentation die Windows-Kopie ebenfalls erneuern. Aus den entpackten Archiven die Simulation und CLI einschließlich der drei Generationen prüfen. Die simulierten Profile liegen in einem temporären Verzeichnis. Ein ausdrücklich gewählter JSON-Export bleibt erhalten.

## Neue Karte

1. Die Modellnummer in `capabilities.FAMILIES` eintragen, sofern sie zur vorhandenen Generation gehört. Neue Spannungs- oder Taktmodelle erst nach Prüfung der Treibersemantik erlauben. Die Werte für die Suche begrenzen die automatisch untersuchten Bereiche.
2. Für beide Betriebssysteme anonymisierte Eingabedaten für Grenzen, Standardwerte, aktuelles Raster, Timing und Rücklesen anlegen. `tests/test_hal_windows.py` und `tests/test_hal_linux.py` zeigen die benötigten Formate. Abweichende Treiberschritte, fehlende Sensoren und mehrdeutige Zuordnungen testen.
3. Ein unbekanntes Modell muss im Lesemodus bleiben. Bei einer neuen Generation zusätzlich den Simulator und die Tests ergänzen. Das Dashboard erzeugt die Felder aus `Device.controls` und benötigt für bekannte Steuerungsarten keine SKU-Abfrage.
4. Vor Freigabe [Hardwarematrix und Abnahmeschritte](docs/VALIDATION.md) durchlaufen. Testdaten mit Treiber-, Kernel- und Firmwarestand getrennt festhalten.

## Neues Backend

Ein Paket unter `backends` mit `list_devices()` und `Backend(gpu=None)` erstellen. Registrierung erfolgt in `backends.platform_driver()`. Der Vertrag `Hardware` umfasst Erkennung, Sensoren, Zustandsaufnahme, Schreiben, Rücknahme, Werksreset, Fehlerprüfung und Schließen. Zeitgrenzen, Rechte und Identitätsprüfung gehören in die Implementierung. `snapshot()` muss als JSON verlustfrei speicherbar sein. Bei nicht unterstützten Funktionen den Eintrag weglassen. Jede Abweichung beim Rücklesen muss die Operation scheitern lassen.

Beim Ändern der nativen Schnittstellen die Versionsprüfung gemeinsam aktualisieren. Aktuell verlangen die Windows-Bridge HAL 3, der Vulkan-Prüfer Protokoll 2 und der Linux-Socket Protokoll 2. Die Desktop-Anmeldung verwendet `sweetspot/login/1` separat vom austauschbaren `sweetspot/1`. Die CLI-Hilfe, Diagnosefelder und einzelne technische Detailmeldungen bleiben in der Originalsprache. Eine neue Profilversion braucht eine explizite Lesefunktion und Tests für alte und fehlerhafte Dateien. Das Original bleibt beim Import unverändert.

## Übergang von v3 und Veröffentlichung

Die vorherigen Monolithen liegen zur Nachvollziehbarkeit und für Bestandstests im Quellbaum. `sweetspot.py`, `engine/`, `capabilities/`, `backends/`, `profiles/`, `startup/`, `ui/`, `gpu_evidence.py` und die nativen Hilfsprogramme bilden den neuen Laufzeitpfad. Frühere Autostart-Aufgaben, Watchdog-Dateien und Benutzerprofile werden beim Upgrade nicht verändert.

Die v4-Version steht für die bestehenden Build- und Releasewerkzeuge in `APP_VERSION` in `app_ui.py`. Ein lokaler Build veröffentlicht nichts. Externes Signieren, Hochladen, Release-Notizen und eine öffentliche Freigabe sind eigenständige Schritte. Die [Abnahmeliste](docs/VALIDATION.md) enthält den noch ausstehenden Hardwareteil.
