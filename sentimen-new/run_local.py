"""Start all development services from an isolated project directory."""
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent


def main():
    env = {**{k: v for k, v in dotenv_values(ROOT / '.env').items() if v is not None}, **os.environ}
    data = Path(env.get('DATA_DIR') or ROOT / 'var').expanduser()
    if not data.is_absolute():
        data = ROOT / data
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    env['DATA_DIR'] = str(data.resolve())
    for name in ('INTERNAL_TOKEN', 'DJANGO_SECRET_KEY'):
        path = data / ('.' + name.lower())
        if not env.get(name):
            try:
                with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as out:
                    out.write(secrets.token_urlsafe(48))
            except FileExistsError:
                pass
            env[name] = path.read_text().strip()
    env.setdefault('FLASK_API_URL', 'http://127.0.0.1:5056')
    env['PYTHONUNBUFFERED'] = '1'
    commands = [['-m', 'backend', 'init-db'], ['frontend/manage.py', 'migrate', '--noinput']]
    for command in commands:
        subprocess.run([sys.executable, *command], cwd=ROOT, env=env, check=True)
    running = []
    try:
        for command in (['-m', 'backend', 'serve'], ['-m', 'backend', 'worker'],
                        ['frontend/manage.py', 'runserver', '127.0.0.1:8000', '--noreload']):
            running.append(subprocess.Popen([sys.executable, *command], cwd=ROOT, env=env))
        while all(proc.poll() is None for proc in running):
            time.sleep(0.3)
        return next((proc.returncode for proc in running if proc.returncode), 1)
    except KeyboardInterrupt:
        return 0
    finally:
        for proc in running:
            if proc.poll() is None:
                proc.terminate()
        for proc in running:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


if __name__ == '__main__':
    raise SystemExit(main())
