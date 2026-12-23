"""Window-independent decisions shared by the desktop and offline workflow checks."""
from __future__ import annotations

from math import ceil

from engine.options import Options
from engine.progress import Progress
from engine.search import AI, MODEL

from .fields import UNITS, integer


DEPTHS = {
    "quick": ("Nur Vorprüfung", "Prüft die aktuellen Einstellungen. Es werden keine Werte geändert."),
    "standard": ("Standard", "Empfohlene Dauer für den abschließenden Stabilitätstest."),
    "extended": ("Erweitert", "Zusätzliche Messungen und längere Lasttests erhöhen die Prüftiefe."),
}
TEST_ACTIONS = ("search", "apply", "check", "login", "adopt", "single")


def stability_level(result):
    analysis = result.get("analysis")
    report = analysis.get("stability") if isinstance(analysis, dict) else None
    if not isinstance(report, dict):
        return "review"
    if report.get("level") == "rejected":
        return "rejected"
    checks = report.get("checks")
    if (report.get("level") == "reliable" and type(checks) is int and checks > 0
            and report.get("tests") and analysis.get("verdict") != "preview"):
        return "reliable"
    return "review"


def verdict(result):
    """Only explicit, nonempty improvements can be adopted."""
    analysis = result.get("analysis")
    key = analysis.get("verdict") if isinstance(analysis, dict) else None
    if key in ("keep", "uncertain", "preview"):
        return key
    values = result.get("values")
    if key == "improve" and isinstance(values, dict) and values and stability_level(result) == "reliable":
        return "improve"
    return "uncertain"


def ai_status(status):
    """(parts, colour, download offered) for the start page and the expert search."""
    pack = status.get("pack")
    if pack == "ready":
        if status.get("model"):
            return ("KI-Test bereit", "Matrixtest und PyTorch"), "success", False
        return ("KI-Matrixtest bereit", "PyTorch-Test nicht eingerichtet"), "success", False
    if pack == "missing":
        return ("KI-Test noch nicht geladen", "Bitte vor der Suche laden"), "warning", True
    if pack == "damaged":
        return ("KI-Testpaket beschädigt", "Bitte neu laden"), "warning", True
    if pack == "unsupported":
        return ("Für diese Grafikkarte gibt es keinen KI-Test.",), "muted", False
    if pack == "simulation":
        return ("Simulation ohne KI-Test",), "muted", False
    return ("KI-Test wird geprüft …",), "muted", False


def ai_result(result):
    """Which AI tests the proposed profile passed. None if there was no full validation."""
    if verdict(result) == "preview":
        return None
    report = (result.get("analysis") or {}).get("stability")
    tests = report.get("tests") if isinstance(report, dict) else None
    if not tests or report.get("level") == "rejected":
        return None
    if "ai" not in tests:
        return ("Ohne KI-Test geprüft",), "warning"
    if "aimodel" in tests:
        return ("KI-Test bestanden", "Matrixtest und PyTorch"), "success"
    return ("KI-Matrixtest bestanden", "PyTorch-Test nicht gelaufen"), "warning"


def search_result(event):
    """Never expose a draft from a preflight or a rejected comparison."""
    analysis = event.get("analysis")
    comparison = event.get("comparison") or {}
    result = {k: comparison[k] for k in ("before", "after") if isinstance(comparison.get(k), dict)}
    result.update(values=event.get("values") or {}, analysis=analysis if isinstance(analysis, dict) else {})
    if verdict(result) != "improve":
        result["values"] = {}
    return result


def guide_view(state):
    if state.busy and (state.action in TEST_ACTIONS or state.action == "restore"):
        return "running"
    if state.pending or (state.active and verdict(state.result) != "improve"):
        return "recover"
    if state.setup or state.offline or not state.device or not state.device.controls:
        if state.busy or (not state.device and state.tone != "error" and not state.offline):
            return "loading"
        return "unavailable"
    if verdict(state.result) == "preview":
        return "preview"
    return "result" if state.result else "welcome"


def allowed(state, name):
    if state.busy or state.closing:
        return False
    if name == "refresh":
        return not state.active and not state.pending
    if name == "gpu":
        return len(state.devices) > 1 and not state.active and not state.pending
    if name == "startup_off":
        return True
    if name == "installer":
        return state.setup
    if not state.device or state.offline:
        return False
    if name == "restore":
        return state.active or state.pending
    if (state.active or state.pending or state.setup) and name in TEST_ACTIONS:
        return False
    if name == "ai_install":
        return not state.active and not state.pending
    if name in ("adopt", "save_result"):
        return not state.pending and verdict(state.result) == "improve"
    return name != "search" or any(k in state.device.controls for k in UNITS)


def begin(state, action, settings):
    """Begin only after the worker accepted the command."""
    state.step, state.deadline = 1, None
    if action in ("reset", "search", "apply", "check", "refresh", "single"):
        state.result, state.suggestion = {}, {}
    state.action, state.measurement = action, ""
    state.running_quick = action == "search" and settings.get("depth") == "quick"
    state.busy, state.fraction = True, 0


def request_stop(state):
    if state.busy and state.action in TEST_ACTIONS and not state.stopping and not state.closing:
        state.stopping = True
        state.controller.stop()
        return True
    return False


def accept_event(state, event):
    """Project worker events into the same state consumed by the two desktop views."""
    kind, action = event["kind"], event.get("action")
    state.active = event.get("applied", state.active)
    state.pending = event.get("pending", state.pending)
    if kind == "busy":
        state.action = event.get("action", state.action)
        state.busy = event["active"]
        if not state.busy:
            state.stopping = False
    elif kind == "error":
        state.error_code = event.get("error_code", "")
        if action in ("adopt", "restore", "monitor", "search"):
            state.result, state.suggestion = {}, {}
    elif kind == "result":
        if action == "search":
            state.result = search_result(event)
            state.suggestion = state.result["values"]
        elif action in ("restore", "import", "load", "fallback"):
            state.result, state.suggestion = {}, {}


def targets(watts, rate, sequence):
    """Validate expert input with the controller's ranges before closing the editor."""
    data = {}
    if watts.strip():
        data["max_watts"] = integer(watts)
    if rate.strip():
        data["min_rate_pct"] = integer(rate)
    if sequence:
        data["sequence"] = [[key, integer(seconds)] for key, seconds in sequence]
    Options(**data)
    return data


def search_request(device, *, goal="balanced", depth="standard", expert=False, reserve="standard",
                   scope=None, bounds=None, duration_pct=100, goals=None):
    """Keep the one-click search independent from a previously edited expert draft."""
    axes = {key: key in device.controls and (not expert or scope is None or scope.get(key, False)) for key in UNITS}
    if not any(axes.values()):
        raise ValueError("Wähle mindestens einen Bereich für die Suche.")
    args = dict(goal=goal, safety=reserve if expert else "standard", voltage=axes["uv"], memory=axes["vram"],
                power=axes["power"], clock=axes["clock"])
    if expert and depth != "quick":
        args["duration_pct"] = duration_pct
        args.update(goals or {})
        if bounds:
            args["bounds"] = {k: list(v) for k, v in bounds.items() if axes.get(k)}
    if depth != "standard":
        args["depth"] = depth
    return args


def predicted_seconds(device, goal, depth, ai=None):
    """Use exactly the same per-stage time budgets as the progress indicator."""
    args = search_request(device, goal=goal, depth=depth)
    options = Options(**args)
    plan = Progress("search", options, device)
    if depth != "quick" and (ai or {}).get("pack") == "ready":
        plan.extend(AI, options, "uv" in device.controls)
        if ai.get("model"):
            plan.extend(MODEL, options, False, 40)
    return ceil(sum(plan.budgets))
