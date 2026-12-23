"""Portable, script-free local report of a completed session, independent of Tk."""
from datetime import datetime
import html
import json
import math
import os
from pathlib import Path
import tempfile

from ui.language import Language

FIELDS = (("power_w", "Stromverbrauch", "W"), ("gops", "Rechenleistung", "GIter/s"),
          ("hotspot_c", "Hotspot", "°C"), ("fan_rpm", "Lüfter", "U/min"),
          ("gpu_mhz", "GPU-Takt", "MHz"), ("effective_mhz", "Effektiver Takt", "MHz"))
VERDICT = {"improve": "Übernahme empfohlen", "keep": "Bisherige Werte behalten",
           "uncertain": "Kein verlässliches Ergebnis", "preview": "Vorprüfung", "rejected": "Profil verworfen"}
CSS = """
*{box-sizing:border-box}body{margin:0 auto;padding:32px 5%;max-width:1080px;background:#0b0e11;color:#ebf1f3;
font:16px/1.5 system-ui,sans-serif;overflow-wrap:anywhere}header{border-top:5px solid #32e696;padding-top:20px}
header b,small{color:#61eab1}h1{font-size:clamp(22px,4vw,36px);margin:10px 0}h2{font-size:1.1rem}
section,details{background:#12191f;margin:18px 0;padding:16px 22px;border:1px solid #324149;border-radius:10px}
p,caption,figcaption{color:#b6c8cf}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th,td{text-align:end;padding:8px;border-block-end:1px solid #46535a}th:first-child,td:first-child{text-align:start}
.wrap{overflow:auto}.graphs{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,290px),1fr));gap:22px}
figure{margin:0}svg{display:block;width:100%;margin-top:8px;background:#0a1014}pre{white-space:pre-wrap;overflow-wrap:anywhere}
summary{cursor:pointer}code{font-size:.875em}@media print{body,section,details,svg{background:white!important;color:black}
section,figure{break-inside:avoid}header b,small,p,caption,figcaption{color:#25413c}polyline{stroke:#007550}}
"""


def esc(value):
    return html.escape(str(value), quote=True)


def numeric(value):
    return type(value) in (float, int) and math.isfinite(value)


def fmt(value, unit=""):
    return f"{value:.2f} {unit}".rstrip() if numeric(value) else "—"


def series(samples, key, label, unit):
    """Plot observed time only. Break the line across missing values."""
    rows = [(p["time"], p.get(key)) for p in samples if numeric(p.get("time"))]
    valid = [v for _, v in rows if numeric(v)]
    if not valid:
        return ""
    start, end = min(t for t, _ in rows), max(t for t, _ in rows)
    low, high = min(valid), max(valid)
    text = f"{label} · {fmt(low)} – {fmt(high, unit)} · {fmt(end-start, 's')}"
    paths, group = [], []
    for t, val in rows + [(end, None)]:
        if not numeric(val):
            if group:
                paths.append('<polyline points="' + " ".join(group) + '"/>')
                group = []
            continue
        x = 8 + 484 * (t - start) / max(end - start, .001)
        y = 65 if high == low else 118 - 106 * (val-low)/(high-low)
        group.append(f"{x:.2f},{y:.2f}")
    return (f'<figure><figcaption>{text}</figcaption><svg role="img" aria-label="{text}" viewBox="0 0 500 130">'
            f'<g stroke="#32e696" fill="none" stroke-width="2">{"".join(paths)}</g></svg></figure>')


def render(run, device, simulation, language, tick):
    lang = Language(False, code=language)
    def tr(key):
        return esc(lang.tr(key))

    def table(headers, rows):
        title = "".join("<th>" + tr(k) + "</th>" for k in headers)
        lines = "".join("<tr>" + "".join(f"<td>{esc(value)}</td>" for value in row) + "</tr>" for row in rows)
        return f'<div class="wrap"><table><thead><tr>{title}</tr></thead><tbody>{lines}</tbody></table></div>'

    analysis = run["analysis"]
    left, right = (run["comparison"].get(p, {}) for p in ("before", "after"))
    error = run.get("error")
    verdict = "rejected" if error else analysis.get("verdict")
    verdict_text = "Profil verworfen" if error else VERDICT.get(verdict, "Prüfung beendet")
    if run.get("action") in ("apply", "check", "login", "adopt", "single") and not error:
        verdict_text = "Prüfung beendet"
    direction = "rtl" if lang.rtl else "ltr"
    start = datetime.fromtimestamp(run["time"]).astimezone().isoformat(timespec="seconds")
    label = tr("Simulation") if simulation else tr("Messwerte")
    page = [f'<!doctype html><html lang="{esc(lang.code)}" dir="{direction}"><head><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">""",
            f'<title>SweetSpot · {esc(device.name)}</title><style>{CSS}</style></head><body>',
            f'<header><b>SweetSpot {esc(run.get("version",""))} · {label}</b><h1>{esc(device.name)}</h1>',
            f'<p>{esc(start)} · RDNA {device.generation} · {tr("Treiber")} {esc(run.get("driver", "—"))}</p></header>',
            f'<section><h2>{tr(verdict_text)}</h2>']
    if error:
        page.append(f'<p>{esc(run.get("error_code", ""))} · {esc(error)}</p>')
    elif analysis.get("reason") and run.get("action") == "search":
        page.append(f'<p>{tr(analysis["reason"])}</p>')
    page.append(f'<p>{tr("Die Einschätzung gilt für die getesteten Lasten. Sie ist keine Garantie für jede Anwendung.")}</p>')
    if left and right:
        rows = []
        for key, name, unit in FIELDS:
            a, b = left.get(key), right.get(key)
            unit = lang.tr(unit)
            rows.append((lang.tr(name), fmt(a, unit), fmt(b, unit), fmt(b - a if numeric(a) and numeric(b) else None, unit)))
        page.append(table(("Messwert", "Vorher", "Nachher", "Änderung"), rows))
    page.append("</section>")
    graphs = []
    for key, name, unit in (FIELDS[0], FIELDS[2], FIELDS[3], FIELDS[4]):
        tick()
        graphs.append(series(run["samples"], key, tr(name), tr(unit)))
    if any(graphs):
        page.append(f'<section><h2>{tr("Sensoren")}</h2><div class="graphs">{"".join(graphs)}</div></section>')
    candidates = analysis.get("candidates", [])
    if candidates:
        rows = []
        for row in candidates:
            vals, m = row["values"], row["metrics"]
            title = lang.tr("Im Test zuverlässig") if row["validated"] and verdict == "improve" and not error else "—"
            rows.append((title, *(vals.get(k, "—") for k in ("uv", "clock", "vram", "power")),
                         fmt(m.get("gops")), fmt(m.get("power_w"))))
        page.append(f'<section><h2>{tr("Suchverlauf")}</h2>')
        page.append(table(("Stabilität", "mV", "GPU MHz", "VRAM MHz", "PL %", "GIter/s", "W"), rows))
        page.append("</section>")
    tick()
    details = json.dumps(run, ensure_ascii=False, indent=1, allow_nan=False)
    page.append(f'<details><summary>{tr("Prüfdetails")} · JSON</summary><pre dir="ltr">{esc(details)}</pre></details>')
    page.append("</body></html>")
    return "".join(page)


def export_html(archive, filename, device, simulated, tick, language):
    destination = Path(filename)
    if destination.suffix.lower() != ".html" or destination.is_symlink() or ":" in destination.name:
        raise ValueError("Für den Export bitte eine reguläre .html-Datei angeben.")
    doc = next(archive.records(device, tick), None)
    if not doc:
        raise ValueError("Noch keine Messreihen vorhanden.")
    page = render(doc["run"], device, simulated, language, tick)
    with tempfile.NamedTemporaryFile("w", dir=destination.parent, encoding="utf-8", delete=False) as handle:
        temp = Path(handle.name)
        try:
            tick()
            handle.write(page)
            handle.flush()
            os.fsync(handle.fileno())
            handle.close()
            tick()
            os.replace(temp, destination)
        finally:
            handle.close()
            temp.unlink(missing_ok=True)
