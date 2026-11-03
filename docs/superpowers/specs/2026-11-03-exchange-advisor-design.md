# Exchange Advisor Design

## Intent

Exangent is a local website for an exchange applicant at any home institution. The applicant supplies a profile and their home institution's exchange notice and partner-school list as PDFs. The site recommends only schools found in the reviewed uploaded list, researches official host-school pages, and answers questions with page or URL citations. The result is a documented comparison of published conditions, never an admission decision.

The course-facing demo uses the two NCU 116 academic-year PDFs named in `samples/README.md`. The [115-1 NLP course page](https://hospitable-top-f1b.notion.site/115-1-NLP-NCU-bc3419cb831a83ffb705016c703d5b5e) lists Azure Language, summarization, and AI Agent topics, but notes that teaching progress can change. The demo explains which features were implemented; it does not claim every listed topic was actually taught.

## Goals and boundaries

- React/TypeScript/Vite frontend and FastAPI backend, bound to `127.0.0.1` for a one-machine demo.
- Profile form: home institution, degree, year, major, grade plus scale, language tests with exam/score/date, desired term, budget, preferred countries, interests, and free text. Nationality is optional and only used for a cited restriction.
- Accept up to five PDFs, 10 MiB each and 50 pages total per session. Reject other formats and over-limit documents with a useful message before any paid Azure call.
- Azure Document Intelligence `prebuilt-layout` supplies page, table, and text structure. Preserve cell text and page references; show extracted candidate rows and requirements for user correction before use. Missing or ambiguous cells stay unconfirmed.
- Azure Language detects entities and PII in free text, and produces optional extractive summaries of public school information. A summary is never used to establish eligibility.
- Azure embeddings and local SQLite vectors form a session-scoped RAG index. Foundry Web Search discovers current host-school information; the backend fetches cited pages for extractable evidence. Only reviewed PDF rows can become candidates.
- No account system, public hosting, Azure AI Search, personal transcript uploads, automatic application, or guarantee of real-time quota availability in v1.

## User flow and trust

1. Create a random session ID; store it in browser session storage. The app exposes no public endpoint and does not bind outside loopback.
2. Save the profile and upload home-institution PDFs. Store originals locally so a PDF-page citation can be opened; clear them and all derived data when the session is deleted or expires after 24 hours.
3. Display parsed schools and restrictions with filename/page. The applicant edits or removes rows and confirms the reviewed set. Keep repeated names as separate programs or quotas when the document distinguishes them.
4. Preselect candidates from the reviewed list, then search at most 20 host schools per recommendation request. Search queries contain only public school names and topics, never profile text, identifiers, grades, or document contents.
5. Propose host-school URLs from Foundry Web Search. A host source is verified only when the user confirms its official domain, or an official URL is explicitly linked by the reviewed home PDF. Failed page fetches, unverifiable domains, and conflicting sources remain unknown.
6. Evaluate mandatory rules deterministically. Show up to five eligible recommendations ranked by evidence-backed preference matches. List unknown and ineligible candidates separately with the missing or failed checks. If none qualify, show the next evidence needed.
7. Answer follow-up questions using retrieved PDF rows and fetched host pages. Every factual claim must reference available evidence IDs; a source instruction is always treated as data. If the retrieved evidence cannot answer, say so.

The upload is trusted as the applicant's chosen source, not authenticated as an official document. UI copy says `依上傳文件與已確認的目標校網頁判斷`. The home PDF controls its own partner list and published home rules. The host's confirmed official page controls current host requirements. An explicit conflict results in `unknown` and displays both sources. Quotas and deadlines are dated snapshots, not live seats.

## Domain and API contract

`Evidence`: `kind` (`home_pdf` or `host_web`), `title`, `excerpt`, optional `page` or `url`, and retrieval date. `Requirement`: `side`, `field`, `operator`, `value`, mandatory flag, and exactly one evidence reference. `Candidate`: stable ID derived from document/page/row, school/program, quota, source page, reviewed state, verified host source, and requirements. `Eligibility`: `eligible`, `ineligible`, or `unknown` plus per-rule `met`, `unmet`, or `unknown` checks and missing-evidence reasons. Grade scales and language exams are never silently converted.

| Endpoint | Request | Result |
| --- | --- | --- |
| `POST /api/sessions` | empty | session ID and expiry |
| `DELETE /api/sessions/{id}` | empty | 204; PDFs and derived data removed |
| `PUT /api/sessions/{id}/profile` | `Profile` | validated profile and Azure Language hints |
| `POST /api/sessions/{id}/documents` | multipart PDF | document ID, extraction status, draft candidates |
| `PUT /api/sessions/{id}/documents/{doc_id}/review` | edited candidates and global rules | saved reviewed set |
| `GET /api/sessions/{id}/documents/{doc_id}/file` | empty | local PDF for source inspection |
| `POST /api/sessions/{id}/recommendations` | optional priority weights | eligible top five, unknown, ineligible, citations |
| `POST /api/sessions/{id}/questions` | question and optional candidate ID | answer, citations, insufficiency flag |

No response exposes an API key, full personal profile in a web URL, raw vector, or another session's data. Use typed error codes for invalid PDF, missing profile, unreviewed list, unavailable Azure service, web failure, and insufficient evidence. User-facing messages distinguish each case.

## Decision logic and acceptance

An unmet trusted mandatory rule yields `ineligible`. A candidate is `eligible` only when the home row is reviewed, there is explicit home-rule coverage, a host source is verified and readable, all mandatory home and host rules are structured and met, and no conflict remains. Otherwise it is `unknown`. Unknown does not become eligible because a model sounds confident. `B2`, IELTS, TOEFL, TOEIC and other exams remain distinct unless a cited rule explicitly permits a conversion.

Preference ranking runs only after eligibility. Equal weights apply to factors the user selected; a missing fact earns no match and is shown as missing, never guessed. The score explanation contains cited matches. The answer generator may paraphrase or summarize evidence, but cannot change the rule engine's status.

Automated fixtures cover table spans, duplicate school names with different programs, language sub-scores, degree/major restrictions, missing scores, stale quota notes, host-source conflict, prompt injection, session isolation, and failed web fetches. Manual acceptance uploads both NCU PDFs and records a real Azure run separately from mocked/fixed-data tests. If the available student/trial credit lacks a required service, the live acceptance is reported blocked; no paid resource is created automatically.

## Approaches considered

- **Chosen: evidence-first hybrid.** Azure parses and reasons; SQLite holds local session vectors. This keeps the rule boundary visible and avoids a standing search-service charge.
- Full Azure AI Search: useful for multi-user scale, but adds a managed index and access-control work that a local course demo does not need.
- One managed Agent for files and web: quickest to prototype, but too opaque for row review and deterministic eligibility.
