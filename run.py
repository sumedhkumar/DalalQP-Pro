"""One command to start Dalal Pilot '92:  python run.py

Checks Python and Node, creates the virtual environment, installs what is missing, creates .env,
builds the interface, finds free ports, starts both servers on 127.0.0.1 and opens the browser.
Ctrl+C stops everything.   Options: --no-browser  --rebuild
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FRONTEND = ROOT / "frontend"
VENV = ROOT / ".venv"
PY = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
STATE = ROOT / ".run"
NODE_MIN = (20, 19)


def fail(text: str) -> None:
    print(f"\n  {text}\n", file=sys.stderr)
    sys.exit(1)


def say(text: str) -> None:
    print(f"  * {text}", flush=True)


def digest(*paths: Path) -> str:
    h = hashlib.sha256()
    for p in paths:
        if p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file():
                    h.update(str(f.relative_to(p)).encode())
                    h.update(f.read_bytes())
        elif p.exists():
            h.update(p.read_bytes())
    return h.hexdigest()


def stamp(name: str, value: str | None = None) -> str:
    path = STATE / name
    if value is not None:
        STATE.mkdir(exist_ok=True)
        path.write_text(value)
    return path.read_text() if path.exists() else ""


def check_versions() -> str:
    if sys.version_info < (3, 11):
        fail(f"Python 3.11 or newer is needed. You have {sys.version.split()[0]}. Get it from https://python.org")
    node = shutil.which("node")
    if not node:
        fail("Node.js is not installed. Get the LTS version from https://nodejs.org and run this again.")
    version = subprocess.check_output([node, "--version"], text=True).strip().lstrip("v")
    major, minor = (int(x) for x in version.split(".")[:2])
    if (major, minor) < NODE_MIN or (major == 22 and minor < 12) or major == 21:
        fail(f"Node.js 20.19+ or 22.12+ is needed. You have {version}. Get the LTS from https://nodejs.org")
    say(f"Python {sys.version.split()[0]}, Node {version}")
    return node


def ensure_python() -> None:
    if not PY.exists():
        say("Creating the Python environment")
        subprocess.check_call([sys.executable, "-m", "venv", str(VENV)])
    want = digest(ROOT / "requirements.txt")
    if stamp("python") != want:
        say("Installing Python packages (first run takes a few minutes)")
        subprocess.check_call([str(PY), "-m", "pip", "install", "-q", "--disable-pip-version-check",
                               "-r", str(ROOT / "requirements.txt")])
        stamp("python", want)


def ensure_frontend(node: str, rebuild: bool) -> Path:
    vite = FRONTEND / "node_modules" / "vite" / "bin" / "vite.js"
    want = digest(FRONTEND / "package.json")
    if not vite.exists() or stamp("node") != want:
        npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
        if not npm:
            fail("npm was not found next to Node.js")
        say("Installing interface packages")
        subprocess.check_call([npm, "ci", "--no-audit", "--no-fund"], cwd=FRONTEND)
        stamp("node", want)
    built = digest(FRONTEND / "src", FRONTEND / "index.html", FRONTEND / "vite.config.ts",
                   FRONTEND / "package.json", ROOT / "config" / "links.json")
    if rebuild or stamp("build") != built or not (FRONTEND / "dist" / "index.html").exists():
        say("Building the interface")
        subprocess.check_call([node, str(vite), "build"], cwd=FRONTEND)
        stamp("build", built)
    return vite


def free_port(start: int, taken: set[int] = frozenset()) -> int:
    for port in range(start, start + 200):
        if port in taken:
            continue
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    fail(f"No free port near {start}")


def healthy(url: str, procs: list, timeout: float = 120) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if any(p.poll() is not None for p in procs):
            return False
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return True
        except OSError:
            time.sleep(0.5)
    return False


def database() -> Path:
    return Path(os.environ.get("DALAL_DB_PATH", ROOT / "dalal.db")).resolve()


def database_id() -> str:
    return hashlib.sha256(str(database()).encode()).hexdigest()[:12]


def already_running() -> str:
    """URL of a copy already serving this database, else an empty string.

    Two copies on one database would each manage the same trades.
    """
    try:
        url = Path(f"{database()}.url").read_text().strip()
        with urllib.request.urlopen(f"{url}/api/health", timeout=3) as r:
            return url if json.load(r).get("database") == database_id() else ""
    except (OSError, ValueError):
        return ""


def stop(procs: list) -> None:
    for p in procs:
        if p.poll() is None:
            p.terminate()
    for p in procs:
        try:
            p.wait(timeout=8)
        except subprocess.TimeoutExpired:
            p.kill()


def main() -> int:
    print("\n  DALAL PILOT '92\n")
    running = already_running()
    if running:
        say(f"Already running at {running}")
        if "--no-browser" not in sys.argv:
            webbrowser.open(running)
        return 0
    node = check_versions()
    ensure_python()
    if not (ROOT / ".env").exists():
        shutil.copy(ROOT / ".env.example", ROOT / ".env")
        say("Created .env from .env.example")
    vite = ensure_frontend(node, "--rebuild" in sys.argv)

    api_port = free_port(8792)
    web_port = free_port(5173, {api_port})
    url = f"http://127.0.0.1:{web_port}"
    env = dict(os.environ, DALAL_TOKEN=secrets.token_urlsafe(32), DALAL_API_PORT=str(api_port),
               DALAL_ORIGINS=f"{url},http://localhost:{web_port}",
               DALAL_DB_ID=database_id(), PYTHONUNBUFFERED="1")

    procs: list[subprocess.Popen] = []

    def interrupted(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupted)
    try:
        say("Starting the back office")
        procs.append(subprocess.Popen([str(PY), "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1",
                                       "--port", str(api_port), "--log-level", "warning"], cwd=ROOT, env=env))
        procs.append(subprocess.Popen([node, str(vite), "preview", "--host", "127.0.0.1", "--port", str(web_port),
                                       "--strictPort", "--bypass-lock"], cwd=FRONTEND, env=env, stdout=subprocess.DEVNULL))
        if not healthy(f"http://127.0.0.1:{api_port}/api/health", procs) or not healthy(f"{url}/api/health", procs):
            fail("A server did not start. Read the messages above.")
        say(f"Ready at {url}   (Ctrl+C to stop)")
        STATE.mkdir(exist_ok=True)
        (STATE / "url").write_text(url)
        Path(f"{database()}.url").write_text(url)
        if "--no-browser" not in sys.argv:
            webbrowser.open(url)
        while all(p.poll() is None for p in procs):
            time.sleep(0.5)
        say("A server stopped unexpectedly")
        return 1
    except KeyboardInterrupt:
        print()
        say("Stopping")
        return 0
    finally:
        stop(procs)


if __name__ == "__main__":
    sys.exit(main())
