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

    print(f"Target: {target}")
    print(f"App:    {name}")
    print(f"Exe:    {exe}.exe")
    print(f"Port:   {port} (env {port_env}, fallback PORT)")
    print(f"Health: {health}")
    print(f"Server: {args.server_entry}")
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
    print(" - use per-app browser profile + unique mutex/event ID (avoids instance collision)")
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
    }

    for tpl_name, out_name in TEMPLATE_FILES.items():
        tpl = (TEMPLATE_DIR / tpl_name).read_text(encoding="utf-8")
        (native_dir / out_name).write_text(render_template(tpl, mapping), encoding="utf-8")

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
    print("Note: browser app windows may still be grouped by Windows taskbar; tray instances are separated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
