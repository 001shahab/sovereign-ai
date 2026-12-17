#!/usr/bin/env python3
"""
Sovereign AI — one command to run everything.

    python app.py

What happens:
  1. Missing Python packages are installed into the *current* interpreter
     (your virtual environment) from requirements.txt.
  2. A database is prepared:
       • DATABASE_URL set            → use that PostgreSQL server
       • PostgreSQL installed locally → start a private cluster in ./data/postgres
       • otherwise                    → fall back to SQLite in ./data/sovereign.db
  3. The React dashboard is built into frontend/dist (only when sources changed).
  4. Ollama / vLLM are auto-detected and registered as private models.
  5. The API gateway + dashboard are served on http://127.0.0.1:8000

Options:  python app.py --help
"""

from __future__ import annotations

import argparse
import atexit
import importlib.util
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
PG_DIR = DATA / "postgres"
FRONTEND = ROOT / "frontend"

BLUE, GRAY, BOLD, RESET = "\033[38;5;111m", "\033[90m", "\033[1m", "\033[0m"


def say(message: str) -> None:
    print(f"{BLUE}●{RESET} {message}", flush=True)


def note(message: str) -> None:
    print(f"  {GRAY}{message}{RESET}", flush=True)


# --------------------------------------------------------------------------- #
# 1. Python dependencies
# --------------------------------------------------------------------------- #
REQUIRED_MODULES = ["fastapi", "uvicorn", "sqlalchemy", "psycopg", "litellm", "dotenv", "httpx", "opentelemetry.sdk"]


def ensure_python_dependencies() -> None:
    if sys.version_info < (3, 10):
        sys.exit("Sovereign AI needs Python 3.10 or newer.")
    if sys.prefix == sys.base_prefix:
        note("Tip: you are not inside a virtual environment (e.g. `source myenv/bin/activate`).")

    def missing() -> list[str]:
        out = []
        for name in REQUIRED_MODULES:
            try:
                if importlib.util.find_spec(name) is None:
                    out.append(name)
            except ModuleNotFoundError:
                out.append(name)
        return out

    if not missing():
        return
    say("Installing Python dependencies (first run only)…")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "-r", str(ROOT / "requirements.txt")])
    importlib.invalidate_caches()
    if missing():
        sys.exit(f"Could not import: {', '.join(missing())}. Run `pip install -r requirements.txt` manually.")


def load_env() -> None:
    from dotenv import load_dotenv

    env_file = ROOT / ".env"
    if env_file.exists():
        load_dotenv(env_file, override=False)
        note("Loaded configuration from .env")


# --------------------------------------------------------------------------- #
# 2. Database
# --------------------------------------------------------------------------- #
PG_SEARCH_PATHS = [
    "/opt/homebrew/opt/postgresql@{v}/bin",
    "/usr/local/opt/postgresql@{v}/bin",
    "/usr/lib/postgresql/{v}/bin",
    "/Applications/Postgres.app/Contents/Versions/{v}/bin",
]


def _pg_bin_dir() -> Path | None:
    """Find PostgreSQL server binaries, matching an existing cluster's version."""
    wanted = None
    if (PG_DIR / "PG_VERSION").exists():
        wanted = (PG_DIR / "PG_VERSION").read_text().strip()
    candidates: list[Path] = []
    versions = [wanted] if wanted else ["18", "17", "16", "15", "14"]
    for version in versions:
        for pattern in PG_SEARCH_PATHS:
            candidates.append(Path(pattern.format(v=version)))
    on_path = shutil.which("pg_ctl")
    if on_path:
        candidates.append(Path(on_path).resolve().parent)
    for directory in candidates:
        if not (directory / "pg_ctl").exists() or not (directory / "initdb").exists():
            continue
        if wanted:
            out = subprocess.run([str(directory / "pg_ctl"), "--version"], capture_output=True, text=True).stdout
            if f" {wanted}." not in out and f" {wanted} " not in out:
                continue
        return directory
    return None


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        return s.connect_ex(("127.0.0.1", port)) != 0


def _running_port() -> int | None:
    pid_file = PG_DIR / "postmaster.pid"
    if not pid_file.exists():
        return None
    try:
        lines = pid_file.read_text().splitlines()
        pid, port = int(lines[0]), int(lines[3])
        os.kill(pid, 0)
        return port
    except (ValueError, IndexError, ProcessLookupError, PermissionError):
        return None


def start_local_postgres() -> str | None:
    """Start (or reuse) a private PostgreSQL cluster in ./data/postgres."""
    bin_dir = _pg_bin_dir()
    if bin_dir is None:
        return None
    pg_ctl, initdb = str(bin_dir / "pg_ctl"), str(bin_dir / "initdb")
    DATA.mkdir(exist_ok=True)

    if not (PG_DIR / "PG_VERSION").exists():
        say("Initialising a private PostgreSQL cluster in ./data/postgres …")
        subprocess.run(
            [initdb, "-D", str(PG_DIR), "-U", "sovereign", "--auth=trust", "-E", "UTF8", "--locale=C"],
            check=True, capture_output=True,
        )

    port = _running_port()
    started_here = False
    if port is None:
        port = int(os.getenv("SOVEREIGN_PG_PORT", "5433"))
        while not _port_free(port):
            port += 1
        options = f"-p {port} -c listen_addresses=127.0.0.1 -c unix_socket_directories=''"
        subprocess.run(
            [pg_ctl, "-D", str(PG_DIR), "-l", str(DATA / "postgres.log"), "-o", options, "-w", "-t", "30", "start"],
            check=True, capture_output=True,
        )
        started_here = True

    import psycopg

    for _ in range(30):
        try:
            with psycopg.connect(f"host=127.0.0.1 port={port} user=sovereign dbname=postgres", autocommit=True) as conn:
                exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = 'sovereign'").fetchone()
                if not exists:
                    conn.execute("CREATE DATABASE sovereign")
            break
        except psycopg.OperationalError:
            time.sleep(0.5)
    else:
        raise RuntimeError("PostgreSQL did not accept connections")

    if started_here and os.getenv("SOVEREIGN_KEEP_DB_RUNNING", "").lower() not in {"1", "true", "yes"}:
        atexit.register(
            lambda: subprocess.run([pg_ctl, "-D", str(PG_DIR), "-m", "fast", "stop"], capture_output=True)
        )
    return f"postgresql://sovereign@127.0.0.1:{port}/sovereign"


def prepare_database(force_sqlite: bool) -> str:
    if os.getenv("DATABASE_URL"):
        return "external PostgreSQL (DATABASE_URL)"
    if force_sqlite:
        return "SQLite (./data/sovereign.db)"
    try:
        url = start_local_postgres()
    except Exception as exc:  # fall back rather than refusing to start
        note(f"Local PostgreSQL could not start ({exc}); see data/postgres.log")
        url = None
    if url:
        os.environ["DATABASE_URL"] = url
        return f"PostgreSQL (private cluster, {url.rsplit('@', 1)[1]})"
    note("PostgreSQL not found — using SQLite. Install it with `brew install postgresql@16` for production use.")
    return "SQLite (./data/sovereign.db)"


# --------------------------------------------------------------------------- #
# 3. Frontend
# --------------------------------------------------------------------------- #
def _newest_mtime(paths: list[Path]) -> float:
    newest = 0.0
    for path in paths:
        if path.is_dir():
            for file in path.rglob("*"):
                if file.is_file():
                    newest = max(newest, file.stat().st_mtime)
        elif path.exists():
            newest = max(newest, path.stat().st_mtime)
    return newest


def build_frontend(force: bool) -> str:
    index = FRONTEND / "dist" / "index.html"
    sources = [FRONTEND / "src", FRONTEND / "index.html", FRONTEND / "package.json", FRONTEND / "vite.config.ts"]
    if index.exists() and not force and index.stat().st_mtime >= _newest_mtime(sources):
        return "up to date"
    npm = shutil.which("npm")
    if npm is None:
        if index.exists():
            return "prebuilt (npm not found, using existing build)"
        note("Node.js/npm not found — the API will run, but install Node.js 18+ to build the dashboard.")
        return "not built"
    if not (FRONTEND / "node_modules").exists() or (FRONTEND / "package.json").stat().st_mtime > (
        FRONTEND / "node_modules"
    ).stat().st_mtime:
        say("Installing dashboard dependencies (first run only)…")
        subprocess.run([npm, "install", "--no-audit", "--no-fund", "--loglevel=error"], cwd=FRONTEND, check=True)
        (FRONTEND / "node_modules").touch()
    say("Building the dashboard…")
    subprocess.run([npm, "run", "build", "--silent"], cwd=FRONTEND, check=True)
    return "built"


def start_dev_server(api_port: int) -> None:
    npm = shutil.which("npm")
    if npm is None:
        sys.exit("--dev needs Node.js/npm")
    if not (FRONTEND / "node_modules").exists():
        subprocess.run([npm, "install", "--no-audit", "--no-fund"], cwd=FRONTEND, check=True)
    env = {**os.environ, "SOVEREIGN_API": f"http://127.0.0.1:{api_port}"}
    proc = subprocess.Popen([npm, "run", "dev"], cwd=FRONTEND, env=env)
    atexit.register(proc.terminate)


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main() -> None:
    parser = argparse.ArgumentParser(description="Run Sovereign AI (gateway + dashboard + database).")
    parser.add_argument("--host", default=None, help="Bind address (default 127.0.0.1, use 0.0.0.0 in containers)")
    parser.add_argument("--port", type=int, default=None, help="HTTP port (default 8000)")
    parser.add_argument("--sqlite", action="store_true", help="Use SQLite instead of PostgreSQL")
    parser.add_argument("--no-demo", action="store_true", help="Do not seed demo traffic on first run")
    parser.add_argument("--no-build", action="store_true", help="Skip building the dashboard")
    parser.add_argument("--rebuild", action="store_true", help="Force a fresh dashboard build")
    parser.add_argument("--dev", action="store_true", help="Also run the Vite dev server with hot reload (:5173)")
    parser.add_argument("--reload", action="store_true", help="Auto-reload the backend on code changes")
    args = parser.parse_args()

    print(f"\n{BOLD}Sovereign AI{RESET} {GRAY}· visibility, optimisation and control for AI{RESET}\n")
    ensure_python_dependencies()
    load_env()

    host = args.host or os.getenv("SOVEREIGN_HOST", "127.0.0.1")
    port = args.port or int(os.getenv("SOVEREIGN_PORT", "8000"))
    os.environ["SOVEREIGN_HOST"], os.environ["SOVEREIGN_PORT"] = host, str(port)
    if args.no_demo:
        os.environ["SOVEREIGN_SEED_DEMO"] = "false"

    database = prepare_database(args.sqlite)
    say(f"Database   {database}")

    frontend = "skipped" if args.no_build or args.dev else build_frontend(args.rebuild)
    say(f"Dashboard  {frontend}")
    if args.dev:
        start_dev_server(port)
        say("Dev UI     http://127.0.0.1:5173  (hot reload)")

    shown = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    say(f"Open       {BOLD}http://{shown}:{port}{RESET}")
    note(f"Gateway    http://{shown}:{port}/v1  (OpenAI-compatible)")
    note(f"API docs   http://{shown}:{port}/docs")
    print()

    import uvicorn

    uvicorn.run("sovereign.main:app", host=host, port=port, reload=args.reload, log_level="info",
                reload_dirs=[str(ROOT / "sovereign")] if args.reload else None)


if __name__ == "__main__":
    main()
