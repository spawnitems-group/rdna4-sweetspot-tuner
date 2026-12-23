# Deinen Sweet Spot in wenigen Schritten finden

### 1 · Starten

**Windows** — Entpacke die ganze ZIP-Datei und öffne `SweetSpot.exe` im Ordner `SweetSpot`. Lass die anderen Dateien im selben Ordner.

**Linux** — Entpacke das Archiv. Starte `./SweetSpot.sh` oder `python3 sweetspot.py`. Bei „GPU-Steuerung einrichten“ folge dem [Einrichtungsassistenten](../backends/linux/README.md). Er braucht deine Zustimmung, um den lokalen Dienst einzurichten. Das Hauptprogramm läuft mit deinem normalen Konto.

Zum Ausprobieren ohne Änderungen an der Grafikkarte öffne `Simulation.bat` unter Windows oder `./Simulation.sh` unter Linux. Oben im Fenster steht dann **Simulation**. Die angezeigten Zahlen sind Beispiele.

### 2 · Ein Ziel wählen

Schau nach, ob oben deine Karte steht. Bei mehreren Karten wähle die richtige aus. Lass **Ausgewogen** ausgewählt, wenn du unsicher bist. **Leise und effizient** lässt etwas mehr Leistungsverlust zu. **Maximale Leistung** kann den Verbrauch erhöhen. Eine geringere Lüfterdrehzahl kann auf weniger Lärm hindeuten. Die App misst keine Lautstärke.

Unter **Weitere Einstellungen** kannst du mit **Nur Vorprüfung** beginnen. Die Vorprüfung erzeugt Last und lässt alle Regler unverändert. Anschließend wählst du **Standardsuche starten**. Die Einstellung **Erweitert** braucht mehr Zeit. Für den Anfang reicht **Standard**.

### 3 · Meinen Sweet Spot finden

Speichere vorher offene Dateien und schließe andere Tuner, Spiele und Programme mit hoher Grafiklast. Die echte Suche ändert Werte vorübergehend und kann zu einem Absturz führen. Sie dauert mehrere Minuten. Du siehst den aktuellen Schritt und die geschätzte Restzeit. **Abbrechen** oder Esc stoppt die Suche. Warte, bis die Rücknahme bestätigt ist.

### 4 · Ergebnis ansehen

Vergleiche Watt und Rechenleistung. Weniger Watt bei ungefähr gleicher Leistung ist ein gutes Ergebnis für das Ziel **Ausgewogen**. Öffne **Prüfdetails**, um zu sehen, welche Prüfungen bestanden wurden und welche Sensorwerte fehlen. Die Rechenleistung gehört zum eingebauten Test. Spiel-FPS können sich anders verhalten. Ein Strich steht für einen fehlenden Messwert. Nach erfolgreicher Suche sind zunächst deine bisherigen Einstellungen aktiv.

### 5 · Auf die Ampel schauen

- **Übernahme empfohlen** bedeutet, dass der Vorschlag im Test besser zu deinem Ziel passt. Du kannst ihn übernehmen oder die bisherigen Werte behalten.
- **Bisherige Werte behalten** bedeutet, dass du schon gut aufgestellt bist. Du musst nichts ändern.
- **Kein verlässliches Ergebnis** bedeutet, dass der Vorteil zu klein ist oder Messwerte fehlen oder schwanken. Lass die bisherigen Werte aktiv. Folge bei einer Fehlermeldung dem Hinweis im Fenster.

Unter **Stromkosten schätzen** kannst du den Preis pro Kilowattstunde und die Stunden pro Tag eingeben, in denen deine Karte ähnlich stark arbeitet. Die Schätzung bezieht sich nur auf diese GPU-Last.

### Wenn du die Empfehlung ausprobieren möchtest

- **Ergebnis übernehmen** prüft das frische Ergebnis kurz nach und aktiviert es für die überwachte Sitzung. Lass SweetSpot geöffnet. Du kannst das Fenster minimieren. Beim Beenden stellt es deine vorherigen Werte wieder her.
- **Profil speichern** legt einen Namen für diese Karte an. Du findest das Profil im **Expertenmodus → Profile**.
- **Ausgangswerte wiederherstellen** verwirft den Vorschlag oder beendet die aktive Sitzung. **Werkseinstellungen** ist eine separate Aktion, die auch vorherige Anpassungen entfernt.

### Optional · Bei der nächsten Anmeldung

Erst nach erfolgreicher Übernahme kannst du den Start bei der Anmeldung ausdrücklich einschalten. Die Anwendung öffnet sich beim Anmelden, prüft das Profil erneut und überwacht es. Ein Treiberwechsel, eigene Zielgrenzen oder weitere Prüfstufen lösen eine vollständige Prüfung aus. Unter Linux kann Polkit erneut nach einer Bestätigung fragen. Ein vorhandener v3-Autostart wird dabei ersetzt, das System fragt dafür einmal nach. Bei Fehlern bleibt das Profil gesperrt. Hinweise zur Rücknahme stehen in den [FAQ](FAQ.md).

## Wenn du mehr einstellen möchtest

Im **Expertenmodus** findest du die Suchbereiche, Verlaufskurven, Feintuning, Lüfterkurve bei verfügbarem Rückweg, Profilverwaltung und Diagnose. Für reines Undervolting aktiviere nur die Spannung. Unter **Verlauf & Vergleich** kannst du Messpunkte auswählen, zwei Profile vergleichen und die Daten speichern. Bei der Sicherheitsreserve hält **Besonders stabil** mehr Abstand zur ermittelten Fehlergrenze. **Aggressiv** erhöht das Risiko von Abstürzen. Unter **Versionen** lädst du alte Einstellungen als Entwurf. Mit **Einzeltest** wählst du eine bestimmte Last aus. Bei manuellen Werten ist **Nur prüfen** ein guter erster Schritt.

[Was bereits getestet wurde](VALIDATION.md) · [Hardwarehinweise](../README.md)
