"""Riviera: public TikTok profiles, comments and video tools."""
import argparse
from contextlib import nullcontext
from http.client import HTTPException
import json
import os
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
if sys.version_info < (3, 9):
    raise SystemExit("Riviera requires Python 3.9 or newer.")

# Use this project's environment when available, including direct Python startup.
if __name__ == "__main__":
    environment = Path(__file__).resolve().parent / ".venv"
    interpreter = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if interpreter.is_file() and Path(sys.prefix).resolve() != environment.resolve():
        command = [str(interpreter), "-B", "-X", "utf8", str(Path(__file__).resolve()), *sys.argv[1:]]
        if os.name == "nt":
            # Windows execv ends the process CMD waits for. Keep this parent
            # alive so CMD cannot resume and consume the menu's console input.
            try:
                raise SystemExit(subprocess.call(command))
            except KeyboardInterrupt:
                raise SystemExit(130) from None
        os.execv(str(interpreter), command)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    argv = list(sys.argv[1:] if argv is None else argv)
    # Preserve positional username arguments and the existing comments syntax.
    if argv[:1] == ["tiktok"] and argv[1:2] and argv[1] in {"time", "info", "batch-time", "profile", "comments"}:
        argv.pop(0)
    if argv and argv[0] == "comments":
        from tools.tiktok_comments import main as comments_main
        return comments_main(argv[1:])
    commands = {"menu", "profile", "time", "info", "batch-time", "-h", "--help"}
    if argv and (argv[0] == "profile" or argv[0] not in commands):
        from tools.tiktok_profile import main as profile_main
        return profile_main(argv[1:] if argv[0] == "profile" else argv)
    try:
        from tools import terminal_ui as ui
    except ImportError as error:
        print("Install dependencies: python -m pip install -r requirements.txt", file=sys.stderr)
        return 1
    if not argv or argv == ["menu"]:
        return ui.menu(main)
    parser = argparse.ArgumentParser(prog="riviera.py", description=__doc__,
                                     epilog="Legacy profile syntax also works: python riviera.py @username")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("menu", help="Open the interactive menu")
    sub.add_parser("profile", help="Look up a public profile and its timeline; profile --help for options")
    sub.add_parser("comments", help="Read/search comments; comments --help for options")
    for name, help_text in (("time", "Extract post publication or ID time"),
                            ("info", "Show public video metadata"),
                            ("batch-time", "Process a UTF-8 list of post URLs or IDs")):
        command = sub.add_parser(name, help=help_text)
        command.add_argument("input", help="Video URL or ID" if name != "batch-time" else "Input text file, or - for stdin")
        command.add_argument("--timezone", default="local", help="local, UTC, +06:00 or an IANA zone")
        command.add_argument("--json", action="store_true", help="Print plain JSON")
        if name != "info":
            command.add_argument("--offline", action="store_true", help="Decode IDs without network requests")
        if name == "batch-time":
            command.add_argument("--output", help="Save a .json or .csv report")
    args = parser.parse_args(argv)
    from tools.tiktok_video import batch_time, extract_video, write_batch
    try:
        if args.command == "batch-time":
            if args.output:
                if Path(args.output).suffix.lower() not in {".json", ".csv"}:
                    raise ValueError("Output filename must end in .json or .csv.")
                if args.input != "-" and Path(args.output).resolve() == Path(args.input).resolve():
                    raise ValueError("Input and output must be different files.")
            lines = sys.stdin if args.input == "-" else Path(args.input).read_text(encoding="utf-8-sig").splitlines()
            with nullcontext() if args.json else ui.console.status("Processing video list…", spinner_style=ui.INK):
                report = batch_time(lines, zone=args.timezone, offline=args.offline)
            if args.output:
                write_batch(report, args.output)
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                ui.batch_report(report, args.output)
            return 1 if report["failed"] else 0
        with nullcontext() if args.json else ui.console.status("Reading TikTok data…", spinner_style=ui.INK):
            report = extract_video(args.input, zone=args.timezone, offline=getattr(args, "offline", False), info=args.command == "info")
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            ui.video_report(report, info=args.command == "info")
        return 2 if args.command == "info" and not report["metadata_available"] else 0
    except (ValueError, OSError, HTTPException) as error:
        if args.json:
            print(json.dumps({"error": str(error)}, ensure_ascii=False))
        else:
            ui.console.print(ui.Text("Error: " + ui.clean(error), style=ui.MUTED))
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
