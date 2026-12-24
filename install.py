#!/usr/bin/env python3
"""Check and install Natify's build and runtime dependencies.

Detects Python, Node.js, npm, PowerShell, the .NET Framework C# compiler
(csc.exe) and an Edge/Chrome browser. Missing items can be installed via
winget/choco/scoop (with explicit confirmation) or by pointing to an existing
executable. Resolved paths are saved to natify.config.json for natify.py and
the generated build script.

Every run appends a detailed, timestamped trace to install.log (path override
with --log) including detection attempts, user decisions, executed commands,
exit codes, durations and command output tails.
"""
from __future__ import annotations

import argparse
import getpass
import json
import logging
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "natify.config.json"
DEFAULT_LOG_PATH = ROOT / "install.log"
MAX_LOG_BYTES = 2 * 1024 * 1024

log = logging.getLogger("natify.install")
log.propagate = False


def normalize(path: str) -> Path:
    cleaned = path.strip().strip('"').strip("'")
    return Path(os.path.expandvars(os.path.expanduser(cleaned))).resolve()


def format_command(command: list[str]) -> str:
    if os.name == "nt":
        return subprocess.list2cmdline(command)
    return " ".join(shlex.quote(part) for part in command)


def is_admin() -> bool:
    if os.name == "nt":
        try:
            import ctypes

            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    try:
        return os.geteuid() == 0
    except AttributeError:
        return False


def get_user() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return os.environ.get("USERNAME") or os.environ.get("USER") or "unknown"


def setup_logging(log_path: Path) -> Path | None:
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError, OSError):
        pass

    log.setLevel(logging.DEBUG)
    for handler in list(log.handlers):
        log.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass

    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.INFO)
    console.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(console)

    resolved: Path | None = None
    try:
        target = log_path.expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file() and target.stat().st_size > MAX_LOG_BYTES:
            backup = target.with_name(target.name + ".1")
            try:
                os.replace(target, backup)
            except OSError:
                pass
        file_handler = logging.FileHandler(target, mode="a", encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)-7s %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
        )
        log.addHandler(file_handler)
        resolved = target
    except OSError as exc:
        log.warning("Could not open log file %s: %s (continuing without file log)", log_path, exc)
    except Exception as exc:
        log.warning("Could not set up log file %s: %s (continuing without file log)", log_path, exc)
    return resolved


def _which(name: str) -> str | None:
    try:
        return shutil.which(name)
    except OSError:
        return None


def configured(config: dict, key: str) -> str | None:
    value = config.get("paths", {}).get(key)
    if isinstance(value, str) and value.strip():
        path = Path(value)
        try:
            if path.is_file():
                return str(path)
        except OSError:
            return None
    return None


def candidates_python(config: dict) -> list[str]:
    return [
        configured(config, "python") or "",
        sys.executable or "",
        _which("python") or "",
        _which("python3") or "",
        _which("py") or "",
    ]


def candidates_node(config: dict) -> list[str]:
    return [
        configured(config, "node") or "",
        _which("node") or "",
        os.path.join(os.environ.get("PROGRAMFILES", r"C:\Program Files"), "nodejs", "node.exe"),
        os.path.join(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"), "nodejs", "node.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "nodejs", "node.exe"),
    ]


def candidates_npm(config: dict) -> list[str]:
    out: list[str] = [
        configured(config, "npm") or "",
        _which("npm") or "",
    ]
    for node in (configured(config, "node"), configured(config, "node") or _which("node")):
        if node:
            node_path = Path(node)
            out.extend([str(node_path.with_name("npm.cmd")), str(node_path.with_name("npm"))])
    out.extend(
        [
            os.path.join(os.environ.get("PROGRAMFILES", r"C:\Program Files"), "nodejs", "npm.cmd"),
            os.path.join(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"), "nodejs", "npm.cmd"),
        ]
    )
    return out


def candidates_powershell(config: dict) -> list[str]:
    windir = os.environ.get("WINDIR", r"C:\Windows")
    return [
        configured(config, "powershell") or "",
        os.path.join(windir, "System32", "WindowsPowerShell", "v1.0", "powershell.exe"),
        _which("powershell") or "",
        _which("pwsh") or "",
    ]


def candidates_csc(config: dict) -> list[str]:
    windir = os.environ.get("WINDIR", r"C:\Windows")
    return [
        configured(config, "csc") or "",
        os.path.join(windir, "Microsoft.NET", "Framework64", "v4.0.30319", "csc.exe"),
        os.path.join(windir, "Microsoft.NET", "Framework", "v4.0.30319", "csc.exe"),
        _which("csc") or "",
    ]


def candidates_browser(config: dict) -> list[str]:
    return [
        configured(config, "browser") or "",
        os.path.join(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("PROGRAMFILES", r"C:\Program Files"), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("PROGRAMFILES", r"C:\Program Files"), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
        _which("msedge") or "",
        _which("chrome") or "",
    ]


def run_capture(exe: str, args: list[str], timeout: int = 10) -> str | None:
    command = [exe, *args]
    if os.name == "nt" and Path(exe).suffix.lower() in {".cmd", ".bat"}:
        command = [os.environ.get("COMSPEC", "cmd.exe"), "/c", exe, *args]
    log.debug("Probe command: %s", format_command(command))
    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.TimeoutExpired:
        log.debug("Probe timed out after %ss: %s", timeout, format_command(command))
        return None
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("Probe failed to start %s: %s", format_command(command), exc)
        return None
    output = (proc.stdout or proc.stderr or "").strip()
    first_line = output.splitlines()[0] if output else ""
    log.debug("Probe exit=%s output=%r", proc.returncode, first_line)
    if proc.returncode != 0:
        return None
    return output


def probe_python(path: str) -> tuple[bool, str]:
    output = run_capture(path, ["--version"])
    if not output:
        return False, "could not run --version"
    match = re.search(r"Python\s+(\d+)\.(\d+)", output)
    if not match:
        return False, f"unexpected output: {output.splitlines()[0]}"
    major, minor = int(match.group(1)), int(match.group(2))
    if (major, minor) < (3, 10):
        return False, f"Python {major}.{minor} (requires 3.10+)"
    return True, f"Python {major}.{minor}"


def probe_node(path: str) -> tuple[bool, str]:
    output = run_capture(path, ["--version"])
    if output:
        return True, output.splitlines()[0]
    return False, "could not run --version"


def probe_npm(path: str) -> tuple[bool, str]:
    output = run_capture(path, ["--version"])
    if output:
        return True, output.splitlines()[0]
    return False, "could not run --version"


def probe_file(path: str) -> tuple[bool, str]:
    try:
        ok = Path(path).is_file()
    except OSError:
        return False, "not accessible"
    return ok, "" if ok else "not a file"


DEPS: list[dict] = [
    {
        "key": "python",
        "label": "Python 3.10+",
        "candidates": candidates_python,
        "probe": probe_python,
        "prompt": "Path to python.exe",
        "install": {"winget": "Python.Python.3.12", "choco": "python", "scoop": "python"},
        "hint": "Install Python 3.10+ from python.org or your package manager.",
    },
    {
        "key": "node",
        "label": "Node.js",
        "candidates": candidates_node,
        "probe": probe_node,
        "prompt": "Path to node.exe",
        "install": {"winget": "OpenJS.NodeJS.LTS", "choco": "nodejs-lts", "scoop": "nodejs-lts"},
        "hint": "Install Node.js LTS or point to node.exe.",
    },
    {
        "key": "npm",
        "label": "npm",
        "candidates": candidates_npm,
        "probe": probe_npm,
        "prompt": "Path to npm.cmd",
        "install": {"winget": "OpenJS.NodeJS.LTS", "choco": "nodejs-lts", "scoop": "nodejs-lts"},
        "hint": "npm ships with Node.js.",
    },
    {
        "key": "powershell",
        "label": "PowerShell",
        "candidates": candidates_powershell,
        "probe": probe_file,
        "prompt": "Path to powershell.exe",
        "install": {"winget": "Microsoft.PowerShell", "choco": "powershell"},
        "hint": "Windows PowerShell ships with Windows 10/11.",
    },
    {
        "key": "csc",
        "label": ".NET Framework csc.exe",
        "candidates": candidates_csc,
        "probe": probe_file,
        "prompt": "Path to csc.exe",
        "install": {"winget": "Microsoft.DotNet.Framework.DeveloperPack_4"},
        "hint": "csc.exe ships with .NET Framework 4.x; install the Developer Pack or enable the Windows feature.",
    },
    {
        "key": "browser",
        "label": "Edge/Chrome",
        "candidates": candidates_browser,
        "probe": probe_file,
        "prompt": "Path to msedge.exe or chrome.exe",
        "install": {"winget": "Microsoft.Edge", "choco": "googlechrome", "scoop": "extras/googlechrome"},
        "hint": "Install Microsoft Edge or Google Chrome.",
    },
]


def load_config() -> dict:
    if not CONFIG_PATH.is_file():
        log.debug("No config file at %s; starting fresh", CONFIG_PATH)
        return {"paths": {}}
    backup = CONFIG_PATH.with_name(CONFIG_PATH.name + ".bak")
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        try:
            shutil.copy2(CONFIG_PATH, backup)
            log.warning("Invalid config %s (%s); backed up to %s and starting fresh", CONFIG_PATH, exc, backup)
        except OSError as backup_exc:
            log.warning(
                "Invalid config %s (%s); backup failed (%s); starting fresh",
                CONFIG_PATH,
                exc,
                backup_exc,
            )
        return {"paths": {}}
    if not isinstance(data, dict):
        log.warning("Config %s is not a JSON object; starting fresh", CONFIG_PATH)
        return {"paths": {}}
    paths = data.get("paths")
    if not isinstance(paths, dict):
        if paths is not None:
            log.warning("Config 'paths' is not an object; resetting it")
        data["paths"] = {}
        return data
    for key in list(data["paths"]):
        value = data["paths"][key]
        if not isinstance(value, str) or not value.strip():
            data["paths"].pop(key, None)
            log.debug("Dropped empty config entry for '%s'", key)
            continue
        try:
            exists = Path(value).is_file()
        except OSError:
            exists = False
        if not exists:
            log.warning("Configured path for '%s' no longer exists: %s", key, value)
            data["paths"].pop(key, None)
    log.debug("Loaded config %s paths=%s", CONFIG_PATH, data["paths"])
    return data


def save_config(config: dict) -> bool:
    tmp = CONFIG_PATH.with_name(CONFIG_PATH.name + ".tmp")
    try:
        payload = json.dumps(config, indent=2) + "\n"
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, CONFIG_PATH)
    except OSError as exc:
        log.error("Could not save config %s: %s", CONFIG_PATH, exc)
        try:
            tmp.unlink()
        except OSError:
            pass
        return False
    log.debug("Saved config %s paths=%s", CONFIG_PATH, config.get("paths", {}))
    return True


def find_package_manager() -> str | None:
    for manager in ("winget", "choco", "scoop"):
        if _which(manager):
            log.debug("Package manager available: %s (%s)", manager, _which(manager))
            return manager
    log.debug("No supported package manager found (looked for winget, choco, scoop)")
    return None


def install_command(dep: dict, manager: str) -> list[str] | None:
    package = (dep.get("install") or {}).get(manager)
    if not package:
        return None
    if manager == "winget":
        return [
            manager,
            "install",
            "-e",
            "--id",
            package,
            "--accept-package-agreements",
            "--accept-source-agreements",
        ]
    if manager == "choco":
        return [manager, "install", "-y", package]
    if manager == "scoop":
        return [manager, "install", package]
    return None


def find_valid(dep: dict, config: dict) -> tuple[str | None, str]:
    key = dep["key"]
    seen: set[str] = set()
    for raw in dep["candidates"](config):
        if not raw:
            continue
        candidate = str(Path(os.path.expandvars(os.path.expanduser(str(raw)))))
        marker = os.path.normcase(os.path.abspath(candidate))
        if marker in seen:
            continue
        seen.add(marker)
        try:
            exists = Path(candidate).is_file()
        except OSError:
            exists = False
        if not exists:
            log.debug("[%s] skipped candidate (not a file): %s", key, candidate)
            continue
        ok, detail = dep["probe"](candidate)
        if ok:
            log.debug("[%s] accepted candidate: %s (%s)", key, candidate, detail)
            return candidate, detail
        log.debug("[%s] rejected candidate: %s (%s)", key, candidate, detail)
    return None, ""


def terminate_process(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                timeout=15,
            )
        else:
            proc.kill()
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("Could not terminate PID %s cleanly: %s", proc.pid, exc)
    try:
        proc.wait(timeout=5)
    except Exception:
        pass


def run_install_command(command: list[str], timeout: int) -> str:
    started = time.monotonic()
    log.info("  [run]     %s", format_command(command))
    log.info("  [run]     cwd=%s timeout=%ss", ROOT, timeout)
    try:
        proc = subprocess.Popen(
            command,
            cwd=str(ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.error("  [error]   failed to start installer: %s", exc)
        return "failed"

    def pump_output() -> None:
        stream = proc.stdout
        if stream is None:
            return
        try:
            for line in stream:
                text = line.rstrip()
                if text:
                    log.info("  [output]  %s", text)
        except Exception as exc:
            log.debug("Output reader stopped: %s", exc)

    reader = threading.Thread(target=pump_output, name="install-output", daemon=True)
    reader.start()
    try:
        code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        duration = time.monotonic() - started
        log.error("  [timeout] command exceeded %ss; terminating PID %s", timeout, proc.pid)
        terminate_process(proc)
        reader.join(timeout=3)
        log.error("  [run]     status=timeout duration=%.1fs", duration)
        return "timeout"
    reader.join(timeout=5)
    duration = time.monotonic() - started
    if code == 0:
        log.info("  [run]     exit=0 duration=%.1fs", duration)
        return "ok"
    log.error("  [run]     exit=%s duration=%.1fs", code, duration)
    return "failed"


def prompt(label: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        value = input(f"{label}{suffix}: ").strip()
    except EOFError:
        log.debug("stdin closed while prompting (%s); using default %r", label, default)
        return default
    except KeyboardInterrupt:
        raise
    return value or default


def auto_install(dep: dict, manager: str, config: dict, args: argparse.Namespace) -> str | None:
    label = dep["label"]
    command = install_command(dep, manager)
    if not command:
        log.error("  [error]   no %s recipe for %s", manager, label)
        return None
    log.info("  [plan]    install %s using %s", label, manager)
    log.info("  [cmd]     %s", format_command(command))
    if not args.yes:
        answer = prompt("  Run this command? [y/N]", "N").strip().lower()
        log.info("  Confirmation: %s", answer or "N")
        if answer not in {"y", "yes"}:
            log.warning("  [skip]    installation declined by user")
            return None
    status = run_install_command(command, args.timeout)
    if status != "ok":
        log.error("  [error]   installation of %s failed (status=%s); see log for command output", label, status)
        return None
    log.info("  [install] %s: installer finished; re-detecting", label)
    found, detail = find_valid(dep, config)
    if found:
        suffix = f" ({detail})" if detail else ""
        log.info("  [ok]      %s: %s%s (installed)", label, found, suffix)
        return found
    log.warning("  [warn]    installed but not detected yet; restart the terminal or point to the executable")
    log.warning("  [warn]    searched candidates: %s", dep["candidates"](config))
    return None


def point_to_path(dep: dict) -> str | None:
    label = dep["label"]
    raw = prompt(f"  {dep['prompt']}", "")
    if not raw:
        log.info("  [skip]    no path entered for %s", label)
        return None
    try:
        candidate = normalize(raw)
    except OSError as exc:
        log.error("  [invalid] %s: could not resolve path %r (%s)", label, raw, exc)
        return None
    log.info("  Path entered: %s", candidate)
    if not candidate.is_file():
        log.error("  [invalid] %s: not a file: %s", label, candidate)
        return None
    try:
        ok, detail = dep["probe"](str(candidate))
    except Exception as exc:
        log.error("  [invalid] %s: probe failed for %s (%s)", label, candidate, exc)
        return None
    if not ok:
        log.error("  [invalid] %s: %s (%s)", label, candidate, detail)
        return None
    suffix = f" ({detail})" if detail else ""
    log.info("  [ok]      %s: %s%s", label, candidate, suffix)
    return str(candidate)


def resolve_dependency(dep: dict, config: dict, args: argparse.Namespace) -> str | None:
    label = dep["label"]
    log.info("Checking %s", label)
    found, detail = find_valid(dep, config)
    if found:
        suffix = f" ({detail})" if detail else ""
        log.info("  [ok]      %s: %s%s", label, found, suffix)
        return found
    log.info("  [missing] %s", label)

    if args.check:
        return None

    if args.install:
        manager = find_package_manager()
        if not manager:
            log.error("  [error]   cannot auto-install %s: no package manager found (winget/choco/scoop)", label)
            return None
        return auto_install(dep, manager, config, args)

    manager = find_package_manager()
    while True:
        log.info("  %s is not ready. %s", label, dep.get("hint", "").strip())
        can_install = bool(manager and install_command(dep, manager))
        if can_install:
            log.info("    1) Install automatically with %s", manager)
            log.info("    2) Point to an existing executable")
            log.info("    3) Skip")
            choice = prompt("  Choose", "3")
            log.info("  Choice: %s", choice)
            if choice == "1":
                installed = auto_install(dep, manager, config, args)
                if installed:
                    return installed
                log.info("  Install did not complete; choose again or skip.")
                continue
            if choice == "2":
                pointed = point_to_path(dep)
                if pointed:
                    return pointed
                log.info("  Path not accepted; choose again or skip.")
                continue
            if choice == "3":
                log.info("  [skip]    %s skipped by user", label)
                return None
            log.info("  [invalid] unknown choice %r; enter 1, 2 or 3", choice)
            continue
        log.info("    1) Point to an existing executable")
        log.info("    2) Skip")
        choice = prompt("  Choose", "2")
        log.info("  Choice: %s", choice)
        if choice == "1":
            pointed = point_to_path(dep)
            if pointed:
                return pointed
            log.info("  Path not accepted; choose again or skip.")
            continue
        if choice == "2":
            log.info("  [skip]    %s skipped by user", label)
            return None
        log.info("  [invalid] unknown choice %r; enter 1 or 2", choice)


def run_setup(args: argparse.Namespace, config: dict) -> int:
    paths = config.setdefault("paths", {})
    results: dict[str, str | None] = {}
    missing: list[str] = []
    save_failed = False

    for dep in DEPS:
        key = dep["key"]
        before = paths.get(key)
        path = resolve_dependency(dep, config, args)
        results[key] = path
        if path:
            paths[key] = path
            if before != path and not save_config(config):
                save_failed = True
        else:
            missing.append(dep["label"])
            if not args.check and key in paths:
                paths.pop(key, None)
                if not save_config(config):
                    save_failed = True

    log.info("")
    log.info("Summary")
    log.info("-" * 60)
    for dep in DEPS:
        path = results.get(dep["key"])
        status = "OK" if path else "MISSING"
        log.info("  [%7s] %s: %s", status, dep["label"], path or "-")

    if missing:
        log.warning("")
        log.warning("%d dependency(ies) still missing: %s", len(missing), ", ".join(missing))
        log.warning("Re-run the installer or run `python install.py --check` to verify; full details are in the log file.")
        return 1

    if args.check:
        log.info("")
        log.info("All dependencies are ready.")
        return 0

    if not save_config(config):
        save_failed = True
    log.info("")
    log.info("All dependencies are ready. Config saved to: %s", CONFIG_PATH)
    if save_failed:
        log.warning("One or more config writes failed; see log above.")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Check and install Natify dependencies.")
    parser.add_argument("--check", action="store_true", help="Only report dependency status; do not prompt or install")
    parser.add_argument("--install", action="store_true", help="Auto-install missing dependencies with the detected package manager")
    parser.add_argument("--yes", action="store_true", help="Confirm package-manager installs without prompting (use with --install)")
    parser.add_argument("--log", default=str(DEFAULT_LOG_PATH), help="Log file path (default: install.log)")
    parser.add_argument("--timeout", type=int, default=1800, help="Installer command timeout in seconds (default: 1800)")
    args = parser.parse_args(argv)
    if args.check and args.install:
        parser.error("--check and --install cannot be used together")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")

    log_path = setup_logging(Path(args.log))
    admin = is_admin()
    mode = "check" if args.check else ("install" if args.install else "interactive")

    log.info("=" * 60)
    log.info("Natify dependency setup")
    log.info("=" * 60)
    log.info("Started:  %s", time.strftime("%Y-%m-%d %H:%M:%S"))
    log.info("Platform: %s", platform.platform())
    log.info("Python:   %s (%s)", sys.version.split()[0], sys.executable)
    log.info("User:     %s%s", get_user(), " (elevated)" if admin else "")
    log.info("Cwd:      %s", os.getcwd())
    log.info("Args:     %s", argv)
    log.info("Mode:     %s", mode)
    log.info("Log file: %s", log_path or "(disabled)")
    log.debug("Environment: PATH=%s", os.environ.get("PATH", ""))

    if platform.system() != "Windows":
        log.warning("Natify targets Windows; Windows-only tools will be reported missing on this platform.")
    if admin and not args.check:
        log.warning("Running elevated: package installs may affect all users on this machine.")
    if not args.check and not sys.stdin.isatty():
        log.warning("stdin is not interactive; missing dependencies are skipped unless --install is used.")
        if args.install and not args.yes:
            log.warning("--install without --yes in non-interactive mode: installs will not be confirmed and are skipped.")

    exit_code = 1
    try:
        config = load_config()
        exit_code = run_setup(args, config)
    except KeyboardInterrupt:
        log.warning("")
        log.warning("Interrupted by user (Ctrl+C). Progress saved so far: %s", CONFIG_PATH)
        exit_code = 130
    except Exception:
        log.exception("Unexpected installer error")
        exit_code = 1
    log.info("Finished: %s exit=%s", time.strftime("%Y-%m-%d %H:%M:%S"), exit_code)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
