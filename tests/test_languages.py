"""The offline catalogue and per-session language work without a window or drivers."""
from collections import Counter
import ast
import os
from pathlib import Path
from string import Formatter
import tempfile
import unittest
from unittest.mock import Mock, patch

from ui.language import LANGUAGES, Language
from ui.translations import PHRASES, table


class Languages(unittest.TestCase):
    def test_ten_languages_have_matching_fields(self):
        self.assertEqual(tuple(LANGUAGES), ("de", "en", "fr", "es", "pt", "uk", "hi", "ja", "zh", "ar"))
        parser = Formatter()

        def fields(text):
            return Counter((name, spec, conv) for _, name, spec, conv in parser.parse(text) if name is not None)

        for source, row in PHRASES.items():
            self.assertEqual(source, row[0])
            self.assertEqual(len(row), len(LANGUAGES))
            for translation in row:
                self.assertEqual(translation, translation.strip(), source)
                self.assertEqual(fields(translation), fields(source), (source, translation))

    def test_missing_or_duplicate_cells_fail(self):
        with self.assertRaises(ValueError):
            table("partial|row")
        duplicate = "x|" * 9 + "x"
        with self.assertRaises(ValueError):
            table(duplicate, duplicate)

    def test_worker_message_and_untrusted_text(self):
        language = Language(False, code="en")
        self.assertEqual(language.tr("Spannung · Prüfe -58 mV"), "Voltage · Testing -58 mV")
        self.assertEqual(language.tr("vram · 0 Fehler"), "vram · Errors: 0")
        self.assertEqual(language.tr("Spannungsversatz · Erlaubt sind -200 bis 0 mV in Schritten von 1 mV."),
                         "Voltage offset · Use -200 to 0 mV in steps of 1 mV.")
        name = "test {model}{unknown}"
        self.assertIn(name, language.tr("Profil „{name}“ ersetzen?", name=name))
        self.assertEqual(language.tr(name), name)
        self.assertIn(name, language.tr("Bitte diese Programme vor dem Test schließen: " + name))
        self.assertIn("Factory reset failed (ADLX 18)", language.tr(
            "Wiederherstellung fehlgeschlagen (Polkit · test). Werksreset fehlgeschlagen (ADLX 18). Treiber prüfen!"))
        self.assertEqual(language.tr("suite meldet 31 Rechenfehler."), "suite reported 31 calculation errors.")
        self.assertEqual(language.tr("Polkit · Zugriff verweigert"), "Polkit · Access denied")
        self.assertEqual(language.tr("Maximaltakt gesperrt. ADLX liefert kein passendes Modell, Raster oder Readback."),
                         "Maximum clock locked. ADLX cannot confirm the model, step size or current value.")

    def test_static_ui_translations(self):
        files = ("dashboard", "guide", "options", "library", "installer", "curve", "telemetry",
                 "fields", "insights", "lab", "history", "analysis", "stability", "workflow")
        for module in files:
            source = Path(__file__).resolve().parents[1] / "ui" / (module + ".py")
            tree = ast.parse(source.read_text(encoding="utf-8-sig"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not node.args:
                    continue
                func = node.func
                if getattr(func, "attr", getattr(func, "id", None)) != "tr":
                    continue
                arg = node.args[0]
                if isinstance(arg, ast.Constant) and type(arg.value) is str and arg.value != "Sweet Spot":
                    self.assertTrue(arg.value in PHRASES, (module, node.lineno, arg.value))

    def test_local_html_report_in_every_language(self):
        from html import escape
        from backends.mock import Backend
        from profiles.report import render
        run = dict(action="search", time=1_800_000_000, comparison={}, samples=[],
                   analysis=dict(verdict="preview", reason="Vorprüfung abgeschlossen. Einstellungen unverändert."))
        with patch("ui.language.state_dir", side_effect=AssertionError):
            for code in LANGUAGES:
                lang = Language(False, code=code)
                page = render(run, Backend().describe(), True, code, lambda: None)
                self.assertIn(f'lang="{code}"', page)
                self.assertIn('dir="rtl"' if code == "ar" else 'dir="ltr"', page)
                for phrase in ("Treiber", "Simulation", "Prüfdetails", "Vorprüfung", run["analysis"]["reason"]):
                    self.assertIn(escape(PHRASES[phrase][lang.index]), page)

    def test_analysis_history_and_progress(self):
        labels = ("Einzeltest", "In den Infobereich", "Profile vergleichen", "Verlauf & Vergleich",
                  "Lädt die letzten Messwerte und die gespeicherten Profile der ausgewählten Grafikkarte.",
                  "Übernahme empfohlen", "Speicherbandbreite", "Letztes stabiles Profil laden",
                  "Ein Einzeltest belegt keine dauerhafte Stabilität.", "Temperaturgrenze", "Speicherfehler",
                  "Nur getestete Rasterpunkte. Diese Grenzen sind keine Empfehlung für den Alltag.")
        for code in LANGUAGES:
            language = Language(False, code=code)
            for label in labels:
                self.assertEqual(language.tr(label), PHRASES[label][language.index])
            self.assertIn("6.25", language.tr("VRAM-Test bis zu 6.25 GiB im verfügbaren Speicherbudget."))
            self.assertIn("-10 MHz", language.tr("GPU-Takt -10 MHz"))
            self.assertEqual(language.tr("Power-Limit {model}"), "Power-Limit {model}")
            self.assertIn("1.5", language.tr(
                "365 Tage mit jeweils {hours} Stunden bei gleicher GPU-Last und gleichbleibendem Strompreis.", hours="1.5"))
        language = Language(False, code="en")
        self.assertEqual(language.tr("GPU-Takt -10 MHz"), "GPU clock -10 MHz")
        self.assertEqual(language.tr("VRAM-Test bis zu 6.25 GiB im verfügbaren Speicherbudget."),
                         "VRAM test up to 6.25 GiB within available memory.")

    def test_sensor_loss_and_shutdown_are_distinct(self):
        labels = ("Hotspot-Sensor nicht verfügbar.", "Hotspot hat die Abschaltgrenze erreicht.",
                  "Speichertemperatursensor nicht verfügbar.", "Speichertemperatur hat die Abschaltgrenze erreicht.",
                  "Ungültiges Verlaufsverzeichnis.", "Fehlerhistorie beschädigt. Bitte lokale Sicherung prüfen.",
                  "Der Abstand zur Leistungsgrenze ist zu klein. Bisherige Einstellungen beibehalten.")
        for code in LANGUAGES:
            language = Language(False, code=code)
            results = [language.tr(label) for label in labels]
            self.assertEqual(len(set(results)), len(labels), code)
            if code != "de":
                self.assertTrue(set(results).isdisjoint(labels), code)

    def test_probe_and_history_diagnostics_keep_details_verbatim(self):
        detail = "Vulkan · {unknown}\nsource/file"
        messages = (("Vulkan-Prüfer oder PCI-Bus passt nicht. Hilfsprogramme neu bauen. " + detail, detail),
                    ("suite lieferte keinen gültigen Prüfnachweis. " + detail, detail),
                    ("Unvollständige Prüfabschnitte bei suite.", "suite"),
                    ("Sicherungsdatei nicht aktualisierbar (" + detail + ")", detail),
                    ("Lokaler Prüfbericht konnte nicht gespeichert werden (FileExistsError).", "FileExistsError"),
                    ("Doppeltes Feld im Profil: " + detail, detail),
                    ("vram ist nicht verfügbar oder außerhalb der Treibergrenzen.", "vram"))
        for code in LANGUAGES:
            language = Language(False, code=code)
            for message, token in messages:
                translated = language.tr(message)
                self.assertIn(token, translated, code)
                if code != "de":
                    self.assertNotEqual(message, translated, code)
        language = Language(False, code="en")
        self.assertEqual(language.tr("suite lieferte keinen gültigen Prüfnachweis."),
                         "suite returned no valid test evidence.")

    def test_installed_font_fallback(self):
        root = Mock()
        root.tk.splitlist.return_value = ("IPAGothic", "FreeSans", "DejaVu Sans", "WenQuanYi Zen Hei")
        for code, font in (("ja", "IPAGothic"), ("hi", "FreeSans"), ("ar", "DejaVu Sans"),
                           ("zh", "WenQuanYi Zen Hei"), ("en", None)):
            self.assertEqual(Language(False, code=code).font_for(root), font)

    def test_mock_never_reads_or_writes_preferences(self):
        with patch("ui.language.state_dir", side_effect=AssertionError):
            first = Language(False, code="ar")
            second = Language(False, code="fr")
            self.assertTrue(first.rtl)
            self.assertTrue(first.font_family)
            self.assertEqual(first.tr("Bereit"), "جاهز")
            for code in LANGUAGES:
                first.set_code(code)
                self.assertEqual(first.tr("PCI-Bus {bus}", bus=47), PHRASES["PCI-Bus {bus}"][first.index].format(bus=47))
                self.assertEqual(first.tr("RX 7900 XT {id}"), "RX 7900 XT {id}")
            self.assertEqual(second.code, "fr")
            self.assertEqual(second.tr("Bereit"), "Prêt")
            with self.assertRaises(ValueError):
                second.set_code("../unknown")

    def test_persistence_fallback_and_read_only(self):
        with tempfile.TemporaryDirectory() as folder, patch("ui.language.state_dir", return_value=Path(folder)), patch("ui.language._default", return_value="de"):
            current = Language()
            self.assertEqual(current.code, "de")
            self.assertTrue(current.set_code("uk"))
            self.assertEqual(Language().code, "uk")
            self.assertEqual(os.listdir(folder), ["language.json"])
            current.path.write_text("invalid", encoding="utf-8")
            self.assertEqual(Language().code, "de")
            with patch("ui.language.atomic", side_effect=PermissionError()):
                self.assertFalse(current.set_code("zh"))
            self.assertEqual(current.tr("Fehler"), "错误")
