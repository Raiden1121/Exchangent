# Exchange Advisor Design

## Intent

Exangent is a local website for an exchange applicant at any home institution. The applicant enters fixed academic facts, writes their goals in their own words, and supplies their home institution's exchange notice and partner-school list as PDFs. The site recommends only schools found in the reviewed uploaded list, researches official host-school pages, and answers questions with page or URL citations. The result is a documented comparison of published conditions, never an admission decision.

The course-facing demo uses the two NCU 116 academic-year PDFs named in `samples/README.md`. The [115-1 NLP course page](https://hospitable-top-f1b.notion.site/115-1-NLP-NCU-bc3419cb831a83ffb705016c703d5b5e) lists Azure Language, summarization, and AI Agent topics, but notes that teaching progress can change. The demo explains which features were implemented; it does not claim every listed topic was actually taught. The exact proposed services and NLP techniques are listed in [`docs/azure-nlp-map.md`](../../azure-nlp-map.md).

## Goals and boundaries

- React/TypeScript/Vite frontend and FastAPI backend, bound to `127.0.0.1` for a one-machine demo.
- Fixed-fact form: home institution, degree, year, major, GPA plus its scale, and language exams (TOEFL, IELTS, English proficiency test, etc.) with exam name, overall/section scores, and date. Nationality and intended application term are optional facts requested when a cited rule needs them. Budget, preferred countries, subject interests, lifestyle, and travel goals belong in a separate free-text preference field, not mandatory fixed-choice fields.
- Free-text preferences can say, for example, `我想交換的時候可以去附近國家`. Azure Language and an Azure OpenAI structured-output model draft named places and soft preferences; the applicant reviews and corrects the draft before ranking. The sentence cannot change GPA or language-test facts or create a new partner school.
- Accept up to five PDFs, 10 MiB each and 50 pages total per session. Reject other formats and over-limit documents with a useful message before any paid Azure call.
- Azure Document Intelligence `prebuilt-layout` supplies page, table, and text structure. Preserve cell text and page references; show extracted candidate rows and requirements for user correction before use. Missing or ambiguous cells stay unconfirmed.
- Azure Language detects named entities and PII in free text, and produces optional extractive summaries of public school information. The raw preference text reaches Azure Language; only redacted text reaches the preference LLM. A summary is never used to establish eligibility.
- Azure OpenAI structured outputs extract intent, named destinations, budget phrases, negation, and unresolved details from redacted preference text into a schema-validated draft. This complements NER: the phrase `附近國家` contains no named country. If the deployment lacks structured outputs, preference automation is marked unavailable rather than silently guessed.
- Azure embeddings and local SQLite vectors form a session-scoped RAG index. Foundry Web Search discovers current host-school information; the backend fetches cited pages for extractable evidence. Only reviewed PDF rows can become candidates.
- No account system, public hosting, Azure AI Search, personal transcript uploads, automatic application, or guarantee of real-time quota availability in v1.

## User flow and trust

1. Create a random session ID; store it in browser session storage. The app exposes no public endpoint and does not bind outside loopback.
2. Save fixed academic facts and optionally enter a free-text preference paragraph. Show that Azure Language receives the preference text for PII/NER and that subsequent model analysis uses the redacted version. Display extracted preference chips, missing details, and the original phrase for correction and confirmation. Store originals locally; clear them and all derived data when the session is deleted or expires after 24 hours.
3. Display parsed schools and restrictions with filename/page. The applicant edits or removes rows and confirms the reviewed set. Keep repeated names as separate programs or quotas when the document distinguishes them.
4. Preselect candidates from the reviewed list, then search at most 20 host schools per recommendation request. Search queries contain only public school names and generic topics, never profile text, free-text preferences, identifiers, grades, or document contents.
5. Propose host-school URLs from Foundry Web Search. A host source is verified only when the user confirms its official domain, or an official URL is explicitly linked by the reviewed home PDF. Failed page fetches, unverifiable domains, and conflicting sources remain unknown.
6. Evaluate mandatory rules deterministically. Show up to five eligible recommendations ranked by confirmed, evidence-backed soft preferences. For a confirmed generic `附近國家` preference, use a versioned geographic country-border dataset only as an approximate, explicitly labeled adjacency signal; never infer visas, route availability, or travel costs. If the host country or geographic evidence is missing, or the applicant specified a travel mode/destination that the available evidence cannot assess, leave that factor unscored and explain why. List unknown and ineligible candidates separately with the missing or failed checks. If none qualify, show the next evidence needed.
7. Answer follow-up questions using retrieved PDF rows and fetched host pages; a travel question may also retrieve candidate-scoped, versioned geography evidence. Every factual claim must reference available evidence IDs; geography cannot be cited as proof of visa or transport access. A source instruction is always treated as data. If the retrieved evidence cannot answer, say so.

The upload is trusted as the applicant's chosen source, not authenticated as an official document. UI copy says `依上傳文件與已確認的目標校網頁判斷`. The home PDF controls its own partner list and published home rules. The host's confirmed official page controls current host requirements. An explicit conflict results in `unknown` and displays both sources. Quotas and deadlines are dated snapshots, not live seats.

## Domain and API contract

`ProfileFacts`: home institution, degree, year, major, GPA value/scale, language tests and section scores/dates, and optional nationality/term; no model-generated facts. `PreferenceDraft`: original text, redacted text, named entities, typed intents/slots, uncertainty, and review state. `ConfirmedPreference`: user-edited soft factors only. `Evidence`: `kind` (`home_pdf`, `host_web`, or `geo_reference`), `title`, `excerpt`, optional `page` or `url`, and retrieval/version date; `geo_reference` may justify only a preference, never eligibility. `Requirement`: `side`, `field`, `operator`, `value`, mandatory flag, and exactly one evidence reference. `Candidate`: stable ID derived from document/page/row, school/program, quota, source page, reviewed state, verified host source, and requirements. `Eligibility`: `eligible`, `ineligible`, or `unknown` plus per-rule `met`, `unmet`, or `unknown` checks and missing-evidence reasons. Grade scales and language exams are never silently converted.

| Endpoint | Request | Result |
| --- | --- | --- |
| `POST /api/sessions` | empty | session ID and expiry |
| `DELETE /api/sessions/{id}` | empty | 204; PDFs and derived data removed |
| `PUT /api/sessions/{id}/profile` | fixed `ProfileFacts` only | validated academic facts |
| `POST /api/sessions/{id}/preferences/interpret` | `{text}` | PII/NER results and schema-validated preference draft; no web search |
| `PUT /api/sessions/{id}/preferences` | corrected preference draft | confirmed soft factors for ranking |
| `POST /api/sessions/{id}/documents` | multipart PDF | document ID, extraction status, draft candidates |
| `PUT /api/sessions/{id}/documents/{doc_id}/review` | edited candidates and global rules | saved reviewed set |
| `GET /api/sessions/{id}/documents/{doc_id}/file` | empty | local PDF for source inspection |
| `POST /api/sessions/{id}/recommendations` | optional priority weights | eligible top five, unknown, ineligible, citations |
| `POST /api/sessions/{id}/questions` | question and optional candidate ID | answer, citations, insufficiency flag |

No response exposes an API key, full personal profile in a web URL, raw vector, or another session's data. Use typed error codes for invalid PDF, missing profile, unreviewed list, unavailable Azure service, web failure, and insufficient evidence. User-facing messages distinguish each case.

## Decision logic and acceptance

An unmet trusted mandatory rule yields `ineligible`. A candidate is `eligible` only when the home row is reviewed, there is explicit home-rule coverage, a host source is verified and readable, all mandatory home and host rules are structured and met, and no conflict remains. Otherwise it is `unknown`. Unknown does not become eligible because a model sounds confident. `B2`, IELTS, TOEFL, TOEIC and other exams remain distinct unless a cited rule explicitly permits a conversion.

Preference ranking runs only after eligibility. Only confirmed free-text interpretations become factors; the applicant may remove any extracted factor. Equal weights apply to selected factors; a missing fact earns no match and is shown as missing, never guessed. A generic `nearby countries` factor uses a pinned country-border reference, confirmed host country, and a labeled approximation; it never means a visa or transport route is available. The score explanation contains cited matches. The answer generator may paraphrase or summarize evidence, but cannot change the rule engine's status.

Automated fixtures cover table spans, duplicate school names with different programs, language sub-scores, degree/major restrictions, missing scores, stale quota notes, host-source conflict, prompt injection, session isolation, failed web fetches, preference PII redaction, named versus unnamed places, negation, confirmation edits, a confirmed generic travel proxy, and an unscored specific travel request without route evidence. Manual acceptance uploads both NCU PDFs, submits one free-text travel preference, and records real Azure calls separately from mocked/fixed-data tests. If the available student/trial credit lacks a required service, the live acceptance is reported blocked; no paid resource is created automatically.

## Approaches considered

- **Chosen: evidence-first hybrid.** Azure parses and reasons; SQLite holds local session vectors. This keeps the rule boundary visible and avoids a standing search-service charge.
- Full Azure AI Search: useful for multi-user scale, but adds a managed index and access-control work that a local course demo does not need.
- One managed Agent for files and web: quickest to prototype, but too opaque for row review and deterministic eligibility.
