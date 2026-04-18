import pytest
from unittest.mock import MagicMock, patch
from pathlib import Path

from postman_converter.agents.framework_analyzer import FrameworkAnalyzerAgent
from postman_converter.models import FrameworkBlueprint

@pytest.fixture
def mock_llm():
    llm = MagicMock()
    # Setup default structured response for LLM
    llm.invoke_structured.return_value = {
        "framework_name": "restassured",
        "language": "java",
        "base_test_class": "BaseTest",
        "base_test_import": "com.example.BaseTest",
        "http_client_class": "RestAssured",
        "assertion_style": "assertThat",
        "config_mechanism": "properties",
        "package_pattern": "com.example.tests",
        "test_annotation": "@Test",
        "naming_convention": "camelCase",
        "sample_patterns": ["given().when().then()"]
    }
    return llm

@pytest.fixture
def analyzer(mock_llm):
    return FrameworkAnalyzerAgent(llm=mock_llm)

def test_analyze_caching(analyzer, mock_llm):
    project_path = "/fake/project"
    
    with patch("os.path.abspath", return_value="/absolute/fake/project"), \
         patch.object(analyzer, "_scan_project") as mock_scan, \
         patch.object(analyzer, "_collect_samples") as mock_collect, \
         patch.object(analyzer, "_analyze_with_llm") as mock_analyze:
         
        mock_analyze.return_value = FrameworkBlueprint(
            framework_name="jest",
            language="javascript",
            base_test_class=None,
            base_test_import=None,
            http_client_class="axios",
            assertion_style="expect",
            config_mechanism="env",
            package_pattern="tests",
            test_annotation="test",
            naming_convention="camelCase",
            sample_patterns=[]
        )
        
        # First call
        blueprint1 = analyzer.analyze(project_path)
        assert blueprint1.framework_name == "jest"
        mock_scan.assert_called_once()
        mock_analyze.assert_called_once()
        
        # Second call (should use cache)
        mock_scan.reset_mock()
        mock_analyze.reset_mock()
        blueprint2 = analyzer.analyze(project_path)
        assert blueprint2.framework_name == "jest"
        mock_scan.assert_not_called()
        mock_analyze.assert_not_called()
        
        # Third call with force_refresh
        blueprint3 = analyzer.analyze(project_path, force_refresh=True)
        assert blueprint3.framework_name == "jest"
        mock_scan.assert_called_once()
        mock_analyze.assert_called_once()

def test_scan_project(analyzer):
    with patch("postman_converter.agents.framework_analyzer.Path") as MockPath:
        mock_root = MockPath.return_value
        mock_root.exists.return_value = True
        
        # Setup mock files
        file1 = MagicMock()
        file1.is_dir.return_value = False
        file1.parts = ("fake", "project", "src", "test.java")
        file1.suffix = ".java"
        file1.name = "test.java"
        
        file2 = MagicMock()
        file2.is_dir.return_value = False
        file2.parts = ("fake", "project", "package.json")
        file2.suffix = ".json"
        file2.name = "package.json"
        
        mock_root.rglob.return_value = [file1, file2]
        
        dir1 = MagicMock()
        dir1.is_dir.return_value = True
        dir1.name = "src"
        mock_root.iterdir.return_value = [dir1]
        
        result = analyzer._scan_project("/fake/project")
        
        assert result["languages"]["java"] == 1
        assert str(file2) in result["config_files"]
        assert "src" in result["directory_structure"]

def test_collect_samples(analyzer):
    with patch("postman_converter.agents.framework_analyzer.Path") as MockPath:
        mock_root = MockPath.return_value
        
        # Setup mock file to collect
        mock_file = MagicMock()
        mock_file.is_file.return_value = True
        mock_file.suffix = ".ts"
        mock_file.read_text.return_value = "import { test } from '@playwright/test';"
        mock_file.relative_to.return_value = "tests/example.spec.ts"
        mock_root.rglob.return_value = [mock_file]
        
        scan_result = {"languages": {"typescript": 1}, "config_files": [], "directory_structure": {}}
        
        samples = analyzer._collect_samples("/fake/project", scan_result)
        
        assert len(samples) > 0
        assert samples[0]["path"] == "tests/example.spec.ts"
        assert "import { test }" in samples[0]["content"]

def test_analyze_with_llm(analyzer, mock_llm):
    scan_result = {
        "languages": {"java": 2},
        "config_files": ["pom.xml"],
        "directory_structure": {"src": "directory"}
    }
    samples = [{"path": "src/test/java/ExampleTest.java", "content": "import io.restassured.RestAssured;"}]
    
    blueprint = analyzer._analyze_with_llm(samples, scan_result)
    
    assert blueprint.framework_name == "restassured"
    assert blueprint.language == "java"
    assert blueprint.assertion_style == "assertThat"
    mock_llm.invoke_structured.assert_called_once()

def test_static_fallback(analyzer):
    scan_result = {
        "languages": {"typescript": 2},
        "config_files": [],
        "directory_structure": {}
    }
    samples = [{"path": "spec.ts", "content": "import { expect } from '@playwright/test'; page.goto('url');"}]
    
    blueprint = analyzer._static_fallback(samples, scan_result)
    
    assert blueprint.framework_name == "playwright"
    assert blueprint.language == "typescript"
