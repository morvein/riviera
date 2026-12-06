"""Monochrome terminal layout and interactive navigation for Riviera."""
from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

INK, MUTED, BORDER = "#dedede", "#a0a0a0", "#747474"
console = Console(highlight=False)
LOGO = (
    r"    ____  _       _                 ",
    r"   / __ \(_)   __(_)__  _________ _ ",
    r"  / /_/ / / | / / / _ \/ ___/ __ `/ ",
    r" / _, _/ /| |/ / /  __/ /  / /_/ /  ",
    r"/_/ |_/_/ |___/_/\___/_/   \__,_/   ",
)
ENTRIES = (
    ("01", "Profile search"),
    ("02", "Profile analysis"),
    ("03", "Comments"),
    ("04", "Video time"),
    ("05", "Video info"),
    ("06", "Batch time"),
)


def clean(value):
    return "".join(char if char.isprintable() or char == "\n" else " " for char in str(value))


def panel(title, content, output=None, max_width=88):
    output = console if output is None else output
    output.print(Panel(content, title=Text(title, style=INK), title_align="left", border_style=BORDER,
                       padding=(1, 2), box=box.ROUNDED, width=min(output.width, max_width)))


def fields(rows):
    table = Table.grid(padding=(0, 2), expand=True)
    table.add_column(style=MUTED, ratio=1)
    table.add_column(style=INK, ratio=3, overflow="fold")
    for label, value in rows:
        table.add_row(Text(label), Text(clean(value) if value is not None else "unavailable"))
    return table


def header(output=None, compact=False, max_width=88):
    output = console if output is None else output
    output.print()
    for line in (("R I V I E R A",) if compact or output.width < 52 else LOGO):
        output.print(Text(line.rstrip(), style=INK))
    output.print(Text("TIKTOK TOOLKIT  /  by morvein", style=MUTED))
    output.print(Rule(style=BORDER), width=min(output.width, max_width))
    output.print()


def home(output=None):
    output = console if output is None else output
    header(output, max_width=56)
    table = Table.grid(padding=(0, 2), expand=True)
    table.add_column(width=4, no_wrap=True, style=INK)
    table.add_column(style=INK, ratio=1)
    for number, title in (*ENTRIES, ("", ""), ("00", "Exit")):
        table.add_row(Text("[" + number + "]" if number else ""), Text(title))
    output.print(Panel(table, border_style=BORDER, padding=(1, 2),
                       box=box.SQUARE, width=min(output.width, 56)))
    output.print()


def video_report(report, info=False):
    if info:
        author = report["author"]
        panel("VIDEO INFO", fields((
            ("Author", "@" + author["username"] if isinstance(author["username"], str) else None),
            ("Display name", author["display_name"]), ("Description", report["description"]),
            ("Hashtags", " ".join("#" + tag for tag in report["hashtags"]) or "—"),
            ("Duration", str(report["duration_seconds"]) + " s" if report["duration_seconds"] is not None else None),
        )))
        names = {"views": "Views", "likes": "Likes", "comments": "Comments", "shares": "Shares", "saves": "Saves"}
        panel("STATISTICS", fields((names[key], f"{value:,}".replace(",", " ") if value is not None else None)
                                  for key, value in report["statistics"].items()))
    panel("VIDEO TIME", fields((
        ("Video ID", report["id"]),
        ("Source", "Published · TikTok createTime" if report["publication_time_available"] else "ID time · publication unverified"),
        ("UTC", report["time_utc"]), (report["timezone"], report["time_display"]),
    )))
    if report["warning"]:
        console.print(Text(clean(report["warning"]), style=MUTED))
    console.print(Text("Publication time does not establish when footage was filmed or the author's time zone.\n", style=MUTED))


def batch_report(report, filename=None):
    table = Table(box=box.SIMPLE, expand=True, padding=(0, 1))
    table.add_column("Line", style=MUTED)
    table.add_column("Video ID", style=INK, overflow="fold", ratio=2)
    table.add_column("Date and time", style=INK, overflow="fold", ratio=2)
    table.add_column("Source", style=MUTED)
    for row in report["results"]:
        table.add_row(str(row["line"]), Text(clean(row.get("id", row["input"]))),
                      Text(row.get("time_display", "—")),
                      "error" if "error" in row else "TikTok" if row["publication_time_available"] else "ID*")
    summary = Text(f"Total {report['total']}  /  Processed {report['succeeded']}  /  Failed {report['failed']}", style=INK)
    panel("BATCH TIME", Group(summary, Text(""), table))
    for row in report["results"]:
        message = row.get("error") or row.get("warning")
        if message:
            console.print(Text(f"Line {row['line']}: {clean(message)}", style=MUTED))
    if any(row.get("timestamp_source") == "video_id" for row in report["results"]):
        console.print(Text("* ID — identifier creation time; publication time is unverified.", style=MUTED))
    if filename:
        console.print(Text("Saved: " + str(filename), style=INK))


class BackToMenu(Exception):
    pass


def ask(label, default=None, required=False):
    while True:
        prompt = Text("  › " + label, style=INK)
        if default is not None:
            prompt.append(" [" + str(default) + "]", style=MUTED)
        prompt.append(": ", style=MUTED)
        value = console.input(prompt).strip()
        if value == "/back":
            raise BackToMenu
        if value:
            return value
        if default is not None:
            return str(default)
        if not required:
            return ""
        console.print(Text("  Enter a value or /back.", style=MUTED))


def offline_choice():
    while True:
        value = ask("Offline ID decoding?", "n").lower()
        if value in {"y", "yes"}:
            return ["--offline"]
        if value in {"n", "no"}:
            return []
        console.print(Text("  Enter y or n.", style=MUTED))


def form(choice):
    title = dict((str(int(key)), name) for key, name in ENTRIES)[choice]
    if console.is_terminal:
        console.clear()
    console.print()
    console.print(Text(title, style="bold " + INK))
    console.print()
    if choice in {"1", "2"}:
        username = ask("Username or profile URL", required=True)
        args = ["profile", username]
        limit = "1" if choice == "1" else ask("Post limit (Enter for all available)")
        if limit:
            args += ["--limit", limit]
        return args
    if choice == "3":
        args = ["comments"]
        urls = ask("Video URLs separated by spaces (Enter for saved HTML)")
        if urls:
            args += urls.split()
        else:
            args += ["--html", ask("Saved HTML file", required=True).strip('"')]
        author = ask("Author filter (Enter for all comments)")
        if author:
            args += ["--author", author]
        return args + ["--limit", ask("Comments per page", "20")]
    name = {"4": "time", "5": "info", "6": "batch-time"}[choice]
    label = "Input file" if choice == "6" else "Video URL" + (" or video ID" if choice == "4" else "")
    value = ask(label, required=True).strip('"')
    if choice == "6" and value == "-":
        raise ValueError("Choose an input file in the menu; stdin is available with batch-time -.")
    args = [name, value, "--timezone=" + ask("Time zone", "local")]
    if choice != "5":
        args += offline_choice()
    if choice == "6":
        filename = ask("Output .csv or .json (Enter to skip)").strip('"')
        if filename:
            args += ["--output", filename]
    return args


def menu(run_command):
    while True:
        if console.is_terminal:
            console.clear()
        home()
        try:
            choice = ask("Select option", required=True)
            if choice in {"0", "00"}:
                return 0
            choice = choice.lstrip("0")
            if choice not in {"1", "2", "3", "4", "5", "6"}:
                console.print(Text("  Choose 1–6, or 0 to exit.", style=MUTED))
                ask("Press Enter to continue")
                continue
            args = form(choice)
            console.print()
            try:
                code = run_command(args)
            except SystemExit as error:
                code = error.code if isinstance(error.code, int) else 1
            if code:
                console.print(Text("Some data is unavailable or the action failed. See the result above.", style=MUTED))
            ask("Press Enter to return")
        except ValueError as error:
            console.print(Text(clean(error), style=MUTED))
            try:
                ask("Press Enter to return")
            except (BackToMenu, EOFError, KeyboardInterrupt):
                pass
        except BackToMenu:
            continue
        except EOFError:
            return 0
        except KeyboardInterrupt:
            console.print()
            return 130
