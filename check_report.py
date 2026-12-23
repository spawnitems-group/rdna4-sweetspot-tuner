"""v3.5.33: stability report - a plain-text record of a stability check (Windows app + Linux --check).

Written next to the program as stability_reports/stability_<date>_<time>.txt after every check: verdict in one line,
the values that were checked, then every test with runs, errors, hottest hotspot, highest clock and power. Good to keep
after a driver update, to compare summer and winter, or to attach to an RMA / bug report. It contains no user name,
host name or folder path."""
import os
import time

VERDICT = {True: "STABLE", False: "NOT STABLE", None: "NOT FINISHED"}
MODE = {"stock": "factory settings", "tuned": "tuned values", "custom": "own values"}


def build_report(result, tests=None, gpu="", driver="", app_version="", when=None):
    """result = the check's result_plain dict ({"mode", "ok", "why", "minutes", "rounds", "hot_max", "uv", "vram", "power"}),
    tests = SmartEngine.check_tests ({name: {"runs", "passed", "errors", "hot_max", "clk_max", "pwr_max", "gbps_min",
    "gbps_max", "seconds", "last"}}). Returns the report text."""
    r = result or {}
    tests = tests or {}
    when = when or time.strftime("%Y-%m-%d %H:%M")
    ok = r.get("ok")
    lines = [f"RDNA 4 Sweet-Spot Tuner {app_version} - stability report".strip(), "=" * 72,
             f"Result    : {VERDICT.get(ok, 'NOT FINISHED')}" + (f" - {r['why']}" if r.get("why") else ""),
             f"Date      : {when}",
             f"GPU       : {gpu or '?'}" + (f" | AMD driver {driver}" if driver else ""),
             f"Checked   : {MODE.get(r.get('mode'), r.get('mode') or '?')} | voltage {int(r.get('uv') or 0):+d} mV | memory "
             f"{str(r['vram']) + ' MHz' if r.get('vram') else 'factory'} | power limit {int(r.get('power') or 0):+d} %",
             f"Budget    : {r.get('minutes', '?')} min, {r.get('rounds', 0)} rounds of every load pattern"
             + (f", hotspot up to {r['hot_max']} °C" if r.get("hot_max") else ""),
             ""]
    if "coverage" in r:
        lines.extend([f"Required stages completed: {r['coverage']}/7. Optional AI: {r.get('ai', 'not run')}",
                      f"Clock cap requested: {r.get('cap')}. Settings above are targets, not sensor readings.",
                      f"Commands acknowledged: {r.get('writes', 'unknown')}",
                      "Readback (start/end): " + " / ".join(r.get("readbacks") or ["unavailable"]), ""])
    if "restore" in r:
        lines.extend([f"Profile restoration: {r['restore']}", ""])
    if tests:
        w = max(len(n) for n in tests)
        lines.append(f"{'Test':<{w}}  {'runs':>4}  {'clean':>5}  {'errors':>6}  {'hotspot':>7}  {'clock':>9}  {'power':>6}  memory")
        lines.append("-" * (w + 60))
        for name, t in tests.items():
            mem = (f"{t['gbps_min']:.0f}-{t['gbps_max']:.0f} GB/s" if t.get("gbps_max") else "")
            lines.append(f"{name:<{w}}  {t.get('runs', 0):>4}  {t.get('passed', 0):>5}  {t.get('errors', 0):>6}  "
                         f"{(str(t.get('hot_max')) + ' °C') if t.get('hot_max') else '-':>7}  "
                         f"{(str(t.get('clk_max')) + ' MHz') if t.get('clk_max') else '-':>9}  "
                         f"{(str(t.get('pwr_max')) + ' W') if t.get('pwr_max') else '-':>6}  {mem}")
            if "min_seconds" in t:
                lines.append(f"  {t['seconds']:.1f} s total | minimum {t['min_seconds']} s per full stage | "
                             f"{t['checks']} checks | last result {t['last']}")
        bad = [(n, t) for n, t in tests.items() if t.get("errors") or t.get("passed", 0) < t.get("runs", 0)]
        for n, t in bad:
            lines.append(f"  -> {n}: {t.get('last', '')}")
        lines.append("")
    lines.append({True: "All required stages completed without a wrong result.",
                  False: "Wrong results mean the card computed something incorrectly - games or AI apps can crash or show errors "
                         "with these values.",
                  None: "The check did not finish, so it says nothing about stability yet."}[ok])
    tip = {("stock", False): "Errors at factory settings are not caused by tuning: close other tuning tools, reset Adrenalin, "
                             "check the driver. If it stays, it is a case for warranty - this report helps there.",
           ("tuned", False): "Run the tuner again (\"Safest\" gives the biggest margin) - the card or its surroundings changed.",
           ("custom", False): "Use 10-20 mV less undervolt or a lower memory clock and check again."}.get((r.get("mode"), ok))
    if tip:
        lines.append(tip)
    return "\n".join(lines) + "\n"


def save_report(work_dir, text, when=None):
    """Writes stability_reports/stability_<YYYY-MM-DD_HHMM>.txt; returns its path (or None if the folder is read-only)."""
    folder = os.path.join(work_dir, "stability_reports")
    try:
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"stability_{when or time.strftime('%Y-%m-%d_%H%M')}.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path
    except OSError:
        return None
