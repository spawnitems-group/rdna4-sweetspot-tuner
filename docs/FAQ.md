# Häufige Fragen zu SweetSpot 4

## Muss ich etwas einstellen?

Für den ersten Lauf genügen **Ausgewogen** und **Standard**. Die App erkennt verfügbare Bereiche und prüft auf störende Programme. Sie beendet keine fremden Prozesse. Schließe Spiele und andere Tuner vor dem Test. Bei bereits angepassten Werten vergleicht die App das Ergebnis mit dem angetroffenen Zustand.

## Was passiert bei „Nur Vorprüfung“?

Hier laufen drei kurze Tests mit den aktuellen Einstellungen. Es gibt keinen Profilvorschlag. Die Standardsuche prüft zusätzlich neue Werte, vergleicht sie mehrfach mit dem bisherigen Zustand und nimmt die Änderungen anschließend zurück. **Erweitert** plant längere Abschlussprüfungen und mehr Vergleichsmessungen ein.

## Warum kann ich mich auf „Leise“ oder ein Wattziel nicht in jedem Spiel verlassen?

Die App misst die Leistungsaufnahme unter ihrer eigenen Rechenlast. Sie vergleicht zusätzlich Hotspot und Lüfterdrehzahl, sofern deine Karte diese Werte meldet. Es gibt kein Mikrofon und keine dB-Messung. Ein Wattziel schützt nicht vor Lastspitzen. Das Prozentziel bezieht sich auf den Durchsatz des Prüfkernels. Ein niedrigerer Prozentwert hebt die Mindestleistung des gewählten Ziels nicht auf.

## Was bedeutet „Ergebnis übernehmen“?

Der Suchlauf stellt zuerst deinen Ausgangszustand wieder her. Innerhalb von 30 Minuten kann die App die unveränderte Empfehlung einmal kurz nachprüfen und aktivieren. Nach einer Änderung von Karte, Treiber oder Ausgangswerten brauchst du einen neuen Test. Über **Expertenmodus → Profile** kannst du ein gespeichertes Profil erneut laden und vollständig prüfen.

## Warum fehlt der Knopf zum Übernehmen?

Die App bietet ihn nur bei einer klaren Verbesserung an. Sind deine bisherigen Werte bereits gut, hast du nichts weiter zu tun. Bei stark schwankenden Messungen schließe andere Programme mit Grafiklast. Fehlen Wattwerte, ist eine Aussage zur Energieeffizienz nicht möglich. Die Ampel kann auch bei einem kleinen gemessenen Vorteil rot bleiben.

## Warum stoppt die Suche bei fehlenden Wattwerten?

Eine Effizienzbewertung benötigt die Leistungsaufnahme. Bei fehlenden Wattwerten kann SweetSpot das bisherige Power-Limit beibehalten, wenn deine Suchgrenzen das zulassen. Liegt der bisherige Wert außerhalb deines Bereichs oder ist nur das Power-Limit ausgewählt, stoppt die Suche. Prüfe, ob dein Treiber Wattwerte liefert.

## Wie realistisch sind die Stromkosten?

Der Rechner multipliziert die Wattdifferenz aus dem Test mit den täglichen Laststunden und 365 Tagen, teilt durch 1.000 und verwendet deinen Preis pro kWh. Zähle nur Stunden mit vergleichbarer GPU-Last. Leerlauf, andere Komponenten und ein veränderter Strompreis können die Rechnung verändern.

## Wie komme ich nach einem Fehler zurück?

Bei offener Sicherung zuerst **Ausgangswerte wiederherstellen** wählen und die Bestätigung abwarten. Unter **Expertenmodus → Verlauf & Vergleich → Fehler** findest du die letzte Meldung und Hinweise. Falls verfügbar, lädt **Letztes stabiles Profil laden** einen früher geprüften Entwurf. Prüfe ihn vor der Aktivierung erneut. Ein Treiberwechsel oder andere Lasten können das Ergebnis verändern.

## Wofür stehen die Grenzen im Verlauf?

Es sind einzelne getestete Werte. An der Grenze kann eine längere Prüfung bereits fehlschlagen. Die automatische Suche hält Abstand dazu. Für Vergleiche werden Messwerte nur bei passenden Einstellungen zugeordnet. Ein Strich bedeutet, dass es keinen passenden Messwert gibt.

## Sind alle Punkte in der Stabilitätskarte sichere Profile?

Nur der ausgewählte Vorschlag durchläuft die ganze Abschlussprüfung. Andere Punkte zeigen einzelne Messungen. Die Pareto-Ansicht hebt Punkte hervor, für die kein anderer Messpunkt bei gleichem oder geringerem Verbrauch mindestens gleich schnell und in einem der beiden Werte besser ist. Eine passende Profilversion lässt sich als Entwurf laden und erneut prüfen. Ein früheres Ergebnis erteilt keine Freigabe.

## Wie gebe ich ein Ergebnis weiter?

Unter **Verlauf & Vergleich** kannst du einen HTML-Bericht zum letzten gespeicherten Lauf erstellen. Er lässt sich offline öffnen. CSV und JSON enthalten mehrere Läufe. Prüfe Geräteangaben und Zeitstempel vor dem Teilen. In der Simulation musst du vor dem Schließen des Fensters exportieren.

## Wie öffne ich das minimierte Fenster?

Klicke auf das Symbol im Infobereich oder auf den Eintrag in der Taskleiste. Unter Linux wird ein lokaler X11-Infobereich mit XEmbed benötigt. Bei reinem Wayland und in der Simulation bleibt die normale Minimierung verfügbar.

## Warum bleibt ein Profil nach einem Neustart inaktiv?

Der Autostart ist zunächst aus. Erst ein aktiviertes Profil lässt sich über **Bei der Anmeldung** freigeben. Die App muss an derselben Stelle bleiben. Schalte den Autostart vor einem Umzug aus. Wähle unter Windows einen kurzen Installationspfad, der das Limit von 260 UTF-16-Zeichen für den vollständigen Anmeldebefehl einhält. Bei unterbrochener Sitzung, fremdem Eintrag, geänderter Karte oder unpassendem Timing bleibt der Start gesperrt. Prüfe zuerst die Wiederherstellung. Deaktiviere anschließend den Eintrag, prüfe die Werte neu und gib das Profil bei Bedarf erneut frei. Die Option **Sicherere Werte ansehen** zeigt einen ungeprüften Entwurf. Ein Autostart aus v3 würde seine alten Werte bei jeder Anmeldung erneut schreiben. Beim Aktivieren schaltet SweetSpot ihn deshalb ab. Windows fragt dafür einmal nach Administratorrechten, Linux über Polkit. Lehnst du ab, ändert sich nichts. Die alte Aufgabe bleibt in der Aufgabenplanung und lässt sich dort wieder einschalten. Unter Linux benötigt jede Änderung weiterhin Polkit. Nach der Anmeldung wartet SweetSpot, bis die übrigen Programme gestartet sind und die Grafikkarte 20 Sekunden ruhig war, höchstens drei Minuten. Scheitert schon die Vorprüfung, bleibt das Profil freigegeben und die nächste Anmeldung versucht es erneut. Scheitert ein Test, wird der Autostart pausiert. Fährst du Windows bei aktivem Profil herunter, zählt das als normales Ende. Beim nächsten Start setzt SweetSpot zuerst deine Ausgangswerte und prüft das Profil danach erneut. Nach einem Absturz oder Stromausfall bleibt der Start gesperrt. Unter Linux beendest du SweetSpot vor dem Abmelden selbst. Eine Anmeldung prüft das Startverhalten auch bei einer bereits warmen Karte. Ein echter Kaltstart ist separat zu testen.

## Was bedeutet „Wiederherstellung offen“?

Die letzte Sitzung konnte den ursprünglichen Zustand nicht bestätigen. Beende andere Tuning-Programme und prüfe Geräte-ID und aktuelle Werte. Wähle **Wiederherstellen** oder führe `python sweetspot.py restore` aus. Bei einer unterbrochenen Wiederherstellung gibt es keinen automatischen Wiederholungsversuch. Prüfe den Treiber. **Werkseinstellungen** bzw. `reset` setzt die Karte ausdrücklich auf Werk zurück und kann vorherige Profile ersetzen. Die Sicherung erst nach überprüftem Ergebnis verwerfen.

## Warum fehlt ein Regler?

Fehlt ein eindeutiger Treiberbereich, ein unterstütztes Modell, ein Rücklesewert oder bei absoluter Spannung der Werkswert, bleibt dieser Regler gesperrt. Die Teilsuche nutzt die übrigen Funktionen. Bei mehreren Karten zuerst `--list` ausführen. Zuordnung per `--gpu` wiederholen. Keine fremden MHz-Werte übernehmen.

## Was tun bei Linux-Rechtefehlern?

Lies `cat /sys/module/amdgpu/parameters/ppfeaturemask` und die Gerätehinweise in `python3 sweetspot.py status`. Die Anwendung berechnet bei fehlendem OverDrive-Bit die vorhandene Maske mit gesetztem Bit 14. Für echte Schreibvorgänge [Dienst, Journal und Polkit prüfen](../backends/linux/README.md). Starte die Oberfläche als normaler Benutzer. Nach einem Verbindungsverlust keine Schreibaktion ungeprüft wiederholen.

## Warum fehlt die Lüfterkurve unter Linux?

Manche Treiber geben die Kurvenpunkte, aber keinen aktiven Regelmodus zurück. Ein expliziter Werksreset kann einen bekannten Ausgangszustand schaffen. Das löscht bestehende Anpassungen. Der Editor bleibt gesperrt, wenn die Schnittstelle oder der sichere Rückweg fehlt. Eigene Lüfterkurven sind unter Linux an die aktuelle Sitzung gebunden und für den Autostart gesperrt.

## Wie übernehme ich v3-Profile?

Importiere die alte JSON-Datei unter **Profile**. Die Migration liest passende Geräte-, Takt- und Timingdaten und ignoriert Autostart- und Reparaturfelder. Unklare Gerätebindungen oder alte Lüfterformate werden abgewiesen. Exportiere unter einem neuen Namen. Die alte Datei und bereits eingerichtete v3-Anmeldeaufgaben bleiben bestehen. Vermeide parallele Steuerung.

## Was besagt ein erfolgreicher Test?

Das Profil bestand die ausgeführten Prüfstufen. Fehlende ECC-Sensoren, ein tatsächlicher Kaltstart sowie andere Spiele, Treiber und Umgebungstemperaturen bleiben eigenständige Risiken. Bandbreitenabweichungen sind ein Indiz und kein eindeutiger Nachweis für interne Fehlerkorrektur.

## Warum verweigert v4 alte Hilfsprogramme?

Die Anwendung verlangt ADLX-HAL 3 und Vulkan-Protokoll 2. Die alten Hilfsprogramme konnten mehrere Messwerte und die Gerätebindung nicht eindeutig bestätigen. Verwende alle Dateien desselben [Builds](../MAINTENANCE.md).
