<p align="center">
  <img src="docs/riviera-banner.png" alt="Riviera — TikTok Toolkit" width="960">
</p>

<p align="center">
  <strong>Public TikTok profiles, comments, and video timestamps — from your terminal.</strong>
</p>

<p align="center">
  <code>Python 3.9+</code> · <code>Interactive CLI</code> · <code>JSON &amp; CSV</code>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#interactive-menu">Menu</a> ·
  <a href="#profiles">Profiles</a> ·
  <a href="#comments">Comments</a> ·
  <a href="#video-tools">Video tools</a> ·
  <a href="#batch-time">Batch time</a>
</p>

---

Riviera is a command-line toolkit for inspecting public TikTok profiles, reading and searching comments, extracting video metadata, and building timestamp reports. Use the numbered menu for interactive work or run individual commands from scripts.

## Features

| Tool | What it does |
| --- | --- |
| **Profile search** | Look up a profile by `@username` or URL, using a one-post sample for a quicker lookup. |
| **Profile analysis** | Read public profile fields, available counters, name-change dates, and the earliest/latest posts found. |
| **Comments** | Read top-level comments and search by exact author username across post URLs or saved HTML pages. |
| **Video time** | Read publication time from TikTok metadata, with explicitly marked ID-derived time as a fallback. |
| **Video info** | Extract the author, description, hashtags, duration, dimensions, and available engagement counts. |
| **Batch time** | Process a file of post URLs or IDs and export timestamp results to JSON or CSV. |

## Quick start

**Requirements:** Python 3.9 or newer. Chrome or Edge is needed for browser-assisted lookups and live comments. Internet access is needed for live lookups; ID decoding and saved comment pages can be processed offline.

Run the following commands from the project directory.

### Windows

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
python riviera.py
```

The `python` command must be on your `PATH`. You can also launch with:

```powershell
.\start-riviera.cmd
```

### macOS and Linux

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python riviera.py
```

The entry point automatically uses the project's `.venv` when it exists. The examples below use `python`; use `.venv/bin/python` on macOS/Linux if that command is unavailable.

## Interactive menu

```powershell
python riviera.py
```

```text
[01]  Profile search
[02]  Profile analysis
[03]  Comments
[04]  Video time
[05]  Video info
[06]  Batch time

[00]  Exit
```

At `Select option:`, enter a number and press **Enter** to launch the tool. Follow its input prompts, then press Enter to return to the menu. Type `/back` in a form to go back, or choose `0` to exit. Ctrl+C cancels the current operation or exits the menu.

## Profiles

Pass a username, a handle, or a full profile URL:

```powershell
python riviera.py profile tiktok
python riviera.py profile "https://www.tiktok.com/@tiktok" --json
python riviera.py profile @tiktok --limit 1
```

The shorter positional syntax is also supported:

```powershell
python riviera.py @tiktok
```

Reports include available profile fields, follower/following/friend/post/like counts, and a timeline of the earliest and latest posts found. Name-change dates and account creation time are included when exposed by TikTok.

`--limit` caps the number of posts considered in the sample. A limit of `1` also skips the browser search for older posts. When the complete post history is unavailable, the earliest result is labeled **Earliest in sample**.

<details>
<summary>Example profile report</summary>

![Example Riviera profile report](docs/riviera-output.png)

The preview shows a profile report. Long URLs are shortened in the image.

</details>

## Comments

Read comments from a public video or photo post:

```powershell
python riviera.py comments "https://www.tiktok.com/@tiktok/photo/7715596235788307725" --limit 20
```

Search one or more posts for comments by an exact author username:

```powershell
python riviera.py comments "FIRST_POST_URL" "SECOND_POST_URL" --author username --json
```

Read saved pages without opening a browser:

```powershell
python riviera.py comments --html first.html --html second.html --author username
```

Replace the URL placeholders and `username` with your inputs. Author matching is case-insensitive. `--limit` defaults to 20 comments per page and applies before the author filter. Save HTML after loading the comments you want to inspect; unloaded comments cannot be extracted from the saved file.

## Video tools

### Video time

```powershell
python riviera.py time "https://www.tiktok.com/@scout2015/video/6718335390845095173"
python riviera.py time "https://vm.tiktok.com/SHARE_CODE/" --timezone Asia/Bishkek
python riviera.py time 6718335390845095173 --offline --timezone UTC --json
```

Replace `SHARE_CODE` with an actual share link. Full `/video/` and `/photo/` URLs, short `vm.tiktok.com` / `vt.tiktok.com` links, and numeric video IDs are accepted. Short links need an internet connection to resolve.

The output includes UTC, the selected display time, and the timestamp source:

| Source | Meaning |
| --- | --- |
| `createTime` | Publication time read from the requested post's TikTok metadata. |
| `video_id` | Time encoded in the post ID; publication time is unverified. |

ID time can differ from publication time. A decoded ID does not confirm that a post exists, and neither timestamp identifies when footage was filmed or the author's time zone. JSON includes `publication_time_available` and `id_created_at_utc` so the two sources remain distinguishable.

`--timezone` accepts `local` (default), `UTC`, a fixed offset such as `+06:00`, or an IANA name such as `Asia/Bishkek`. Use `--timezone=-05:00` for negative offsets. Windows time-zone data is included in the requirements.

`--offline` performs local ID decoding without requests. Bare numeric IDs are also decoded locally.

### Video info

```powershell
python riviera.py info "https://www.tiktok.com/@scout2015/video/6718335390845095173"
python riviera.py info "https://www.tiktok.com/@scout2015/video/6718335390845095173" --timezone UTC --json
```

Video info requires a full or short post URL. It reports available author details, description, hashtags, duration, dimensions, views, likes, comments, shares, saves, and timestamps. Unknown values remain `null` in JSON and appear as `unavailable` or `—` in text. A missing counter is not treated as zero.

## Batch time

Create `links.txt` as a UTF-8 file with one post URL or numeric ID per line:

```text
# One entry per line
https://www.tiktok.com/@scout2015/video/6718335390845095173
6718335390845095173
```

Run the batch and save a report:

```powershell
python riviera.py batch-time links.txt --timezone Asia/Bishkek --output dates.csv
python riviera.py batch-time links.txt --offline --output dates.json --json
```

Read from standard input with `-`:

```powershell
Get-Content links.txt | python riviera.py batch-time - --offline --json
```

Blank lines and lines beginning with `#` are ignored. Input order, duplicate entries, and line numbers are retained. Failed entries are recorded while the rest continue. Each result identifies its timestamp source and publication-time availability; successful ID decoding does not mean verified publication time.

The output filename selects JSON or CSV. CSV uses a UTF-8 BOM for spreadsheet compatibility. `--json` prints the complete report to standard output. Input and output must be different files.

## Reading results

- Profile text dates use the computer's time zone; profile JSON dates use UTC. Comment dates are preserved as displayed by TikTok.
- Timeline JSON includes `timeline.first_seen`, `timeline.last_seen`, and the available post sample. ID-derived dates are marked with `~` in the profile text report.
- Public fields depend on what TikTok exposes. Private profiles may have public metadata, while posts or comments can remain unavailable.
- Profile region and post country fields describe the returned metadata; they do not establish the person's current location.

## Command help

```powershell
python riviera.py --help
python riviera.py profile --help
python riviera.py comments --help
python riviera.py time --help
python riviera.py info --help
python riviera.py batch-time --help
```

## License

[MIT License](LICENSE).
