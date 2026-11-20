# Step 5 Qualification and Summary Display Design

## Intent

Make Step 5 show the applicant's available English-test and major checks as one concise preliminary qualification result, display LLM summaries when they cite found information, and keep source details together at the bottom of the page.

## Goals

- Use the existing school-list PDF checks as the single qualification result when available; otherwise retain the existing home-rule result.
- Show short check labels such as `英文：符合` and `科系不限` beside the result.
- Display a topic summary when it cites one or more existing facts for that topic, allowing minor paraphrase differences.
- Keep source references traceable through numbered links to the page footer.
- Label skipped research steps as `略過`.

## Non-goals

- Do not generate eligibility, course, or cost claims when the corresponding source facts are absent.
- Do not change the candidate pool, ranking weights, profile facts, or PDF parsing rules.
- Do not claim that an exchange host has formally accepted the applicant.

## Approaches

1. **Chosen: one preliminary qualification result.** Prefer `school_list_fit` when the selected school has a school-list PDF check; fall back to the current reviewed home-rule result when it does not. Show the result and compact language/major checks in the same qualification cell. Use `初步` in the status so a PDF check is not presented as a host school's final approval.
2. Keep the reviewed home-rule result and PDF checks as separate visible results. This preserves the current distinction, but leaves the requested English and major facts detached from the qualification result.
3. Show any LLM response whenever a school has any source. Rejected because a source for one topic does not support a summary for another topic.

## Design

- Reuse `RankedExplorationSchool.school_list_fit`; its checks already compare the PDF row with the confirmed profile. The comparison table displays the resulting status plus concise language and major outcomes. PDF source links continue to target the unified source list.
- When a school-list PDF result is available, use it in place of the separate missing-home-rule banner so the page does not show two conflicting qualification results.
- In the school-detail summary service, accept a concise Chinese section when its cited fact IDs exist in the submitted facts for that same field. Keep the source-ID and same-field checks, the no-source empty result, and the guard against unsupported eligibility claims. Do not reject a source-linked paraphrase because it contains many English names or mentions a related detail category. Ask the LLM for one section for every field with supplied facts. Keep Step 4 summary validation unchanged and bump the detail-summary cache version.
- Remove the per-topic original-source expanders and the exact stale-source warning sentence. Keep compact source-number links in content and show full source metadata and excerpts only in the existing footer.
- Render conversation citations as compact numbered links to that footer; source titles, URLs, and excerpts appear there rather than beside the answer.
- Change the activity label for `skipped` from `重用或略過` to `略過`; actual reuse remains described in the activity detail.

## Constraints

- A qualification outcome based on the school-list PDF remains explicitly preliminary.
- LLM text must cite existing facts from the same topic; no facts or no valid citations means no generated summary is displayed.
- Source excerpts and links are consolidated in the existing footer; no duplicate source blocks remain under individual topics.

## Verification

- Backend summary tests cover a paraphrase that cites valid same-topic facts, English-heavy language conditions, and related-topic wording; reject missing or cross-topic fact IDs; require the prompt to cover every field with facts; and preserve the no-facts behavior.
- Frontend tests cover the combined qualification label and compact English/major checks, `略過`, removal of the stale warning and per-topic source blocks, and footer source links.
- Run focused backend and frontend tests, then the frontend build.
