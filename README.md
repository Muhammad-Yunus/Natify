<h1 align="center">Natify</h1>

<p align="center">
  <strong>Turn any local web app into a native Windows desktop app.</strong><br/>
  One command scaffolds a Node-bundled local server, a system-tray launcher, and a compiled <code>.exe</code>.
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white" />
  <img alt="Platform" src="https://img.shields.io/badge/Platform-Windows-0078D6?logo=windows&logoColor=white" />
  <img alt="Runtime" src="https://img.shields.io/badge/Runtime-Node.js-339933?logo=node.js&logoColor=white" />
  <img alt="Bundle" src="https://img.shields.io/badge/Bundler-esbuild-FFCF00?logo=esbuild&logoColor=black" />
  <img alt="Compiler" src="https://img.shields.io/badge/Compiler-.NET%20csc.exe-512BD4?logo=dotnet&logoColor=white" />
  <img alt="Shell" src="https://img.shields.io/badge/Shell-PowerShell-5391FE?logo=powershell&logoColor=white" />
  <img alt="Status" src="https://img.shields.io/badge/Status-Active-success" />
</p>

---

## Why Natify?

Web apps usually need a browser tab, a dev server, and manual cleanup. Natify packages a
Node/Vite app into something that feels like a native desktop program:

- **One command** — point it at a repo, confirm the detected values, done.
- **No Electron** — uses your installed Edge/Chrome in app mode, so bundles stay small.
- **Matched title bar** — on Edge, the window frame color is tinted from `<meta name="theme-color">`, a CSS theme variable (`--accent`/`--primary`/`--brand`/`--theme`, or `--color-*` shade 600/500 in `src/**/*.css`), the dominant saturated color in `src` (fallback), or `--accent` at generate time via a generated theme extension (Chrome `--app` ignores themes).
- **Tray-native** — single instance, dedicated browser profile, clean server shutdown on exit.
- **Safe by design** — validates the target repo and stops with an explicit missing-items list instead of guessing.

## Features

| Feature | Description |
| --- | --- |
| Auto-detection | App name, title, port, health path and server entry detected from the target repo |
| Bundled server | `build.mjs` bundles the server entry into `native/server.cjs` via esbuild |
| Icon pipeline | `render-icon.html` → headless browser screenshot → PNG → multi-size `.ico` |
| Single-instance | Named mutex per app prevents accidental duplicate launches |
| Matched window color | Edge `--app` frame tinted from `meta[name="theme-color"]`, CSS theme variable in `src/**/*.css`, dominant saturated color in `src` (fallback), or `--accent` via a generated theme extension (`native/theme/manifest.json`, loaded with `--load-extension`) |
| Isolated profile | Per-app Edge/Chrome user-data dir with a unique folder name (separate from the user's browser; gives each app its own taskbar button and icon) |
| Health-gated launch | Server starts, health endpoint is polled, then the window opens |
| Tray controls | Open / Exit menu, auto-shutdown when the app window closes |
| Idempotent | Re-running rewrites managed files, preserves existing `.gitignore` and `build:native` |

## Requirements

- **OS:** Windows 10/11
- **Python:** 3.10+
- **Node.js:** `node` available in `PATH`
- **Target repo:**
  - `package.json` with a `scripts.build` that produces `dist/`
  - a server entry with a `listen()` call (default: `server.ts`)
  - `esbuild` as a dependency
  - an icon source at `native/icon.svg` or `public/favicon.svg`
- **Toolchain:** Edge or Chrome, .NET Framework `csc.exe`, PowerShell

## Installation

Run the dependency installer once. It detects each tool automatically, and for
anything missing it asks whether to install via `winget`/`choco`/`scoop` or to
point at an existing executable. Resolved paths are saved to
`natify.config.json` (gitignored) and used by `natify.py` and the generated
build script.

```powershell
# Windows wrapper (bootstraps Python if needed)
.\install.ps1

# or directly with Python
python install.py

# report status only, no prompts or installs
python install.py --check

# auto-install everything missing with the detected package manager
python install.py --install

# auto-install without per-command confirmation
python install.py --install --yes

# custom trace log path / installer timeout (seconds)
python install.py --log C:\temp\natify-install.log --timeout 600
```

For the PowerShell wrapper, pass the same switches (`.\install.ps1 -Check`,
`-Install`, `-Yes`, `-LogPath ...`).

Checked dependencies: Python 3.10+, Node.js, npm, PowerShell, .NET Framework
`csc.exe`, and Edge/Chrome.

### Safety and traceability

- **Nothing installs silently** — package-manager commands are shown and require
  `y` confirmation unless `--yes` is passed explicitly.
- **Never blocks the installer** — failed or declined installs fall back to
  pointing at an executable or skipping.
- **Config is resilient** — a corrupt `natify.config.json` is backed up to
  `.bak` and rebuilt; writes are atomic (`.tmp` + replace); missing configured
  paths are dropped with a warning.
- **Install commands are bounded** — they run with a timeout, output is streamed
  live, and the process tree is terminated on timeout.
- **Comprehensive logging** — every run appends timestamped details to
  `install.log` (gitignored, rotated to `install.log.1` above 2 MB): platform,
  user, arguments, each detection candidate and why it was accepted/rejected,
  probe commands with exit codes, user choices, exact install commands with
  duration/exit code/output, timeouts, and any unexpected exception with a full
  traceback.
- **Ctrl+C is safe** — interrupted runs still save the config resolved so far
  and log the interruption.

## Quick Start

```powershell
# generate the native wrapper for a web app repo
python natify.py ..\my-app

# non-interactive
python natify.py ..\my-app --name "My App" --port 5173 --yes
```

Then, from the generated app's root:

```powershell
npm install
npm run build:native
```

Output: `native\<App>Studio.exe`.

### CLI Options

| Option | Default | Description |
| --- | --- | --- |
| `path` | prompt / cwd | Target repo path |
| `--name` | package name / title | App display name |
| `--port` | detected / `3000` | Default local server port |
| `--health` | detected / `/api/health` | Health check path |
| `--server-entry` | `server.ts` | Server entry file |
| `--exe` | `<Slug>Studio` | EXE base name (without `.exe`) |
| `--accent` | auto-detected | Title bar color override (`#RRGGBB`); default reads `<meta name="theme-color">`, then CSS theme variables, then the dominant saturated color in `src`, at generate time |
| `--yes` | — | Skip confirmation prompt |

The generated launcher accepts `--shutdown` to close a running instance.

## Project Structure

```text
Natify/
├── natify.py                  # CLI generator + target validation
├── install.py                 # dependency detection / install / path pointing
├── install.ps1                # Windows bootstrap for install.py (Python check first)
├── natify.config.json         # resolved tool paths (gitignored)
├── README.md
├── .gitignore
└── templates/
    ├── Launcher.cs.tmpl       # C# tray/launcher app (mutex, browser, server lifecycle)
    ├── build.mjs.tmpl         # esbuild bundle + icon render + csc compile
    ├── make-icon.ps1          # PNG → multi-size .ico
    ├── render-icon.html       # icon.svg → PNG via headless browser
    └── README.md.tmpl         # README generated into the target app
```

### Generated target layout

```text
<target-repo>/
├── native/
│   ├── Launcher.cs            # managed by Natify
│   ├── build.mjs              # managed by Natify
│   ├── make-icon.ps1          # managed by Natify
│   ├── render-icon.html       # managed by Natify
│   ├── README.md              # managed by Natify
│   ├── icon.svg               # provided by app (or copied from public/favicon.svg)
│   ├── server.cjs             # build output (gitignored)
│   ├── icon.png               # build output (gitignored)
│   ├── <Slug>.ico             # build output (gitignored)
│   ├── <Exe>.exe              # build output (gitignored)
│   └── theme/manifest.json    # generated Edge theme extension (only when a color is detected)
├── dist/                      # app frontend build
└── .gitignore                 # generated outputs appended
```

The runtime browser profile lives outside the repo at `%LOCALAPPDATA%\<Exe>\<Exe>-profile\`
(the folder name is unique per app so Edge/Chrome gives each app its own taskbar icon).

## System Architecture

```mermaid
flowchart LR
    subgraph CLI["Natify CLI (Python)"]
        A[natify.py] --> B[Validate target repo]
        B --> C[Render templates]
        C --> D[Patch package.json & .gitignore]
    end

    D --> E[native/ files in target repo]

    subgraph BUILD["Build pipeline (Node)"]
        E --> F[esbuild → server.cjs]
        E --> G[headless Edge/Chrome → icon.png]
        G --> H[make-icon.ps1 → .ico]
        F --> I[csc.exe → AppStudio.exe]
        H --> I
    end

    subgraph RUN["Runtime (AppStudio.exe)"]
        I --> J[Start node server.cjs]
        J --> K[Poll health endpoint]
        K --> L[Open Edge/Chrome --app mode]
        L --> L2[Edge: --load-extension native/theme if color set]
        L2 --> M[Tray icon: Open / Exit]
        M --> N[Shutdown server when browser process exits]
    end
```

### Lifecycle

1. **Generate** — `natify.py` validates the target, renders templates with app-specific values
   (name, title, port, env var, health path, slug, icon resource, EXE name), patches
   `package.json` (`build:native`) and `.gitignore`.
2. **Build** — `build.mjs` bundles the server with esbuild, generates the icon, and compiles
   `Launcher.cs` into a typecheck-free `.NET` executable with an embedded icon resource.
3. **Run** — the EXE takes a per-app mutex, starts `server.cjs`, waits for the health path,
   then opens an app-mode browser window bound to a dedicated profile (with the generated
   theme extension on Edge). A tray icon provides Open / Exit; the launcher tracks the browser
   process by its `--app=<url>` command line and shuts the server down when it exits.

## Tech Stack

| Layer | Technology |
| --- | --- |
| Generator | Python 3.10+ (stdlib only) |
| Launcher | C# (.NET Framework, WinForms, System.Drawing, System.Net.Http, System.Management) |
| Server bundle | Node.js, esbuild (`cjs`, target `node22`) |
| UI runtime | Edge or Chrome `--app` mode |
| Icon pipeline | HTML/CSS, PowerShell, headless browser screenshot |
| Build orchestration | Node.js ESM script, PowerShell, `csc.exe` |

## How to Build

Natify ships as a script — no compilation step is required for the CLI itself.

```powershell
# syntax check
python -m py_compile natify.py
```

To produce the native wrapper for an app:

```powershell
# 1. scaffold
python natify.py ..\my-app --yes

# 2. build the app frontend + native wrapper
cd ..\my-app
npm install
npm run build:native
```

`npm run build:native` expands to `vite build && node native/build.mjs` and produces
`native\<Exe>.exe`.

> Close a running launcher (or run `AppStudio.exe --shutdown`) before rebuilding — the EXE
> file is locked while running.

## How to Deploy

Natify is distributed directly from source. The generated artifact is a standalone folder:

1. **Build** the target app (`npm run build:native`).
2. **Ship** the app root or a package containing:
   - `native/<Exe>.exe`
   - `native/server.cjs`
   - `native/dist` (or a `dist/` folder next to the EXE)
   - `native/<Slug>.ico` (optional, embedded in EXE)
3. **Run** `<Exe>.exe` on a Windows machine with Node.js in `PATH`.
4. **Configure** port via the per-app env var (e.g. `MYAPP_PORT`) or `PORT`; default is the
   detected port.
5. **Data** is stored in the launcher's working directory, matching the web app's normal
   runtime behavior.

For versioned releases, tag the repo and attach the generated `native/` output or the packaged
folder to the release.

## License

No license file is present in this repository yet. Add one before distributing.
