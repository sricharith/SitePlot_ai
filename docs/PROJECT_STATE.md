# SitePilot AI

## NEXT AGENT — START HERE

Site managers record observations and generate reports in their existing site workspace. Generating a report automatically submits a versioned PDF to the company admin's PDF review queue. The reviewer can open that PDF, approve it, or reject it with a reason. Managers see the decision and can revise and resubmit rejected work. Prior submitted PDFs remain available as the exact bytes originally reviewed.

Company admins use the original company dashboard, site directory, team settings, assignments and performance tools. The Documents and Reports tabs show PDFs for the selected site. Site managers capture observations and create tasks. Only company admins can change task status. Existing credentials and assignments continue to work. Run the following from the repository root to inspect setup options:

```powershell
.\.venv\Scripts\python.exe -m scripts.provision --help
```

The current backend suite passed all 44 tests with the local Whisper recording enabled. Priority field checks are a German site recording, a representative site contract, and an optional live OpenRouter check with a supplied credential. Project evidence stays local.

## Product and architecture decisions

Build a construction site manager assistant around voice and text capture, daily reports, deviations, project memory, claims, document processing, tasks and approvals, and conversational reporting. Evidence chains, claim readiness and contradiction resolution must connect those workflows. Performance intelligence belongs to risk, approvals and reporting. Every assignment starts at 100. Only human-reviewed, admin-approved attributable failures change a score.

Next.js and TypeScript call one FastAPI service through a same-origin /api proxy. SQLite via SQLAlchemy stores companies, users, opaque sessions, sites, time-bounded assignments, performance ledgers and site records. Private source files are served only after checking site access. The Python orchestrator selects from eight specialised functions, uses stored evidence and deterministic calculations, and can request generic review questions from OpenRouter. faster-whisper runs separately on CPU with int8. Daily and risk reports require at least two attachment-only photos.

## Integration contracts and ownership

Foundation owns backend/core.py, backend/performance.py and backend/auth.py. Intelligence owns backend/intelligence.py and backend/provider.py. The UI owns frontend/. The integration lead owns backend/media.py, backend/main.py, dependencies, bootstrapping, verification and this file. All routers are included under /api. Shared imports from backend.core are Base, get_db, current_user, site_access, User, Site, Assignment, Record, add_record and audit. Site routes resolve site_access first. A Record has id, site_id, kind, title, body, data (JSON), status, created_by, created_at. add_record(db, site_id, user_id, kind, title, body="", data=None, status="reported") flushes without commit. Source references are site-local record IDs. JSON replacement preserves ORM change tracking. Upload binaries and internal storage paths stay outside public responses.

## Delivery sequence

1. Authentication, companies, sites, assignment permissions and score ledger.
2. Scoped capture, immutable originals, document extraction and protected retrieval.
3. Eight intelligence services, cited reports, deviations, contradictions, editable notices, approvals and performance review.
4. Integrate browser workflows, compile, then open the systematic testing gate. Verify the persisted concrete-delivery scenario including failure paths and isolation. Live OpenRouter verification depends on the Product Owner's deferred credential.

## Runtime and implementation checkpoint

Use PowerShell at the repository root. Python 3.12 and Node 24 are installed here. On Windows the default database and private uploads live in %LOCALAPPDATA%/SitePilotAI, outside the OneDrive project directory. Other platforms use ~/.local/share/SitePilotAI. The local speech model weighs approximately 484 MB. The configured small multilingual model loaded successfully with the CPU backend reporting int8_float32. A single FastAPI worker handles local speech transcription with a process-level lock. This local deployment requires persistent disk.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix frontend ci
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
# In a second terminal
npm.cmd --prefix frontend run dev
```

Visit http://127.0.0.1:3000 and sign in. A local operator provisions the first company and administrator. Authenticated company admins manage sites, team members and assignments from the dashboard. Bootstrap reads an optional repository-root .env from the backend process. For a production build use npm.cmd --prefix frontend run build followed by npm.cmd --prefix frontend run start. Keep the API loopback-only for this local configuration. Use an HTTPS gateway, protected storage, backups and a secure session cookie for a hosted installation.

The backend has session authentication, dated assignments, a site-scoped record ledger, evidence review, report versions, protected file/media access, photo appendices, claims and approval transitions, a manager dispute workflow, and immutable score movements. Manager-visible score history is assignment-specific. The document extractor stores per-page, per-paragraph or per-row text and fields. Scanned PDFs without text report a processing failure. Correction records preserve the original transcript and each successive version. Source status, filename, page/section and transcript segment times remain accessible through the source chain.

The orchestrator uses the observation parser, daily report composer, project-memory lookup, deterministic deviation detector, claim readiness builder, document contradiction checker, action/review service and management reporting service. OpenRouter's configurable default is openai/gpt-4.1-mini. Its published 1M context and listed $0.40/$1.60 per million input/output tokens make it a candidate for bounded interactive calls. The model is proprietary and offered under hosted provider terms. English/German quality and live latency have not been measured. No benchmark claims are made. The current adapter uses a fixed public review topic and validates a short JSON response. Actual private project excerpts stay local. The Product Owner chose local-only handling for project evidence. Site-specific answers use deterministic extraction, scoped retrieval and source citations. Only fixed generic topics may reach the optional provider. See the [model listing](https://openrouter.ai/openai/gpt-4.1-mini) and [structured outputs documentation](https://openrouter.ai/docs/guides/features/structured-outputs).

## Demonstration

With a site manager assigned to a separate practice site, optionally run the following command. It prompts privately for the manager password and writes a schedule, delivery record and the supplied two-day-delay observation through the API. Use --audio and --contract to supply your own source files. In the browser, review evidence, attach two distinct report photos, inspect the PDF appendix, review the claim checklist and submit the draft for approval. Actual external issuance is recorded by a separate human action.

```powershell
.\.venv\Scripts\python.exe scripts/demo.py --email manager@example.com --site "Practice site"
```

## Test results and limitations

At the preceding release checkpoint, all 41 tests passed, including isolated company and site access, archived assignments, simultaneous approvals, strict score thresholds, PDF/DOCX/XLSX/CSV/TXT ingestion, real audio transcription and correction, evidence citations, duplicate-photo rejection, PDF image appendices, notice issuance confirmation, contradictions and chat history. Provider success and failure cases use an HTTP substitute. Real speech testing found an incompatible PyAV 19 decode API. The declared dependency now selects compatible PyAV 14–15, verified with 15.1.0. Reproduce from the project root with the commands below. Supply a recording of the concrete delivery example to exercise the optional real-speech case.

```powershell
.\.venv\Scripts\python.exe -m pip install pytest
$env:SITEPILOT_TEST_AUDIO = (Resolve-Path tmp/practice-observation.wav).Path
.\.venv\Scripts\python.exe -m pytest -q
```

The initial workspace was empty. SQLite has schema creation for new databases. Upgrades to existing deployed schemas require explicit migrations. Text extraction and English/German rules cover explicit fields and common phrases. Unmatched language requires human review. The report appendix accepts JPEG and PNG, and stores them as attachments without construction analysis. Legal interpretation, automatic sending and normalized manager rankings are outside this implementation.

## Previous release browser verification

Headless Microsoft Edge passed eight workflow groups against an isolated local QA environment. These covered company registration and login, site and manager setup, verified observation capture, notice readiness and editable drafts, source drill-down, administrator approval and manual issuance, weekly reporting and the PDF link, assistant-driven daily report photo gating, company-wide queries, manager score visibility, and navigation on a 390-pixel mobile viewport. The browser run detected no uncaught page exceptions. The backend tests separately checked PDF contents and actual audio transcription. Physical microphone input and a real construction-site recording still need a field trial.

## Reviewer release browser verification

An isolated Edge session verified manager capture and verification, the daily report photo requirement, automatic submission, opening the PDF, report approval, uploaded-PDF rejection, decision reasons and filters, and mobile navigation. The queue refreshes on focus and every 15 seconds while visible. The production frontend and API were restarted on ports 3000 and 8000.
