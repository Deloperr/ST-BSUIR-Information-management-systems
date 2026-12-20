"""Запускает ЛР № 4 на временной локальной копии приложения и базы."""

import argparse
import hashlib
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path


LAB_DIR = Path(__file__).resolve().parent
DB_NAME = "lab4"
DB_USER = "lab4_runner"
ADMIN = "lab4_admin"
APP_BOOT = """
from pathlib import Path
from app import create_app
from werkzeug.serving import make_server

with make_server("127.0.0.1", 0, create_app(), threaded=True) as server:
    Path("flask-port").write_text(str(server.server_port), encoding="ascii")
    server.serve_forever()
"""
CHECK_IMPORTS = (
    "import flask, flask_sqlalchemy, flask_jwt_extended, jwt, werkzeug, dotenv, "
    "psycopg2, reportlab, openpyxl, docx, PIL, pyotp, qrcode, stripe, requests, selenium"
)


def say(message):
    print(message, flush=True)


def postgres_bin():
    override = os.environ.get("LAB_PG_BIN")
    candidates = []
    if override:
        candidates.append(Path(override).expanduser())
    else:
        initdb = shutil.which("initdb")
        if initdb:
            candidates.append(Path(initdb).resolve().parent)
        pg_config = shutil.which("pg_config")
        if pg_config:
            candidates.append(Path(subprocess.check_output([pg_config, "--bindir"], text=True).strip()))
        for pattern in (
            "/Library/PostgreSQL/*/bin",
            "/opt/homebrew/opt/postgresql*/bin",
            "/usr/local/opt/postgresql*/bin",
            "/usr/lib/postgresql/*/bin",
        ):
            candidates.extend(sorted(Path("/").glob(pattern.lstrip("/")), reverse=True))
        candidates.append(Path("/Applications/Postgres.app/Contents/Versions/latest/bin"))
    for directory in candidates:
        if all(os.access(directory / tool, os.X_OK) for tool in ("initdb", "pg_ctl", "createdb", "psql")):
            return directory
    raise RuntimeError("Нужны утилиты PostgreSQL. Укажите папку с initdb в LAB_PG_BIN.")


def choose_python(cache):
    if subprocess.run([sys.executable, "-c", CHECK_IMPORTS], capture_output=True).returncode == 0:
        return sys.executable
    venv = cache / "venv"
    venv_python = venv / "bin" / "python"
    if not venv_python.is_file():
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
    if subprocess.run([venv_python, "-c", CHECK_IMPORTS], capture_output=True).returncode != 0:
        say("Устанавливаю Python-зависимости для стенда.")
        subprocess.run(
            [venv_python, "-m", "pip", "install", "-r", LAB_DIR / "requirements-stand.txt"],
            check=True,
        )
    return venv_python


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for_app(process, port_file):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and process.poll() is None:
        if port_file.is_file():
            port = port_file.read_text(encoding="ascii").strip()
            if port:
                url = f"http://127.0.0.1:{port}"
                try:
                    with urllib.request.urlopen(url + "/login", timeout=1):
                        return url
                except (OSError, urllib.error.URLError):
                    pass
        time.sleep(0.25)
    raise RuntimeError("Flask не запустился. Подробности в flask.log.")


def run_stand(project, pg_bin, python, cache, result, scratch):
    source = scratch / "app"
    source.mkdir()
    for folder in ("app", "static", "templates"):
        shutil.copytree(project / folder, source / folder, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(project / "models.py", source / "models.py")

    pg_port = str(free_port())
    db_password = secrets.token_urlsafe(24)
    admin_password = secrets.token_urlsafe(24)
    pass_file = scratch / "pg-password"
    pass_file.write_text(db_password + "\n", encoding="ascii")
    data = scratch / "postgres"
    pg_env = {
        **os.environ,
        "PGHOST": "127.0.0.1",
        "PGPORT": pg_port,
        "PGUSER": DB_USER,
        "PGPASSWORD": db_password,
        "PGDATABASE": DB_NAME,
    }
    app_env = {
        **os.environ,
        "DB_HOST": "127.0.0.1",
        "DB_PORT": pg_port,
        "DB_NAME": DB_NAME,
        "DB_USER": DB_USER,
        "DB_PASSWORD": db_password,
        "SECRET_KEY": secrets.token_hex(32),
        "JWT_SECRET_KEY": secrets.token_hex(32),
        "PYTHON_DOTENV_DISABLED": "1",
        "SMTP_USER": "",
        "SMTP_PASSWORD": "",
    }

    def postgres(command, *args, **kwargs):
        return subprocess.run([pg_bin / command, *args], env=pg_env, check=True, **kwargs)

    say("Поднимаю временный PostgreSQL и импортирую game_store.sql.")
    try:
        with (result / "setup.log").open("w", encoding="utf-8") as log:
            postgres(
                "initdb", "-D", data, "-U", DB_USER, "-A", "scram-sha-256",
                "--pwfile", pass_file, "--no-locale", "--encoding=UTF8",
                stdout=log, stderr=subprocess.STDOUT,
            )
            pass_file.unlink()
            postgres(
                "pg_ctl", "-D", data, "-l", result / "postgres.log",
                "-o", f"-h 127.0.0.1 -p {pg_port} -k {scratch}", "-w", "start",
                stdout=log, stderr=subprocess.STDOUT,
            )
            postgres("createdb", "--maintenance-db=postgres", DB_NAME, stdout=log, stderr=subprocess.STDOUT)
            postgres(
                "psql", "-X", "-q", "-v", "ON_ERROR_STOP=1",
                "-f", project / "database/game_store.sql", stdout=log, stderr=subprocess.STDOUT,
            )
            password_hash = hashlib.sha256(admin_password.encode()).hexdigest()
            postgres(
                "psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-f", "-",
                input=(
                    "INSERT INTO users (username,email,password_hash,is_admin,email_verified) "
                    f"VALUES ('{ADMIN}','{ADMIN}@example.invalid','{password_hash}',TRUE,TRUE);"
                ),
                text=True, stdout=log, stderr=subprocess.STDOUT,
            )

        say("Запускаю копию Flask и четыре браузерных теста.")
        with (result / "flask.log").open("w", encoding="utf-8") as log:
            flask = subprocess.Popen(
                [python, "-c", APP_BOOT], cwd=source, env=app_env, stdout=log, stderr=subprocess.STDOUT
            )
            try:
                base_url = wait_for_app(flask, source / "flask-port")
                test_env = {
                    **os.environ,
                    "LAB_BASE_URL": base_url,
                    "LAB_TEST_DSN": (
                        f"host=127.0.0.1 port={pg_port} dbname={DB_NAME} "
                        f"user={DB_USER} password={db_password}"
                    ),
                    "LAB_ADMIN_USERNAME": ADMIN,
                    "LAB_ADMIN_PASSWORD": admin_password,
                    "LAB_SCREENSHOTS": str(result / "screenshots"),
                    "SE_CACHE_PATH": str(cache / "selenium"),
                    "SE_AVOID_STATS": "true",
                    "PYTHONUNBUFFERED": "1",
                }
                with subprocess.Popen(
                    [python, LAB_DIR / "test_add_game.py"], cwd=LAB_DIR, env=test_env,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                ) as tests, (result / "run.txt").open("w", encoding="utf-8") as journal:
                    for line in tests.stdout:
                        print(line, end="", flush=True)
                        journal.write(line)
                    return tests.wait()
            finally:
                flask.terminate()
                try:
                    flask.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    flask.kill()
                    flask.wait()
    finally:
        if (data / "postmaster.pid").is_file():
            subprocess.run(
                [pg_bin / "pg_ctl", "-D", data, "-m", "fast", "-w", "stop"],
                env=pg_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", nargs="?", type=Path, default=Path.home() / "DBMS" / "Code")
    project = parser.parse_args().project.expanduser().resolve()
    for name in ("app", "templates", "static", "models.py", "database/game_store.sql"):
        if not (project / name).exists():
            raise RuntimeError(f"В папке проекта отсутствует {name}: {project}")
    if sys.version_info < (3, 10):
        raise RuntimeError("Нужен Python 3.10 или новее. Путь можно указать в LAB_PYTHON.")

    pg_bin = postgres_bin()
    cache = LAB_DIR / ".lab4-cache"
    cache.mkdir(exist_ok=True)
    python = choose_python(cache)
    results = LAB_DIR / "results"
    results.mkdir(exist_ok=True)
    prefix = datetime.now().strftime("%Y-%m-%d_%H-%M-%S_")
    result = Path(tempfile.mkdtemp(prefix=prefix, dir=results))
    say(f"Результаты прогона: {result}")
    with tempfile.TemporaryDirectory(prefix="lab4-", dir="/tmp") as directory:
        status = run_stand(project, pg_bin, python, cache, result, Path(directory))
    say("Прогон завершён. Временный стенд остановлен.")
    return status


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as error:
        print(f"Ошибка запуска команды {Path(error.cmd[0]).name} (код {error.returncode}).", file=sys.stderr)
        sys.exit(2)
    except (OSError, RuntimeError) as error:
        print(f"Ошибка запуска: {error}", file=sys.stderr)
        sys.exit(2)
