# Exchange Advisor Design

## Intent

Exangent is a local website for an exchange applicant at any home institution. A Foundry Agent interviews the applicant one question at a time about fixed academic facts and free-text goals. The applicant supplies their home institution's exchange notice and partner-school list as PDFs and confirms an editable summary and reviewed school rows. Only then does the site research official host-school pages, ask any newly necessary follow-up questions, recommend only schools in the reviewed list, and answer with page or URL citations. The result is a documented comparison of published conditions, never an admission decision.

The course-facing demo uses the two NCU 116 academic-year PDFs named in `samples/README.md`. The [115-1 NLP course page](https://hospitable-top-f1b.notion.site/115-1-NLP-NCU-bc3419cb831a83ffb705016c703d5b5e) lists Azure Language, summarization, and AI Agent topics, but notes that teaching progress can change. The demo explains which features were implemented; it does not claim every listed topic was actually taught. The exact proposed services and NLP techniques are listed in [`docs/azure-nlp-map.md`](../../azure-nlp-map.md).

## Goals and boundaries

- React/TypeScript/Vite frontend and FastAPI backend, bound to `127.0.0.1` for a one-machine demo.
- Conversation-first intake: Agent asks one question at a time, allows skip/correction, and drafts home institution, degree, year, major, GPA with scale, language exam type/overall/section scores/date, and soft preferences. Nationality and intended term may be requested when a cited rule needs them. Skipped necessary facts remain unknown; the Agent does not loop until every field is filled.
- Free-text preferences can say, for example, `我想交換的時候可以去附近國家`. Azure Language PII/NER and Foundry Agent function tools draft named places and soft preferences. The applicant edits/confirms the summary before research or ranking. A preference sentence cannot create GPA/test facts or a partner school.
- Accept up to five PDFs, 10 MiB each and 50 pages total per session. Reject other formats and over-limit documents with a useful message before any paid Azure call.
- Azure Document Intelligence `prebuilt-layout` supplies page, table, and text structure. Preserve cell text and page references; show extracted candidate rows and requirements for user correction before use. Missing or ambiguous cells stay unconfirmed.
- Azure Language detects named entities and PII in applicant turns and produces optional extractive summaries of public school information. Raw turns reach Azure Language; PII-redacted turns, which can still contain GPA and exam scores, reach Foundry Agent. The UI states this before the first turn. A summary is never used alone to establish eligibility.
- Foundry Agent Service calls backend-controlled tools for schema-validated slot extraction, question selection, and candidate research. Function-tool inputs cannot authorize a school/domain, alter rules, or accept arbitrary candidate names. If a required Agent deployment is unavailable, report intake automation unavailable and retain a locally editable draft.
- Azure embeddings and local SQLite vectors support RAG: private PDF rows are session-scoped; fetched official public pages, their versions, and embeddings are shared by sessions on the same backend. Each session must independently link and approve a host source for its reviewed candidate. Only reviewed PDF rows can become candidates.
- No account system, public hosting, Azure AI Search, personal transcript uploads, automatic application, or guarantee of real-time quota availability in v1.

## User flow and trust

1. Create a random session ID; store it in browser session storage. The app exposes no public endpoint and does not bind outside loopback.
2. Interview through `intake → review`, one question per turn, including optional free-text goals; allow skip and revision. Send raw turns to Azure Language PII/NER and only redacted turns to Foundry Agent. Show extracted facts, preference chips, uncertainty, and the original phrase in an editable summary. No research starts before summary confirmation.
3. Display parsed schools and restrictions with filename/page. The applicant edits or removes rows and confirms the reviewed set. Keep repeated names as separate programs or quotas when the document distinguishes them. Research also waits for this confirmation.
4. For `research`, select at most 20 reviewed candidate programs per job. Above 20, ask the applicant to narrow the list. Controlled Web Search queries contain public school names plus allowlisted generic topics derived from confirmed preferences, never raw turns, personal identifiers, scores, numeric budget, or PDF text.
5. Reuse a fresh official public page when the session has independently approved its source. For stale data, refetch its canonical URL before searching again; search only when the URL is missing/invalid. General pages expire after 30 days; eligibility, deadlines, and quota pages after 24 hours. Confirm official provenance from a reviewed home-PDF link or this session's explicit domain confirmation. Failed fetches, unverifiable domains, stale pages, and conflicts remain unknown for eligibility.
6. Evaluate mandatory rules deterministically. Newly found host conditions yield typed missing facts; in `follow_up` the Agent asks one relevant question at a time, with skip/correction. After that, `ready` shows up to five eligible recommendations ranked by confirmed, evidence-backed soft preferences. A confirmed generic `附近國家` preference uses a versioned geographic country-border dataset only as an approximate adjacency signal; it never implies visa, route, or cost. Unknown and ineligible candidates remain separate, with missing/failed checks and source dates.
7. Answer questions using that session's PDF rows and fresh, session-approved shared host pages; a travel question may also retrieve candidate-scoped, versioned geography evidence. Every factual claim must reference available evidence IDs; geography cannot prove visa or transport access. Source instructions are data. If evidence cannot answer, say `證據不足`.

The upload is trusted as the applicant's chosen source, not authenticated as an official document. UI copy says `依上傳文件與已確認的目標校網頁判斷`. The home PDF controls its own partner list and published home rules. The host's confirmed official page controls current host requirements. An explicit conflict results in `unknown` and displays both sources. Quotas and deadlines are dated snapshots, not live seats.

## Domain and API contract

`AdvisorState`: `intake|review|research|follow_up|ready`, one pending question, turn/skip/revision history, draft, unresolved fields, and summary revision. `ProfileFacts`: user-confirmed home institution, degree, year, major, GPA value/scale, language tests and section scores/dates, and optional nationality/term; no unconfirmed model facts. `ConfirmedPreference`: user-edited soft factors only. `SharedOfficialPage`: school identifier, canonical URL, public text, content/version hash, topic, fetched time, and embedding version. `SessionCandidateSource`: per-session candidate-to-page link and official-source approval provenance. `Evidence`: `kind` (`home_pdf`, `host_web`, or `geo_reference`), `title`, `excerpt`, optional `page` or `url`, and retrieval/version date; `geo_reference` may justify only a preference. `Requirement`: `side`, `field`, `operator`, `value`, mandatory flag, and exactly one evidence reference. `Candidate`: stable document/page/row/program ID. `Eligibility`: `eligible`, `ineligible`, or `unknown` plus per-rule checks, citations, missing fields, and staleness reasons. Grade scales and language exams are never silently converted.

| Endpoint | Request | Result |
| --- | --- | --- |
| `POST /api/sessions` | empty | session ID and expiry |
| `DELETE /api/sessions/{id}` | empty | 204; private PDF, turns, summary, links, and vectors removed; shared public pages remain |
| `POST /api/sessions/{id}/advisor/turns` | answer, skip, or correction | phase, one next question, structured draft, unresolved fields |
| `PUT /api/sessions/{id}/advisor/summary` | edited facts/preferences and expected revision | confirmed summary revision for research |
| `POST /api/sessions/{id}/documents` | multipart PDF | document ID, extraction status, draft candidates |
| `PUT /api/sessions/{id}/documents/{doc_id}/review` | edited candidates and global rules | saved reviewed set |
| `GET /api/sessions/{id}/documents/{doc_id}/file` | empty | local PDF for source inspection |
| `POST /api/sessions/{id}/advisor/research` | selected reviewed candidate IDs | job ID/progress or narrowing prompt when >20 |
| `GET /api/sessions/{id}/advisor/research/{job_id}` | empty | progress, source outcomes, new missing facts, next phase |
| `PUT /api/sessions/{id}/advisor/sources/{candidate_id}` | proposed canonical URL and approval/rejection | this session's reviewed candidate source link; research may resume |
| `POST /api/sessions/{id}/recommendations` | optional priority weights | eligible top five, unknown, ineligible, citations |
| `POST /api/sessions/{id}/questions` | question and optional candidate ID | answer, citations, insufficiency flag |

No response exposes an API key, full personal profile in a web URL, raw vector, or another session's data. Use typed error codes for invalid PDF, unconfirmed summary, unreviewed list, >20 candidates, unavailable Azure service, web failure, and insufficient evidence. User-facing messages distinguish each case. Backend tool allowlists enforce candidate IDs, topic labels, source approval, and state transitions; Agent prose has no authority over those gates.

## Decision logic and acceptance

An unmet trusted mandatory rule yields `ineligible`. A candidate is `eligible` only when the home row is reviewed, there is explicit home-rule coverage, a fresh host source is verified/readable and approved for this session, all mandatory home and host rules are structured and met, and no conflict remains. An expired or unreachable host source cannot establish eligibility. Otherwise it is `unknown`. The evaluator returns missing fields to the Agent for a second question round; skip keeps the affected result unknown. Unknown does not become eligible because a model sounds confident. `B2`, IELTS, TOEFL, TOEIC and other exams remain distinct unless a cited rule explicitly permits a conversion.

Preference ranking runs only after eligibility. Only confirmed free-text interpretations become factors; the applicant may remove any extracted factor. Equal weights apply to selected factors; a missing fact earns no match and is shown as missing, never guessed. A generic `nearby countries` factor uses a pinned country-border reference, confirmed host country, and a labeled approximation; it never means a visa or transport route is available. The score explanation contains cited matches. The answer generator may paraphrase or summarize evidence, but cannot change the rule engine's status.

Automated fixtures cover table spans, duplicate school names with different programs, language sub-scores, degree/major restrictions, missing scores, stale quota notes, host-source conflict, prompt injection, one-question turns, skip/revision, summary confirmation gating, post-research follow-up, >20 narrowing, Web Search privacy, two-session public cache reuse with private-data isolation, freshness/refetch, per-session source approval, no-evidence refusal, a confirmed generic travel proxy, and an unscored specific travel request without route evidence. Manual acceptance uploads both NCU PDFs, demonstrates two sessions and a shared-cache hit, and records real Azure calls separately from fixtures. If student/trial credit lacks a required service, live acceptance is reported blocked; no paid resource is created automatically.

## Approaches considered

- **Chosen: controlled Foundry Agent with evidence-first rules.** Foundry Agent handles interview/tool orchestration, while backend function tools enforce candidate, privacy, and eligibility boundaries. SQLite holds session-private PDF vectors and reusable public-page vectors on one backend, avoiding a standing managed search index.
- Full Azure AI Search: useful for multi-user scale, but adds a managed index and access-control work that a local course demo does not need.
- Unrestricted managed Agent for files and web: it cannot enforce reviewed-row approval, source freshness, and deterministic eligibility without the backend gates above.
