"""The container files: the Dockerfile, the run script, the health check and the log config."""
import configparser
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class ContainerFilesTests(unittest.TestCase):
    def test_log_config_is_console_only(self):
        config = configparser.ConfigParser()
        config.read(REPO / "src/web/uvicorn_log_config.ini")
        self.assertEqual(config["handlers"]["keys"], "consoleHandler")

    def test_dockerfile_runs_app_with_healthcheck(self):
        text = (REPO / "DOCKERFILE").read_text()
        for needle in ["FROM python:3.12-slim", "uv sync --locked --no-dev", "web.main:app",
                       "HEALTHCHECK", "web/healthcheck.py", "EXPOSE 8000"]:
            self.assertIn(needle, text)

    def test_create_script_has_no_personal_paths_and_uses_env_file(self):
        text = (REPO / "create-container-route-tools.sh").read_text()
        self.assertIn("--env-file", text)
        self.assertIn("HOST_PORT=8006", text)
        self.assertNotIn("/home/", text)
        self.assertTrue(os.access(REPO / "create-container-route-tools.sh", os.X_OK))

    def test_time_zone_comes_from_env_file_not_the_script(self):
        self.assertNotIn("TZ", (REPO / "create-container-route-tools.sh").read_text())
        self.assertIn("# TZ=Europe/Oslo", (REPO / ".env.example").read_text().splitlines())
        self.assertIn("`TZ`", (REPO / "README.md").read_text())

    def test_healthcheck_reports_unreachable_server(self):
        result = subprocess.run([sys.executable, str(REPO / "src/web/healthcheck.py")],
                                capture_output=True, text=True,
                                env={**os.environ, "HEALTH_URL": "http://127.0.0.1:9/health"})
        self.assertEqual(result.returncode, 1)

    def test_readme_documents_web_app_strava_and_docker(self):
        text = (REPO / "README.md").read_text()
        for heading in ["## Web app", "## Strava API app", "## Docker"]:
            self.assertIn(heading, text)
        self.assertIn("create-container-route-tools.sh", text)
        self.assertIn("Authorization Callback Domain", text)
        self.assertIn("python src\\generate-wheel.py", text)
        self.assertIn("## Ways to run", text)
        self.assertIn("runs on your computer or in Docker", text)
        for needle in ["./run-web-app.sh", "--host 0.0.0.0", "uv run python src/generate-wheel.py",
                       "uv run --env-file ..\\.env uvicorn web.main:app", "### Set up .env",
                       "STRAVA_CLIENT_ID=", "STRAVA_CLIENT_SECRET=", "activity:read_all",
                       "restart it after a change"]:
            self.assertIn(needle, text)
        self.assertNotIn("cd src && uv run", text)

    def test_readme_tells_how_to_get_cli_output_out_of_the_container(self):
        self.assertIn("docker cp route-tools:/app/docs/activity_wheel.png", (REPO / "README.md").read_text())

    def test_dockerignore_keeps_secrets_and_local_files_out_of_the_build(self):
        lines = (REPO / ".dockerignore").read_text().split()
        for entry in [".env", ".venv", ".git", "**/__pycache__"]:
            self.assertIn(entry, lines)

    def test_run_script_starts_the_app_with_uv_and_the_env_file(self):
        path = REPO / "run-web-app.sh"
        text = path.read_text()
        self.assertTrue(os.access(path, os.X_OK))
        for needle in ['cd "$(dirname "$0")/src"', "uv run --env-file ../.env uvicorn web.main:app",
                       "--log-config web/uvicorn_log_config.ini", '"$@"']:
            self.assertIn(needle, text)
        self.assertNotIn("/home/", text)
        self.assertEqual(subprocess.run(["bash", "-n", str(path)]).returncode, 0)

    def test_run_script_without_env_file_says_to_copy_the_example(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "run-web-app.sh"
            shutil.copy(REPO / "run-web-app.sh", script)
            (Path(tmp) / "src").mkdir()
            result = subprocess.run(["bash", str(script)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Copy .env.example to .env", result.stderr)


if __name__ == "__main__":
    unittest.main()
