# SweetSpot Tuner 4.3.0 · Simulation

> Die Zahlen gelten für die Suche in 4.3.0. In 4.3.1 kamen Matrixtests und eine weitere Pflichtstufe hinzu. Diese Kampagne wurde dafür nicht vollständig wiederholt.

## Deutsch

Unter Windows `Simulation.bat` aus dem entpackten Programmordner öffnen. Unter Linux `./Simulation.sh` aus dem Programmordner verwenden. Die Oberfläche zeigt **Simulation** an. Ohne weitere Auswahl simuliert SweetSpot eine RDNA-4-Karte.

Die simulierten Messwerte helfen beim Kennenlernen der Oberfläche. Sie belegen weder die Stabilität noch die Leistung einer echten Grafikkarte. Ein Strich im Diagramm bedeutet, dass für den Zeitpunkt kein Messwert vorliegt.

Mit der Quellfassung lässt sich die simulierte Generation auch gezielt wählen. `python sweetspot.py --dry-run --rdna 3 status` zeigt den simulierten Status für RDNA 3. Für RDNA 2 oder 4 die Zahl entsprechend ersetzen. `--dry-run` bei jedem Aufruf beibehalten.

## Vergleich der Suche in 4.2.0 und 4.3.0

**4.3 empfahl seltener eine Änderung.** Unter den 104.267 Empfehlungen in 200.000 simulierten Fällen fand die Gegenprüfung keine Fehlfreigabe. Der Preis dafür waren mehr ausgelassene Verbesserungen und 23,1 % mehr simulierte Prüfzeit. Selbst in der getrennten Schlussgruppe blieben 6.514 Fälle ohne Empfehlung, obwohl eine unabhängige Stichprobe eine aussichtsreiche Einstellung fand. Die Modelle erlauben keine Aussage darüber, wie oft das auf echter Hardware vorkommt.

Der [JSON-Bericht](fleet-43.txt) enthält beide Teilberichte und die zusammengefassten Zähler. Die [Gesamtprüfung](VALIDATION.md) und die [Gesamtübersicht](simulation-43.txt) führen zusätzlich 20.000 Fälle zur Wiederherstellung und 10.000 zur Bedienung auf. Diese sind hier nicht mitgezählt. Die [historischen Ergebnisse aus 4.2](simulation-42.txt) stammen aus einer früheren Versuchsreihe. Für den direkten Vergleich liefen beide Suchversionen erneut auf denselben Eingaben.

### Direkt vergleichbar · 100.000 Karten

In der Gruppe `cards` konnten beide Versionen alle angeforderten Optionen verarbeiten. Hier ist der Vergleich am aussagekräftigsten. Beide Versionen wurden nach denselben Kriterien bewertet, einschließlich der strengen Anforderungen für **Leise und effizient**.

| Ergebnis auf denselben Karten | 4.2 | 4.3 |
|---|---:|---:|
| Empfehlungen zur Übernahme | 70.989 | 62.606 |
| Davon Fehlfreigaben | 60 | 0 |
| Empfehlungen ohne Fehlfreigabe und ohne Verfahrensfehler | 70.929 | 62.606 |
| Ausgelassene Verbesserungen laut Stichprobe | 21.144 | 28.774 |
| Simulierte Prüfzeit je Fall im Mittel | 891,1 s | 1.090,3 s |

Von den 60 Fehlfreigaben in 4.2 waren 35 nach vollständiger Erwärmung instabil. In 25 Fällen verschlechterte sich bei **Leise und effizient** mindestens einer der Werte für Leistungsaufnahme, Hotspot oder Lüfter. Bei 61.286 Karten lieferten beide Versionen eine bestätigte Empfehlung, bei 9.643 nur 4.2 und bei 1.320 nur 4.3. Bei 27.751 Karten gelang dies keiner Version. Die 22,4 % längere Prüfzeit in 4.3 ging also mit 8.323 weniger bestätigten Empfehlungen einher.

| Mittlere Verbesserung des Zielwerts bei bestätigten Empfehlungen | 4.2 | 4.3 |
|---|---:|---:|
| Maximale Leistung | 3,85 % | 4,04 % |
| Ausgewogen | 12,10 % | 12,14 % |
| Leise und effizient | 15,82 % | 17,21 % |

Die Mittelwerte beziehen sich je Version auf unterschiedliche Teilmengen. Höhere Werte können sich schon dadurch ergeben, dass 4.3 kleinere Gewinne häufiger verwirft. Die Prozentwerte bezeichnen den jeweiligen Zielwert gegenüber der vorgefundenen Einstellung. Daraus lässt sich kein Bildratengewinn ableiten.

### Alle drei Gruppen

Die Spaltenpaare stehen jeweils für **4.2 → 4.3**. Jeder Fall zählt einmal, selbst wenn er zusätzlich mit einer unverzerrten Kontrollmessung geprüft wurde.

| Gruppe | Fälle | Empfehlungen | Fehlfreigaben | Ausgelassene Verbesserungen |
|---|---:|---:|---:|---:|
| Karten | 100.000 | 70.989 → 62.606 | 60 → 0 | 21.144 → 28.774 |
| Expertenvorgaben | 50.000 | 27.322 → 20.136 | 4.516 → 0 | 8.706 → 12.444 |
| Messstörungen | 50.000 | 37.612 → 21.525 | 1.957 → 0 | 9.421 → 23.886 |
| **Gesamt** | **200.000** | **135.923 → 104.267** | **6.533 → 0** | **39.271 → 65.104** |

**Einschränkung bei Expertenvorgaben.** In 17.646 Fällen fehlte 4.2 mindestens eine angeforderte Option, etwa ein Wattziel, eine höhere Mindestleistung, eine erweiterte Prüfung oder zusätzliche Laststufen. Der Vergleich übergab 4.2 nur die unterstützten Felder, bewertete die Empfehlungen aber nach allen Vorgaben des jeweiligen Falls. 3.189 Empfehlungen überschritten das Wattziel und 1.342 verfehlten die Mindestleistung. Gründe können sich überschneiden. Der Gesamtunterschied lässt sich daher nur zum Teil der verbesserten Suche zuschreiben.

| Entscheidung oder Aufwand | 4.2 | 4.3 |
|---|---:|---:|
| Bestätigte Empfehlungen | 125.084 | 104.267 |
| Aktuellen Stand behalten (`keep`) | 14.402 | 21.110 |
| Ergebnis unsicher (`uncertain`) | 44.903 | 69.482 |
| Stabilitätsprüfung gescheitert (`unstable`) | 2.487 | 2.857 |
| Erforderliche Messung fehlt (`unavailable`) | 2.285 | 2.284 |
| Fälle mit Verfahrensfehlern | 5.115 | 0 |
| Lastmessungen | 8.656.379 | 12.872.331 |
| Simulierte Schreibversuche | 3.854.523 | 5.774.328 |
| Messungen mit simulierten Rechenfehlern | 391.932 | 405.015 |
| Wiederholungen laut Suchkern | 73.108 | 62.097 |
| Simulierte Lastzeit der Hauptläufe | 173.046.338 s | 212.972.144 s |

Nur `improve` erlaubt eine Übernahme. Ein Rechenfehler während der Grenzsuche kann einen Kandidaten rechtzeitig ausschließen. Er ist für sich genommen keine Fehlfreigabe. Die gesondert gezählten Verfahrensfehler unter 4.2 betreffen 4.890 übergangene Qualitätshinweise und 225 fehlende Wattmessungen. Sie können mit Fehlfreigaben zusammenfallen. Eine bestätigte Empfehlung muss beide Prüfungen bestehen.

### Messstörungen und Startverzerrung

Bei jeweils 2.942 Fällen wurden die ersten beiden ALU-Messungen gezielt verschoben. Eine Kontrollmessung ohne diese Verschiebung behielt dieselben Zufallswerte bei. „Geändert“ zählt jede andere Entscheidung gegenüber der Kontrolle, auch einen Wechsel zwischen zwei Ablehnungsgründen.

| Verzerrung am Start | Entscheidung geändert 4.2 → 4.3 | Fehlfreigaben 4.2 → 4.3 | Fehlfreigaben ohne Verzerrung 4.2 → 4.3 |
|---|---:|---:|---:|
| Leistungsaufnahme +3 % | 264 → 3 | 48 → 0 | 3 → 0 |
| Durchsatz −1 % | 321 → 5 | 99 → 0 | 0 → 0 |
| Beide zusammen | 501 → 9 | 182 → 0 | 1 → 0 |

4.3 reagierte in 17 dieser 8.826 Vergleiche weiterhin mit einer anderen Entscheidung. Weitere Messfälle enthielten unter anderem Ausreißer, Drift, grobe Messschritte, verspätete oder eingefrorene Werte, fehlende Sensoren und Hintergrundlast. Die Suchkerne sahen Messwerte und gegebenenfalls die Hinweise `invalid_sensor` oder `background_load`. Die simulierte Ursache blieb ihnen verborgen.

### Prüfmethode und Grenzen

Die drei Lastmodelle verwenden eigene Rechenwege für RDNA 2, 3 und 4. Sie bilden unterschiedliche Zusammenhänge ab. Die Auswahl der Chips, Lasten und Störungen wurde für diese Prüfung konstruiert. Häufigkeiten entsprechen keiner erhobenen Verteilung verkaufter Karten.

| Modell | Schwerpunkt | Fälle | Fehlfreigaben 4.2 → 4.3 |
|---|---|---:|---:|
| `electrothermal` | Spannung, Verbrauch und Erwärmung über die Zeit | 66.670 | 1.995 → 0 |
| `coupled` | Wechselwirkungen von GPU und Speicher, Taktstufen und abrupte Timingwechsel | 66.667 | 2.228 → 0 |
| `transient` | Lastsprünge, unterschiedliche Grafik- und Rechenlasten, späte Fehler | 66.663 | 2.310 → 0 |

Beide Suchkerne starteten für jeden Vergleich mit identischer Karte, Einstellung, Wärme und reproduzierbarer Messfolge. Abweichende Prüfabläufe können dazu führen, dass dieselbe Störung zu unterschiedlichen Zeitpunkten auf andere Einstellungen trifft. Die Lastmodelle teilen die Erzeugung der Karten und die Auswertung. Ein gemeinsamer Modellfehler kann daher beide Versionen gleich betreffen.

**Gegenprüfung.** Ein eigener Prüfer berechnete für jeden Vorschlag die vollständig erwärmte Modellantwort ohne Messfehler für ALU, Speicher und kombinierte Last. Als Referenz dienen die bekannten Standardwerte für ausgewählte Regler, sonst die vorgefundenen Werte. Der Mindestdurchsatz richtet sich nach dem höheren Durchsatz von Ausgangslage und Referenz. Eine höhere Nutzervorgabe hat Vorrang. Mit Durchsatz R und Leistungsaufnahme P gelten folgende Regeln.

| Ziel | Mindestdurchsatz | Zu verbessernder Zielwert |
|---|---:|---|
| Maximale Leistung | 99 % | R |
| Ausgewogen | 97 % | R² / P |
| Leise und effizient | 95 % | R / P, ohne Anstieg von Watt, Hotspot oder Lüfterdrehzahl gegenüber dem Ausgangszustand |

Eine Empfehlung zählt als Fehlfreigabe, sobald der Zielwert nicht steigt, eine Zielgrenze verletzt wird oder das warme Modell Instabilität zeigt. Das gilt auch bei mehr als 1 % Speicherbandbreitenverlust oder einem Rückgang des Verhältnisses von wirksamem zu gemeldetem Takt um mehr als sechs Prozentpunkte gegenüber der Referenz. Das Wattziel gilt für die ALU-Messung. Kurze Leistungsspitzen sind damit nicht begrenzt.

**Ablauf.** Der Prüfer überwacht unter anderem Treiberschritte, Nutzergrenzen, abgewählte Regler und gesperrte Einstellungen. In 4.3 muss die Suche die Ausgangslage A und den Vorschlag B wiederholt vergleichen. Liegt A außerhalb der Nutzergrenzen, erfolgt der Vergleich mit A vor dem ersten Schreiben. So muss die Suche A nicht erneut anlegen.

Für eine Freigabe müssen auf der letzten Einstellung zwei oder fünf Speicherprüfungen zu je 12 s und gegebenenfalls die zusätzliche Expertenfolge vorliegen. Es folgen sieben Stufen mit Grundzeiten von 120 s kombinierter Last, zweimal 60 s Speicherlast, 25 s wechselnder Last und je 20 s Grafikspitzen, Leerlaufwechsel und Boost. Die gewählten Sicherheits- und Dauereinstellungen können diese Zeiten verlängern. Zwei oder fünf ALU-Messungen zu je 8 s schließen die Prüfung ab. Eine Änderung der Werte oder ein Rechenfehler unterbricht die Folge.

### Welche Chancen blieben ungenutzt?

Vor jedem Paar wählte ein unabhängiger Algorithmus bis zu 32 verschiedene Einstellungen aus dem zulässigen Raster. Er berücksichtigte einzelne Regler und Zufallskombinationen sowie Spannungs- und Speicherreserven. Beide Versionen erhielten dieselbe Vergleichsmenge zur Bewertung. Die Suche selbst kannte diese Punkte nicht. Von 6.129.552 geprüften Alternativen verbesserten 1.698.852 den Zielwert und erfüllten die Modellvorgaben. In 166.870 Fällen überschritt mindestens eine Alternative die vorab festgelegte Schwelle von 1 % für **Maximale Leistung** bzw. 2 % für die anderen Ziele.

Blieb trotz eines solchen Treffers eine Empfehlung aus, zählt der Fall als ausgelassene Verbesserung. Das Verfahren kann Chancen außerhalb der Stichprobe übersehen. Es sagt auch nichts darüber aus, ob ein empfohlener Wert optimal war. Ein fehlerfreies Modell kann eine Chance erkennen, die aus den gestörten Messungen allein nicht belegbar ist.

Für 4.3 prüfte eine getrennte Diagnose, ob sich die beste gefundene Alternative mit den vorliegenden Messhinweisen und unveränderten Sicherheitsregeln noch bestätigen ließ. Sie behielt Sperren und Reserven bei, setzte nach Abbrüchen nicht fort und verlangte die reguläre Abschlussprüfung. Bei **12.357 der 65.104 ausgelassenen Chancen (19,0 %)** gelang das, darunter 7.873 Karten, 1.970 Expertenfälle und 2.514 Messfälle. Allein 24.528 Fälle scheiterten an der Datenqualität und 6.314 an fehlenden Wattwerten. Die übrigen Gründe stehen unter `retest` im Bericht.

Die Diagnose kannte den besten Stichprobenwert bereits. Sie zeigt, wo eine breitere Kandidatensuche helfen könnte. Sie belegt keine entsprechende Erfolgsquote im normalen Betrieb. Ihre 11.717.240 zusätzlichen simulierten Lastsekunden sowie die Kontrollmessungen sind aus den Hauptlaufzeiten herausgerechnet. Die ursprünglichen Entscheidungen blieben unverändert.

### Aufteilung und Reproduktion

Die letzten 10 % jeder Gruppe blieben bis zum Abschluss der Entwicklung reserviert. Beide Durchläufe verwendeten denselben eingefrorenen Such- und Modellcode. Die Schlussgruppe wurde danach weder zur Anpassung noch für einen weiteren Durchlauf verwendet. Die Tabelle gibt einschließlich der Randwerte die Indizes und jeweils den Zufallsstartwert an.

| Gruppe | Entwicklung · Index / Seed | Schlussprüfung · Index / Seed |
|---|---|---|
| `cards` | 0–89.999 / 431029 | 90.000–99.999 / 9431029 |
| `expert` | 0–44.999 / 432071 | 45.000–49.999 / 9432071 |
| `measurement` | 0–44.999 / 433013 | 45.000–49.999 / 9433013 |

| Teilmenge | Fälle | Empfehlungen 4.2 → 4.3 | Fehlfreigaben 4.2 → 4.3 | Ausgelassen 4.2 → 4.3 | Davon in 4.3 nachträglich bestätigt |
|---|---:|---:|---:|---:|---:|
| Entwicklung | 180.000 | 122.320 → 93.837 | 5.867 → 0 | 35.356 → 58.590 | 11.111 |
| Schlussprüfung | 20.000 | 13.603 → 10.430 | 666 → 0 | 3.915 → 6.514 | 1.246 |

Die folgenden Befehle laufen offline aus dem Stammordner der entpackten Quellfassung. Die ersten beiden prüfen das Werkzeug und zeigen den Entwicklungsfall `43-cards-017803`. Die letzten beiden reproduzieren die vollständigen Serien. Unter Linux gegebenenfalls `python3` verwenden.

```text
python -B -m unittest discover -s tests -p "test_fleet*.py"
python -B tools/simulate_fleet43.py --group cards --start 17803 --count 1
python -B tools/simulate_fleet43.py --all --split development --jobs 14
python -B tools/simulate_fleet43.py --all --split holdout --jobs 14
```

Der Lauf unter Windows mit Python 3.14.4 und 14 Prozessen dauerte zusammen 212,754 s einschließlich Kontrollmessungen, Wiederholungen und Prozessverwaltung. Das ist die Rechenzeit für die Simulation auf diesem Rechner. Die simulierten Lastzeiten stehen separat im Bericht. Die Werkzeuge schreiben JSON auf die Standardausgabe und Fortschritt auf die Fehlerausgabe. Ein Befund in 4.3 oder ein Verfahrensfehler der Diagnose führt zum Rückgabewert 1.

Der Vergleich lädt den archivierten 4.2.0-Suchcode aus `tools/baselines/SweetSpot-v4.2.0-source.zip`. Eine Kopie unter `dist` hat Vorrang, falls vorhanden. Vor dem Laden prüft das Werkzeug SHA-256. Der Bericht hält außerdem die gemeinsame Prüfsumme der beteiligten Quelltexte fest.

| Gegenstand | SHA-256 |
|---|---|
| Quellarchiv 4.2.0 | `176418a311886dccd206244acc567019da79df0fc4ee42d7bb39432458d25681` |
| Such-, Modell- und Prüfcode | `256eebcdb27c4aeaeb049c71c4a11b215c1bb544ecff2b03dd72614d901a7d11` |

Im [JSON-Bericht](fleet-43.txt) entsprechen `old` und `new` den Versionen 4.2 und 4.3. Die Zähler unter `development.results` und `holdout.results` ergeben über sechs Gruppen die Gesamtsummen. Fehlende Zähler bedeuten null. Für Mittelwerte sind die Fallzahlen der jeweiligen Teilmenge maßgeblich. Jeder Teilbericht enthält Grenzen, Beispiele und einen `digest` der geordneten Falldaten ohne reale Laufzeiten. Drei vorab festgelegte Wiederholungen pro Seed lieferten im ursprünglichen Lauf identische Ergebnisse. Diese 18 Kontrollen erhöhen die Fallzahl nicht.

## English

On Windows, open `Simulation.bat` in the extracted application folder. On Linux, run `./Simulation.sh` from that folder. Look for **Simulation** in the window. The default simulated GPU is RDNA 4. A dash indicates a missing reading. From source, run `python sweetspot.py --dry-run --rdna 3 status` for RDNA 3. Substitute 2 or 4 for another generation. Keep `--dry-run` in every simulation command.

The [paired report](fleet-43.txt) covers 200,000 synthetic inputs, each counted once across both versions. The final 20,000 used separate seeds after the code was frozen. On the 100,000 cards with fully shared options, 4.2 made 70,989 recommendations with 60 false positives. 4.3 made 62,606 with none observed. Simulated test time rose by 22.4% on these cards. Across all groups, 4.3 missed 65,104 opportunities found by a bounded independent sample. A diagnostic given the best sampled candidate confirmed 12,357 under the existing safeguards. This extra information was unavailable to the regular search. In 17,646 expert cases, 4.2 lacked at least one requested option.

The commands above reproduce the two series from source. Compare the per-seed digests, excluding wall time. These models cannot establish stability, safety or performance on real GPUs. See [validation](VALIDATION.md) and the [overall report](simulation-43.txt) for the separate recovery and interface tests.
