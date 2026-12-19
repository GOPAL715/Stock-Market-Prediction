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


if __name__ == "__main__":
    unittest.main()
