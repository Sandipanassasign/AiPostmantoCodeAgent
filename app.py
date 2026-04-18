import os
import json
import logging
import tempfile
import streamlit as st
from pathlib import Path

from postman_converter.config import AgentConfig
from postman_converter.agents.coordinator import CoordinatorAgent

# ── Terminal logging setup ────────────────────────────────────────────
_console_handler = logging.StreamHandler()
_console_handler.setFormatter(
    logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
)
_root_logger = logging.getLogger("postman_converter")
_root_logger.setLevel(logging.DEBUG)
_root_logger.addHandler(_console_handler)

# ── Page Config ───────────────────────────────────────────────────────

st.set_page_config(
    page_title="Postman to Automation Converter",
    page_icon="🚀",
    layout="wide"
)

# ── Custom CSS for agent cards ────────────────────────────────────────

st.markdown("""
<style>
    .agent-grid { display: flex; flex-direction: column; gap: 6px; }
    .agent-card {
        display: flex; align-items: center; gap: 12px;
        padding: 10px 16px; border-radius: 10px;
        border: 1px solid rgba(255,255,255,0.06);
        background: rgba(255,255,255,0.02);
        font-size: 0.92rem;
        transition: all 0.3s ease;
    }
    .agent-card .icon { font-size: 1.3rem; min-width: 28px; text-align: center; }
    .agent-card .name { font-weight: 600; min-width: 180px; }
    .agent-card .detail { color: #888; font-size: 0.82rem; flex: 1; }
    .agent-card .badge {
        font-size: 0.72rem; font-weight: 600;
        padding: 2px 10px; border-radius: 20px;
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

# ── Constants ─────────────────────────────────────────────────────────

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

STATUS_ICON = {
    "waiting": "⏸️",
    "running": "🔄",
    "done":    "✅",
    "skipped": "⏭️",
    "error":   "❌",
}

# ── Header ────────────────────────────────────────────────────────────

st.title("Postman to Automation Converter 🚀")
st.markdown("Convert Postman collections into executable automation test suites powered by AI.")

# ── Session state ─────────────────────────────────────────────────────

if "result_zip_path" not in st.session_state:
    st.session_state.result_zip_path = None

# ── Sidebar ───────────────────────────────────────────────────────────

st.sidebar.header("Pipeline Configuration")

# Framework ↔ Language mapping (interdependent)
FRAMEWORK_LANG_MAP = {
    "RestAssured":     {"framework": "restassured", "languages": {"Java": "java"}},
    "Playwright":      {"framework": "playwright",  "languages": {"TypeScript": "typescript", "JavaScript": "javascript"}},
    "Axios":           {"framework": "axios",       "languages": {"JavaScript": "javascript", "TypeScript": "typescript"}},
    "Python Requests": {"framework": "requests",    "languages": {"Python": "python"}},
}

LANG_FRAMEWORK_MAP = {}
for fw_label, info in FRAMEWORK_LANG_MAP.items():
    for lang_label in info["languages"]:
        LANG_FRAMEWORK_MAP.setdefault(lang_label, []).append(fw_label)

selected_framework_label = st.sidebar.selectbox("Target Framework", list(FRAMEWORK_LANG_MAP.keys()))
available_languages = list(FRAMEWORK_LANG_MAP[selected_framework_label]["languages"].keys())
selected_lang_label = st.sidebar.selectbox("Target Language", available_languages)

target_framework = FRAMEWORK_LANG_MAP[selected_framework_label]["framework"]
target_language = FRAMEWORK_LANG_MAP[selected_framework_label]["languages"][selected_lang_label]

st.sidebar.markdown("---")
skip_review = st.sidebar.checkbox("Skip AI Review Step (Faster)", value=False)
existing_project = st.sidebar.text_input("Inject to Existing Project (Optional path)", value="")

# ── Helpers ───────────────────────────────────────────────────────────

def _render_agent_row(icon, name, desc, status, detail=""):
    """Return an HTML string for one agent card."""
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
    """Build the full agent panel HTML from a list of (status, detail) tuples."""
    rows = []
    for (icon, name, desc), (status, detail) in zip(AGENTS, statuses):
        rows.append(_render_agent_row(icon, name, desc, status, detail))
    return '<div class="agent-grid">' + "".join(rows) + '</div>'


def render_agent_details(agent_metadata):
    """Render expandable detail views for each completed agent using Streamlit."""
    for i, (icon, name, desc) in enumerate(AGENTS):
        meta = agent_metadata.get(i)
        if not meta:
            continue
        status = meta.get("status", "waiting")
        detail = meta.get("detail", "")
        data = meta.get("data", {})

        status_emoji = STATUS_ICON.get(status, "")
        label = f"{icon} {name} — {status_emoji} {detail}" if detail else f"{icon} {name} — {status_emoji} {BADGE_TEXT.get(status, '')}"

        with st.expander(label, expanded=(status == "error")):
            if not data:
                st.caption("No additional details.")
                continue

            if i == 0:  # Load Collection
                c1, c2 = st.columns(2)
                c1.metric("Collection", data.get("collection_name", "—"))
                c2.metric("Requests Found", data.get("total_requests", 0))
                if data.get("collection_variables"):
                    st.markdown("**Collection Variables:**")
                    st.code(", ".join(data["collection_variables"]))
                if data.get("env_variables_merged"):
                    st.markdown("**Environment Variables Merged:**")
                    st.code(", ".join(data["env_variables_merged"]))
                if data.get("payloads_attached"):
                    st.markdown("**Payload Files Attached:**")
                    for pn in data["payloads_attached"]:
                        st.markdown(f"  - `{pn}`")

            elif i == 1:  # Sanitizer
                st.metric("Secrets / PII Redacted", data.get("total_findings", 0))
                findings = data.get("findings", [])
                if findings:
                    st.markdown("**Findings:**")
                    for f in findings:
                        st.markdown(
                            f"  - `{f.get('path', '')}` — "
                            f"_{f.get('type', '')}_ — "
                            f"`{f.get('preview', '')}`"
                        )

            elif i == 2:  # Parser
                c1, c2, c3 = st.columns(3)
                c1.metric("Requests", len(data.get("requests", [])))
                c2.metric("Folders", len(data.get("folders", [])))
                c3.metric("Chained Deps", data.get("execution_order_count", 0))
                st.markdown(f"**Base URL:** `{data.get('base_url', 'not detected')}`")
                st.markdown(f"**Auth:** `{data.get('auth_type', 'none')}`")
                requests = data.get("requests", [])
                if requests:
                    st.markdown("**Parsed Requests:**")
                    for r in requests:
                        method_badge = r.get("method", "?")
                        line = f"`{method_badge}` **{r.get('name', '')}** — `{r.get('url', '')}`"
                        extras = []
                        if r.get("has_body"):
                            extras.append("has body")
                        if r.get("has_tests"):
                            extras.append("has tests")
                        if r.get("depends_on"):
                            extras.append(f"depends on: {r['depends_on']}")
                        if r.get("produces"):
                            extras.append(f"produces: {r['produces']}")
                        if extras:
                            line += f"  _({', '.join(extras)})_"
                        st.markdown(line)

            elif i == 3:  # Framework Analyzer
                if data.get("framework"):
                    c1, c2, c3 = st.columns(3)
                    c1.metric("Framework", data.get("framework", "—"))
                    c2.metric("Language", data.get("language", "—"))
                    c3.metric("Reusable Files", data.get("reusable_files", 0))
                    st.markdown(f"**Base Test Class:** `{data.get('base_test_class', '—')}`")
                    st.markdown(f"**Assertion Style:** `{data.get('assertion_style', '—')}`")
                    st.markdown(f"**Naming:** `{data.get('naming_convention', '—')}`")
                    st.markdown(f"**Test Base Dir:** `{data.get('test_base_dir', '—')}`")

                # Show analyzer sub-steps timeline
                analyzer_steps = data.get("analyzer_steps", [])
                if analyzer_steps:
                    st.markdown("**Analysis Steps:**")
                    for step in analyzer_steps:
                        sub = step.get("sub_step", "")
                        msg = step.get("message", "")
                        sdata = step.get("data", {})

                        step_icon = {
                            "scan": "🔍", "samples": "📂", "reusable": "📦",
                            "roots": "🌳", "test_base": "🎯", "llm": "🤖",
                            "done": "✅",
                        }.get(sub, "▸")

                        st.markdown(f"  {step_icon} **{sub}** — {msg}")

                        # Show categorized reusable files
                        if sub == "reusable" and sdata.get("files_by_category"):
                            for cat, files in sdata["files_by_category"].items():
                                file_names = [f.split("\\")[-1].split("/")[-1] for f in files]
                                st.markdown(
                                    f"    - **{cat}** ({len(files)}): "
                                    f"`{'`, `'.join(file_names)}`"
                                )

                        # Show detected config/languages
                        if sub == "scan" and sdata.get("languages"):
                            langs = sdata["languages"]
                            st.markdown(
                                f"    - Languages: "
                                + ", ".join(f"`{k}` ({v} files)" for k, v in langs.items())
                            )
                            if sdata.get("config_files"):
                                st.markdown(
                                    f"    - Config: `{'`, `'.join(sdata['config_files'])}`"
                                )

            elif i == 4:  # Translator
                c1, c2 = st.columns(2)
                c1.metric("Framework", data.get("framework", "—"))
                c2.metric("Language", data.get("language", "—"))
                test_files = data.get("test_files", [])
                if test_files:
                    st.markdown("**Generated Test Files:**")
                    for tf in test_files:
                        st.markdown(
                            f"  - `{tf.get('path', '')}` — "
                            f"{tf.get('lines', 0)} lines ({tf.get('language', '')})"
                        )
                auth_files = data.get("auth_files", [])
                if auth_files:
                    st.markdown("**Auth Utilities:**")
                    for af in auth_files:
                        st.markdown(f"  - `{af.get('path', '')}` ({af.get('language', '')})")
                config_files = data.get("config_files", [])
                if config_files:
                    st.markdown("**Config Files:**")
                    for cf in config_files:
                        st.markdown(f"  - `{cf}`")

            elif i == 5:  # Reviewer
                st.metric("Files Reviewed", data.get("files_reviewed", 0))
                st.markdown(f"**Max Iterations:** {data.get('max_iterations', '—')}")

            elif i == 6:  # Packager
                st.markdown(f"**Mode:** `{data.get('mode', '—')}`")
                if data.get("output_path"):
                    st.markdown(f"**Output:** `{data['output_path']}`")
                files = data.get("files") or data.get("files_written") or []
                if files:
                    st.markdown(f"**Files ({len(files)}):**")
                    for fp in files:
                        st.markdown(f"  - `{fp}`")


# ── Upload ────────────────────────────────────────────────────────────

st.markdown("### 📤 Upload Files")

upload_col1, upload_col2, upload_col3 = st.columns(3)

with upload_col1:
    uploaded_file = st.file_uploader(
        "📋 Postman Collection (required)",
        type=["json"],
        key="collection_upload",
        help="Postman Collection v2.0 / v2.1 JSON export",
    )

with upload_col2:
    env_file = st.file_uploader(
        "🌍 Environment File (optional)",
        type=["json"],
        key="env_upload",
        help="Postman Environment JSON export — variables will be merged into the collection",
    )

with upload_col3:
    payload_files_upload = st.file_uploader(
        "📎 Payload JSON Files (optional)",
        type=["json"],
        key="payload_upload",
        accept_multiple_files=True,
        help="External JSON payloads — matched to requests by filename or attached to bodyless POST/PUT/PATCH",
    )

# Parse uploaded files
environment_data = None
if env_file:
    try:
        environment_data = json.load(env_file)
        env_name = environment_data.get("name", "Unknown")
        env_vars = environment_data.get("values", [])
        active_vars = [v for v in env_vars if v.get("enabled", True)]
        st.success(f"🌍 Environment: **{env_name}** ({len(active_vars)} variables)")
    except Exception as e:
        st.warning(f"Could not parse environment file: {e}")
        environment_data = None

parsed_payloads = []
if payload_files_upload:
    for pf in payload_files_upload:
        try:
            data = json.load(pf)
            parsed_payloads.append({"name": pf.name, "data": data})
            st.success(f"📎 Payload: **{pf.name}** loaded")
        except Exception as e:
            st.warning(f"Could not parse {pf.name}: {e}")

if uploaded_file is not None:
    try:
        collection_data = json.load(uploaded_file)
        st.success(f"📋 Collection: **{collection_data.get('info', {}).get('name', 'Unknown')}**")
    except Exception as e:
        st.error(f"Invalid JSON file: {e}")
        st.stop()

    if st.button("Convert Collection", type="primary"):
        temp_dir = tempfile.mkdtemp()

        try:
            config = AgentConfig.from_env()
        except Exception as e:
            st.error(f"Configuration Error: {e}\nPlease check your .env file.")
            st.stop()

        coordinator = CoordinatorAgent(config=config)

        # -- Agent status panel (real-time) --
        st.markdown("---")
        st.subheader("🤖 Agent Pipeline Status")

        # Initialize all agents as "waiting"
        agent_statuses = [("waiting", "") for _ in AGENTS]
        agent_metadata = {}  # step_index → {status, detail, data}
        panel_placeholder = st.empty()
        panel_placeholder.markdown(
            render_agent_panel(agent_statuses), unsafe_allow_html=True
        )

        progress_bar = st.progress(0.0, text="Starting pipeline …")

        # Progress fractions per step (when it starts running)
        step_progress = [0.05, 0.12, 0.22, 0.35, 0.50, 0.75, 0.90]

        def on_step(step_index, step_name, status, detail="", metadata=None):
            """Callback from CoordinatorAgent — updates UI in real-time."""
            agent_statuses[step_index] = (status, detail)
            agent_metadata[step_index] = {
                "status": status,
                "detail": detail,
                "data": metadata or {},
            }
            panel_placeholder.markdown(
                render_agent_panel(agent_statuses), unsafe_allow_html=True
            )
            if status == "running" and step_index < len(step_progress):
                progress_bar.progress(
                    step_progress[step_index],
                    text=f"{step_name} …",
                )
            elif status == "done" and step_index < len(step_progress):
                progress_bar.progress(
                    min(step_progress[step_index] + 0.08, 0.99),
                    text=f"{step_name} — {detail}",
                )

        # -- Run the pipeline with live callbacks --
        result = coordinator.run(
            postman_json=collection_data,
            target_framework=target_framework,
            target_language=target_language,
            existing_project_path=existing_project if existing_project else None,
            output_dir=temp_dir,
            skip_review=skip_review,
            on_step=on_step,
            environment_json=environment_data,
            payload_files=parsed_payloads if parsed_payloads else None,
        )

        # -- Render detail views for each agent --
        if agent_metadata:
            st.subheader("🔎 Agent Details")
            render_agent_details(agent_metadata)

        # -- Final state --
        if result.success:
            progress_bar.progress(1.0, text="Pipeline complete!")
            st.session_state.result_zip_path = result.output_path

            st.subheader("🎉 Generation Summary")
            col1, col2, col3, col4 = st.columns(4)
            col1.metric("Requests Converted", result.total_requests)
            col2.metric("Files Generated", result.total_files_generated)
            col3.metric("Secrets Redacted", result.sanitizer_findings)
            col4.metric("Time Taken (s)", f"{result.execution_time_seconds:.1f}")

            if result.suite:
                st.subheader("Generated Files Preview")
                for file in result.suite.files:
                    with st.expander(f"📄 {file.file_path}"):
                        st.code(file.content, language=file.language)
                for cfile in result.suite.config_files:
                    with st.expander(f"⚙️ {cfile.file_path}"):
                        st.code(cfile.content, language=cfile.language)
                for auth_file in result.suite.auth_utilities:
                    with st.expander(f"🔐 {auth_file.file_path}"):
                        st.code(auth_file.content, language=auth_file.language)
        else:
            progress_bar.progress(1.0, text="Pipeline failed!")
            for err in result.errors:
                st.error(err)

# ── Download ──────────────────────────────────────────────────────────

if st.session_state.result_zip_path and os.path.exists(st.session_state.result_zip_path):
    st.markdown("---")
    st.subheader("Download Artifacts")

    zip_path = st.session_state.result_zip_path
    if zip_path.endswith('.zip'):
        with open(zip_path, "rb") as fp:
            st.download_button(
                label="⬇️ Download Generated Test Suite (.zip)",
                data=fp,
                file_name=os.path.basename(zip_path),
                mime="application/zip",
                type="primary"
            )
    else:
        st.success(f"Files successfully injected into existing project at: `{zip_path}`")
