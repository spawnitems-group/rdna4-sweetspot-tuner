"""Shared GUI and CLI entry point. Hardware writes require an explicit tuning action."""
import argparse
from dataclasses import asdict, is_dataclass
import json
import sys
import multiprocessing
import signal

from backends import platform_driver
from engine.guard import Guardian
from engine.session import SINGLE_STAGES


def cli(controller, args):
    failed = holding = False
    values = None
    jobs = {
        "status": [], "apply": ["import", "apply"], "check": ["import", "check"],
        "search": ["search"] + (["export"] if args.output else []),
        "diagnose": ["diagnose"], "restore": ["restore"], "reset": ["reset"],
        "history": ["history"], "measurements": ["measurements"], "single": ["single"],
    }[args.action]
    try:
        while True:
            event = controller.events.get()
            kind = event["kind"]
            if kind == "closed":
                return int(failed or bool(event.get("error")))
            if kind == "error":
                if event["action"] != "recovery" or args.action not in ("diagnose", "restore", "reset"):
                    failed = True
                if holding:
                    controller.close()
            if kind == "busy" and not event["active"]:
                if not failed and jobs:
                    action = jobs.pop(0)
                    path = args.profile if action == "import" else args.output
                    if not controller.submit(action, path=path, values=values, goal=args.goal, safety=args.safety,
                                             memory=not args.voltage_only, power=not args.voltage_only,
                                             clock=not args.voltage_only and not args.no_clock,
                                             bounds=args.bounds, duration_pct=args.duration_pct,
                                             depth=args.depth, max_watts=args.max_watts, min_rate_pct=args.min_rate_pct,
                                             sequence=args.sequence, stage=args.stage, seconds=args.seconds):
                        raise RuntimeError("Auftrag nicht angenommen.")
                elif not holding:
                    controller.close()
            elif kind == "result":
                values = event.get("values")
                if args.output and event.get("action") == "search" and event.get("analysis", {}).get("verdict") != "improve":
                    jobs.clear()
                    failed = True
                    print(json.dumps(dict(kind="error", action="export", message="Kein empfohlenes Profil zum Exportieren.")), flush=True)
                holding = event.get("applied", False)
            if kind not in ("log", "busy") and (kind != "sample" or args.action == "status"):
                print(json.dumps({key: asdict(val) if is_dataclass(val) else val for key, val in event.items()}), flush=True)
    finally:
        controller.close()
        controller.thread.join()


def manage_ai_pack(action, gpu):
    """Only an explicit install contacts AMD's package server. The search itself stays offline."""
    import ai_pack
    from profiles import state_dir
    folder = state_dir()
    if action == "install":
        folder.mkdir(parents=True, exist_ok=True)
        names = [name for uid, name in platform_driver().list_devices()
                 if gpu in (None, uid) and ai_pack.arch_for_gpu(name)]
        if not names:
            raise SystemExit("Für diese Grafikkarte gibt es kein KI-Testpaket.")
        ok, message = ai_pack.install(str(folder), names[0], log=lambda *_: None)
        print(message)
        return 0 if ok else 1
    if action == "remove":
        ai_pack.remove(str(folder))
    print(json.dumps(ai_pack.status(folder)))
    return 0


def interrupt(signum, frame):
    raise KeyboardInterrupt


def main(argv=None):
    parser = argparse.ArgumentParser(description="SweetSpot · AMD RDNA 2 / 3 / 4")
    parser.add_argument("--dry-run", action="store_true", help="Nur simulierte GPU, keine Hardwarezugriffe")
    parser.add_argument("--rdna", choices=(2, 3, 4), type=int, help="Simulierte Generation (Standard 4)")
    parser.add_argument("--gpu", help="Geräte-ID aus --list")
    parser.add_argument("--login", action="store_true", help="Freigegebenes Anmeldeprofil prüfen")
    parser.add_argument("--setup", action="store_true", help="Linux-Einrichtungsassistent")
    parser.add_argument("--goal", choices=("balanced", "quiet", "performance"), default="balanced")
    parser.add_argument("--safety", choices=("standard", "stable", "aggressive"), default="standard")
    parser.add_argument("--voltage-only", action="store_true", help="Nur Spannung optimieren")
    parser.add_argument("--no-clock", action="store_true", help="GPU-Takt unverändert lassen")
    parser.add_argument("--bounds", type=json.loads, help='Suchgrenzen als JSON, z. B. {"uv":[-80,0]}')
    parser.add_argument("--duration-pct", type=int, default=100, help="Härtungsdauer in Prozent (100–300)")
    parser.add_argument("--depth", choices=("quick", "standard", "extended"), default="standard")
    parser.add_argument("--max-watts", type=int, help="Messziel in Watt. Kein physisches Leistungslimit.")
    parser.add_argument("--min-rate-pct", type=int, help="Gewünschte Mindestleistung relativ zum Ausgangswert")
    parser.add_argument("--sequence", type=json.loads, help='Zusätzliche Testfolge als JSON, z. B. [["gfx",30],["alu",25]]')
    parser.add_argument("--stage", choices=SINGLE_STAGES, help="Einzeltest auf aktuellen Einstellungen")
    parser.add_argument("--seconds", type=int, default=30, help="Dauer des Einzeltests (5–600 s)")
    parser.add_argument("--ai-pack", choices=("status", "install", "remove"),
                        help="KI-Testpaket anzeigen, von AMD laden (rund 90 MB) oder entfernen")
    parser.add_argument("--list", action="store_true", help="Erkannte Geräte auflisten")
    parser.add_argument("--output", help="Zieldatei für Diagnose, Profil (JSON) oder Messreihen (CSV/JSON/HTML)")
    parser.add_argument("--profile", help="Profil für check oder apply (aktiv bis Strg+C)")
    parser.add_argument("action", choices=("gui", "status", "search", "check", "apply", "diagnose", "reset", "restore", "history", "measurements", "single"), nargs="?", default="gui")
    args = parser.parse_args(argv)
    if args.depth == "quick" and (args.action != "search" or args.output):
        parser.error("--depth quick ist eine Vorprüfung ohne Profil und ohne Export")
    if args.rdna and not args.dry_run:
        parser.error("--rdna erfordert --dry-run")
    if args.action in ("diagnose", "measurements") and not args.output:
        parser.error("diagnose und measurements erfordern --output")
    if args.action == "single" and not args.stage:
        parser.error("single erfordert --stage")
    if args.action in ("apply", "check") and not args.profile:
        parser.error("check und apply erfordern --profile")
    mock = (args.rdna or 4) if args.dry_run else None
    if args.ai_pack:
        return manage_ai_pack(args.ai_pack, args.gpu)
    if args.list:
        print(json.dumps([(f"mock-{mock}", f"RDNA {mock}")] if mock else platform_driver().list_devices()))
        return 0
    if args.login and (mock or not args.gpu or args.action != "gui" or args.setup):
        parser.error("--login erfordert --gpu und den regulären Desktopmodus")
    if args.setup:
        if mock or sys.platform != "linux" or args.action != "gui":
            parser.error("--setup ist nur für Linux im regulären Desktopmodus verfügbar")
        from ui.installer import run_installer
        if run_installer():
            return 1
    controller = Guardian(args.gpu, mock, login=args.login, resume=args.action == "gui")
    signal.signal(signal.SIGTERM, interrupt)
    if args.action != "gui":
        return cli(controller, args)
    try:
        from ui import run
        run(controller)
    finally:
        controller.close()
        controller.thread.join()
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except (OSError, RuntimeError, ImportError) as exc:
        sys.exit(str(exc))
