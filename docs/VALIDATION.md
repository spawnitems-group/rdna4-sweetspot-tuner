# Prüfprotokoll · SweetSpot Tuner 4.3.0

> **Stand 4.3.7, 23.12.2026.** Die Zahlen unten gehören zu 4.3.0. Der erste Lauf auf einer echten RX 9070 XT brach nach acht Minuten wegen einer Messlücke ab und zeigte eine zu lasche Spannungssuche. 4.3.1 ändert beides und den Prüfplan. Dafür gibt es bisher Softwaretests unter Linux und 27.000 Vergleichsfälle aus den bekannten Entwicklungsgruppen ohne Fehlfreigabe. Der simulierte Zeitbedarf liegt rund 36 % über 4.2. Der erste echte Lauf mit 4.3.1 fand KI-Fehler bis -84 mV, brach aber nach zwölf Minuten bei 97 °C Hotspot ab. 4.3.2 überspringt zu heiße Punkte. Der erste echte Lauf damit endete vor dem Schlusstest, weil der 75-Sekunden-Kombinationstest zwei verlangte Teile nie erreichte. 4.3.3 behebt das und bewertet Messschwankungen neu. Geprüft wurden 432 Karten im strengen Modell ohne Verstoß, 9.000 Vergleichsfälle aus den Entwicklungsgruppen ohne Fehlfreigabe und ein kompletter Ablauf mit dem echten Prüfprogramm auf einem Software-Vulkan. Eine Nachbildung mit den Messwerten der echten Karte lieferte bei 60 von 60 Läufen für „Leise und effizient“ eine Empfehlung, vorher war es weniger als einer von hundert. Der erste vollständige Lauf auf einer echten RX 9070 XT gelang am 23.12.2026 mit 4.3.4: 27 Minuten Suche, 316 auf 253 W bei 2,8 % weniger Rechenleistung, KI-Tests und Schlussprüfung ohne Fehler. Die Übernahme bestand die Nachprüfung. Mit 4.3.6 liefen nach einem echten Neustart vier Lasttests ohne Fehler, danach war das Profil aktiv. Das ist eine Karte unter Windows. Andere Karten, Linux und Langzeitstabilität sind auf echter Hardware ungeprüft.

**21.12.2026 · Lokaler Prüfkandidat für Windows und Linux**  
Die neun Durchläufe und ihre Änderungen sind im [Änderungsprotokoll](../CHANGELOG.md) zusammengefasst. Sämtliche Ergebniszahlen beziehen sich auf synthetische Karten und isolierte Softwareprüfungen. Es gab keine Abfrage einer echten Grafikkarte, keine reale GPU-Last, keine Installation, keine Registrierung von Autostart oder Dienst und keine Veröffentlichung.

## Die wichtigste Abwägung

Bei **100.000 simulierten Karten mit identischen Vorgaben** gab 4.3 weniger Empfehlungen ab. Keine der 62.606 Empfehlungen verletzte die geprüften Bedingungen des heißen, rauschfreien Modells. Bei 4.2 waren es 60 von 70.989. Davon betrafen 35 Fälle die Stabilität unter Dauerlast und 25 das Ziel „Leise und effizient“. Die größere Zurückhaltung hat messbare Nachteile. Die Suche verpasste häufiger eine mögliche Verbesserung und benötigte mehr simulierte Lastzeit.

| Gleiche 100.000 Karten | 4.2 | 4.3 |
|---|---:|---:|
| Empfehlungen | 70.989 | 62.606 |
| Empfehlungen mit Modellverstoß | 60 | 0 |
| Keine Empfehlung trotz besserer Stichprobenalternative | 21.144 | 28.774 |
| Lastdauer je Fall im Mittel | 14,85 min | 18,17 min |

Bei 7.873 dieser 28.774 verpassten Chancen bestand eine zusätzlich vorgegebene Alternative auch die strenge Nachprüfung. Die Suche selbst kannte diese Alternative nicht im Voraus. Die Zahlen sprechen für eine vorsichtigere, aber weiterhin unvollständige Suche. Für einen nächsten Entwicklungsschritt wäre eine gezielte Auswahl der Alternativen sinnvoll. Eine Lockerung der Prüfkriterien lässt sich daraus nicht ableiten.

## Aufteilung und Schlussprüfung

Eine Fallnummer zählt einmal. Beide Suchversionen, Wiederholungen, Vergleichsmessungen, Kontrollläufe ohne Startverzerrung, Regressionstests und Diagnoseversuche erhöhen den Zähler nicht. Die Schlussgruppe mit 10 % der Fälle blieb bis nach dem Entwicklungsdurchlauf gesperrt. Die Modell- und Suchdateien hatten in beiden Teilläufen dieselbe Prüfsumme. Die Schlussgruppe wurde anschließend nicht zur Optimierung verwendet.

| Fälle | Entwicklung | Schlussgruppe | Gesamt |
|---|---:|---:|---:|
| Synthetische Karten | 90.000 | 10.000 | 100.000 |
| Expertenkombinationen | 45.000 | 5.000 | 50.000 |
| Messstörungen und Kontrollen | 45.000 | 5.000 | 50.000 |
| Wiederherstellung und Sperren | 18.000 | 2.000 | 20.000 |
| Simulierte Bedienabläufe | 9.000 | 1.000 | 10.000 |
| **Summe** | **207.000** | **23.000** | **230.000** |

[Gesamtauswertung als JSON](simulation-43.txt) · [Paarvergleiche und Prüfsummen als JSON](fleet-43.txt) · [Modelle und Reproduktionsbefehle](SIMULATIONS.md)

### Alle 200.000 Suchvergleiche

Die Referenz ist der tatsächliche, per Prüfsumme identifizierte Suchkern des lokalen Quellarchivs 4.2.0. Beide Versionen erhalten denselben Modellfall. Elektrothermisches Modell, gekoppelte Regler und transiente Lasten liefern drei verschiedene Reaktionsmodelle. Die Messstörung wird separat erzeugt. Die Gegenrechnung wertet den tatsächlich vorgeschlagenen Punkt ohne Messrauschen unter anhaltender Last aus. Bei expliziten Sensorwarnungen lässt die simulierte Suchauswertung die Bewertung bis zur Sperre weiterlaufen. Die Sitzung in der Anwendung bricht bereits bei der Warnung ab. Der direkte Vergleich betrifft den Suchkern.

| Messgröße | 4.2 Entwicklung | 4.3 Entwicklung | 4.2 Schlussgruppe | 4.3 Schlussgruppe |
|---|---:|---:|---:|---:|
| Empfehlungen | 122.320 | 93.837 | 13.603 | 10.430 |
| Davon mit Modellverstoß | 5.867 | 0 | 666 | 0 |
| Fälle mit Abweichung vom Prüfprotokoll | 4.608 | 0 | 507 | 0 |
| Keine Empfehlung trotz besserer Alternative | 35.356 | 58.590 | 3.915 | 6.514 |
| Simulierte Lastsekunden der Suche | 155.739.418 | 191.670.329 | 17.306.920 | 21.301.815 |

Im Gesamtlauf lagen 104.267 Empfehlungen von 4.3 vor. 69.482 Ergebnisse waren unklar, 21.110 rieten zum Beibehalten, 2.857 Prüfungen endeten wegen Instabilität und weitere 2.284 wegen fehlender Messmöglichkeiten. Das ist keine allgemeine Erfolgsquote. Protokollabweichungen und Modellverstöße können sich überschneiden. Der Vergleich der insgesamt 6.533 Modellverstöße bei 4.2 mit null bei 4.3 ist durch die 17.646 Expertenfälle mit zuvor unbekannten Optionen verzerrt. Deshalb steht der gemeinsame Kartenvergleich an erster Stelle.

Für jeden Fall wurden bis zu 32 weitere Punkte innerhalb der erlaubten Raster unabhängig von der Wahl des Tuners gezogen. Die Gegenprobe umfasste 6.129.552 Alternativen. Als verpasst zählt ein Fall ohne Empfehlung, wenn mindestens eine zulässige Alternative das Modellziel um mehr als 1 % bei Leistung oder 2 % bei den Effizienzzielen verbesserte. Bei 4.3 betraf das 65.104 Fälle, bei 4.2 waren es 39.271. Der strengere Nachtest unter den Bedingungen von 4.3 bestätigte davon **12.357** Möglichkeiten einschließlich 1.246 in der Schlussgruppe. Diese Nachprüfung hat keinen Einfluss auf das ursprüngliche Urteil.

Die simulierte Lastzeit stieg insgesamt um **23,1 %** von durchschnittlich 14,42 auf 17,75 Minuten pro Fall. Der Prüfstand zählte 5.774.328 Aufrufe der Einstellfunktion gegenüber 3.854.523 in 4.2. Diese Zähler sind keine physischen Treiberschreibvorgänge. Der Simulator kennt weder den Aufwand des Treibers noch typische Spiel- oder Desktoplasten.

### Welche Fehler vor der Schlussgruppe korrigiert wurden

- Bei einer Grenze von 123 W lag der simulierte Verbrauch trotz günstiger gerundeter Anzeige bei 123,00865 W. Der Vergleich verwendet ungerundete Werte mit einer zusätzlichen Reserve.
- Die Wärmeprüfung deckte instabile Kombinationen bei erhöhtem GPU-Takt oder Power-Limit sowie gleichzeitig abgesenkter Spannung und höherem Speichertakt auf. Die Suche nimmt nun vor der Abschlussprüfung einen Schritt zurück. Eine Korrektur startet die Pflichtprüfungen erneut.
- Ein positives früheres Ergebnis reichte bei der Übernahme zunächst trotz neuer Sensorwarnungen. Vorprüfung, Einzeltest, manuelle Prüfung, Übernahme und Anmeldung blockieren jetzt bei solchen Warnungen. Die Übernahme bestätigt Bandbreite, Zielvorteil und Rechenleistung erneut.
- Eine gestörte Rückmeldung an die Oberfläche darf die Wiederherstellung nicht unterbrechen. Auch Änderungen einer zuvor unveränderten lesbaren Lüfterkurve werden überwacht.

### Wiederherstellung und Schutz

Alle **20.000** Fälle entsprachen dem vorab definierten Schutzverhalten. Die 50 Fehlertypen kamen je 400 Mal vor. Die Fälle verteilten sich auf 6.700 RDNA-2-, 6.650 RDNA-3- und 6.650 RDNA-4-Karten. Simulierte Treiber, temporäre Dateien und kontrollierte Unterbrechungen übten die produktive Sitzungs-, Journal- und Controllerlogik aus.

| Erwartete Reaktion | Gesamt | Davon Schlussgruppe |
|---|---:|---:|
| Ausgangszustand wiederhergestellt | 8.400 | 840 |
| Unsichere Aktion oder Wiederholung gesperrt | 8.000 | 800 |
| Anmeldung pausiert | 800 | 80 |
| Werksreset als Rückfall | 800 | 80 |
| Sauberer Neustart | 1.600 | 160 |
| Erneute Prüfung nach Treiberwechsel | 400 | 40 |

Ein bestätigter Werksreset kann vorherige Anpassungen entfernen. Bei nicht bestätigter Wiederherstellung bleibt die Sperre wichtig. Eine Wiederherstellung nach realem Geräteverlust oder Stromausfall ist durch diesen Test nicht nachgewiesen.

### Bedienung

**10.000 parametrisierte Abläufe** mit 754.600 Soll-Ist-Vergleichen und 29.914 simulierten Aufträgen verliefen ohne Abweichung. 5.065 Fälle verwendeten den Einsteigermodus und 4.935 den Expertenmodus. Unter Einbezug von Eingaben und Antworten gab es 9.937 unterschiedliche Ereignisfolgen. Ohne alle Parameter blieben 300 unterschiedliche Schrittfolgen. Zu den Prüfungen gehörten ein abgelaufener Übernahmenachweis, eine offene Sicherung, Doppelklicks, wiederholte Abbrüche, ein Treiberfehler und das Laden einer früheren Profilversion.

Der Generator verwendet die produktive Eingabe- und Ablaufsteuerung mit simulierten Antworten. Zusätzlich wurden 780 Geometrieprüfungen der Tk-Ansichten bei 810 × 575 und 100, 125 sowie 150 % in zehn Sprachen durchgeführt. Sie meldeten keine abgeschnittenen Bedienelemente. Die fünf Abbildungen in der [Anleitung](../README.md) zeigen die Simulation. Der Katalog enthält 624 Texte pro Sprache. Die CLI und technische Diagnosen bleiben teilweise in der Originalsprache. Diese Prüfungen belegen weder die Verständlichkeit für Menschen noch freie Bedienbarkeit auf jedem Desktop.

### Wiederholung im Quellpaket

Die folgenden Befehle verwenden lokale Testdaten. Die Referenzdatei befindet sich im entpackten Quellpaket. Für knappe Ressourcen lässt sich die Anzahl der Prozesse verringern. `--holdout` und `--split holdout` reproduzieren bereits ausgewertete Fälle. Für eine neue unabhängige Bewertung sind neue Startwerte nötig.

```text
python -B tools/simulate_fleet43.py --all --split development --jobs 14
python -B tools/simulate_fleet43.py --all --split holdout --jobs 14
python -B tools/simulate_recovery.py --blocks 360 --jobs 4
python -B tools/simulate_recovery.py --holdout --jobs 4
python -B tools/simulate_users.py --partition development
python -B tools/simulate_users.py --partition holdout
```

Die Wiederherstellungsserie lief mit temporären Dateien im Arbeitsspeicher unter Ubuntu in WSL. Die Bedienserie speichert je Fall eine Zeile unter `build/qa43`. Die Ergebnisdateien enthalten Startwerte und Prüfsummen. [Build und Softwaretests](../MAINTENANCE.md) sind getrennt von der Fallzählung.

## Software und Auslieferung

| Prüfung | Beobachtung |
|---|---|
| Windows x64, Python 3.14.4 | 394 erfasst, 386 bestanden, acht übersprungen |
| Ubuntu 24.04 in WSL, Python 3.12.3, Tk/Xvfb | 412 erfasst, 405 bestanden, sieben übersprungen |
| Windows-Prüfskript | Syntax, Ruff, Testlauf mit 432 Demonstrationsfällen, Unit-Tests und PowerShell-Syntax bestanden |
| Lokale Hilfswerkzeuge | 20 Tests mit nachgebildeten Diensten bestanden |
| Windows-Programme | Produkt- und Dateiversion 4.3.0 für App, ADLX-Brücke und Vulkan-Prüfer. 27 Kombinationen mit simulierter Rücknahme bestanden |
| Linux-Prüfer | ELF x86-64, neu kompiliert und bytegleich mit dem vorhandenen Build. Kein Start des Prüfers |

Die plattformspezifischen Tests der jeweils anderen Umgebung und der echte Gerätetest blieben ausgespart. Die ausführbaren Programme wurden lokal gebaut. Betriebssystemfreigaben, Treiberverhalten, Wiederanlauf nach realem Ausfall, Temperaturverhalten realer Karten, Spielleistung, Langzeitstabilität und Bedienung durch echte Anfänger bleiben offen.

## English summary

The offline campaign covered 200,000 paired model inputs, 20,000 recovery incidents and 10,000 simulated user flows. The final 23,000 cases were reserved until development ended. All 10,430 recommendations in the final 20,000 search cases met the model constraints. In the full search campaign, simulated workload time increased by 23.1%. A separate check found 12,357 viable alternatives missed by the search. No real GPU, system integration or usability study was involved. Since then one RX 9070 XT on Windows completed a full search, applied the result and passed the check after a real restart. Other cards, Linux and long-term stability are untested on real hardware.
