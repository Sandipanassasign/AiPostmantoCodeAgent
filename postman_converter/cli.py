"""
CLI entry point for the Postman to Automation Converter Agent.
Provides a command-line interface for running the conversion pipeline.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from postman_converter.config import AgentConfig
from postman_converter.agents.coordinator import CoordinatorAgent


def setup_logging(level: str = "INFO") -> None:
    """Configure logging with rich formatting."""
    log_format = (
        "%(asctime)s │ %(levelname)-8s │ %(name)-30s │ %(message)s"
    )
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format=log_format,
        datefmt="%H:%M:%S",
    )


def parse_args() -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        prog="postman-converter",
        description=(
            "Postman to Automation Converter Agent — "
            "Convert Postman collections into executable test code"
        ),
    )

    parser.add_argument(
        "collection",
        help="Path to Postman collection JSON file",
    )

    parser.add_argument(
        "-f", "--framework",
        default="restassured",
        choices=["restassured", "playwright", "axios", "requests"],
        help="Target automation framework (default: restassured)",
    )

    parser.add_argument(
        "-l", "--language",
        default="java",
        choices=["java", "typescript", "javascript", "python"],
        help="Target programming language (default: java)",
    )

    parser.add_argument(
        "-e", "--existing-project",
        default=None,
        help=(
            "Path to an existing automation project. "
            "The agent will analyze its patterns and inject generated code."
        ),
    )

    parser.add_argument(
        "-o", "--output",
        default="./output",
        help="Output directory (default: ./output)",
    )

    parser.add_argument(
        "--env-file",
        default=None,
        help="Path to .env file with LLM configuration",
    )

    parser.add_argument(
        "--skip-review",
        action="store_true",
        help="Skip the AI code review step (faster but less reliable)",
    )

    parser.add_argument(
        "--skip-sanitize",
        action="store_true",
        help="Skip the secret/PII sanitization step",
    )

    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Enable verbose (DEBUG) logging",
    )

    return parser.parse_args()


def main() -> None:
    """Main CLI entry point."""
    args = parse_args()

    # Setup logging
    log_level = "DEBUG" if args.verbose else "INFO"
    setup_logging(log_level)

    logger = logging.getLogger("postman_converter.cli")

    # Load config
    config = AgentConfig.from_env(env_path=args.env_file)

    # Validate config
    errors = config.validate()
    if errors:
        logger.error("Configuration errors:")
        for err in errors:
            logger.error("  - %s", err)
        sys.exit(1)

    # Verify collection file exists
    collection_path = Path(args.collection)
    if not collection_path.exists():
        logger.error("Collection file not found: %s", args.collection)
        sys.exit(1)

    # Print startup banner
    logger.info("╔══════════════════════════════════════════════════════╗")
    logger.info("║   Postman to Automation Converter Agent v1.0.0      ║")
    logger.info("║   GD Bank — Multi-Agent Orchestrated Solution       ║")
    logger.info("╚══════════════════════════════════════════════════════╝")
    logger.info("")
    logger.info("Collection:  %s", args.collection)
    logger.info("Framework:   %s", args.framework)
    logger.info("Language:    %s", args.language)
    logger.info("LLM:         %s", config.llm_provider)
    if args.existing_project:
        logger.info("Existing:    %s", args.existing_project)
    logger.info("Output:      %s", args.output)
    logger.info("")

    # Initialize and run
    coordinator = CoordinatorAgent(config=config)

    result = coordinator.run(
        postman_json=args.collection,
        target_framework=args.framework,
        target_language=args.language,
        existing_project_path=args.existing_project,
        output_dir=args.output,
        skip_review=args.skip_review,
    )

    # Exit code
    sys.exit(0 if result.success else 1)


if __name__ == "__main__":
    main()
