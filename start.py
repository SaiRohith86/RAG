"""One-command local launcher for Enterprise RAG (Windows/macOS/Linux).

Drop this file into the unzipped `enterprise-rag` folder, then run:

    python start.py           # set up (first run) + start backend & frontend
    python start.py --check   # only check Python/Node/Ollama/.env, start nothing

It replaces the 3-PowerShell-window dance: it creates the venv, installs
backend deps, installs frontend deps, starts uvicorn and Vite in their own
windows, waits for each to answer, and opens the app in your browser.
If REDIS_URL is set (in .env or the environment) it also starts the
ingestion worker (`python -m backend.app.worker`) in its own window -
without it, uploads would sit in the Redis queue at "uploaded" forever.
Sample docs: after login, drag the files from sample_docs/ into the
Documents page - no seed script or third window needed.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
IS_WIN = os.name == "nt"
VENV_PY = ROOT / ".venv" / ("Scripts/python.exe" if IS_WIN else "bin/python")
STAMP = ROOT / ".venv" / ".rag-installed"


def say(msg):
    print(f"[start] {msg}", flush=True)


def fail(msg):
    print(f"[start] ERROR: {msg}", file=sys.stderr)
    return 1


def read_env():
    env = {}
    p = ROOT / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def redis_url(env=None):
    """Effective REDIS_URL: environment wins over .env, like the backend."""
    raw = os.environ.get("REDIS_URL")
    if raw is None:
        raw = (env if env is not None else read_env()).get("REDIS_URL", "")
    return raw.strip().strip("\"'")


def should_start_worker(env=None):
    """The worker is required exactly when uploads go to the Redis queue."""
    return bool(redis_url(env))


def http_ok(url, timeout=3):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "ignore")
    except Exception as e:  # connection refused, HTTP error body, etc.
        body = ""
        if hasattr(e, "read"):
            try:
                body = e.read().decode("utf-8", "ignore")
            except Exception:
                pass
        return getattr(e, "code", None), body


def check_ollama(model):
    status, body = http_ok("http://localhost:11434/api/tags")
    if status != 200:
        return f"Ollama not reachable at localhost:11434 - start Ollama first, then re-run."
    try:
        names = [m.get("name", "") for m in json.loads(body).get("models", [])]
    except Exception:
        names = []
    if model and not any(n == model or n.startswith(model + ":") for n in names):
        return f"Model '{model}' not in `ollama list` ({', '.join(names) or 'none'}). Run: ollama pull {model}"
    return None


def checks():
    problems = []
    if not (ROOT / "backend/app/main.py").exists() or not (ROOT / "frontend/package.json").exists():
        problems.append("start.py must sit inside the unzipped enterprise-rag folder (next to backend/ and frontend/).")
        return problems
    if sys.version_info < (3, 10):
        problems.append(f"Python 3.10+ needed, you have {sys.version.split()[0]}.")
    if not shutil.which("npm"):
        problems.append("npm not found - install Node.js 20+ from nodejs.org, then re-run.")
    env = read_env()
    if not env:
        problems.append(".env missing - a normal run copies .env.example for you; edit ADMIN_PASSWORD and SECRET_KEY in it.")
    model = env.get("OLLAMA_MODEL", "qwen3:8b")
    if env.get("LLM_PROVIDER", "ollama") == "ollama":
        err = check_ollama(model)
        if err:
            problems.append(err)
    return problems


def run(cmd, cwd=ROOT):
    say(" ".join(str(c) for c in cmd))
    return subprocess.run(cmd, cwd=cwd).returncode


def spawn(cmd, cwd):
    kwargs = {"cwd": cwd}
    if IS_WIN:
        kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE
    return subprocess.Popen(cmd, **kwargs)


def wait_for(url, label, seconds=180):
    say(f"waiting for {label} at {url} (first run downloads the embedding model, be patient)...")
    deadline = time.time() + seconds
    last_status = None
    while time.time() < deadline:
        status, _ = http_ok(url)
        if status == 200:
            say(f"{label} is answering (HTTP 200).")
            return True
        last_status = status
        time.sleep(2)
    if last_status is not None:
        say(f"{label} answered HTTP {last_status}, not 200 - check its window for the error.")
    return False


def main():
    ap = argparse.ArgumentParser(description="Start Enterprise RAG locally")
    ap.add_argument("--check", action="store_true", help="only run checks, start nothing")
    args = ap.parse_args()

    if args.check:
        problems = checks()
        for p in problems:
            print(f"[check] {p}")
        print("[check] all good - run: python start.py" if not problems else f"[check] {len(problems)} thing(s) to fix above.")
        return 0 if not problems else 1

    if not (ROOT / "backend/app/main.py").exists():
        return fail("put start.py inside the unzipped enterprise-rag folder, then run it from there.")
    if not shutil.which("npm"):
        return fail("npm not found - install Node.js 20+ from nodejs.org, then re-run.")

    # .env: create from example on first run and let Sai set his own secrets.
    if not (ROOT / ".env").exists():
        shutil.copy(ROOT / ".env.example", ROOT / ".env")
        say("created .env from .env.example - set your own ADMIN_PASSWORD and SECRET_KEY in it.")
        if IS_WIN:
            os.startfile(ROOT / ".env")  # noqa: S606 - opens Notepad on Windows
        input("[start] edit .env, save it, then press Enter to continue... ")
    env = read_env()
    if env.get("LLM_PROVIDER", "ollama") == "ollama":
        err = check_ollama(env.get("OLLAMA_MODEL", "qwen3:8b"))
        if err:
            return fail(err)

    # Backend deps (only when venv is new or a previous install didn't finish).
    if not VENV_PY.exists():
        if run([sys.executable, "-m", "venv", str(ROOT / ".venv")]) != 0:
            return fail("could not create .venv")
    if not STAMP.exists():
        if run([str(VENV_PY), "-m", "pip", "install", "-r", "backend/requirements.txt"]) != 0:
            return fail("pip install failed - screenshot the error above")
        STAMP.write_text("ok\n", encoding="utf-8")

    # Frontend deps.
    npm = shutil.which("npm")
    if not (ROOT / "frontend/node_modules").exists():
        if run([npm, "install"], cwd=ROOT / "frontend") != 0:
            return fail("npm install failed - screenshot the error above")

    spawn([str(VENV_PY), "-m", "uvicorn", "backend.app.main:app", "--port", "8000"], cwd=ROOT)
    if not wait_for("http://localhost:8000/ready", "backend"):
        return fail("backend did not come up - check the backend window for the error")
    status, body = http_ok("http://localhost:8000/ready")
    say(f"/ready says: {body[:200]}")

    # With REDIS_URL set, uploads are queued in Redis and only the worker
    # indexes them - start it in its own window, same as backend/frontend.
    worker = None
    if should_start_worker(env):
        say("REDIS_URL is set - starting the ingestion worker in its own window.")
        worker = spawn([str(VENV_PY), "-m", "backend.app.worker"], cwd=ROOT)
        time.sleep(2)
        if worker.poll() is not None:
            return fail("ingestion worker exited immediately - check the worker window for the error")

    spawn([npm, "run", "dev"], cwd=ROOT / "frontend")
    if not wait_for("http://localhost:5173", "frontend", seconds=60):
        return fail("frontend did not come up - check the frontend window for the error")

    webbrowser.open("http://localhost:5173")
    say(f"open http://localhost:5173 and log in as {env.get('ADMIN_EMAIL', 'admin@example.com')} (password from .env).")
    say("then drag the files from sample_docs/ into the Documents page, wait for 'indexed',")
    say('and ask: "What is multi-head attention?" - success = answer with a cited source.')
    windows = "backend, worker and frontend" if worker is not None else "backend and frontend"
    say(f"{windows} keep running in their own windows; close those windows to stop.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
