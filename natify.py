#!/usr/bin/env python3
"""Generate a native/ Windows web-app wrapper for a repo.

Scaffolds a Node-bundled local server launcher (Edge/Chrome app mode + tray)
similar to ZYNQ-Programmable-Studio/native. Validates the target repo before
writing, and stops with missing-item errors instead of guessing.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
CONFIG_PATH = Path(__file__).resolve().parent / "natify.config.json"
TEMPLATE_FILES = {
    "Launcher.cs.tmpl": "Launcher.cs",
    "build.mjs.tmpl": "build.mjs",
    "make-icon.ps1": "make-icon.ps1",
    "render-icon.html": "render-icon.html",
    "README.md.tmpl": "README.md",
}
DEFAULT_HEALTH = "/api/health"
DEFAULT_SERVER_ENTRY = "server.ts"
DEFAULT_PORT = 3000
NATIVE_BUILD_SCRIPT = "vite build && node native/build.mjs"


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def prompt(label: str, default: str | None = None) -> str:
    suffix = f" [{default}]" if default else ""
    try:
        value = input(f"{label}{suffix}: ").strip()
    except EOFError:
        return default or ""
    return value or (default or "")


def normalize(path: str | Path) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(str(path)))).resolve()


def load_package_json(target: Path) -> dict:
    path = target / "package.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def detect_title(target: Path) -> str | None:
    candidates = [target / "dist" / "index.html", target / "index.html"]
    for index in candidates:
        if not index.is_file():
            continue
        try:
            html = index.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        m = re.search(r"<title>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
        if not m:
            continue
        title = re.sub(r"\s+", " ", m.group(1)).strip()
        if title:
            return title
    return None


THEME_VAR_RE = re.compile(r"(?:^|[-_])(accent|primary|brand|theme)(?:[-_]|$)")
PALETTE_PREFERRED_SHADES = ("600", "500")


def collect_css_vars(target: Path) -> list[tuple[str, str]]:
    sources: list[str] = []
    for index in (target / "dist" / "index.html", target / "index.html"):
        if index.is_file():
            html = read_text(index)
            for m in re.finditer(r"<style[^>]*>(.*?)</style>", html, re.IGNORECASE | re.DOTALL):
                sources.append(m.group(1))
    css_files: list[Path] = []
    src_dir = target / "src"
    if src_dir.is_dir():
        css_files.extend(sorted(src_dir.rglob("*.css")))
    for css_file in css_files:
        sources.append(read_text(css_file))
    found: list[tuple[str, str]] = []
    for css in sources:
        for m in re.finditer(r"(--[A-Za-z0-9_-]+)\s*:\s*#([0-9a-fA-F]{3,8})\b", css):
            name = m.group(1).lower()
            value = parse_hex_color(m.group(2))
            if value:
                found.append((name, value))
    return found


SOURCE_COLOR_EXTS = {".ts", ".tsx", ".js", ".jsx", ".css", ".html"}


def collect_source_colors(target: Path) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    files: list[Path] = [target / "index.html"]
    src_dir = target / "src"
    if src_dir.is_dir():
        files.extend(sorted(p for p in src_dir.rglob("*") if p.is_file() and p.suffix.lower() in SOURCE_COLOR_EXTS))
    for path in files:
        if not path.is_file():
            continue
        text = read_text(path)
        for m in re.finditer(r"#([0-9a-fA-F]{6})\b", text):
            r, g, b = (int(m.group(1)[i:i + 2], 16) / 255 for i in (0, 2, 4))
            hi, lo = max(r, g, b), min(r, g, b)
            sat = 0.0 if hi == 0 else (hi - lo) / hi
            if sat >= 0.35 and 0.2 <= hi <= 0.95:
                key = "#" + m.group(1).lower()
                counts[key] = counts.get(key, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


def detect_theme_color_with_source(target: Path) -> tuple[str | None, str | None]:
    candidates = [target / "dist" / "index.html", target / "index.html"]
    for index in candidates:
        if not index.is_file():
            continue
        html = read_text(index)
        m = re.search(r"<meta[^>]+name=[\"']theme-color[\"'][^>]*>", html, re.IGNORECASE)
        if not m:
            continue
        c = re.search(r"content=[\"']#?([0-9a-fA-F]{3,8})[\"']", m.group(0), re.IGNORECASE)
        if c:
            value = parse_hex_color(c.group(1))
            if value:
                return value, f'meta[name="theme-color"] ({index.relative_to(target).as_posix()})'
    css_vars = collect_css_vars(target)
    if css_vars:
        for name, value in css_vars:
            if THEME_VAR_RE.search(name):
                return value, f"CSS variable {name}"
        for shade in PALETTE_PREFERRED_SHADES:
            suffix = "-" + shade
            for name, value in css_vars:
                if name.startswith("--color-") and name.endswith(suffix):
                    return value, f"CSS variable {name}"
    source_colors = collect_source_colors(target)
    if source_colors:
        color, count = source_colors[0]
        return color, f"dominant color in src ({count}x {color})"
    return None, None


def detect_theme_color(target: Path) -> str | None:
    return detect_theme_color_with_source(target)[0]


def parse_hex_color(raw: str) -> str | None:
    value = raw.strip().lstrip("#").lower()
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    if len(value) != 6 or any(ch not in "0123456789abcdef" for ch in value):
        return None
    return "#" + value


def rgb_tuple(hex_color: str) -> list[int]:
    value = hex_color.lstrip("#")
    return [int(value[i:i + 2], 16) for i in (0, 2, 4)]


def write_theme_extension(native_dir: Path, app_name: str, hex_color: str) -> Path:
    rgb = rgb_tuple(hex_color)
    luminance = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
    text = [255, 255, 255] if luminance < 140 else [17, 17, 17]
    colors = {
        "frame": rgb,
        "frame_inactive": rgb,
        "tab_text": text,
        "tab_background_text": text,
    }
    theme_dir = native_dir / "theme"
    theme_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "manifest_version": 3,
        "name": f"{app_name} Theme",
        "version": "1.0",
        "theme": {"colors": colors},
    }
    (theme_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return theme_dir


def slugify(name: str) -> str:
    parts = re.findall(r"[A-Za-z0-9]+", name)
    if not parts:
        return "WebApp"
    return "".join(p[:1].upper() + p[1:] for p in parts)


def exe_name_from_slug(slug: str) -> str:
    return slug + "Studio" if not slug.lower().endswith("studio") else slug


def port_is_listening(port: int, host: str = "127.0.0.1") -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.4)
            return sock.connect_ex((host, port)) == 0
    except OSError:
        return False


def find_running_launcher(exe: str) -> str | None:
    if os.name != "nt":
        return None
    try:
        out = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    wanted = f"{exe.lower()}.exe"
    for line in out.splitlines():
        parts = [p.strip().strip('"') for p in line.split(",")]
        if parts and parts[0].lower() == wanted:
            return parts[0]
    return None


def lock_native_dir_warnings(native_dir: Path, exe: str, port: int) -> list[str]:
    warnings: list[str] = []
    running = find_running_launcher(exe)
    if running:
        warnings.append(f"{running} is running; close it or run `--shutdown` before rebuilding (EXE is locked)")
    if port_is_listening(port):
        warnings.append(f"port {port} is already in use; the new server may fail to bind or health check may hit another app")
    return warnings


def detect_port(server_text: str) -> int:
    patterns = (
        r"process\.env\.PORT\s*\)\s*\|\|\s*(\d+)",
        r"process\.env\.PORT\s*,\s*(\d+)",
        r"process\.env\.PORT\s*\?\?\s*(\d+)",
        r"PORT\s*=\s*(\d+)",
    )
    for pattern in patterns:
        m = re.search(pattern, server_text)
        if m:
            return int(m.group(1))
    return DEFAULT_PORT


def detect_health(server_text: str) -> str:
    for candidate in ("/api/health", "/health", "/api/status"):
        if candidate in server_text:
            return candidate
    return DEFAULT_HEALTH


def configured_path(key: str) -> str | None:
    if not CONFIG_PATH.is_file():
        return None
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    paths = data.get("paths") if isinstance(data, dict) else None
    value = paths.get(key) if isinstance(paths, dict) else None
    if isinstance(value, str) and value.strip() and Path(value).is_file():
        return value
    return None


def command_exists(name: str) -> bool:
    return configured_path(name) is not None or shutil.which(name) is not None


def find_powershell() -> str | None:
    configured = configured_path("powershell")
    if configured:
        return configured
    windir = os.environ.get("WINDIR", r"C:\Windows")
    path = Path(windir) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if path.is_file():
        return str(path)
    return shutil.which("powershell") or shutil.which("pwsh")


def find_browser() -> str | None:
    configured = configured_path("browser")
    if configured:
        return configured
    candidates = [
        os.path.join(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("PROGRAMFILES", r"C:\Program Files"), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("PROGRAMFILES", r"C:\Program Files"), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return c
    return shutil.which("msedge") or shutil.which("chrome")


def find_csc() -> str | None:
    configured = configured_path("csc")
    if configured:
        return configured
    windir = os.environ.get("WINDIR", r"C:\Windows")
    path = Path(windir) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    if path.is_file():
        return str(path)
    path = Path(windir) / "Microsoft.NET" / "Framework" / "v4.0.30319" / "csc.exe"
    return str(path) if path.is_file() else shutil.which("csc")


def has_dist_script(pkg: dict) -> bool:
    scripts = pkg.get("scripts")
    return isinstance(scripts, dict) and isinstance(scripts.get("build"), str) and bool(scripts.get("build").strip())


def has_dep(pkg: dict, name: str) -> bool:
    for key in ("dependencies", "devDependencies"):
        deps = pkg.get(key)
        if isinstance(deps, dict) and name in deps:
            return True
    return False


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def collect_checks(target: Path, server_entry: str) -> tuple[list[str], list[str], dict]:
    missing: list[str] = []
    warnings: list[str] = []
    info: dict[str, str | int] = {}

    pkg_path = target / "package.json"
    pkg = load_package_json(target)
    if not pkg_path.is_file():
        missing.append("package.json (not found)")
    elif not pkg:
        missing.append("package.json (unreadable/invalid JSON)")

    server_path = target / server_entry
    server_text = ""
    if not server_path.is_file():
        missing.append(f"{server_entry} (server entry not found)")
    else:
        server_text = read_text(server_path)
        if "express" not in server_text.lower() and "listen(" not in server_text:
            warnings.append(f"{server_entry} does not obviously look like a local HTTP server (no express/listen detected)")
        if "listen(" not in server_text:
            missing.append(f"{server_entry} has no listen() call; natify needs a local server entry")

    index_path = target / "index.html"
    if not index_path.is_file():
        warnings.append("index.html not found (ok for some setups, but native build expects dist/index.html after build)")

    if pkg and not has_dist_script(pkg):
        missing.append("package.json scripts.build (required to produce dist/)")

    dist_dir = target / "dist"
    if not dist_dir.is_dir():
        warnings.append("dist/ not found yet (run npm run build before node native/build.mjs)")

    if pkg and not has_dep(pkg, "esbuild") and not (target / "node_modules" / "esbuild").exists():
        warnings.append("esbuild not found in package.json/node_modules; native/build.mjs imports esbuild")

    icon = target / "native" / "icon.svg"
    icon_fallback = target / "public" / "favicon.svg"
    if not icon.is_file() and not icon_fallback.is_file():
        missing.append("icon source (need native/icon.svg or public/favicon.svg)")
    else:
        info["icon"] = str(icon if icon.is_file() else icon_fallback)

    node = configured_path("node") or shutil.which("node")
    if not node:
        missing.append("node.exe (Node.js not found in PATH; run install.py or pass --node)")
    else:
        info["node"] = node
    npm = configured_path("npm") or shutil.which("npm")
    if not npm:
        warnings.append("npm not found in PATH (needed to build dist)")
    else:
        info["npm"] = npm
    powershell = find_powershell()
    if not powershell:
        missing.append("powershell.exe (PowerShell not found)")
    else:
        info["powershell"] = powershell
    csc = find_csc()
    if not csc:
        missing.append("csc.exe (.NET Framework C# compiler not found)")
    else:
        info["csc"] = csc
    browser = find_browser()
    if not browser:
        missing.append("Edge/Chrome executable (needed to render icon during native build)")
    else:
        info["browser"] = browser

    for name in TEMPLATE_FILES:
        if not (TEMPLATE_DIR / name).is_file():
            missing.append(f"natify template missing: {TEMPLATE_DIR / name}")

    name = (pkg.get("name") if isinstance(pkg.get("name"), str) else None) or detect_title(target) or target.name
    title = detect_title(target) or name
    info["name"] = name
    info["title"] = title
    generic_names = {"react-example", "web-app", "my-app", "newapp", "untitled", "app", "example"}
    if name.lower() in generic_names or re.fullmatch(r"[a-z0-9]+-example", name.lower()):
        warnings.append(f"package.json name '{name}' looks like a template; pass --name <App Name> so the EXE/mutex/port env are named after the real app")
    info["port"] = detect_port(server_text) if server_text else DEFAULT_PORT
    info["health"] = detect_health(server_text) if server_text else DEFAULT_HEALTH
    return missing, warnings, info


def render_template(text: str, mapping: dict[str, str]) -> str:
    out = text
    for k, v in mapping.items():
        out = out.replace(k, v)
    return out


def ensure_gitignore(target: Path, slug: str, exe: str) -> bool:
    path = target / ".gitignore"
    entries = [
        "native/icon.png",
        f"native/{slug}.ico",
        "native/server.cjs",
        f"native/{exe}.exe",
        "native/.icon-profile/",
        f"native/{slug}-profile/",
        "native/dist",
    ]
    lines: list[str] = []
    if path.is_file():
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    existing = {line.strip() for line in lines}
    changed = False
    for entry in entries:
        if entry not in existing:
            lines.append(entry)
            existing.add(entry)
            changed = True
    if changed:
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return changed


def ensure_build_prerequisites(target: Path) -> list[str]:
    path = target / "package.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return []
    scripts = data.get("scripts")
    if not isinstance(scripts, dict):
        scripts = {}
        data["scripts"] = scripts
    notes: list[str] = []
    changed = False
    if "build" not in scripts:
        pkg_mgr = "package-lock.json" if (target / "package-lock.json").is_file() else None
        scripts["build"] = "vite build"
        notes.append("added scripts.build = 'vite build' (adjust if your build command differs)")
        changed = True
    deps_ok = any(
        isinstance(data.get(key), dict) and "esbuild" in data[key]
        for key in ("dependencies", "devDependencies")
    )
    if not deps_ok:
        data.setdefault("devDependencies", {})["esbuild"] = "^0.25.0"
        notes.append("added esbuild to devDependencies (run npm install)")
        changed = True
    if changed:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return notes


def ensure_package_script(target: Path) -> str:
    path = target / "package.json"
    if not path.is_file():
        return "no package.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return "no package.json"
    scripts = data.get("scripts")
    if not isinstance(scripts, dict):
        scripts = {}
        data["scripts"] = scripts
    current = scripts.get("build:native")
    if isinstance(current, str) and current.strip():
        return f"kept existing (`{current}`)" if current != NATIVE_BUILD_SCRIPT else "already set"
    scripts["build:native"] = NATIVE_BUILD_SCRIPT
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return "added"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Generate native/ Windows wrapper for a local web app repo.")
    ap.add_argument("path", nargs="?", help="Target repo path (default: prompt, then current directory)")
    ap.add_argument("--name", help="App display name")
    ap.add_argument("--port", type=int, help="Default local server port")
    ap.add_argument("--health", help="Health check path")
    ap.add_argument("--server-entry", default=DEFAULT_SERVER_ENTRY, help="Server entry file (default: server.ts)")
    ap.add_argument("--exe", help="Exe base name (without .exe)")
    ap.add_argument("--accent", help="Window title bar color override (hex, e.g. #1F6FEB); default reads meta[name=theme-color], then CSS accent/primary/brand/theme variables, then the dominant saturated color in src")
    ap.add_argument("--yes", action="store_true", help="Skip confirmation prompt")
    args = ap.parse_args(argv)

    raw = args.path or prompt("Target repo path", str(Path.cwd()))
    target = normalize(raw)
    if not target.exists() or not target.is_dir():
        eprint(f"Error: target repo not found: {target}")
        return 2

    missing, warnings, info = collect_checks(target, args.server_entry)
    name = args.name or str(info["name"])
    title = str(info["title"]) or args.name
    slug = slugify(name)
    exe = args.exe or exe_name_from_slug(slug)
    port = args.port or int(info["port"])
    health = args.health or str(info["health"])
    port_env = re.sub(r"[^A-Z0-9]+", "_", slug.upper()).strip("_") + "_PORT"
    accent_source: str | None = None
    if args.accent:
        accent = parse_hex_color(args.accent)
        if not accent:
            eprint(f"Error: invalid --accent color: {args.accent!r} (expected #RRGGBB)")
            return 2
        accent_source = "--accent"
    else:
        accent, accent_source = detect_theme_color_with_source(target)
        if not accent:
            warnings.append(
                "no theme color detected (no <meta name=\"theme-color\">, CSS theme variable, or saturated color in src) — "
                "title bar stays default; pass --accent #RRGGBB to tint it"
            )

    print(f"Target: {target}")
    print(f"App:    {name}")
    print(f"Exe:    {exe}.exe")
    print(f"Port:   {port} (env {port_env}, fallback PORT)")
    print(f"Health: {health}")
    print(f"Server: {args.server_entry}")
    if accent:
        print(f"Accent: {accent} (from {accent_source})")
    else:
        print("Accent: (none)")
    if warnings:
        print("\nWarnings:")
        for w in warnings:
            print(f" - {w}")
    if missing:
        print("\nMissing items (stop):")
        for m in missing:
            print(f" - {m}")
        return 1

    native_dir = target / "native"
    existing = [p.name for p in native_dir.iterdir()] if native_dir.is_dir() else []
    if existing:
        print(f"\nNative dir exists: {native_dir}")
        print("Will overwrite natify-managed files: " + ", ".join(TEMPLATE_FILES.values()))

    lock_warnings = lock_native_dir_warnings(native_dir, exe, port)
    if lock_warnings:
        print("\nRun-time checks (resolve before building):")
        for w in lock_warnings:
            print(f" - {w}")

    print("\nPlan:")
    print(f" - create/update native/ wrapper files in {native_dir}")
    print(" - use per-app browser profile with a unique folder name (separate taskbar icon per app) + unique mutex/event ID (avoids instance collision)")
    print(" - add .gitignore entries for native outputs")
    print(" - add package.json scripts.build:native if missing")
    print(" - ensure package.json build script + esbuild dependency if missing")
    if not args.yes:
        confirm = prompt("Proceed? [y/N]", "N").lower()
        if confirm not in {"y", "yes"}:
            print("Aborted.")
            return 1

    native_dir.mkdir(parents=True, exist_ok=True)
    mapping = {
        "__APP_NAME__": name,
        "__WINDOW_TITLE__": title,
        "__DEFAULT_PORT__": str(port),
        "__PORT_ENV__": port_env,
        "__HEALTH_PATH__": health,
        "__EXE__": exe,
        "__SLUG__": slug,
        "__ICON_RESOURCE__": f"{slug}.LauncherIcon",
        "__SERVER_ENTRY__": args.server_entry.replace("\\", "/"),
        "__NODE_EXE__": str(info.get("node", "")).replace("\\", "/"),
        "__NPM_EXE__": str(info.get("npm", "")).replace("\\", "/"),
        "__POWERSHELL_EXE__": str(info.get("powershell", "")).replace("\\", "/"),
        "__CSC_EXE__": str(info.get("csc", "")).replace("\\", "/"),
        "__BROWSER_EXE__": str(info.get("browser", "")).replace("\\", "/"),
        "__THEME_ENABLED__": "true" if accent else "false",
    }

    for tpl_name, out_name in TEMPLATE_FILES.items():
        tpl = (TEMPLATE_DIR / tpl_name).read_text(encoding="utf-8")
        (native_dir / out_name).write_text(render_template(tpl, mapping), encoding="utf-8")

    if accent:
        theme_dir = write_theme_extension(native_dir, name, accent)
        print(f"Theme extension: {theme_dir} (frame #{accent.lstrip('#')})")
    else:
        stale_theme = native_dir / "theme"
        if stale_theme.is_dir():
            shutil.rmtree(stale_theme)
            print("Theme extension: removed (no color detected)")

    icon_src = target / "native" / "icon.svg"
    if not icon_src.is_file():
        fallback = target / "public" / "favicon.svg"
        if fallback.is_file():
            shutil.copy2(fallback, icon_src)
            print(f"Copied icon: {fallback} -> {icon_src}")
        else:
            print(f"Warning: no icon.svg created; provide {icon_src} before build", file=sys.stderr)

    gi_changed = ensure_gitignore(target, slug, exe)
    pkg_status = ensure_package_script(target)
    prereq_notes = ensure_build_prerequisites(target)

    print("\nDone.")
    print(f" - native files: {native_dir}")
    print(f" - .gitignore updated: {'yes' if gi_changed else 'no'}")
    print(f" - package.json build:native: {pkg_status}")
    for note in prereq_notes:
        print(f" - package.json: {note}")
    print("Next:")
    print("  npm install")
    print("  npm run build")
    print("  node native/build.mjs")
    print("Note: each app uses a uniquely named browser profile so Edge/Chrome gives it a separate taskbar button and icon.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
