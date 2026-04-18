"""
Packager Agent — assembles the generated test suite into a
deployable project structure. Two modes:
  1. Inject: place files into an existing project
  2. Standalone: create a complete project zip
"""

from __future__ import annotations

import logging
import os
import shutil
import zipfile
from pathlib import Path
from typing import Optional

from postman_converter.models import GeneratedFile, GeneratedTestSuite

logger = logging.getLogger(__name__)


class PackagerAgent:
    """
    Takes finalized generated code and packages it into a project structure.
    """

    def __init__(self, output_dir: str = "./output"):
        self.output_dir = Path(output_dir)

    # ── Public API ─────────────────────────────────────────────────────

    def package_standalone(
        self, suite: GeneratedTestSuite
    ) -> str:
        """
        Write all generated files to the output directory and
        create a zip archive. Returns path to the zip file.
        """
        project_dir = self.output_dir / "generated_suite"

        # Clean previous output
        if project_dir.exists():
            shutil.rmtree(project_dir)

        # Write all files
        self._write_files(project_dir, suite.files)
        self._write_files(project_dir, suite.config_files)
        self._write_files(project_dir, suite.auth_utilities)

        # Generate project scaffolding
        self._generate_scaffold(project_dir, suite)

        # Create zip
        zip_path = self.output_dir / "generated_suite.zip"
        self._create_zip(project_dir, zip_path)

        logger.info(
            "Standalone package created: %s (%d files)",
            zip_path,
            len(suite.files) + len(suite.config_files)
            + len(suite.auth_utilities),
        )
        return str(zip_path)

    def package_inject(
        self,
        suite: GeneratedTestSuite,
        target_project_dir: str,
    ) -> list[str]:
        """
        Inject generated files into an existing project directory.
        Returns list of file paths that were written.
        """
        target = Path(target_project_dir)
        if not target.exists():
            raise FileNotFoundError(
                f"Target project directory not found: {target_project_dir}"
            )

        written: list[str] = []

        for gen_file in suite.files + suite.auth_utilities:
            file_path = target / gen_file.file_path
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(gen_file.content, encoding="utf-8")
            written.append(str(file_path))
            logger.info("Injected: %s", file_path)

        # Write config files only if they don't already exist
        for cfg_file in suite.config_files:
            file_path = target / cfg_file.file_path
            if not file_path.exists():
                file_path.parent.mkdir(parents=True, exist_ok=True)
                file_path.write_text(cfg_file.content, encoding="utf-8")
                written.append(str(file_path))
                logger.info("Injected config: %s", file_path)
            else:
                logger.info(
                    "Skipped existing config: %s", file_path
                )

        logger.info(
            "Injected %d files into %s", len(written), target_project_dir
        )
        return written

    # ── Internal Methods ───────────────────────────────────────────────

    def _write_files(
        self, base_dir: Path, files: list[GeneratedFile]
    ) -> None:
        """Write a list of GeneratedFiles to the base directory."""
        for gen_file in files:
            file_path = base_dir / gen_file.file_path
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(gen_file.content, encoding="utf-8")

    def _generate_scaffold(
        self, project_dir: Path, suite: GeneratedTestSuite
    ) -> None:
        """Generate project scaffolding based on framework."""
        framework = suite.framework.lower()

        if framework in ("restassured", "rest_assured", "rest-assured"):
            self._scaffold_maven(project_dir, suite)
        elif framework in ("playwright",):
            self._scaffold_node(project_dir, suite)
        elif framework in ("axios",):
            self._scaffold_axios(project_dir, suite)
        elif framework in ("requests", "python_requests", "python-requests"):
            self._scaffold_python_requests(project_dir, suite)
        else:
            self._scaffold_generic(project_dir, suite)

    def _scaffold_maven(
        self, project_dir: Path, suite: GeneratedTestSuite
    ) -> None:
        """Generate Maven project scaffolding for RestAssured."""
        pom = """\
<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0"
         xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
         xsi:schemaLocation="http://maven.apache.org/POM/4.0.0 http://maven.apache.org/xsd/maven-4.0.0.xsd">
    <modelVersion>4.0.0</modelVersion>

    <groupId>com.gdbank.automation</groupId>
    <artifactId>api-test-suite</artifactId>
    <version>1.0.0</version>
    <packaging>jar</packaging>

    <properties>
        <maven.compiler.source>17</maven.compiler.source>
        <maven.compiler.target>17</maven.compiler.target>
        <restassured.version>5.4.0</restassured.version>
        <testng.version>7.9.0</testng.version>
        <jackson.version>2.17.0</jackson.version>
    </properties>

    <dependencies>
        <dependency>
            <groupId>io.rest-assured</groupId>
            <artifactId>rest-assured</artifactId>
            <version>${restassured.version}</version>
        </dependency>
        <dependency>
            <groupId>org.testng</groupId>
            <artifactId>testng</artifactId>
            <version>${testng.version}</version>
        </dependency>
        <dependency>
            <groupId>com.fasterxml.jackson.core</groupId>
            <artifactId>jackson-databind</artifactId>
            <version>${jackson.version}</version>
        </dependency>
        <dependency>
            <groupId>io.github.cdimascio</groupId>
            <artifactId>dotenv-java</artifactId>
            <version>3.0.0</version>
        </dependency>
        <dependency>
            <groupId>org.hamcrest</groupId>
            <artifactId>hamcrest</artifactId>
            <version>2.2</version>
        </dependency>
    </dependencies>

    <build>
        <plugins>
            <plugin>
                <groupId>org.apache.maven.plugins</groupId>
                <artifactId>maven-surefire-plugin</artifactId>
                <version>3.2.5</version>
            </plugin>
        </plugins>
    </build>
</project>
"""
        (project_dir / "pom.xml").write_text(pom, encoding="utf-8")

        # Create standard Maven directories
        (project_dir / "src/test/java/com/gdbank/tests").mkdir(
            parents=True, exist_ok=True
        )
        (project_dir / "src/test/resources").mkdir(
            parents=True, exist_ok=True
        )

    def _scaffold_node(
        self, project_dir: Path, suite: GeneratedTestSuite
    ) -> None:
        """Generate Node.js project scaffolding for Playwright."""
        package_json = """\
{
  "name": "api-test-suite",
  "version": "1.0.0",
  "description": "Generated API test suite from Postman collection",
  "scripts": {
    "test": "npx playwright test",
    "test:api": "npx playwright test --project=api"
  },
  "devDependencies": {
    "@playwright/test": "^1.42.0",
    "dotenv": "^16.4.0"
  }
}
"""
        (project_dir / "package.json").write_text(
            package_json, encoding="utf-8"
        )

        playwright_config = """\
import { defineConfig } from '@playwright/test';
import dotenv from 'dotenv';
dotenv.config();

export default defineConfig({
  testDir: './tests',
  timeout: 30000,
  retries: 1,
  use: {
    baseURL: process.env.BASE_URL || 'https://api.example.com',
    extraHTTPHeaders: {
      'Accept': 'application/json',
      'Content-Type': 'application/json',
    },
  },
  projects: [
    {
      name: 'api',
      testMatch: '**/*.spec.ts',
    },
  ],
});
"""
        (project_dir / "playwright.config.ts").write_text(
            playwright_config, encoding="utf-8"
        )

        # Create test directory
        (project_dir / "tests").mkdir(parents=True, exist_ok=True)

    def _scaffold_axios(
        self, project_dir: Path, suite: GeneratedTestSuite
    ) -> None:
        """Generate Node.js project scaffolding for Axios + Jest."""
        package_json = """\
{
  "name": "api-test-suite",
  "version": "1.0.0",
  "description": "Generated API test suite from Postman collection",
  "scripts": {
    "test": "jest --verbose",
    "test:watch": "jest --watch"
  },
  "devDependencies": {
    "axios": "^1.7.0",
    "jest": "^29.7.0",
    "dotenv": "^16.4.0"
  }
}
"""
        (project_dir / "package.json").write_text(
            package_json, encoding="utf-8"
        )

        jest_config = """\
module.exports = {
  testEnvironment: 'node',
  testMatch: ['**/tests/**/*.test.js', '**/tests/**/*.test.ts'],
  testTimeout: 30000,
  verbose: true,
};
"""
        (project_dir / "jest.config.js").write_text(
            jest_config, encoding="utf-8"
        )

        # Create directories
        (project_dir / "tests").mkdir(parents=True, exist_ok=True)
        (project_dir / "auth").mkdir(parents=True, exist_ok=True)

    def _scaffold_python_requests(
        self, project_dir: Path, suite: GeneratedTestSuite
    ) -> None:
        """Generate Python project scaffolding for requests + pytest."""
        requirements = """\
requests>=2.31.0
pytest>=8.0.0
python-dotenv>=1.0.0
pytest-html>=4.1.0
"""
        (project_dir / "requirements.txt").write_text(
            requirements, encoding="utf-8"
        )

        pytest_ini = """\
[pytest]
testpaths = tests
python_files = test_*.py
python_classes = Test*
python_functions = test_*
addopts = -v --tb=short
"""
        (project_dir / "pytest.ini").write_text(
            pytest_ini, encoding="utf-8"
        )

        conftest = """\
import os
import pytest
import requests
from dotenv import load_dotenv

load_dotenv()


@pytest.fixture(scope="session")
def base_url():
    return os.getenv("BASE_URL", "https://api.example.com")


@pytest.fixture(scope="session")
def session(base_url):
    s = requests.Session()
    s.headers.update({
        "Content-Type": "application/json",
        "Accept": "application/json",
    })
    return s


@pytest.fixture(scope="session")
def auth_token(session, base_url):
    token_url = os.getenv("PINGFED_TOKEN_URL", f"{base_url}/as/token.oauth2")
    resp = session.post(token_url, data={
        "grant_type": "client_credentials",
        "client_id": os.getenv("PINGFED_CLIENT_ID", ""),
        "client_secret": os.getenv("PINGFED_CLIENT_SECRET", ""),
    })
    resp.raise_for_status()
    token = resp.json().get("access_token")
    session.headers["Authorization"] = f"Bearer {token}"
    return token
"""
        (project_dir / "conftest.py").write_text(
            conftest, encoding="utf-8"
        )

        # Create directories
        (project_dir / "tests").mkdir(parents=True, exist_ok=True)
        (project_dir / "auth").mkdir(parents=True, exist_ok=True)

    def _scaffold_generic(
        self, project_dir: Path, suite: GeneratedTestSuite
    ) -> None:
        """Generate minimal scaffolding for other frameworks."""
        readme = (
            f"# Generated API Test Suite\n\n"
            f"Framework: {suite.framework}\n"
            f"Language: {suite.language}\n"
            f"Total test files: {suite.total_test_files}\n"
        )
        (project_dir / "README.md").write_text(readme, encoding="utf-8")

    @staticmethod
    def _create_zip(source_dir: Path, zip_path: Path) -> None:
        """Create a zip archive from a directory."""
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for file_path in source_dir.rglob("*"):
                if file_path.is_file():
                    arcname = file_path.relative_to(source_dir)
                    zf.write(file_path, arcname)
