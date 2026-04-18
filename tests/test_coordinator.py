import os
from unittest.mock import MagicMock, patch
import pytest

from postman_converter.agents.coordinator import CoordinatorAgent, PipelineResult
from postman_converter.models import (
    NormalizedCollection,
    FrameworkBlueprint,
    GeneratedTestSuite,
    GeneratedFile
)

@pytest.fixture
def mock_config():
    config = MagicMock()
    config.validate.return_value = []
    config.llm_provider = "bedrock"
    config.max_review_iterations = 1
    return config

@pytest.fixture
def coordinator(mock_config):
    with patch("postman_converter.agents.coordinator.LLMProvider"):
        coord = CoordinatorAgent(config=mock_config)
        
        # Mock sub-agents to isolate coordinator logic
        coord._sanitizer = MagicMock()
        coord._sanitizer.sanitize_collection.return_value = {"info": {"name": "Test Collection"}, "item": []}
        coord._sanitizer.findings = ["secret1"]
        
        coord._parser = MagicMock()
        coord._parser.parse.return_value = NormalizedCollection(
            name="Test Collection",
            folders=[],
            requests=[],
            variables=[],
            execution_order=[],
            total_requests=1,
            total_folders=0
        )
        
        coord._analyzer = MagicMock()
        coord._analyzer.analyze.return_value = FrameworkBlueprint(
            framework_name="jest",
            language="javascript",
            directory_structure={}
        )
        
        coord._translator = MagicMock()
        coord._translator.translate.return_value = GeneratedTestSuite(
            framework="jest",
            language="javascript",
            files=[GeneratedFile(file_path="test.js", content="test();", purpose="test", language="javascript")],
            config_files=[],
            auth_utilities=[],
            total_test_files=1
        )
        
        coord._reviewer = MagicMock()
        coord._reviewer.review_suite.return_value = GeneratedTestSuite(
            framework="jest",
            language="javascript",
            files=[GeneratedFile(file_path="test.js", content="test();", purpose="test", language="javascript")],
            config_files=[],
            auth_utilities=[],
            total_test_files=1
        )
        
        return coord

@patch("postman_converter.agents.coordinator.PackagerAgent")
def test_coordinator_standalone_run(MockPackagerAgent, coordinator, tmp_path):
    mock_packager_instance = MockPackagerAgent.return_value
    mock_packager_instance.package_standalone.return_value = "/fake/output.zip"
    
    postman_dict = {"info": {"name": "Test"}}
    
    result = coordinator.run(
        postman_json=postman_dict,
        target_framework="playwright",
        target_language="typescript",
        output_dir=str(tmp_path),
        skip_review=False
    )
    
    assert result.success is True
    assert result.collection_name == "Test Collection"
    assert result.total_requests == 1
    assert result.sanitizer_findings == 1
    assert result.output_path == "/fake/output.zip"
    
    # Verify sub-agents were called
    coordinator._sanitizer.sanitize_collection.assert_called_once_with(postman_dict)
    coordinator._parser.parse.assert_called_once()
    coordinator._analyzer.analyze.assert_not_called()  # Because no existing_project_path
    
    # Check translator arguments
    kwargs = coordinator._translator.translate.call_args[1]
    assert kwargs["target_framework"] == "playwright"
    assert kwargs["target_language"] == "typescript"
    assert kwargs["blueprint"] is None
    
    coordinator._reviewer.review_suite.assert_called_once()
    mock_packager_instance.package_standalone.assert_called_once()
    mock_packager_instance.package_inject.assert_not_called()

@patch("postman_converter.agents.coordinator.PackagerAgent")
def test_coordinator_inject_run(MockPackagerAgent, coordinator, tmp_path):
    mock_packager_instance = MockPackagerAgent.return_value
    mock_packager_instance.package_inject.return_value = ["/fake/target/test.js"]
    
    postman_dict = {"info": {"name": "Test"}}
    target_project = str(tmp_path / "existing_project")
    
    result = coordinator.run(
        postman_json=postman_dict,
        existing_project_path=target_project,
        output_dir=str(tmp_path),
        skip_review=True
    )
    
    assert result.success is True
    assert result.output_path == target_project
    
    # Verify analyzer was called
    coordinator._analyzer.analyze.assert_called_once_with(target_project)
    
    # Check translator arguments - should be overridden by blueprint
    kwargs = coordinator._translator.translate.call_args[1]
    assert kwargs["target_framework"] == "jest"
    assert kwargs["target_language"] == "javascript"
    assert kwargs["blueprint"] is not None
    
    # Reviewer should be skipped
    coordinator._reviewer.review_suite.assert_not_called()
    
    # Packager should use inject
    mock_packager_instance.package_inject.assert_called_once()
    mock_packager_instance.package_standalone.assert_not_called()

@patch("postman_converter.agents.coordinator.PackagerAgent")
def test_coordinator_exception_handling(MockPackagerAgent, coordinator, tmp_path):
    mock_packager_instance = MockPackagerAgent.return_value
    
    # Make parser throw an exception
    coordinator._parser.parse.side_effect = ValueError("Invalid Postman Collection")
    
    result = coordinator.run(
        postman_json={"invalid": "json"},
        output_dir=str(tmp_path)
    )
    
    # Result should reflect failure
    assert result.success is False
    assert len(result.errors) > 0
    assert "Invalid Postman Collection" in result.errors[0]
    
    # Subsequent stages should not have been called
    coordinator._translator.translate.assert_not_called()
    mock_packager_instance.package_standalone.assert_not_called()

def test_load_collection_from_file(coordinator, tmp_path):
    json_path = tmp_path / "test.json"
    json_path.write_text('{"info": {"name": "File JSON"}}', encoding="utf-8")
    
    # We expect this to fail downstream because the mock parser expects a dict and returns NormalizedCollection,
    # but the test just checks the loader. Let's patch PackagerAgent anyway to be safe.
    with patch("postman_converter.agents.coordinator.PackagerAgent"):
        result = coordinator.run(
            postman_json=str(json_path),
            output_dir=str(tmp_path)
        )
    
    assert result.success is True
    coordinator._sanitizer.sanitize_collection.assert_called_once_with({"info": {"name": "File JSON"}})

def test_load_collection_from_string(coordinator, tmp_path):
    json_str = '{"info": {"name": "String JSON"}}'
    
    with patch("postman_converter.agents.coordinator.PackagerAgent"):
        result = coordinator.run(
            postman_json=json_str,
            output_dir=str(tmp_path)
        )
    
    assert result.success is True
    coordinator._sanitizer.sanitize_collection.assert_called_once_with({"info": {"name": "String JSON"}})
