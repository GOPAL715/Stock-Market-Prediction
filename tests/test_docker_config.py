import unittest
from pathlib import Path


class DockerConfigTests(unittest.TestCase):
    def test_dockerfile_and_compose_exist(self):
        root = Path(__file__).resolve().parent.parent
        df = (root / "Dockerfile").read_text(encoding="utf-8")
        dc = (root / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("FROM python:3.12", df)
        self.assertIn("5000", dc)
        self.assertTrue((root / ".dockerignore").exists())

    def test_dockerfile_is_multi_stage_non_root_with_healthcheck(self):
        root = Path(__file__).resolve().parent.parent
        df = (root / "Dockerfile").read_text(encoding="utf-8")
        self.assertGreaterEqual(df.count("FROM "), 2, "expected a multi-stage build")
        self.assertIn("USER app", df)
        self.assertNotIn("USER root", df)
        self.assertIn("HEALTHCHECK", df)
        self.assertIn("/api/health", df)
        self.assertIn("gunicorn", df)
        self.assertNotIn("flask run", df.lower())
        self.assertIn("VOLUME [\"/data\"]", df)

    def test_compose_has_persistent_volume_and_env_passthrough(self):
        root = Path(__file__).resolve().parent.parent
        dc = (root / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("stock-data:/data", dc)
        self.assertIn("STOCK_SECRET_KEY", dc)
        self.assertIn("STOCK_HTTPS", dc)
        self.assertIn("STOCK_DB_PATH", dc)
        for var in ("UPSTOX_CLIENT_ID", "UPSTOX_CLIENT_SECRET", "UPSTOX_REDIRECT_URI"):
            self.assertIn(var, dc)
        self.assertIn("healthcheck", dc)
        self.assertIn("/api/health", dc)


if __name__ == "__main__":
    unittest.main()
