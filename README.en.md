# bili2nb

**English** | [简体中文](README.md)

[![CI](https://github.com/zvision755/Bili2NotebookLM/actions/workflows/ci.yml/badge.svg)](https://github.com/zvision755/Bili2NotebookLM/actions/workflows/ci.yml)

Turn a public Bilibili video into audio + a keyframe PDF you can feed straight into NotebookLM, Tencent ima or any other knowledge base. **Give the command a URL or a BV id and it starts converting right away** (all local, no Google sign-in):

```
bili2nb <Bilibili URL or BV id>
```

It downloads the audio, picks key frames into a PDF and finishes with **one folder**, `<output>/<BV id>-upload/`: one audio (`P113 Part title.m4a`) and one PDF (`P113 Part title.pdf`) per part, named so they sort in playback order. Drag the whole folder into NotebookLM, ima or any other knowledge base (no opening one sub-folder per part, no renaming). The last two lines printed are the folder's path and its `file://` link.

After converting, in a terminal it asks you two things (either can simply be skipped): **whether to merge parts** (for when there are more files than a NotebookLM notebook's source limit; the merged files go into a `merged` subfolder of that folder, the per-part files in the root stay as they are, and you are told what to upload first and from which part to continue), and **whether to upload automatically** to NotebookLM (default: no). **Signing in to Google and automatic upload are both optional**: only if you choose automatic upload does it check the sign-in (and guide you through it), then create a notebook, upload, wait for READY and print the notebook link. A non-terminal run (pipe, `--json`) only converts and neither merges nor uploads unless options explicitly ask for it. `bili2nb convert <URL>` only converts (asks nothing) and `bili2nb import <URL>` explicitly asks for the automatic upload.

**The core and the automatic upload are two layers**: the default install contains only what conversion, merging and artifact management (`artifacts` / `status` / `jobs` / `clean`) need. **It does not install notebooklm-py or Playwright and needs no Google sign-in, yet the whole core works.** The automatic upload is an **optional component** (`bili2nb[upload]`, install steps below); without it, choosing upload makes the tool finish the conversion first and then exit with code **32** (`UPLOAD_COMPONENT_MISSING`) and tell you how to install it. The converted files stay as they are and can always be dragged into a knowledge base by hand.

**Multi-part videos are processed in full by default**: every part gets its own audio and PDF; with automatic upload all parts go into **one** notebook. NotebookLM does the transcription and summarising itself; nothing runs locally (no Whisper, no LLM calls).

> A local command-line tool. **macOS** has been fully verified for real (including a real NotebookLM import). **macOS / Windows / Linux** are all tested automatically by GitHub Actions (install, offline tests, `doctor`, global command start-up), but real Google sign-in and NotebookLM import on Windows and Linux are not verified yet. Only process public videos you are allowed to access, respect Bilibili's rules and copyright; media files stay on your computer.
> The optional automatic upload relies on the **unofficial** library [notebooklm-py](https://github.com/teng-lin/notebooklm-py) (pinned to 0.8.6); Google may change its interface at any time and break it. It is not part of the core acceptance: a real NotebookLM import has only been verified by hand on macOS, everything else is mock testing and must not be read as real acceptance.

## One-line install

> **Status: not published yet.** The one-line scripts only exist on a local branch and have not been pushed to GitHub, so the links below only work after release; until then use the manual route under "Quick start". The scripts have only been verified with a real (sandboxed) install on macOS arm64; the other platforms are **unverified**, see [docs/INSTALLER.md](docs/INSTALLER.md) (Chinese).

macOS / Linux (x86_64, arm64):

```sh
curl --proto '=https' --tlsv1.2 -fsSL https://raw.githubusercontent.com/zvision755/Bili2NotebookLM/main/install.sh | sh
```

Windows (PowerShell, x64; native install on Windows ARM64 is not supported yet):

```powershell
irm https://raw.githubusercontent.com/zvision755/Bili2NotebookLM/main/install.ps1 | iex
```

The script first prints what it is about to do, then installs uv (the official installer) and a missing ffmpeg (on macOS it downloads a signed static build into `~/.local/share/bili2nb/tools`, no Homebrew needed; apt/dnf/pacman/zypper on Linux, winget on Windows; it asks first when sudo is needed), then uses uv to install the `bili2nb` / `bili2notebooklm` commands (you need neither Python nor git), and finally runs `bili2nb doctor`. By default it installs **the core only** (convert, merge, artifacts) and does not download notebooklm-py / Playwright; afterwards `bili2nb <URL>` converts right away and needs no Google sign-in. For the automatic upload add `--with-upload` (PowerShell: `-WithUpload`; or set `BILI2NB_WITH_UPLOAD=1`) and then run `bili2nb setup` yourself to sign in to Google (the script does **not** sign in for you). To have the installer also set a folder as the work directory, add `--work-dir DIR` (PowerShell: `-WorkDir DIR`); it only records the folder and does not sign in.

- To read it before running it: download `install.sh` (or `install.ps1`) first; add `--dry-run` (PowerShell: `-DryRun`) to only print the plan and change nothing.
- To add the automatic upload later, run the same command again with `--with-upload` (`-WithUpload`).
- To skip the questions add `--yes` (`-Yes`); to keep the script away from system packages add `--no-system-packages` (`-NoSystemPackages`). Passing options through a pipe: `... | sh -s -- --yes`.
- Running the same command again upgrades. Uninstall: `sh install.sh --uninstall` (PowerShell: `.\install.ps1 -Uninstall`) or `uv tool uninstall bili2nb`; your work directory and Google sign-in are not deleted.

## Quick start (manual install)

You need three things first: **uv** (the Python tool manager), **ffmpeg** and **git**. Each step below is done once.

### Windows (PowerShell)

```powershell
# 1. Install uv, ffmpeg and git (then close and reopen PowerShell)
winget install --id astral-sh.uv -e
winget install --id Gyan.FFmpeg -e
winget install --id Git.Git -e

# 2. Get the code and install it (as a global command; no virtual environment to activate)
git clone https://github.com/zvision755/Bili2NotebookLM.git
cd Bili2NotebookLM
uv tool install . --overrides overrides.txt
uv tool update-shell          # then close and reopen PowerShell

# 3. Check the environment (it tells you how to install anything that is missing)
bili2nb doctor

# 4. First-time setup (choose a work directory; it only guides the Google sign-in if the upload components are installed), then just use it
bili2nb setup
bili2nb BV1VV4y1V7Pz
```

(Only needed once you have installed the optional upload components.) Sign-in works the same on all three systems: it automatically uses the **system browser** already on your computer (Windows prefers Edge, then Chrome; macOS / Linux prefer Chrome, then Edge) and **never downloads a browser engine**. To choose one, use `bili2nb setup --browser msedge` (or `chrome`). The default work directory is `%APPDATA%\Bili2NotebookLM`.

### macOS (Terminal)

```bash
# 1. Install uv, ffmpeg and git (manual route uses Homebrew; if you do not have it, install it first: https://brew.sh.
#    To avoid Homebrew use the one-click installer above, which downloads ffmpeg itself)
brew install uv ffmpeg git

# 2. Get the code and install it (as a global command; no virtual environment to activate)
git clone https://github.com/zvision755/Bili2NotebookLM.git
cd Bili2NotebookLM
uv tool install . --overrides overrides.txt
uv tool update-shell          # then reopen the terminal

# 3. Check the environment
bili2nb doctor

# 4. First-time setup (choose a work directory; it only guides the Google sign-in if the upload components are installed), then just use it
bili2nb setup
bili2nb BV1VV4y1V7Pz
```

(Only needed once you have installed the optional upload components.) Sign-in automatically uses your installed **Chrome** (Edge if there is none) and never downloads a browser engine; to choose, use `bili2nb setup --browser msedge`. The default work directory is `~/Library/Application Support/Bili2NotebookLM`.

### Linux (Debian / Ubuntu as an example)

```bash
sudo apt update && sudo apt install -y git curl ffmpeg fonts-wqy-microhei   # fonts-wqy-microhei: lets the PDF cover embed a CJK font
curl -LsSf https://astral.sh/uv/install.sh | sh      # installs uv; reopen the terminal afterwards
git clone https://github.com/zvision755/Bili2NotebookLM.git
cd Bili2NotebookLM
uv tool install . --overrides overrides.txt
uv tool update-shell                                  # then reopen the terminal
bili2nb doctor
bili2nb setup                                         # only picks the work directory; with the upload components installed, signing in to Google needs a graphical desktop (it uses your installed Chrome / Edge and downloads no browser engine)
```

### After installing

```bash
bili2nb <Bilibili URL or BV id>   # convert (no sign-in), then ask whether to merge and whether to upload (the command can also be written bili2notebooklm)
bili2nb convert <URL or BV id>    # only convert: audio + keyframe PDF in a ready-to-upload folder; asks nothing
bili2nb import <URL or BV id>     # explicitly upload to NotebookLM automatically (converts first, then checks the sign-in)
bili2nb doctor                    # check the environment any time; --online makes one real call to NotebookLM
bili2nb --version                 # print the version and build (commit, date): which build is installed
```

### Troubleshooting

- **`bili2nb` command not found**: after `uv tool update-shell` you must **reopen the terminal**; if that is not enough, run `uv tool dir --bin` to see where the command was installed and add that folder to PATH.
- **`bili2nb doctor` says ffmpeg is missing / a command stops at once with `[TOOL_MISSING]`**: on macOS re-run the installer (it downloads ffmpeg; turn your proxy on in the terminal first if you need one), or `brew install ffmpeg`; after Homebrew/winget reopen the terminal so PATH takes effect.
- **Update to a new version**: `git pull`, then `uv tool install --force . --overrides overrides.txt`.
- **Uninstall**: `uv tool uninstall bili2nb` (the sign-in state lives in `~/.notebooklm`, the work directory holds job records; delete them by hand if you want).
- Windows / Linux are currently verified mainly by automated tests (GitHub Actions); reports from real sign-in and import runs are welcome.

## Installation details

You need [uv](https://docs.astral.sh/uv/) and `ffmpeg` (macOS: re-running the installer downloads it, or `brew install ffmpeg`; Windows: `winget install ffmpeg`, then reopen the terminal).

```bash
cd Bili2NotebookLM
uv tool install . --overrides overrides.txt   # installs two identical commands: bili2notebooklm and bili2nb
uv tool update-shell         # if it says PATH is not configured, run it once and reopen the terminal
bili2notebooklm --help
```

**No virtual environment to activate and no need to be in the project folder**: `uv tool install` builds a separate, isolated environment for this tool (its dependencies live there and do not pollute your system Python) and puts a launcher in `~/.local/bin` (the matching uv tool folder on Windows) that points straight at the Python in that environment. So after installing, any terminal can run `bili2nb ...`, just like yt-dlp.

`--overrides overrides.txt` removes the duplicate OpenCV package that scenedetect drags in (`opencv-python` and `opencv-python-headless` share one `cv2` folder and conflict).

Reinstall after updating the code: `uv tool install --force . --overrides overrides.txt`. Uninstall: `uv tool uninstall bili2nb`.

**For the automatic upload (optional)**: reinstall from the project folder with the `upload` extra. It adds notebooklm-py (pinned to 0.8.6), curl_cffi and Playwright (used only for sign-in, with your system browser; no browser engine is downloaded):

```bash
uv tool install --force ".[upload]" --overrides overrides.txt
bili2nb doctor        # now also shows the upload checks
bili2nb setup         # choose the work directory and sign in to Google
```

Without it, `convert`, `prepare`, `run --no-upload`, `artifacts`, `status`, `jobs`, `clean`, `doctor` and `setup` all work as usual (`setup --json` never waits for input; `setup` without `--json` only picks the work directory and does not guide a sign-in). Commands that need the upload components (`import`, `run --upload`, `auth login` / `auth check`, `verify`, `retry`) first finish whatever conversion they can, then exit with code 32 and print the install command.

## Usage (like yt-dlp)

```bash
bili2notebooklm "https://www.bilibili.com/video/BV1VV4y1V7Pz"   # a URL
bili2notebooklm BV1VV4y1V7Pz                                    # or just the BV id (av ids work too)
bili2notebooklm BV1VV4y1V7Pz?p=3                                # only part 3 (also --part 3; or --part 8-27 for a range)
bili2notebooklm --json --keep-files BV1VV4y1V7Pz                # options may come first
```

Giving a URL / BV id directly (since 2026-11-16) is a three-step flow, "convert first, merging and uploading optional":

1. **Convert**: download the audio, build the keyframe PDF, get the upload folder `<output>/<BV id>-upload/`. This step does **not check the sign-in and does not run the first-time setup**, so a first run is never sent off to sign in.
2. **Ask whether to merge** (terminal only, and only with more than one part): it first shows how many files there are now. You can skip; if you merge you can enter "max number of sources" (default 300) and "max MB per file" (default 190), Enter takes the default. If the file count is already within the limit it says "no merging needed" and you can still insist on merging into fewer files.
3. **Ask whether to upload automatically** (terminal only, default: no): if you skip, it only prints the folder path and its clickable link; only if you choose upload does it check the sign-in (guiding you through it if needed) and upload. With more than one part it first warns "for multi-part videos upload by hand" and asks you to confirm once more (default: no).

Choices already given as options are not asked again: `--merge` / `--no-merge`, `--source-limit N`, `--max-file-mb N` (giving either of the last two means you want to merge), `--upload` / `--no-upload`. The `--json` output carries `upload_dir`, `merged`, `merged_dir`, `merged_file_count`, `uploaded` and so on. For an automatic upload with no questions use `bili2nb import <URL>` (it converts first, then checks the sign-in; with many parts it asks once in a terminal, and outside a terminal it only prints the warning and goes on). Uploading the same video again returns the original notebook instead of creating another.

### Multi-part videos

> **Recommendation: for videos with many parts (dozens or more), upload by hand.** Run `bili2nb <URL or BV id>` (or `bili2nb convert <URL or BV id>`), skip the "upload automatically?" question, then drag the files in the generated `<BV id>-upload` folder into the NotebookLM web page (see "Convert" below). In real use, the automatic upload of a 120-part video kept losing its connection once the notebook held 170+ sources and could not resume, while dragging the remaining files in by hand was fast and did not stall. The automatic upload (`bili2nb import <URL>`, or choosing upload in the default flow) suits single videos or videos with few parts.

```bash
bili2nb BV1xxxxxxxxx            # no part given: convert all parts of the video (then optional merge, optional upload; an upload makes ONE notebook)
bili2nb "BV1xxxxxxxxx?p=3"      # only P3 (p in the link wins over --part)
bili2nb BV1xxxxxxxxx --part 3   # same
bili2nb BV1xxxxxxxxx --part 8-27     # only P8 to P27 (20 parts), still ONE notebook
bili2nb BV1xxxxxxxxx --part 1,3,5    # only P1, P3, P5
bili2nb BV1xxxxxxxxx --part 1-3,7    # mixed: P1, P2, P3, P7
bili2nb BV1xxxxxxxxx --audio-only   # audio only for every part
```

`--part` accepts a single number, a range `a-b`, a comma list, or a combination; duplicates are dropped and parts are processed in ascending order. `0`, negative numbers, backwards ranges (`5-3`), empty items (`1,,2`) and letters are rejected right away (exit code 10, `INVALID_URL`) without touching the network. A `?p=N` in the link always wins over `--part`. `convert` and `import` behave the same.

- A selection of several (but not all) parts: the job is remembered per selection (importing the same selection again reuses the original notebook; a different selection is a different job and a different notebook). A single selected part behaves exactly like the old `--part N`. Selecting all parts is the same as omitting `--part`.
- The `P08` in a source title is always the video's real part number; when parts have to be merged over the limit, a non-consecutive selection is written with its real members such as `P01+P03+P05` rather than pretending to be consecutive.

- A 3-part video gives 1 notebook and 6 sources: `P01｜First episode｜Audio`, `P01｜First episode｜Keyframe PDF`, `P02｜…` (in English mode the separator is ` | ` and the labels are `Audio` / `Keyframe PDF`). If a part has no usable frames, only its audio is uploaded and a notice is shown.
- **Convert everything first, then create the notebook**: the notebook is created in NotebookLM only after every part has been converted and checked locally and the upload plan is known to fit. If one part fails to download, nothing is created in the cloud, and the finished parts are reused next time (`bili2nb retry <job_id>`).
- After an interruption (Ctrl+C) or an upload that failed halfway, `retry` only continues with the unfinished sources: no second notebook, no re-upload of sources that already succeeded.
- When the total number of parts cannot be determined (Bilibili API unavailable), it does not quietly process only P1: it reports an error and asks you to choose with `--part` (e.g. `--part 3` or `--part 1-5`).
- Each part's output is stored separately in `<output dir>/<BV id>/P01_title/`; the top-level `manifest.json` records the state of every part; `--force-new` only ever creates one new notebook.

### Per-notebook source limit

NotebookLM caps the number of sources per notebook (currently 50 for free accounts, more for paid tiers) and each file at 200 MB. The tool **reads your account's real limit** (falling back to a conservative 50 with a notice if it cannot), and then:

1. If everything fits: audio and PDF are uploaded per part (the default, and the safest on an unstable network: one drop only costs one small file).
2. If it does not fit: **merge only as much as needed**, with audio and PDF **aligned**. Consecutive parts are cut into g groups of balanced size (differing by at most 1); each group's audio becomes 1 source and its PDF becomes 1 source, both covering exactly the same parts ("group X = audio and PDF of P01–P05"); a group with a single part stays a normal per-part source. g is the **largest value that keeps the total source count within the limit**, so merging is minimal. A merged file must be ≤ 190 MiB: if a group's merged audio or PDF is larger, that group (audio and PDF together) is split in half. The merged PDF has a bookmark per part and an index page listing where each part starts in the merged audio. The per-part originals stay on disk. Examples (account limit 50):
   - 30 parts (per-part would need 60 sources): g=25, 5 groups of two parts and 20 single-part groups, 25 audio + 25 PDF = 50 sources.
   - 132 parts: g=25, 7 groups of 6 parts and 18 groups of 5 parts, 50 sources in total.
   - 30 parts, limit 31: g=16 would need 32 sources, so g=15 (2 parts per group), 30 sources in total.
   - Limit 2: just 1 group (1 audio + 1 PDF), provided both are ≤ 190 MiB.
3. If it still does not fit after merging down to the fewest sources the size limit allows: it fails **before creating the notebook** (exit code 27), stating how many sources are needed and what the limit is, and suggests narrowing with `--part` (e.g. `--part 1-20`). It **never** splits into several notebooks automatically.

> Why not merge down to the minimum straight away: in a real trial a 122 MB merged audio dropped mid-transfer four times in a row on this machine's route to Google and had not finished after 22 minutes; small files lose little when a transfer drops. So the default keeps files small.

**Simulating a small quota: `--source-limit N`** (`import` only, N ≥ 2). Plans as if the account allowed at most N sources, to rehearse a free account's (50 sources) merging behaviour on a paid account:

```bash
bili2nb import BV1xxxxxxxxx --source-limit 50
```

The limit actually used is `min(limit read from the account, N)`: only ever stricter, never looser; when it applies, `upload_plan.limit_origin` in `--json` is `override` and `source_limit` is the effective value. It does not change the job key: if a job for the same selection exists, its plan is kept with a notice; add `--force-new` to redo it with the new limit.

**Optional: `--merge-sources`** (only meaningful for an `import` that selects ≥ 2 parts; `convert` has no such option). When the sources fit, the default is still per-part upload, and over the limit only the minimal merge is done; with `--merge-sources`, consecutive parts are merged into the **fewest** sources whether or not the limit is exceeded (audio and PDF are grouped independently, greedily, to ≤ 190 MiB per file; titles like `P08-P27｜Audio`, and the merged PDF's index page lists where each part starts in the merged audio).

```bash
bili2nb BV1xxxxxxxxx --part 8-27 --merge-sources
```

- It does **not change the job key**: if a job for the same video and selection exists (whether imported per part or merged), it is simply reused; to re-import merged, add `--force-new` (this creates 1 new notebook).
- If only 1 part is selected, the switch is ignored with a one-line notice.
- Trade-off: fewer sources (less fixed upload overhead, fewer resume checkpoints), but **on an unstable network a failed big upload costs more and can end up slower**: the whole big file is re-sent, and in NotebookLM a citation only points at the "merged audio", so you map it to a part with the time stamps on the PDF's index page. Whether it is faster: see [docs/V1.2_MERGE_SOURCES.md](docs/V1.2_MERGE_SOURCES.md) (Chinese).

### First use: work directory and Google sign-in

**Signing in is only needed for automatic upload.** The first time you run `bili2nb import ...` (or choose automatic upload in the default flow) it guides you, right after the conversion (you can also run `bili2notebooklm setup` any time); if you only convert, merge and upload by hand you never need this step:

1. **Work directory**: holds job records and temporary files. Press Enter for the default location, or type another path:
   - macOS default: `~/Library/Application Support/Bili2NotebookLM`
   - Windows default: `%APPDATA%\Bili2NotebookLM`
   - To change it later: run `bili2notebooklm setup` again, or `bili2notebooklm setup --work-dir D:\bili2nb`; the `BILI2NB_HOME` environment variable also works (highest priority).
2. **Google sign-in**: a browser opens and you sign in to Google yourself; the tool only keeps the signed-in state, which does not pass through this tool or enter any log. After that there is no need to sign in again (you are asked again when the sign-in expires). No manual cookie copying, and public Bilibili videos need no Bilibili cookie either.
   - It uses the **system browser** already installed, detected locally without network access: Chrome then Edge on macOS / Linux, Edge then Chrome on Windows; the `login-browser` row of `bili2nb doctor` shows what was found. **It never downloads a browser engine.**
   - To choose one: `bili2nb auth login --browser chrome` (or `msedge`).
   - **No Chrome / Edge found**: in an interactive terminal it says "install Chrome or Edge, or explicitly agree to download Playwright Chromium (about 170 MB)" and only downloads after you confirm; non-interactively it just fails with the way out and never downloads silently. You can also use `--browser chromium` explicitly (if the download fails, run the same command again; behind a proxy set `HTTPS_PROXY` first).
   - **Every sign-in uses a fresh, isolated browser profile** (the old one is first renamed to `browser_profile.bili2nb-old` and deleted only after a successful sign-in): verified on a real machine, a leftover Google session in the old profile made the SDK grab the cookies and close the window within seconds, without `__Secure-1PSIDTS`. When the sign-in page appears, finish signing in and wait until the NotebookLM home page is fully shown; do not close the window by hand.
   - **A failed sign-in does not destroy the existing one**: `storage_state.json` is backed up before signing in and the required cookies (including `__Secure-1PSIDTS`) are checked afterwards; if they are incomplete, the browser is closed, it times out (5 minutes by default) or you press Ctrl-C, that counts as "sign-in not completed", the original `storage_state.json` and old browser profile are restored automatically, and it says "your previous login is unchanged"; just run `bili2nb auth login` again. The tool only renames or deletes folders it named itself, never other folders you left there.
   - **The login window cannot reach Google** (the terminal shows `net::ERR_CONNECTION_CLOSED` or similar): a momentary cut is retried automatically up to 2 more times; if it still fails, the message says it is a network problem, not a browser problem. Check that this computer can open https://accounts.google.com in a guest window; a proxy or VPN must cover all programs (system proxy or TUN mode), not only a browser extension.
   - Linux needs a graphical desktop; on a headless server, sign in once on a machine that has one.
   - Reading an existing Google sign-in from your browser (`--browser-cookies`) is not supported for now: it would read all Google cookies in the browser, which is a larger privacy surface and runs into per-platform cookie encryption / permission issues; see the [login evaluation](docs/LOGIN_EVALUATION.md) (Chinese).

Non-terminal environments (scripts / `--json`) never prompt; a missing sign-in returns the error code `AUTH_REQUIRED`.

### Convert: get a ready-to-upload folder (`convert`, or step 1 of the default flow; no Google sign-in)

```bash
bili2notebooklm convert BV1VV4y1V7Pz --output ./out      # cache: ./out/<BV id>/P01_Title/{audio.m4a, keyframes.pdf, manifest.json}
                                                         # ready to upload: ./out/<BV id>-upload/P01 Title.m4a, P01 Title.pdf ...
```

`convert` works like `import`: with no part given it processes all parts. The per-part sub-folders (`<BV id>/P01_Title/`, each holding a file called `audio.m4a` / `keyframes.pdf`) are the **cache**: `import`, `retry` and `clean` rely on it, so leave it alone. The folder meant for people is the flat one next to it, **`<BV id>-upload/`**:

- One audio `P113 Part title.m4a` per part, plus `P113 Part title.pdf` when the part has a keyframe PDF; **never merged**, numbers are zero-padded (at least 3 digits) so sorting by name is playback order; single-part videos work the same way.
- Real files (hardlinks, copies when links are not possible; never symlinks), so deleting either side never damages the other.
- **Cumulative**: it lists every part of this BV that is currently converted OK in the cache, not just the ones you selected this time. `--part 1-50` followed by `--part 51-120` leaves all 120 in the folder.
- A rerun replaces only the files **it created itself** (listed in a hidden `.bili2nb-upload.json`, which also carries the Hidden attribute on Windows so Explorer does not show it by default); when you drag files into a knowledge base just select the audio and PDF files: `.bili2nb-upload.json` is bili2nb's own record and is not meant for upload. Anything else you put there is never removed or overwritten (a name clash gets a ` (2)` suffix). The root always holds the full per-part set; merged files live in the `merged/` subfolder (next section), which `convert` does not touch.
- A problem building this folder is only a warning: `convert` still succeeds (exit code 0) and the cache is intact. To skip it add `--no-upload-folder`. `--json` gains `upload_dir`, `upload_dir_url` and `upload_files` (name, path, size); the existing fields are unchanged.

`import` does the same local conversion and builds the same folder first, and only then checks the sign-in; if the upload fails, the error tells you the files can be uploaded by hand from that folder. When a successful import cleans its local files, the matching files in the folder (including those in `merged/`) go too (see "What happens to local files" below).

Other options: `--part N|a-b|a,b,c`, `--frames auto|slides|scene|none`, `--audio-only`, `--keep-files`, `--force-new` (create another notebook for the same video); `import` only: `--merge-sources` (see above).

### Merge into fewer files and upload by hand (the `merged` subfolder; `prepare`, no Google sign-in)

A NotebookLM notebook has a source limit (free account 50, paid accounts 300). One audio plus one PDF per part means 370 files for a 185-part video, which cannot all be dragged in. Use the "merge" step of the default flow (`bili2nb <URL>`, or the options `--merge --source-limit 300`), or `prepare` on its own:

```bash
bili2notebooklm prepare BV1VV4y1V7Pz [--part 1-20] [--source-limit 50] [--max-file-mb 190] [--merge-sources] [--json]
```

The result is the same folder, `<output>/<BV id>-upload/`:

- **The root**: every part's own file, kept as it is, nothing deleted or renamed.
- **`merged/`**: **only files that were merged** (parts that were not merged are not copied in). For example 185 parts with a limit of 300: the first 70 parts are merged in pairs, so `merged/` holds 35 audio + 35 PDF files, and the 230 files of P071 to P185 in the root stay unchanged.
- At the end it tells you how to upload: **first drag the 70 files in `merged/` into NotebookLM, then, from the root, drag P071 and everything after it (230 files)**; 300 files in total, within the limit. The root files of P001-P070 are not needed (they are inside the merged files).
- Each merged file is at most `--max-file-mb` (default 190; NotebookLM's own limit is 200). Merging uses aligned balanced groups (audio and PDF share the same boundaries). Names sort in playback order, e.g. `P001-P002 Title.m4a`.
- Merging again with other options first clears the old `merged/` content, so old and new files never mix; the files in `merged/` are listed in the hidden `.bili2nb-upload.json` too, `bili2nb clean` knows them, and files you put there yourself are never touched.
- When the file count is already within the limit the default flow says "no merging needed" (you can still insist on merging into fewer); `prepare` makes no `merged/` when everything fits, just drag the root files.

`prepare`'s `--source-limit` defaults to 50 (free account) while the default flow's merge defaults to 300; adjust either to match your account. `--merge-sources` merges into as few files as possible. The last two lines printed are the folder's path and its `file://` link: Cmd-click in macOS Terminal (Ctrl-click in Windows Terminal) opens it. `prepare` and the merge step neither read nor create any sign-in state and never touch the jobs database, so they work on a computer that never signed in.

> Windows note: the default folder, the ffmpeg hint and the sign-in flow are adapted for Windows, but the project has so far only been verified for real on macOS; please report problems you hit on Windows.

## Language

All messages (progress lines, errors and their fixes, `doctor`, prompts, `--help`) come in **English** and **Simplified Chinese**, chosen automatically:

1. The `BILI2NB_LANG` environment variable wins if set: `en` or `zh` (case-insensitive; `en_US`, `zh_CN`, `zh-Hans` … are accepted too).
2. Otherwise the system language: a Chinese locale gives Chinese; anything else, or if it cannot be detected, gives English. On macOS / Linux the order is `LC_ALL` > `LC_MESSAGES` > `LANG`; if those are unset or `C` on macOS, the first entry of the system's preferred languages is used; on Windows it is the display (UI) language.

```bash
BILI2NB_LANG=en bili2nb doctor        # force English for one command (Windows PowerShell: $env:BILI2NB_LANG = 'en')
```

The `--json` output keys and the error / status codes are identical in both languages; video titles are never translated. The installers follow the same rule for their work-directory question (the rest of the installer output is English). Not translated yet: the documents under `docs/` (Chinese only).

## For agents (non-interactive, resumable, headless)

Full conventions: [docs/AGENT_GUIDE.md](docs/AGENT_GUIDE.md) (Chinese). In short:

- Add `--json` to any command: one JSON line on stdout. Failures always have the shape `{"status":"failed","error_code","exit_code","retryable","message",…}`; an agent retries as-is when `retryable` is true.
- **Concurrency safety**: only one writing command (`convert`/`prepare`/`run`/`import`/`retry`) per video at a time. If another process holds the video, exit code **29** (`BUSY`, retryable); `--wait SECONDS` queues for it. The lock is an OS file lock, released automatically if the process dies.
- **Interrupt recovery**: SIGTERM / SIGHUP behave like Ctrl-C: the checkpoint is saved and the exit code is 130; `bili2nb retry <job_id>` resumes.
- **Converted, but upload is slow or failed**: `bili2nb artifacts <URL|BV> --output DIR --json` (offline, read-only, no login) returns absolute paths of every converted part's audio/PDF plus the `<BV>-upload/` and `merged/` file lists, so an agent can upload them through the NotebookLM web page in a real browser, without converting again. No artifacts yet: exit code **31**.
- **Verify the cloud**: `bili2nb verify <job_id> --json` reads the source list only and compares it with the job record (0 all READY / 22 missing or errored / 23 still processing).

## Dependencies

| Category | Dependency | Notes |
|---|---|---|
| Python | **≥ 3.11** | The full test suite passes in CI on 3.11 and 3.12 (Ubuntu, Windows; 3.12 on macOS); `uv tool install` picks 3.14 by default, the README install block on Ubuntu was verified with 3.14.4 passing `doctor` and a smoke test, and the dev machine also ran the full tests on 3.14.7; 3.13 / 3.15 not tried |
| System tools | **ffmpeg + ffprobe** (tried with 9.0.2) | Used to check the audio and transcode when necessary; not installed with the Python package; the macOS one-click installer downloads it, or install it yourself (PATH is checked first, then `~/.local/share/bili2nb/tools`) |
| Bilibili download | `yt-dlp` (Python package, locked at 2026.10.26, requires ≥ 2026.1.1) | Used as a library, **no separate yt-dlp command needed**; upgrade it when Bilibili changes |
| Automatic upload (**optional**, `bili2nb[upload]`) | `notebooklm-py[browser,impersonate]` **==0.8.6** (unofficial, MIT) | **Not** in the default install; brings playwright (sign-in only) and curl_cffi (required for uploads); `--browser chrome` uses the system Chrome, no download |
| Image processing | `opencv-python-headless`, `numpy`, `scenedetect` | See below |
| PDF | `reportlab` (generate), `pillow` (read image sizes), `pypdf` (check) | See below |
| Command line | `typer` | |

No Whisper / OCR / LLM dependencies. The default (core) install is mostly OpenCV and the other frame-processing libraries; the optional upload components add Playwright, curl_cffi and more (the real size is whatever `uv tool install` downloads; no fixed figure is quoted here).

## How convert turns a video into a "keyframe PDF"

1. **Download** (yt-dlp): only the **audio stream** (m4a/AAC) and a **video-only stream at ≤720p** (H.264 preferred, used only to grab frames; the whole video is neither merged nor kept).
2. **Audio** (ffprobe/ffmpeg): AAC/MP3 is **kept as is, not recompressed**; the duration (against truncation) and decodability are checked. It is transcoded only when the format is wrong or it exceeds NotebookLM's 200 MB limit (96 kbps then, **never truncating**); if it is still over the limit it fails clearly.
3. **Frame selection** (OpenCV, default `auto` mode): one frame every 2 seconds (3 seconds beyond 30 minutes) is decoded sequentially and shrunk to a 160×90 grey thumbnail, **ignoring the bottom 14% of the picture (burned-in subtitles)**:
   - The picture must be stable (change ≤1%) to count as "a stable slide"; a change >4% against the current page starts a new page, and the most complete stable state of the page is kept;
   - Fully black / solid frames are dropped; frames similar (≤2%) to one already kept count as duplicates;
   - If too few pages are detected (< video minutes / 2, at least 3), timed frames are added and a **warning** is given, so it never quietly passes as "no visuals";
   - At most 150 frames; more are thinned evenly.
   - **PySceneDetect is only used in `--frames scene` mode** (AdaptiveDetector); if it fails the tool falls back to timed frames with a warning.
4. **Images**: at the selected times, OpenCV grabs the **full frame at native resolution** (usually 1280×720) from the video and stores it as JPEG (quality 88).
5. **PDF** (ReportLab): a cover (title, uploader, original video link, duration, screenshot count; CJK text uses an **embedded font subset**) + one screenshot per page, with a **clickable timestamp** at the top (jumps back to that time on Bilibili) and bookmarks; the JPEG is embedded as is, without further resizing or recompression. pypdf then reopens it to check the page count, size and cover text.

## Controlling the size

- **Audio**: not compressed on purpose; the size is that of Bilibili's audio stream (about 130–320 kbps measured: 6 MB for 6 minutes, 47 MB for 20 minutes, 37 MB for 38 minutes). The limit is 200 MB; the bitrate is only lowered when it is exceeded.
- **PDF**: we chose **readability first and do not cut quality to save size**. The size is about screenshot count × 140–240 KB (measured: 14 frames 2.3 MB, 42 frames 10 MB). Only a few things control it: the 150-page cap, near-duplicate removal, the frame interval, and using only the ≤720p stream; the worst case is about 150 × 240 KB ≈ 36 MB, well under the 200 MB limit.
- Uploads use resumable 2 MB chunks, so big files get through even on an unstable network.

## What happens to local files

After a successful `import`, the local audio / keyframe PDF are no longer needed and the tool **cleans them up automatically** so the disk does not fill up:

- **When**: after the whole job has completed **and the cloud notebook has been checked to contain every recorded source** (multi-part: all sources present and READY; single part: the source ids are in the notebook). If the check does not pass, **nothing is cleaned**: the files are kept with a warning. Cleaning happens at the very end of the job, not while uploading.
- **What**: only the part folders **this job used** (including ones reused from the cache), `_merged/` for merged sources, and the emptied batch manifest and `<BV>/` folder. **Parts of the same `<BV>/` that were not selected this time** (for example ones you made earlier with `convert`) and unrelated files are **left untouched**, and the batch manifest is only rewritten to describe the remaining parts; importing other parts therefore never deletes what you made with `convert`. Every path to delete must be inside the output root; symlinks and paths outside it are skipped. A cleaning error is only a warning and never turns a successful import into a failure.
- **The `<BV id>-upload/` folder**: when the part folders are cleaned, the files in this folder that **bili2nb itself wrote and that point at a removed part** go too (all of them when `<BV>/` is emptied); anything else you put there is never touched, and the folder itself stays when something else is in it. The files are hardlinks, so deleting either side never damages the other.
- **Not cleaned**: with `--keep-files` or `--output` (you clearly want the files); failed / interrupted jobs (`retry` needs the files); repeated imports that just return an existing notebook.
- **Seeing the result**: `--json` has `cleanup` (`status`: `done` / `skipped` / `kept` / `failed_verify`, `freed_bytes`, `removed`, `kept_other_parts`), and normal output has a line saying how much space was freed.
- **Cleaning leftovers by hand**: old jobs replaced by a new one after a failure, and files left because the cloud check did not pass, can be cleaned with `clean`:

```bash
bili2notebooklm clean               # only list (preview), delete nothing
bili2notebooklm clean --dry-run     # same, spelled out (cannot be combined with --yes: that is an error and nothing is deleted)
bili2notebooklm clean --yes         # really delete what was listed
bili2notebooklm clean <job_id> --yes   # only this job (the only way to clean "the newest failed job")
bili2notebooklm clean --json        # machine-readable (stdout is a single JSON document)
```

  `clean` never touches: running jobs, the newest failed job that can still be `retry`-ed (unless you name its job id), locations kept by `--keep-files` / `--output`, or anything outside the output root; it only updates `files_cleaned` in the job database. `clean` does not use the network and does not check the cloud, so files left because the cloud check failed are only deleted when you name the job id.

## What to do after a failure

Job state is stored in your work directory (see above for the default; the file is `jobs.sqlite`; `bili2notebooklm setup` or the `BILI2NB_HOME` environment variable can move it).

```bash
bili2notebooklm jobs                 # list past jobs
bili2notebooklm status <job_id>      # show one job
bili2notebooklm retry <job_id>       # continue from the last checkpoint, no second notebook / re-upload
```

For rate limiting and network errors the tool retries automatically up to 8 times (waits of 2, 4, 8, 16, 30, 30, 30 s plus a little jitter); if it still fails, the job is kept for you to `retry`. Read-only requests such as listing a notebook's sources have their own internal retries (up to 6; that large response often drops mid-way on notebooks with many sources) and the list is read in full only once per run. Ctrl-C marks the job interrupted, which can also be `retry`-ed. The underlying cause is shown as `detail` by `bili2nb status <job_id>`, and the full story is in `logs/<job_id>.log` in the work directory (no cookies or tokens).

### Upload components not installed (UPLOAD_COMPONENT_MISSING, exit code 32)

The default install has no automatic upload. When upload is chosen (`import`, `run --upload`) the tool **finishes the conversion first**, then exits with 32 and prints the install command and the `upload_dir`; in `--json`, `retryable` is `false` (retrying is pointless until the upload components are installed). Once installed, `bili2nb retry <job_id>` (or another `import`) continues without converting again.

### Sign-in expired (AUTH_REQUIRED, exit code 20)

`bili2nb <URL>` (the default flow when you do not choose upload) and `convert` are unaffected; `import` (or choosing automatic upload) checks the sign-in after the conversion and reports `AUTH_REQUIRED`; the converted files are still there, ready to upload by hand. Fix:

```bash
bili2notebooklm auth login --browser chrome
bili2notebooklm retry <job_id>       # or simply import again
```

### Exit codes

| Code | Meaning | Code | Meaning |
|---|---|---|---|
| 10 | Invalid URL | 21 | Creating the notebook failed |
| 11 | Video unavailable | 22 | Upload failed |
| 12 | Media processing failed | 23 | Source did not become READY |
| 13 | ffmpeg or another tool missing | 24 | Rate limited |
| 14 | Not enough disk space | 25 | Network error |
| 20 | Sign-in needed again | 26 | SDK version / interface incompatible (stopped safely before any cloud write, see the [SDK private-API list](docs/SDK_PRIVATE_API.md), Chinese) |
| 27 | Source count / size over the account limit (does not fit even with merged parts; **no notebook was created**) | 30 | Job not found |
| 28 | The video's parts do not match the existing job record (re-import with `--force-new`) | 130 | Interrupted by the user |
| 29 | Another bili2nb process is already working on the same video (retryable; add `--wait SECONDS` to queue) | 31 | No artifacts for this video yet (run convert first; returned by `artifacts`) |
| 1 | Internal error | 32 | The optional automatic-upload components are not installed (the conversion is done and kept; install `bili2nb[upload]` as told and retry) |

## Credentials and privacy

- **Google sign-in**: done by you in the browser; pasting cookies by hand is neither needed nor accepted. The signed-in state is stored by `notebooklm-py` in `~/.notebooklm/profiles/<profile>/storage_state.json` (Windows: `%USERPROFILE%\.notebooklm\...`; the `NOTEBOOKLM_HOME` environment variable changes the location). That file is effectively your login credential: **this tool does not read its contents, print or copy it**, and there are no cookies in the job database or the `--json` output.
- **Bilibili**: only public videos are processed, and the download uses no login information.
- **Expired sign-in**: `import` (or choosing automatic upload in the default flow) reports `AUTH_REQUIRED` (exit code 20) after the conversion and before uploading; `convert` and the default flow without upload are unaffected. Run `bili2nb setup` (or `bili2nb auth login`) to sign in again, then `bili2nb retry <job_id>`.
- **Never commit or share**: `~/.notebooklm/`, `storage_state*.json`, `*cookies*`, `.env*`, `jobs.sqlite`, the work directory, downloaded audio / video, generated PDFs, logs, screenshots containing real notebook links. `.gitignore` covers them and there is an automated test.
- See [SECURITY.md](SECURITY.md) for vulnerability reporting, credential protection and the risks of an unofficial API.

## Known limitations

- NotebookLM's per-file upload limit is 200 MB; audio over the limit fails with a clear error.
- When uploading a somewhat larger file, the connection may be cut at the last step while **the server has often already accepted it**. The tool waits and checks the cloud instead of blindly re-uploading; stuck empty-shell sources left behind by a failure (only ones this tool uploaded itself, with the same name, in state PREPARING/ERROR) are cleaned up automatically, and READY sources and other files are never deleted.
- A notebook created by this tool is never deleted automatically; delete it in the NotebookLM web app if you want to.
- Keyframe selection is heuristic (stable-slide detection, falling back to timed frames with a warning), so it does not cover every kind of video.
- Out of V1 scope: remote control, bots, a GUI, a browser extension, local transcription / OCR.

## Development

```bash
uv run pytest -q      # everything offline by default
uv run ruff check src tests
```

Tests are offline by default (sockets are disabled); real NotebookLM verification needs an explicit `--live` and the user's consent. The acceptance record is in `docs/TEST_REPORT.md`, environment and SDK facts in `docs/ENVIRONMENT.md`, and the development log in `docs/DEV_LOG.md` (these documents are in Chinese).

## License

[MIT](LICENSE) © 2026 Ziwei Zhao.

This tool is not affiliated with Google or Bilibili; the NotebookLM part relies on an unofficial library, so judge the risk of use yourself and follow the relevant terms of service.
