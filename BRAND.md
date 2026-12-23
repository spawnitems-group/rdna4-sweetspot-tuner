# SpawnItems · SweetSpot Tuner · RDNA 2, 3 und 4

Für skalierbare Grafiken das [SVG](docs/brand/icon.svg) verwenden, für Rastergrafiken das [PNG mit 512 Pixeln](docs/brand/icon-512.png) und für die README das [Banner](docs/brand/banner.png). Für geteilte Links gibt es ein [Vorschaubild](docs/brand/social.png). Proportionen und Farben beibehalten.

Die Akzentfarbe des RDNA-Symbols ist Smaragdgrün (`#32E696`). Es kennzeichnet den SweetSpot Tuner für RDNA 2, 3 und 4.

- `assets/spawnitems.ico` enthält die Windows-Symbole für die Anwendung, die Hilfsprogramme und die Desktopverknüpfung.
- `assets/spawnitems_{24,26,32,48,256}.png` enthält die Größen für Fenster und Dialoge. `ui/dashboard.py` lädt die Kopfzeile je nach Skalierung mit 32 oder 48 Pixeln.
- Für Änderungen alle Größen aus `brand/products/rdna4/` im SpawnItems-Webportal übernehmen. `icon-N.png` wird in der App zu `spawnitems_N.png`. `icon.ico` wird zu `spawnitems.ico`.
- Danach die Pakete neu bauen. `Build_Windows.bat` und `tools/package_local.py` übernehmen die Dateien in die jeweiligen Pakete.
