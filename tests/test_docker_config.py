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

    def test_prod_compose_has_postgres_redis_and_health_checks(self):
        root = Path(__file__).resolve().parent.parent
        prod = (root / "docker-compose.prod.yml").read_text(encoding="utf-8")
        self.assertIn("postgres:16", prod)
        self.assertIn("redis:7", prod)
        self.assertIn("STOCK_DATABASE_URL", prod)
        self.assertIn("@postgres:5432/stock", prod)
        self.assertIn("STOCK_QUEUE_URL", prod)
        self.assertIn("redis://redis:6379/0", prod)
        self.assertIn("condition: service_healthy", prod)
        self.assertIn("pg_isready", prod)
        self.assertIn("redis-cli", prod)
        self.assertIn("stock-data:/data", prod)
        self.assertIn("STOCK_SECRET_KEY", prod)
        # Secrets must come from the environment, not hardcoded values.
        self.assertIn("${STOCK_SECRET_KEY:?", prod)
        self.assertIn("${STOCK_DB_PASSWORD:?", prod)
        self.assertIn('STOCK_HTTPS: "${STOCK_HTTPS:-1}"', prod)
        self.assertNotIn("postgres:postgres@", prod)
        req = (root / "requirements-prod.txt").read_text(encoding="utf-8")
        self.assertIn("psycopg", req)
        self.assertIn("redis", req)

    def test_dependency_automation_configured(self):
        root = Path(__file__).resolve().parent.parent
        body = (root / ".github" / "dependabot.yml").read_text(encoding="utf-8")
        for ecosystem in ("pip", "github-actions", "docker"):
            self.assertIn(f'package-ecosystem: "{ecosystem}"', body)


if __name__ == "__main__":
    unittest.main()
