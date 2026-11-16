# Live Azure Acceptance — 2026-11-15

## Result

**Status: BLOCKED before any Azure service call.** This is a record of the real-service preflight outcome, not a passed live acceptance. No Azure resources were created, no Azure requests were sent, and neither NCU PDF was uploaded to a cloud service during this run.

## Run scope and preflight

- Run date: 2026-11-15 (Asia/Taipei).
- Planned inputs: the two public NCU PDFs listed below, plus synthetic interview answers containing fake PII only.
- Both local PDFs exist and their SHA-256 values match the copies documented in [`samples/README.md`](../../samples/README.md):
  - `docs/116exchangenotice.pdf` — `2503f05463954cf222108578442f5b4dc85ca1c231539341f7f11e7c2f00a303`
  - `docs/116exchangeschoollist-1022.pdf` — `cb248b65a4a6533732d2afa26d83cd968df70528091646e4461869090e5299db`
- The repository root `.env` is absent; all nine required Azure variables are unset in the process environment. `.env.example` contains blank placeholders and sets `AZURE_ENABLED=0`.
- Local `Settings` / readiness result: `enabled=false`, `configuration_status=incomplete`, `verification_status=not_performed`. All eight capabilities report `configured=false` and `availability=unverified`.
- The `az` CLI is unavailable. Therefore the active Azure subscription, student/trial credit, quotas, resource regions, deployment names, and `DefaultAzureCredential` access could not be inspected. Foundry Agent function-calling and Web Search access were not verified.
- The data boundary was reviewed before stopping: demonstrations must use fake name/contact/score values; interview source text is sent to Language for PII/NER, PDF content to Document Intelligence, redacted interview context and cited evidence to Agent/OpenAI, and only reviewed school names plus fixed general topics to Web Search. No such data was sent in this run.
- Expected future usage depends on PDF page counts, interview/follow-up turns, extracted chunks, candidate count, web-search results, embedding tokens, and answer tokens. No numeric cost estimate is claimed without a known subscription, region, service SKU, and available credit. This run made **zero Azure requests and generated no Azure service usage**; account-level charges from any unrelated resources were not inspected.

## Live service results

| Planned capability | Result | Evidence |
| --- | --- | --- |
| Document Intelligence `prebuilt-layout` on both NCU PDFs | **Blocked** | Endpoint and key are missing; no PDF analysis request was made and no rows/restrictions were extracted for comparison. |
| Azure Language Text PII, NER, and extractive summary | **Blocked** | Endpoint and key are missing; no synthetic answer or web excerpt was sent. |
| Foundry Agent function calling | **Blocked** | Foundry project endpoint and chat deployment are missing; Azure CLI login and project permissions could not be checked. |
| Foundry Web Search / Grounding with Bing | **Blocked** | Foundry endpoint/deployment and access/credit are unverified; no search ran. |
| Azure OpenAI embeddings and chat | **Blocked** | Endpoint, key, and both deployment names are missing; no embedding or answer was requested. |
| Reviewed recommendation, PDF-plus-web cited Q&A, and host-rule follow-up | **Not attempted — blocked at preflight** | The Azure-dependent workflow could not be started. No citations, source dates, eligibility result, preference ranking, or follow-up answer are claimed as live output. |
| Independent second-session public-cache reuse and deletion boundary | **Not attempted — blocked at preflight** | No live research result existed to reuse or delete. Existing fixture/local tests remain separate evidence. |

No Azure HTTP/service error was returned because no service request was issued. The exact local readiness result was `configuration_status=incomplete`, `enabled=false`, `verification_status=not_performed`, with all required service fields missing.

## Fixture/local verification (separate from live acceptance)

These results verify local code and fixtures only; they do not change the blocked live status:

- Backend: 246 tests passed on Python 3.12 and Python 3.14; one existing Starlette/httpx `TestClient` deprecation warning.
- Frontend: 38 tests passed.
- TypeScript/Vite production build passed; Ruff `src tests` and `git diff --check` passed.
- A prior Azure-disabled browser smoke verified session deletion and creation of a replacement session. It did not call Azure or exercise the live NCU-document workflow.

## To resume live acceptance

Configure the available student/trial Azure resources locally using `.env.example` without adding secrets to Git or chat. Before enabling requests, verify subscription credit/budgets, service region and deployments, Foundry identity and project role, function-calling/Web Search availability, and the current external data policy for Grounding with Bing. Then repeat the planned UI workflow and replace this blocked record with dated, service-by-service live evidence; retain the fixture results as a separate section.
