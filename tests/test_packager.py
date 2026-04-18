import os
import zipfile
import pytest
from pathlib import Path

from postman_converter.agents.packager import PackagerAgent
from postman_converter.models import GeneratedFile, GeneratedTestSuite

@pytest.fixture
def sample_suite():
    return GeneratedTestSuite(
        framework="restassured",
        language="java",
        files=[
            GeneratedFile(
                file_path="src/test/java/com/gdbank/tests/AuthTest.java",
                content="public class AuthTest {}",
                purpose="test",
                language="java"
            )
        ],
        config_files=[
            GeneratedFile(
                file_path=".env",
                content="BASE_URL=https://api.example.com",
                purpose="config",
                language="properties"
            )
        ],
        auth_utilities=[],
        total_test_files=1
    )

def test_package_standalone_restassured(tmp_path, sample_suite):
    packager = PackagerAgent(output_dir=str(tmp_path))
    
    zip_path_str = packager.package_standalone(sample_suite)
    zip_path = Path(zip_path_str)
    
    # Check that zip was created
    assert zip_path.exists()
    assert zip_path.suffix == ".zip"
    
    # Check contents of the zip
    with zipfile.ZipFile(zip_path, "r") as zf:
        namelist = zf.namelist()
        assert "src/test/java/com/gdbank/tests/AuthTest.java" in namelist
        assert ".env" in namelist
        assert "pom.xml" in namelist  # From Maven scaffolding

def test_package_inject(tmp_path, sample_suite):
    # Setup target directory
    target_dir = tmp_path / "target_project"
    target_dir.mkdir()
    
    # Create an existing config file to test skipping
    env_file = target_dir / ".env"
    env_file.write_text("EXISTING=true", encoding="utf-8")
    
    packager = PackagerAgent(output_dir=str(tmp_path))
    written_files = packager.package_inject(sample_suite, str(target_dir))
    
    # Verify written files
    assert len(written_files) == 1
    assert "AuthTest.java" in written_files[0]
    
    # Verify file contents
    test_file = target_dir / "src/test/java/com/gdbank/tests/AuthTest.java"
    assert test_file.exists()
    assert test_file.read_text() == "public class AuthTest {}"
    
    # Verify existing config was NOT overwritten
    assert env_file.read_text() == "EXISTING=true"

def test_scaffold_node(tmp_path):
    packager = PackagerAgent(output_dir=str(tmp_path))
    suite = GeneratedTestSuite(
        framework="playwright",
        language="typescript",
        files=[],
        config_files=[],
        auth_utilities=[],
        total_test_files=0
    )
    project_dir = tmp_path / "playwright_project"
    project_dir.mkdir()
    
    packager._generate_scaffold(project_dir, suite)
    
    assert (project_dir / "package.json").exists()
    assert (project_dir / "playwright.config.ts").exists()
    assert (project_dir / "tests").is_dir()

def test_scaffold_axios(tmp_path):
    packager = PackagerAgent(output_dir=str(tmp_path))
    suite = GeneratedTestSuite(
        framework="axios",
        language="javascript",
        files=[],
        config_files=[],
        auth_utilities=[],
        total_test_files=0
    )
    project_dir = tmp_path / "axios_project"
    project_dir.mkdir()
    
    packager._generate_scaffold(project_dir, suite)
    
    assert (project_dir / "package.json").exists()
    assert (project_dir / "jest.config.js").exists()
    assert (project_dir / "tests").is_dir()

def test_scaffold_python_requests(tmp_path):
    packager = PackagerAgent(output_dir=str(tmp_path))
    suite = GeneratedTestSuite(
        framework="python_requests",
        language="python",
        files=[],
        config_files=[],
        auth_utilities=[],
        total_test_files=0
    )
    project_dir = tmp_path / "requests_project"
    project_dir.mkdir()
    
    packager._generate_scaffold(project_dir, suite)
    
    assert (project_dir / "requirements.txt").exists()
    assert (project_dir / "pytest.ini").exists()
    assert (project_dir / "conftest.py").exists()
    assert (project_dir / "tests").is_dir()

def test_scaffold_generic(tmp_path):
    packager = PackagerAgent(output_dir=str(tmp_path))
    suite = GeneratedTestSuite(
        framework="unknown_fw",
        language="unknown_lang",
        files=[],
        config_files=[],
        auth_utilities=[],
        total_test_files=5
    )
    project_dir = tmp_path / "generic_project"
    project_dir.mkdir()
    
    packager._generate_scaffold(project_dir, suite)
    
    readme = project_dir / "README.md"
    assert readme.exists()
    content = readme.read_text()
    assert "unknown_fw" in content
    assert "unknown_lang" in content
    assert "5" in content
