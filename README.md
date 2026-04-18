# Postman to Automation Converter Agent

Multi-agent orchestrated solution for XYZ Bank. Converts Postman collections into executable automation test code.

## Quick Start

### 1. Setup
```bash
# Create and activate a virtual environment (recommended)
python -m venv venv
source venv/bin/activate  
On Windows, use: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt


# Configure LLM provider
cp .env.example .env
# Edit .env with your Amazon Bedrock or Azure OpenAI credentials
```

### 2. Run via CLI or Web UI
```bash
# Launch the interactive Web UI
streamlit run app.py

# Basic: Generate RestAssured (Java) tests
python -m postman_converter.cli collection.json

# Generate Playwright (TypeScript), Axios (JavaScript), or Requests (Python)
python -m postman_converter.cli collection.json -f playwright -l typescript
python -m postman_converter.cli collection.json -f axios -l javascript
python -m postman_converter.cli collection.json -f requests -l python

# Inject into existing project
python -m postman_converter.cli collection.json -e /path/to/existing/project

# Full options
python -m postman_converter.cli collection.json \
  -f restassured \
  -l java \
  -e /path/to/existing/project \
  -o ./output \
  --env-file .env \
  -v
```

### 3. Run via Python API
```python
from postman_converter.config import AgentConfig
from postman_converter.agents.coordinator import CoordinatorAgent

config = AgentConfig.from_env()
coordinator = CoordinatorAgent(config=config)

result = coordinator.run(
    postman_json="my_collection.json",
    target_framework="restassured",
    target_language="java",
    existing_project_path="/path/to/my/framework",  # optional
)

print(f"Generated {result.total_files_generated} files → {result.output_path}")
```

## Testing

To run the unit test suite across all agents (Sanitizer, Parser, Analyzer, Translator, Reviewer, Packager, Coordinator):

```bash
# Run all tests
pytest tests/

# Run tests without logfire (if applicable)
pytest -p no:logfire tests/

# Run with coverage (requires pytest-cov)
pytest --cov=postman_converter tests/
```

## Features

- **Chained request handling** — Response-to-request variable passing (dependency graph)
- **PingFederate + Bearer auth** — Generates reusable auth utility classes
- **Nested JSON** — Preserves deep payloads and generates proper JSONPath extraction
- **Existing framework ingestion** — Learns your code patterns and matches them
- **Secret scrubbing** — Strips tokens/PII before LLM processing
- **Self-healing review** — AI reviewer with up to 3 retry iterations
- **Dual LLM support** — Amazon Bedrock (primary) + Azure OpenAI (secondary)

## Architecture

```
Postman JSON → [Sanitizer] → [Parser] → [Framework Analyzer] → [Translator] → [Reviewer] → [Packager] → Output
                                              ↑                      ↕
                                       Existing Project         Self-healing loop
```

## Project Structure

```
postman_converter/
├── __init__.py
├── cli.py                    # CLI entry point
├── config.py                 # Dual-provider LLM config
├── llm_provider.py           # Bedrock / Azure OpenAI abstraction
├── models.py                 # Pydantic data models
└── agents/
    ├── __init__.py
    ├── coordinator.py        # Main orchestrator
    ├── sanitizer.py          # Secret/PII scrubber
    ├── parser.py             # Postman JSON parser
    ├── framework_analyzer.py # Existing codebase analyzer
    ├── translator.py         # Code generation engine
    ├── reviewer.py           # Code review + self-healing
    └── packager.py           # Project packaging
```
