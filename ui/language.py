"""Per-window offline language selection and formatting. No Tk or driver imports."""
import locale
import os
import re
import sys
from profiles import atomic, read, state_dir
from .translations import LANGUAGES, PHRASES

__all__ = ["Language", "LANGUAGES"]

_EVENTS = (
    (re.compile(r"Vulkan-Prüfer oder PCI-Bus passt nicht\. Hilfsprogramme neu bauen\. ?(?P<detail>.*)", re.S),
     "Vulkan-Prüfer oder PCI-Bus passt nicht. Hilfsprogramme neu bauen. {detail}"),
    (re.compile(r"(?P<stage>\w+) lieferte keinen gültigen Prüfnachweis\. ?(?P<detail>.*)", re.S),
     "{stage} lieferte keinen gültigen Prüfnachweis. {detail}"),
    (re.compile(r"Unvollständige Prüfabschnitte bei (?P<stage>\w+)\."), "Unvollständige Prüfabschnitte bei {stage}."),
    (re.compile(r"Sicherungsdatei nicht aktualisierbar \((?P<error>.+)\)", re.S),
     "Sicherungsdatei nicht aktualisierbar ({error})"),
    (re.compile(r"Lokaler Prüfbericht konnte nicht gespeichert werden \((?P<error>\w+)\)\."),
     "Lokaler Prüfbericht konnte nicht gespeichert werden ({error})."),
    (re.compile(r"Doppeltes Feld im Profil: (?P<key>.+)", re.S), "Doppeltes Feld im Profil: {key}"),
    (re.compile(r"(?P<key>\w+) ist nicht verfügbar oder außerhalb der Treibergrenzen\."),
     "{key} ist nicht verfügbar oder außerhalb der Treibergrenzen."),
    (re.compile(r"Wiederherstellung fehlgeschlagen \((?P<error>.+)\)\. Werksreset fehlgeschlagen \((?P<reset>.+)\)\. Treiber prüfen!"),
     "Wiederherstellung fehlgeschlagen ({error}). Werksreset fehlgeschlagen ({reset}). Treiber prüfen!"),
    (re.compile(r"Ausgangswerte nicht wiederherstellbar \((?P<error>.+)\)\. Werksreset bestätigt\."),
     "Ausgangswerte nicht wiederherstellbar ({error}). Werksreset bestätigt."),
    (re.compile(r"Sicherung nicht wiederherstellbar \((?P<error>.+)\)\. Bitte Werkseinstellungen prüfen\."),
     "Sicherung nicht wiederherstellbar ({error}). Bitte Werkseinstellungen prüfen."),
    (re.compile(r"(?P<stage>\w+) meldet (?P<count>\d+) Rechenfehler\."), "{stage} meldet {count} Rechenfehler."),
    (re.compile(r"(?P<stage>\w+) abgebrochen\. GPU-Hang, Geräteverlust, PCIe- oder Massenfehler\."),
     "{stage} abgebrochen. GPU-Hang, Geräteverlust, PCIe- oder Massenfehler."),
    (re.compile(r"Prüfe (?P<value>-?\d+) (?P<unit>mV|MHz)"), "Prüfe {value} {unit}"),
    (re.compile(r"VRAM-Test bis zu (?P<size>\d+(?:\.\d+)?) GiB im verfügbaren Speicherbudget\."),
     "VRAM-Test bis zu {size} GiB im verfügbaren Speicherbudget."),
    (re.compile(r"Messlücke bei (?P<stage>\w+)\. Test wird wiederholt\."), "Messlücke bei {stage}. Test wird wiederholt."),
    (re.compile(r"(?P<stage>\w+) wurde zu heiß\. Die Karte kühlt ab, dann wird der Test wiederholt\."),
     "{stage} wurde zu heiß. Die Karte kühlt ab, dann wird der Test wiederholt."),
    (re.compile(r"Hotspot zu heiß\. Weiter mit Power-Limit (?P<value>-?\d+) %"), "Hotspot zu heiß. Weiter mit Power-Limit {value} %"),
    (re.compile(r"Matrixtests bei (?P<value>-?\d+) mV"), "Matrixtests bei {value} mV"),
    (re.compile(r"KI-Testpaket fehlt\. Zusätzliche Reserve (?P<value>\d+) mV"), "KI-Testpaket fehlt. Zusätzliche Reserve {value} mV"),
    (re.compile(r"(?P<count>\d+) Fehler"), "{count} Fehler"),
    (re.compile(r"Erlaubt sind (?P<low>-?\d+) bis (?P<high>-?\d+) (?P<unit>MHz|mV|%) in Schritten von (?P<step>\d+) (?P=unit)\."),
     "Erlaubt sind {low} bis {high} {unit} in Schritten von {step} {unit}."),
    (re.compile(r"Bitte diese Programme vor dem Test schließen: (?P<apps>.+)"), "Bitte diese Programme vor dem Test schließen: {apps}"),
    (re.compile(r"Mögliche Hintergrundlast: (?P<apps>.+)"), "Mögliche Hintergrundlast: {apps}"),
)

# Keep discovery local to an existing Tk interpreter. A headless test, the
# Vulkan worker and the CLI must not initialize a display or launch fc-match.
_FONTS = {
    "ja": ("Yu Gothic UI", "Noto Sans CJK JP", "Noto Sans JP", "IPAPGothic", "IPAGothic", "Meiryo UI", "MS UI Gothic"),
    "zh": ("Microsoft YaHei UI", "Noto Sans CJK SC", "Noto Sans SC", "WenQuanYi Zen Hei", "SimHei"),
    "hi": ("Nirmala UI", "Noto Sans Devanagari", "Mangal", "FreeSans"),
    "ar": ("Segoe UI", "Noto Sans Arabic", "Noto Naskh Arabic", "DejaVu Sans", "Arial"),
}


def _default():
    try:
        if sys.platform == "win32":
            import ctypes
            name = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "")
        else:
            name = locale.getlocale()[0] or os.environ.get("LANG", "")
        code = name[:2].lower()
        return code if code in LANGUAGES else "en"
    except (OSError, ValueError, AttributeError):
        return "en"


class Language:
    def __init__(self, persist=True, *, code=None):
        self.path = state_dir() / "language.json" if persist else None
        if code is None and self.path:
            try:
                code = read(self.path, maximum=1024).get("language")
            except (OSError, ValueError, RecursionError):
                pass
        self._select(code if isinstance(code, str) and code in LANGUAGES else _default())

    def _select(self, code):
        if code not in LANGUAGES:
            raise ValueError("Unsupported language.")
        self.code = code
        self.index = tuple(LANGUAGES).index(code)
        self.rtl = code == "ar"
        self.font_family = _FONTS[code][0 if sys.platform == "win32" else 1] if code in _FONTS else None

    def font_for(self, root):
        if self.code not in _FONTS:
            return None
        available = {name.casefold(): name for name in root.tk.splitlist(root.tk.call("font", "families"))}
        for choice in (*_FONTS[self.code], "Unifont"):
            if choice.casefold() in available:
                return available[choice.casefold()]
        return None

    def set_code(self, code):
        """Switch immediately. A read-only filesystem must never block use of the UI."""
        self._select(code)
        if self.path:
            try:
                atomic(self.path, {"language": code})
            except OSError:
                return False
        return True

    def tr(self, text, /, **values):
        """Resolve the German UI phrase before interpolating caller-owned data."""
        row = PHRASES.get(text)
        if row or values:
            phrase = row[self.index] if row else text
            return phrase.format_map(values) if values else phrase
        if self.code == "de" or not text:
            return text
        # Worker events are already formatted. Translate only known full phrases
        # and validated numeric fragments, never interpolate paths or driver text.
        for pattern, key in _EVENTS:
            if match := pattern.fullmatch(text):
                return PHRASES[key][self.index].format_map(match.groupdict()).rstrip()
        if " · " in text:
            return " · ".join(self.tr(part) for part in text.split(" · "))
        if match := re.fullmatch(r"(Spannung|Maximaltakt|VRAM|Power-Limit) gesperrt\. ADLX liefert kein passendes Modell, Raster oder Readback\.", text):
            return self.tr("{control} gesperrt. ADLX liefert kein passendes Modell, Raster oder Readback.",
                           control=self.tr(match[1]))
        if match := re.fullmatch(r"(Power-Limit|GPU-Takt) ([+-]?\d+ (?:%|MHz))", text):
            return self.tr(match[1]) + " " + match[2]
        return text
