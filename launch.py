#!/usr/bin/env python3
"""
InfraProfile AI – Single-port launcher.
Frontend + backend served from the same origin → downloads work in Chrome macOS.
"""
import sys, os, http.client, threading, webbrowser, socket, time
import subprocess, pathlib, signal

ROOT = pathlib.Path(__file__).parent
BACKEND_DIR = ROOT / "backend"

def find_free_port(start=8700):
    for p in range(start, start+100):
        with socket.socket() as s:
            if s.connect_ex(('127.0.0.1', p)) != 0:
                return p

def find_python():
    # Prefer conda env if set, then anaconda locations, then PATH python
    candidates = []
    conda = os.environ.get('CONDA_PREFIX')
    if conda:
        candidates.append(str(pathlib.Path(conda) / 'bin' / 'python'))
    for p in ['/opt/anaconda3/bin/python3', '/opt/anaconda3/bin/python',
              str(pathlib.Path.home()/'anaconda3/bin/python3'),
              str(pathlib.Path.home()/'miniconda3/bin/python3'),
              'python3', 'python', sys.executable]:
        if p and p not in candidates:
            candidates.append(p)
    for py in candidates:
        try:
            r = subprocess.run([py, '-c', 'import fastapi, uvicorn'],
                               capture_output=True, timeout=5)
            if r.returncode == 0:
                return py
        except Exception:
            pass
    return sys.executable

def wait_ready(port, timeout=30):
    for _ in range(int(timeout/0.4)):
        time.sleep(0.4)
        try:
            c = http.client.HTTPConnection('127.0.0.1', port, timeout=1)
            c.request('GET', '/app')
            r = c.getresponse()
            r.read()
            c.close()
            if r.status in (200, 302, 307):
                return True
        except Exception:
            continue
    return False

def start_backend(python, port):
    env = os.environ.copy()
    env['PYTHONPATH'] = str(BACKEND_DIR)
    env['PYTHONUNBUFFERED'] = '1'
    env['INFRAPROFILE_PORT'] = str(port)
    env['INFRAPROFILE_DB'] = str(pathlib.Path.home()/'.infraprofile'/'infraprofile.db')
    env['PATH'] = str(pathlib.Path(python).parent) + os.pathsep + env.get('PATH','')
    (pathlib.Path.home()/'.infraprofile').mkdir(exist_ok=True)

    return subprocess.Popen(
        [python, '-m', 'uvicorn', 'main:app',
         '--host', '127.0.0.1', '--port', str(port), '--log-level', 'warning'],
        cwd=str(BACKEND_DIR), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT
    )

print("\n🚀 InfraProfile AI v5.0")
print("─" * 44)

python = find_python()
print(f"✓ Python: {python}")

port = find_free_port(8700)
print(f"✓ Port: {port}")

proc = start_backend(python, port)

lines = []
def _rd():
    for l in proc.stdout:
        lines.append(l.decode('utf-8','replace').rstrip())
threading.Thread(target=_rd, daemon=True).start()

print("⚡ Khởi động server...")
if not wait_ready(port, 30):
    print("❌ Backend không phản hồi. Output:")
    for l in lines[-20:]: print(f"   {l}")
    proc.terminate(); sys.exit(1)
print("✓ Server sẵn sàng")

url = f"http://127.0.0.1:{port}/app"
print(f"\n╔════════════════════════════════════════════╗")
print(f"║  Mở trình duyệt: {url:<26}║")
print(f"║  API docs: http://127.0.0.1:{port}/docs       ║")
print(f"╚════════════════════════════════════════════╝\n")

webbrowser.open(url)

def shutdown(*a):
    print("\n👋 Tắt InfraProfile AI...")
    try: proc.terminate()
    except Exception: pass
    sys.exit(0)

signal.signal(signal.SIGINT, shutdown)
signal.signal(signal.SIGTERM, shutdown)
print("Nhấn Ctrl+C để tắt\n")
proc.wait()
