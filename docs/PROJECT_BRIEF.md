# Original Project Brief

> Preserved verbatim from the lost OpenCode session `ses_e84baa680ffel3EvL4LLNBuXZn`.
> The brief and the seven milestone prompts below are the authoritative requirements.
> Code snippets later in that session were never written to disk and are **not** authoritative.
>
> Full transcript: [`ORIGINAL_SESSION.md`](ORIGINAL_SESSION.md).

## Part 1 — Project brief (verbatim)

# Project: Local Job Application Agent

## Objective

Build a fully functional, local-first AI job search and application management system inspired by the publicly advertised functionality of Jobbie.bot.

Reference: https://jobbie.bot/

The goal is to create a personal job search agent that runs on my Windows 11 computer and uses my existing local LLM for inference.

This is a functional software project, not a mockup or a prototype made of disconnected components.

The system should eventually support:

1. Resume ingestion and candidate profile management.
2. Job discovery from supported sources.
3. Job matching and ranking.
4. AI-generated, job-specific application materials.
5. Browser-based application form assistance.
6. Application tracking and analytics.
7. A persistent overnight job-search workflow.
8. A local dashboard for monitoring and controlling the entire process.

Build an original implementation. Do not copy proprietary source code, branding, or assets.

## My environment

- Operating system: Windows 11.
- GPU: NVIDIA RTX 5070 with 12 GB VRAM.
- System RAM: 32 GB.
- Local model server: OpenAI-compatible API.
- Default API base URL: http://localhost:1234/v1.
- Development environment: VS Code and OpenCode.
- Python is installed.

The model URL and model identifier must be configurable.

Do not assume a particular model is always loaded. Detect API failures and provide useful diagnostic messages.

Optimize for one locally hosted model at a time.

## Technology stack

Use:

- Python and FastAPI for the backend.
- React and Vite for the frontend.
- SQLite for persistent local storage.
- SQLAlchemy or an equivalent well-maintained database abstraction.
- Playwright for browser automation.
- Pydantic for configuration, input validation, and structured model outputs.
- pytest for backend tests.
- Appropriate frontend and browser tests.

Choose compatible, stable dependencies.

Keep the architecture modular so that job sources, LLM providers, document parsers, and application-platform adapters can be added independently.

## Required architecture

Separate the application into these components:

1. Candidate Profile Service
2. Resume Parsing Service
3. Job Source Connectors
4. Job Normalization and Deduplication
5. Job Matching Engine
6. LLM Client
7. Resume and Cover Letter Generator
8. Screening Question Answer Generator
9. Application Workflow Manager
10. Browser Automation Adapters
11. Application Tracking Service
12. Scheduler and Background Worker
13. Local Dashboard
14. Audit Logging and Error Recovery

The AI must not directly control unrestricted system execution.

Expose narrowly defined functions for permitted operations.

Use typed data models between components instead of passing arbitrary unstructured text wherever practical.

## Local-first requirements

- Run the application on localhost by default.
- Keep candidate profiles, resumes, job records, application history, and generated documents locally.
- Never upload resumes to an external AI provider.
- Do not send personal information to external services unless a specific, documented integration requires it and the user explicitly enables that integration.
- Store API keys and credentials outside source control.
- Never log passwords, session cookies, access tokens, or other secrets.
- Do not bind the dashboard to a public network interface by default.

External job sources may still be necessary for discovering jobs. Document which connections are external and what information they access.

## Candidate profile requirements

The profile must support:

- Name and contact information.
- Location and work authorization.
- Resume and employment history.
- Education and certifications.
- Skills and technical experience.
- Target job titles.
- Preferred industries.
- Preferred locations.
- Remote, hybrid, and on-site preferences.
- Minimum salary.
- Employment type.
- Experience level.
- Required and excluded keywords.
- Companies to include or exclude.
- Work authorization and sponsorship preferences.
- User-approved answers to common screening questions.

Never invent candidate qualifications, employment history, degrees, certifications, or experience.

Store verified candidate facts separately from generated application content.

## Job discovery requirements

Create a provider interface so that new job sources can be added without rewriting the application.

Support importing jobs from:

- Public job feeds and APIs where permitted.
- Supported ATS job-board interfaces.
- Manually supplied job URLs.
- Locally imported job listings.

Start with a simple, reliable source before adding multiple integrations.

Normalize each job into a consistent schema containing:

- Company.
- Title.
- Description.
- Location.
- Employment type.
- Salary range when available.
- Date discovered.
- Original posting date when available.
- Application URL.
- Source.
- Required qualifications.
- Preferred qualifications.
- Job status.
- Deduplication identifier.

Deduplicate listings using stable identifiers where available, with normalized URLs and other identifying fields as fallbacks.

Record discovery errors without stopping the entire worker.

Respect source access restrictions, applicable terms, and rate limits. Do not bypass CAPTCHAs, access controls, or anti-bot protections.

## AI matching requirements

Build an explainable matching system.

Use deterministic filters for hard constraints and the local LLM for interpreting job descriptions and candidate experience.

Return structured results containing:

- Overall match score.
- Required qualification matches.
- Missing required qualifications.
- Preferred qualification matches.
- Relevant candidate experience.
- Potential concerns.
- Eligibility assessment.
- Explanation of the recommendation.

Do not treat the model's self-reported confidence as a calibrated probability of getting an interview.

A high score must not override a failed hard constraint.

Allow the user to adjust minimum match thresholds and inspect why each job was ranked.

## Application preparation requirements

For each selected job, the system should be able to generate:

1. A job-specific resume.
2. A cover letter when appropriate.
3. Answers to screening questions.
4. A structured application package.
5. A list of facts used in generated answers.
6. A list of unanswered questions or missing information.

Tailoring may emphasize relevant experience and reorder information, but must not fabricate facts or materially misrepresent the candidate's qualifications.

Generated documents must be saved locally and associated with the relevant job.

Preserve the original resume.

Allow the user to inspect and edit every generated document.

For questions that cannot be answered accurately from verified profile information, request user input instead of guessing.

## Browser automation requirements

Use Playwright and modular platform adapters.

Begin with a supported test form and synthetic candidate data.

The initial implementation must be able to:

- Open a job's application page.
- Inspect the form.
- Identify supported fields.
- Map candidate information to form fields.
- Fill supported fields.
- Upload the appropriate resume.
- Validate required fields.
- Capture a summary of the proposed answers.
- Save a screenshot or diagnostic record when useful.
- Stop before the final submission action.

Do not implement CAPTCHA bypass or other anti-bot circumvention.

Handle unsupported questions, unexpected form layouts, authentication requirements, and ambiguous fields safely.

Never silently guess answers to legal declarations, work authorization questions, sponsorship questions, criminal history questions, disability disclosures, demographic questions, or other sensitive screening questions.

Use explicitly configured, user-approved answers where appropriate.

## Application submission safety

Implement human approval before submitting applications in the initial version.

A review screen must show the employer, job title, destination URL, selected resume, screening answers, and any generated materials.

Submission must be a separate action from filling the form.

Do not claim that an application was submitted unless the system obtains reliable evidence of successful submission.

Record the result as submitted, failed, pending verification, or another appropriate explicit status.

Any future unattended submission mode must be separately configurable, disabled by default, and restricted to applications that meet user-defined rules and have complete, verified answers.

## Dashboard requirements

Build a usable interface containing:

- Overview dashboard.
- Candidate profile.
- Resume manager.
- Job preferences.
- Discovered jobs.
- Match scores and explanations.
- Saved jobs.
- Application review queue.
- Generated application materials.
- Application history.
- Application statuses.
- Search and filter controls.
- Activity logs.
- Worker status.
- Pause and resume controls.
- Settings.
- Overnight run summary.

The dashboard must display real database-backed information.

Do not substitute static mock data for implemented functionality.

Include useful loading, empty, success, and error states.

## Persistent worker requirements

The background worker must support:

- A persistent task queue.
- Durable task states.
- Restart recovery.
- Deduplication.
- Configurable polling intervals.
- Request timeouts.
- Bounded retries.
- Exponential backoff where appropriate.
- Rate limits.
- Maximum runtime.
- Maximum number of jobs processed per run.
- A pause and stop mechanism.
- Progress logging.
- A final run report.

A failure on one job must not terminate unrelated tasks.

Do not repeatedly invoke the LLM without a clear reason.

Persist important state to SQLite so that restarting the application does not lose progress.

## Development requirements

Work incrementally.

Do not attempt to implement every feature in one enormous code generation step.

Before changing anything:

1. Inspect the existing repository.
2. Identify existing working code.
3. Identify missing components.
4. Create or update the project plan.
5. Establish the current test baseline.

For each milestone:

1. Implement a complete vertical slice.
2. Add appropriate tests.
3. Run the tests.
4. Fix failures caused by the changes.
5. Update documentation.
6. Report what is implemented and what remains incomplete.

Do not overwrite working components without understanding their purpose.

Do not claim tests passed unless they were actually executed.

Do not install unnecessary dependencies.

Keep functions small and use clear interfaces.

## First task

Do not build the entire application immediately.

Start by creating a concise architecture and implementation plan.

Then implement Milestone 0 only:

- Project structure.
- Backend startup.
- Frontend startup.
- Local configuration.
- SQLite initialization.
- Health-check endpoint.
- Basic dashboard shell.
- Automated smoke tests.
- Windows development instructions.

Run the available tests and verify that the application starts.

Stop after Milestone 0 and report:

- Files created.
- Commands to start the application.
- Tests executed and their actual results.
- Known limitations.
- The exact next milestone to implement.

## Part 2 — Milestone prompts (verbatim)

### Milestone 1

Implement Milestone 1 of the local job application agent.

First inspect the existing project and its current tests. Preserve the working functionality from Milestone 0.

Implement:

1. Resume upload for PDF and DOCX files.
2. Text extraction and normalization.
3. Structured extraction of candidate information.
4. An editable candidate profile in the dashboard.
5. Employment history, education, skills, certifications, and contact details.
6. Persistent SQLite storage.
7. Resume version management.
8. A user-editable list of verified facts.
9. User-approved answers to common application questions.
10. Input validation and useful parsing errors.

Use the configured local LLM for structured extraction when needed. Require validated structured output, and provide a deterministic fallback where possible.

Never silently replace verified information with a model-generated guess.

Do not send resumes or candidate data to an external LLM.

Write tests using synthetic resumes. Include malformed documents, missing fields, duplicate uploads, and invalid structured model responses.

Add a profile page that allows users to correct extracted information before saving it as verified.

Run all relevant tests, fix failures, and update the documentation.

Do not implement job discovery yet. Stop when this milestone is complete.

### Milestone 2

Implement Milestone 2 of the local job application agent.

Inspect the existing repository and preserve all passing functionality.

Build a job discovery subsystem with a provider interface.

Implement:

1. Manual job URL import.
2. Import of structured job listings from local JSON files.
3. At least one real job source using a permitted public feed, API, or ATS job-board interface.
4. Normalization into a shared job schema.
5. Deduplication.
6. Persistent SQLite storage.
7. Job detail pages.
8. Search and filtering.
9. Company, location, employment type, and date fields.
10. Discovery logs and source-specific error handling.

Where a job URL is supplied, retrieve and parse the posting only when access is permitted.

Do not scrape authenticated services without authorization, bypass anti-bot protections, or fabricate job openings.

Design the provider interface so additional ATS integrations can be added independently.

Add tests for duplicate jobs, missing fields, invalid URLs, failed requests, and inconsistent posting data.

Verify that imported jobs remain available after restarting the application.

Run all tests and update the documentation.

Do not implement AI matching or browser-based application filling yet.

### Milestone 3

Implement Milestone 3 of the local job application agent.

Use the existing candidate profile and normalized job records.

Build an explainable matching engine using a combination of deterministic rules and the configured local LLM.

Implement:

1. Hard eligibility filters.
2. Required and preferred qualification extraction.
3. Candidate-to-job skill matching.
4. Experience relevance analysis.
5. Job seniority assessment.
6. Configurable location and workplace preferences.
7. Salary and employment-type preferences.
8. Required and excluded keyword filters.
9. Configurable minimum match thresholds.
10. A match score with an explanation.
11. Explicit reasons for rejecting or downranking a job.
12. A dashboard that sorts jobs by match quality.

Keep hard eligibility constraints separate from the model-generated relevance score.

Return validated structured results.

The model must not invent qualifications or infer that a missing requirement has been satisfied.

Clearly distinguish confirmed facts, unknown information, and potential concerns.

Cache matching results and invalidate them when the profile or job description changes.

Add deterministic tests using synthetic candidates and jobs. Test missing requirements, misleading keyword matches, conflicting preferences, and malformed model output.

Run all tests and verify that rankings persist across restarts.

Do not implement automatic applications yet.

### Milestone 4

Implement Milestone 4 of the local job application agent.

Use the verified candidate profile, the original resume, and the selected job description.

Build an application preparation pipeline that generates:

1. A tailored resume.
2. A cover letter when appropriate.
3. Answers to supported screening questions.
4. A list of facts supporting each answer.
5. A list of unanswered questions.
6. A structured application package saved locally.

Requirements:

- Preserve the original resume.
- Tailor emphasis and ordering to the target role.
- Never fabricate employment history, qualifications, accomplishments, metrics, or certifications.
- Never convert an uncertain claim into a confirmed fact.
- Reuse verified profile information wherever possible.
- Ask the user for missing information instead of guessing.
- Require explicit approval for sensitive screening answers.
- Keep all LLM inference local.
- Associate every generated document with its job record and version.
- Provide an editing and preview interface.

Generate professional documents that preserve the candidate's authentic experience and voice.

Add tests that detect unsupported claims and missing required information.

Do not implement final application submission.

Run all tests and report any remaining limitations.

### Milestone 5

Implement Milestone 5 of the local job application agent.

Use Playwright to create a modular browser automation subsystem.

Do not rewrite the existing job discovery, matching, or application preparation components.

Start with a local test application containing synthetic forms.

Implement:

1. Browser session management.
2. Navigation to an application URL.
3. Detection of supported form fields.
4. Mapping of form fields to verified candidate information.
5. Handling of text inputs, dropdowns, checkboxes, and radio buttons.
6. Conditional form fields where supported.
7. Resume upload.
8. Validation of required fields.
9. Detection of unsupported questions.
10. A proposed-answer review.
11. Screenshots and diagnostic logs for failures.
12. Explicit application workflow states.

Implement platform-specific adapters behind a common interface.

The initial implementation must stop before final submission.

Do not bypass CAPTCHAs, access controls, authentication requirements, or anti-bot protections.

Never guess answers to legal declarations or other sensitive screening questions.

If a form cannot be understood reliably, stop and report the unsupported fields.

Use synthetic data for automated tests. Verify that the browser filled the intended fields and uploaded the correct file.

Test navigation failures, unexpected form changes, missing fields, and interrupted sessions.

Do not claim success simply because the browser reached the end of a form.

Run all tests and document the supported application flows.

### Milestone 6

Implement Milestone 6 of the local job application agent.

Build an application tracking system integrated with the existing dashboard and database.

Track:

- Employer.
- Job title.
- Job URL.
- Source.
- Match score at the time of selection.
- Selected resume version.
- Cover letter version.
- Screening answers.
- Application creation time.
- Preparation status.
- Approval status.
- Submission status.
- Submission timestamp, if verified.
- Confirmation details when available.
- Errors and retry history.
- User notes.
- Follow-up dates.
- Interview and offer milestones.

Implement dashboard filters, status counts, search, and an application detail view.

Keep application attempts separate from confirmed submissions.

Use explicit statuses such as:

- Discovered
- Matched
- Saved
- Preparing
- Awaiting Review
- Approved
- Submitted
- Failed
- Pending Verification
- Rejected
- Interview
- Offer

Use appropriate transitions rather than allowing arbitrary status changes to conceal failures.

Prevent duplicate application attempts from being created accidentally.

Add tests for persistence, status transitions, interrupted workflows, duplicate attempts, and reporting accuracy.

Do not assume that a successful browser action guarantees an application was submitted.

Run all tests and update the documentation.

### Milestone 7

Implement Milestone 7 of the local job application agent.

Build a persistent background worker that coordinates the existing job discovery, matching, application preparation, and tracking components.

Do not rebuild those components. Reuse their existing interfaces.

## Worker workflow

1. Load the candidate's active job-search preferences.
2. Retrieve new listings from enabled job sources.
3. Normalize and deduplicate listings.
4. Apply hard eligibility filters.
5. Match eligible jobs against the verified candidate profile.
6. Rank the results.
7. Ignore jobs that fail the configured threshold.
8. Generate application materials for eligible jobs.
9. Validate the generated materials and screening answers.
10. Create application review records.
11. Record all outcomes and failures.
12. Continue to the next eligible job.
13. Produce a run summary when the worker stops.

## Persistent execution

Implement:

- A durable task queue.
- SQLite-backed worker state.
- Recovery after a process restart.
- Bounded retries.
- Exponential backoff.
- Request timeouts.
- Per-source rate limits.
- A configurable runtime limit.
- A configurable maximum number of jobs per run.
- A pause and stop control.
- A worker heartbeat.
- Structured logs.
- A final report.

A failed task must not cause unrelated tasks to fail.

Do not retry the same failed action indefinitely.

## Local LLM handling

Use the configured local model endpoint.

If the model server is unavailable:

1. Record the error.
2. Retry according to the configured policy.
3. Skip tasks that cannot proceed.
4. Continue independent work when possible.
5. Report the failure clearly.

Validate model output before using it in later steps.

Do not assume the model remembers earlier tasks.

Persist all important state and pass the relevant structured records into each operation.

## Application safety

The first autopilot version must be allowed to discover jobs, rank them, prepare documents, and queue applications for review.

It must not automatically submit applications.

Keep the submission step separate and require explicit user approval.

Any future unattended submission mode must be separately enabled and must enforce the user's eligibility rules, approved answers, rate limits, and application restrictions.

Never bypass CAPTCHAs or anti-bot protections.

## Dashboard

Add:

- Start worker.
- Pause worker.
- Resume worker.
- Stop worker.
- Current task.
- Current status.
- Jobs discovered.
- Jobs rejected by filters.
- Jobs matched.
- Applications prepared.
- Applications awaiting review.
- Errors.
- Last successful run.
- Run history.
- Estimated remaining work, when calculable.

## Morning report

At the end of each run, generate a local report containing:

- Number of jobs discovered.
- Number of unique jobs.
- Number of eligible matches.
- Highest-ranked opportunities.
- Application materials prepared.
- Applications awaiting approval.
- Failed tasks.
- Unresolved questions.
- Recommended next steps.

Do not count a prepared application as a submitted application.

## Testing

Use a synthetic job dataset and a mock LLM endpoint for deterministic tests.

Test interruption, restart recovery, model failures, duplicate listings, invalid answers, and pause/stop behavior.

Verify that the worker respects runtime and task limits.

Run all tests and document how to launch the worker on Windows 11.

Do not implement unrestricted autonomous computer control.
