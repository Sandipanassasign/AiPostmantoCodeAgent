"""
Streamlit Web UI for the Postman to Automation Converter Agent.
Provides drag-and-drop collection upload with real-time pipeline progress.
"""

from __future__ import annotations

import json
import logging
import time
from io import StringIO
from pathlib import Path

import streamlit as st

from postman_converter.config import AgentConfig
from postman_converter.agents.coordinator import CoordinatorAgent, PipelineResult

# ── Page Config ────────────────────────────────────────────────────────

st.set_page_config(
    page_title="Postman → Automation Converter",
    page_icon="🔄",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Custom CSS ─────────────────────────────────────────────────────────

st.markdown("""
<style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');

    .stApp {
        font-family: 'Inter', sans-serif;
    }

    .main-header {
        background: linear-gradient(135deg, #1a1a2e 0%, #16213e 50%, #0f3460 100%);
        padding: 2.5rem;
        border-radius: 16px;
        margin-bottom: 2rem;
        border: 1px solid rgba(255,255,255,0.08);
    }
    .main-header h1 {
        color: #e94560;
        margin: 0 0 0.5rem 0;
        font-size: 2rem;
        font-weight: 700;
    }
    .main-header p {
        color: #a0aec0;
        margin: 0;
        font-size: 1rem;
    }

    .stat-card {
        background: linear-gradient(135deg, #1a1a2e, #16213e);
        border: 1px solid rgba(233,69,96,0.3);
        border-radius: 12px;
        padding: 1.2rem;
        text-align: center;
    }
    .stat-card h3 {
        color: #e94560;
        font-size: 1.8rem;
        margin: 0;
        font-weight: 700;
    }
    .stat-card p {
        color: #a0aec0;
        font-size: 0.85rem;
        margin: 0.3rem 0 0 0;
    }

    .agent-card {
        display: flex; align-items: center; gap: 10px;
        padding: 8px 14px; border-radius: 8px;
        border: 1px solid rgba(255,255,255,0.06);
        background: rgba(255,255,255,0.02);
        font-size: 0.85rem; margin: 4px 0;
        transition: all 0.3s ease;
    }
    .agent-card .icon { font-size: 1.1rem; min-width: 24px; text-align: center; }
    .agent-card .name { font-weight: 600; min-width: 140px; }
    .agent-card .detail { color: #888; font-size: 0.78rem; flex: 1; }
    .agent-card .badge {
        font-size: 0.68rem; font-weight: 600;
        padding: 2px 8px; border-radius: 20px;
        text-transform: uppercase; letter-spacing: 0.5px;
    }
    .agent-card.waiting  { opacity: 0.45; }
    .agent-card.waiting  .badge { background: #333; color: #888; }
    .agent-card.running  { border-color: #f0ad4e; background: rgba(240,173,78,0.06); }
    .agent-card.running  .badge { background: #f0ad4e; color: #000; animation: pulse 1.5s infinite; }
    .agent-card.done     { border-color: #00c853; background: rgba(0,200,83,0.05); }
    .agent-card.done     .badge { background: #00c853; color: #000; }
    .agent-card.skipped  { opacity: 0.5; }
    .agent-card.skipped  .badge { background: #555; color: #aaa; }
    .agent-card.error    { border-color: #e94560; background: rgba(233,69,96,0.06); }
    .agent-card.error    .badge { background: #e94560; color: #fff; }
    @keyframes pulse {
        0%, 100% { opacity: 1; }
        50%      { opacity: 0.5; }
    }
</style>
""", unsafe_allow_html=True)


# ── Header ─────────────────────────────────────────────────────────────

st.markdown("""
<div class="main-header">
    <h1>🔄 Postman → Automation Converter</h1>
    <p>GD Bank • Multi-Agent Orchestrated Solution • Converts Postman collections into production-ready test code</p>
</div>
""", unsafe_allow_html=True)


# ── Sidebar Configuration ──────────────────────────────────────────────

with st.sidebar:
    st.markdown("## ⚙️ Configuration")

    st.markdown("### 🎯 Target Framework & Language")

    # Framework ↔ Language mapping (interdependent)
    _FW_LANG = {
        "restassured": {"label": "🟠 RestAssured",          "languages": {"Java": "java"}},
        "playwright":  {"label": "🟢 Playwright",           "languages": {"TypeScript": "typescript", "JavaScript": "javascript"}},
        "axios":       {"label": "🔵 Axios + Jest",         "languages": {"JavaScript": "javascript", "TypeScript": "typescript"}},
        "requests":    {"label": "🐍 Python Requests + pytest", "languages": {"Python": "python"}},
    }

    framework = st.selectbox(
        "Framework",
        list(_FW_LANG.keys()),
        format_func=lambda x: _FW_LANG[x]["label"],
        label_visibility="collapsed",
    )

    available_langs = _FW_LANG[framework]["languages"]
    if len(available_langs) == 1:
        # Single language — show as info, no dropdown needed
        lang_label, language = next(iter(available_langs.items()))
        st.info(f"Language: **{lang_label}**")
    else:
        # Multiple languages — let user pick
        selected_lang_label = st.selectbox(
            "Language",
            list(available_langs.keys()),
            label_visibility="collapsed",
        )
        language = available_langs[selected_lang_label]

    st.markdown("---")

    st.markdown("### 📂 Output Mode")
    output_mode = st.radio(
        "How to output generated code:",
        ["standalone", "inject"],
        format_func=lambda x: {
            "standalone": "📦 Standalone Suite (ZIP)",
            "inject": "💉 Inject into Existing Project",
        }.get(x, x),
        label_visibility="collapsed",
    )

    existing_project = None
    if output_mode == "inject":
        existing_project = st.text_input(
            "Existing project path:",
            placeholder="/path/to/your/automation/project",
        )

    st.markdown("---")

    st.markdown("### 🤖 LLM Provider")
    provider = st.selectbox(
        "Provider",
        ["gcp", "vertexai", "bedrock", "azure_openai"],
        format_func=lambda x: {
            "bedrock": "☁️ Amazon Bedrock",
            "azure_openai": "🔷 Azure OpenAI",
            "gcp": "🟡 GCP — Gemini API Key (GCP Console)",
            "vertexai": "🟢 GCP Vertex AI (gcloud ADC)",
        }.get(x, x),
        label_visibility="collapsed",
    )

    if provider == "gcp":
        st.info(
            "**No gcloud CLI needed.** Get a free API key directly from GCP Console:\n"
            "1. Go to **console.cloud.google.com**\n"
            "2. Search **\"Generative Language API\"** → Enable it\n"
            "3. **APIs & Services → Credentials → + Create Credentials → API key**\n"
            "4. Copy the key (starts with `AIza...`) and paste below",
            icon="🔑",
        )
        gcp_api_key = st.text_input(
            "Gemini API Key (from GCP Console)",
            type="password",
            placeholder="AIzaSy...",
            help="GCP Console → APIs & Services → Credentials → Create API Key",
        )
        gcp_model = st.selectbox(
            "Gemini Model",
            [
                "gemini-2.5-flash",
                "gemini-2.5-pro",
                "gemini-2.0-flash-lite",
            ],
            help="gemini-2.5-flash recommended for new API keys",
        )
        vertexai_project = None
        vertexai_location = None
        vertexai_model = None
    elif provider == "vertexai":
        st.info(
            "Uses your personal GCP login via Application Default Credentials.  \n"
            "Run **once** in a terminal:  \n"
            "`gcloud auth application-default login`",
            icon="🔐",
        )
        vertexai_project = st.text_input(
            "GCP Project ID",
            placeholder="my-gcp-project-123",
            help="Find it in GCP Console → top navigation bar",
        )
        vertexai_location = st.selectbox(
            "Region",
            ["us-central1", "us-east4", "europe-west4", "asia-southeast1"],
        )
        vertexai_model = st.selectbox(
            "Gemini Model",
            ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash-lite"],
        )
        gcp_api_key = None
        gcp_model = None
    else:
        gcp_api_key = None
        gcp_model = None
        vertexai_project = None
        vertexai_location = None
        vertexai_model = None

    st.markdown("---")

    st.markdown("### 🛡️ Options")
    skip_review = st.checkbox("Skip AI code review (faster)")
    verbose = st.checkbox("Verbose logging")

    output_dir = st.text_input(
        "Output directory:",
        value="./output",
    )


# ── Main Content Area ─────────────────────────────────────────────────

col1, col2 = st.columns([3, 2])

with col1:
    st.markdown("### 📤 Upload Files")

    uploaded_file = st.file_uploader(
        "📋 **Postman Collection** (required)",
        type=["json"],
        accept_multiple_files=False,
        help="Supports Postman Collection v2.0 and v2.1 formats",
    )

    ucol1, ucol2 = st.columns(2)
    with ucol1:
        env_file = st.file_uploader(
            "🌍 **Environment** (optional)",
            type=["json"],
            key="env_upload",
            help="Postman Environment export — variables merged into collection",
        )
    with ucol2:
        payload_files_upload = st.file_uploader(
            "📎 **Payload JSONs** (optional)",
            type=["json"],
            key="payload_upload",
            accept_multiple_files=True,
            help="External JSON payloads — matched to requests by filename",
        )

    # Parse environment
    environment_data = None
    if env_file:
        try:
            environment_data = json.load(env_file)
            env_name = environment_data.get("name", "Unknown")
            active = [v for v in environment_data.get("values", []) if v.get("enabled", True)]
            st.success(f"🌍 Environment: **{env_name}** ({len(active)} variables)")
        except Exception:
            st.warning("Could not parse environment file")
            environment_data = None

    # Parse payloads
    parsed_payloads = []
    if payload_files_upload:
        for pf in payload_files_upload:
            try:
                data = json.load(pf)
                parsed_payloads.append({"name": pf.name, "data": data})
                st.success(f"📎 Payload: **{pf.name}**")
            except Exception:
                st.warning(f"Could not parse {pf.name}")

    if uploaded_file:
        try:
            collection_data = json.load(uploaded_file)
            info = collection_data.get("info", {})

            # Preview
            st.success(f"✅ Loaded: **{info.get('name', 'Unknown')}**")

            # Count items
            def count_items(items):
                count = 0
                for item in items:
                    if "item" in item:
                        count += count_items(item["item"])
                    else:
                        count += 1
                return count

            total_items = count_items(collection_data.get("item", []))
            total_folders = sum(
                1 for item in collection_data.get("item", [])
                if "item" in item
            )

            cols = st.columns(3)
            with cols[0]:
                st.markdown(
                    f'<div class="stat-card"><h3>{total_items}</h3>'
                    f'<p>API Requests</p></div>',
                    unsafe_allow_html=True,
                )
            with cols[1]:
                st.markdown(
                    f'<div class="stat-card"><h3>{total_folders}</h3>'
                    f'<p>Folders</p></div>',
                    unsafe_allow_html=True,
                )
            with cols[2]:
                auth_type = collection_data.get("auth", {}).get("type", "none")
                st.markdown(
                    f'<div class="stat-card"><h3>{auth_type}</h3>'
                    f'<p>Auth Type</p></div>',
                    unsafe_allow_html=True,
                )

            # Collection variables preview
            variables = collection_data.get("variable", [])
            if variables:
                with st.expander("📋 Collection Variables", expanded=False):
                    for v in variables:
                        st.code(f"{v.get('key', '')} = {v.get('value', '')}")

        except json.JSONDecodeError:
            st.error("❌ Invalid JSON file. Please upload a valid Postman collection.")

with col2:
    st.markdown("### 🤖 Agent Pipeline")

    AGENTS = [
        ("📥", "Load Collection",          "Parsing JSON file"),
        ("🛡️", "Sanitizer Agent",          "Scrubbing secrets & PII"),
        ("🔍", "Parser Agent",             "Building dependency graph"),
        ("📐", "Framework Analyzer Agent",  "Scanning existing project"),
        ("⚡", "Translator Agent",          "Generating test code via LLM"),
        ("🔁", "Reviewer Agent",           "Self-healing code review"),
        ("📦", "Packager Agent",           "Assembling output"),
    ]

    BADGE_TEXT = {
        "waiting": "Waiting",
        "running": "Running …",
        "done":    "Done ✓",
        "skipped": "Skipped",
        "error":   "Error",
    }

    def _render_agent_row(icon, name, desc, status, detail=""):
        badge = BADGE_TEXT.get(status, status)
        extra = f" — {detail}" if detail else ""
        return (
            f'<div class="agent-card {status}">'
            f'  <span class="icon">{icon}</span>'
            f'  <span class="name">{name}</span>'
            f'  <span class="detail">{desc}{extra}</span>'
            f'  <span class="badge">{badge}</span>'
            f'</div>'
        )

    def render_agent_panel(statuses):
        rows = []
        for (icon, name, desc), (status, detail) in zip(AGENTS, statuses):
            rows.append(_render_agent_row(icon, name, desc, status, detail))
        return "".join(rows)

    # Initial static display (all waiting)
    static_statuses = [("waiting", "") for _ in AGENTS]
    pipeline_panel = st.empty()
    pipeline_panel.markdown(
        render_agent_panel(static_statuses), unsafe_allow_html=True
    )


# ── Run Pipeline ───────────────────────────────────────────────────────

st.markdown("---")

run_col1, run_col2, run_col3 = st.columns([1, 2, 1])

with run_col2:
    run_disabled = uploaded_file is None
    run_button = st.button(
        "🚀 Convert Collection",
        use_container_width=True,
        disabled=run_disabled,
        type="primary",
    )

if run_button and uploaded_file:
    st.markdown("---")
    st.markdown("### ⏳ Pipeline Execution")

    # Setup logging capture
    log_capture = StringIO()
    handler = logging.StreamHandler(log_capture)
    handler.setLevel(logging.INFO if not verbose else logging.DEBUG)
    handler.setFormatter(
        logging.Formatter("%(asctime)s │ %(levelname)-8s │ %(message)s", "%H:%M:%S")
    )
    root_logger = logging.getLogger("postman_converter")
    root_logger.addHandler(handler)
    root_logger.setLevel(logging.DEBUG)

    progress_bar = st.progress(0, text="Initializing pipeline…")
    log_container = st.expander("📜 Pipeline Logs", expanded=True)

    # Live agent statuses — shared with on_step callback
    agent_statuses = [("waiting", "") for _ in AGENTS]
    agent_metadata = {}  # step_index → {status, detail, data}
    step_progress = [0.05, 0.12, 0.22, 0.35, 0.50, 0.75, 0.92]

    def on_step(step_index, step_name, status, detail="", metadata=None):
        """Callback from CoordinatorAgent — updates the agent panel live."""
        agent_statuses[step_index] = (status, detail)
        agent_metadata[step_index] = {
            "status": status, "detail": detail, "data": metadata or {},
        }
        pipeline_panel.markdown(
            render_agent_panel(agent_statuses), unsafe_allow_html=True
        )
        if status == "running" and step_index < len(step_progress):
            progress_bar.progress(step_progress[step_index], text=f"{step_name} …")
        elif status == "done" and step_index < len(step_progress):
            progress_bar.progress(
                min(step_progress[step_index] + 0.06, 0.99),
                text=f"{step_name} — {detail}",
            )

    try:
        # Reset file position
        uploaded_file.seek(0)
        collection_data = json.load(uploaded_file)

        # Initialize config
        config = AgentConfig.from_env()
        config.llm_provider = provider
        if provider == "gcp" and gcp_api_key:
            config.gcp.api_key = gcp_api_key
        if provider == "gcp" and gcp_model:
            config.gcp.model_id = gcp_model
        if provider == "vertexai":
            if vertexai_project:
                config.vertexai.project = vertexai_project
            if vertexai_location:
                config.vertexai.location = vertexai_location
            if vertexai_model:
                config.vertexai.model_id = vertexai_model

        coordinator = CoordinatorAgent(config=config)

        result = coordinator.run(
            postman_json=collection_data,
            target_framework=framework,
            target_language=language,
            existing_project_path=existing_project if output_mode == "inject" else None,
            output_dir=output_dir,
            skip_review=skip_review,
            on_step=on_step,
            environment_json=environment_data,
            payload_files=parsed_payloads if parsed_payloads else None,
        )

        progress_bar.progress(1.0, text="Complete!")

        # Show agent detail views
        if agent_metadata:
            st.markdown("### 🔎 Agent Details")
            for idx, (icon, name, desc) in enumerate(AGENTS):
                meta = agent_metadata.get(idx)
                if not meta:
                    continue
                a_status = meta.get("status", "waiting")
                a_detail = meta.get("detail", "")
                a_data = meta.get("data", {})

                status_icons = {"waiting": "⏸️", "running": "🔄", "done": "✅",
                                "skipped": "⏭️", "error": "❌"}
                s_icon = status_icons.get(a_status, "")
                label = f"{icon} {name} — {s_icon} {a_detail}" if a_detail else f"{icon} {name} — {s_icon}"

                with st.expander(label, expanded=(a_status == "error")):
                    if not a_data:
                        st.caption("No additional details.")
                        continue
                    # Render key-value pairs from metadata
                    for k, v in a_data.items():
                        if isinstance(v, list) and v:
                            st.markdown(f"**{k.replace('_', ' ').title()}:**")
                            for item in v:
                                if isinstance(item, dict):
                                    parts = [f"{ik}: {iv}" for ik, iv in item.items()]
                                    st.markdown(f"  - {' | '.join(parts)}")
                                else:
                                    st.markdown(f"  - `{item}`")
                        elif isinstance(v, dict):
                            st.markdown(f"**{k.replace('_', ' ').title()}:**")
                            st.json(v)
                        elif v is not None and v != "" and v != []:
                            st.markdown(f"**{k.replace('_', ' ').title()}:** `{v}`")

        # Show results
        if result.success:
            st.balloons()
            st.success("✅ **Conversion Complete!**")

            # Stats row
            res_cols = st.columns(4)
            with res_cols[0]:
                st.metric("Files Generated", result.total_files_generated)
            with res_cols[1]:
                st.metric("Requests Converted", result.total_requests)
            with res_cols[2]:
                st.metric("Secrets Redacted", result.sanitizer_findings)
            with res_cols[3]:
                st.metric("Time (seconds)", f"{result.execution_time_seconds:.1f}")

            # Generated code display
            if result.suite:
                st.markdown("### 📄 Generated Code")

                tabs = st.tabs(
                    [f"📝 {f.file_path}" for f in result.suite.files]
                    + [f"🔐 {f.file_path}" for f in result.suite.auth_utilities]
                    + [f"⚙️ {f.file_path}" for f in result.suite.config_files]
                )

                all_files = (
                    result.suite.files
                    + result.suite.auth_utilities
                    + result.suite.config_files
                )

                for tab, gen_file in zip(tabs, all_files):
                    with tab:
                        st.code(gen_file.content, language=gen_file.language)

            # Download button
            if output_mode == "standalone" and result.output_path:
                output_path = Path(result.output_path)
                if output_path.exists() and output_path.suffix == ".zip":
                    with open(output_path, "rb") as f:
                        st.download_button(
                            label="📥 Download Generated Suite (.zip)",
                            data=f.read(),
                            file_name="generated_suite.zip",
                            mime="application/zip",
                            use_container_width=True,
                        )
            elif output_mode == "inject":
                st.info(f"📂 Files injected into: `{result.output_path}`")

        else:
            st.error("❌ **Pipeline Failed**")
            for err in result.errors:
                st.error(f"Error: {err}")

    except Exception as e:
        st.error(f"❌ Pipeline error: {str(e)}")

    finally:
        # Show captured logs
        with log_container:
            log_output = log_capture.getvalue()
            if log_output:
                st.code(log_output, language="log")
            else:
                st.info("No log output captured.")

        root_logger.removeHandler(handler)


# ── Footer ─────────────────────────────────────────────────────────────

st.markdown("---")
st.markdown(
    '<p style="text-align: center; color: #666; font-size: 0.8rem;">'
    "Postman → Automation Converter Agent v1.0 • GD Bank • "
    "Multi-Agent Orchestrated Solution"
    "</p>",
    unsafe_allow_html=True,
)
