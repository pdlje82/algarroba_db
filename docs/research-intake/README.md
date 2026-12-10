# Dryland restoration briefing handoff

The scheduled briefing supplies candidate research to the Algarroba knowledge database. The handoff can travel through a draft pull request in [pdlje82/algarroba_db](https://github.com/pdlje82/algarroba_db) or directly from the briefing chat. The local curator reviews the original evidence and applies an approved import using the existing database workflow.

## GitHub Actions pilot

The [Dryland restoration intake pilot](../../.github/workflows/dryland-intake-pilot.yml) replays one public paper from the 17 November 2026 briefing. The [fixed review packet](dryland-restoration-pilot.md) gives retries identical evidence bytes. Codex checks the metadata against the cited primary records. On a pull request, the workflow runs its staging and replay tests with read access.

After the workflow is on the default branch, open **Actions → Dryland restoration intake pilot → Run workflow** on `main`. The online check uses the repository Actions secret `OPENAI_API_KEY`. A run with **publish_draft** cleared leaves the packet in the run artifact. The packet is also available if source verification fails. Select **publish_draft** to open or reuse the single-packet draft after verification. GitHub must allow the repository’s Actions token to create pull requests for that option. An identical replay returns the same draft. A conflicting, closed or reviewed draft requires human resolution.

The evidence packet stays pending until the local reviewer completes the steps below. Pass the artifact or the evidence draft’s Markdown to the existing intake in `research-results`, `preview-only` mode and reconcile it against the live library and SQLite revision before considering approval.

## Addendum for the existing scheduled task

Copy the text below onto the current task instructions. Keep its title, cadence, timezone, research scope and briefing format.

> Continue the existing dryland restoration research briefing. After each run, prepare an Algarroba review packet from the material sources used in that briefing. Use the reporting window's end date in the task's configured timezone as the run date. When replaying historical briefings, use only their already discussed sources and exact metadata verification, with no additional literature search.
>
> Include one record per work and distinguish editions, preprints, corrections, datasets and related project pages. For each record give its working title and author or issuer, normalized DOI when available, authoritative source link, publication date with precision and online/issue/edition distinction, and the date and source of your metadata check. Provide a verified direct PDF or official repository download link where available. Label landing-only, restricted or unverified links. Record the version, access and licence if known. Use links only in the GitHub packet.
>
> State what you actually examined and give exact page, section, table or figure locators when available. Preserve place, ecological setting, species or communities, treatment, comparison, study design, sample, time span and outcome, with quantity, denominator and units where supported. Include reported uncertainty, limitations and conflicting evidence. Mark abstract, metadata or briefing-only records as leads requiring source review. Keep possible relevance to Alhama de Almería and proposed tests separate from measured results. Record unknowns explicitly.
>
> Before staging, compare within the run and against prior packets, open and closed pull requests and relevant tracked source/import manifests. Normalize DOI case and prefixes. For a source without a DOI, compare the authoritative URL and normalized title, issuer and date. Reuse an existing review item for the same work and edition. Flag likely matches, corrected or updated editions and preprint-to-published relationships for review. Where an exact file hash is already available, record it. Treat live DB and library deduplication as pending human review.
>
> If this scheduled run has verified access to read and write the repository, stage a single Markdown file at `docs/research-intake/dryland-restoration/YYYY-MM-DD.md` on branch `research/dryland-intake-YYYY-MM-DD` based on current `main`. Open a draft pull request to `main` and confirm its head, base and single changed path before reporting the link. Include only public scientific metadata, original paraphrases and public source URLs. Exclude private notes and location details, credentials, PDF or dataset bytes, and generated database artifacts.
>
> On retry, look up the exact branch, path and PR before any write. Return the existing outcome for an identical packet. If the branch and file exist but its PR creation failed, verify the expected contents and diff before opening the draft. If contents differ or the PR has been reviewed or closed, report the conflict for a human to resolve. If every item is already covered, produce no new branch or PR. If a necessary lookup, write, or verification fails, keep the full copyable packet in the briefing, report the exact failed step, and identify any partial branch or PR. Never report a failed lookup as no new items.
>
> Leave publication and import to the local curator. Do not merge a PR, modify `main`, change repository settings, invoke an importer, or try to access a local Windows directory.

## Review packet format

Use one heading per source and keep the following fields even when the value is unknown.

- **Run** — briefing title, reporting window, end date and source of the run. Use the public briefing title and dates in GitHub rather than private chat links.
- **Identity** — normalized DOI or authoritative URL, title, issuer or authors, work type, edition and related identifiers. Record exact and possible duplicate dispositions with links or IDs.
- **Provenance** — publication date and type, date precision, where and when metadata was verified, landing URL, direct PDF or official dataset link, access and licence, extent inspected and checked passage locators. A field for checked PDF position uses one-based indexing. Preserve the printed page separately if it differs.
- **Evidence** — reported finding or guidance, ecological and geographic context, design and scale, conditions, relevant quantitative results, uncertainty and counterevidence. Include independent questions or transfer hypotheses as such.
- **Review action** — reuse, inspect a named passage or edition, resolve a possible duplicate, collect missing metadata, or record why the item remains out of scope. Identify unresolved work that requires access to the live library or database.

A packet is a research input. Keep its disposition as pending until a curator records the outcome. A merged packet can serve as a deduplication reference for future briefings. Merging this Markdown has no effect on the SQLite database.

## Local review and approval

1. Supply only the intended packet to the [existing ingestion prompt](../../DOCUMENT_INGESTION_PROMPT.md). Use **Mode: research-results. Research inputs: the supplied packet. Source boundary: library-and-primary-web, restricted to the packet's citations and directly linked primary evidence. Action: preview-only.** For a library-only review, keep unavailable originals unresolved.
2. Reconcile the live revision, sources, catalogue and coverage. Use the DOI to group work and the exact SHA-256 to compare file editions. Reuse an identical edition, record differing bytes or metadata as an edition question and retain the prior source. Check document rights, file type and page count. Inspect the material passage, tables/figures and exact source labels before preparing any factual record. Store the leads, acquisition ledger and candidates under the existing local `research/<run-id>/` procedure. Git does not carry the authoritative SQLite store, owned library or managed source bytes. See [Sources and media](../SOURCES_AND_MEDIA.md).
3. From the local repository, validate the revision-pinned candidate with the existing importer and organization audit. Review the source texts, record/coverage diff, candidate batch ID and validation output. Record an explicit human disposition for each item.

   ```powershell
   .\.venv\Scripts\python.exe -X utf8 -m backend.cli import BATCH_FILE --check
   .\.venv\Scripts\python.exe -X utf8 -m backend.cli audit-organization --batch BATCH_FILE
   ```

4. Once a person approves the exact candidate, recheck its unchanged contents, source hashes and current database revision. Follow the [checked import contract](../../imports/CONTRACT.md) for backup and local application. Stop and reconcile on a stale revision or changed evidence. Verify accepted IDs, coverage and disposition in the local report. Any historical briefing-only claim that still lacks evidence remains unresolved.

## Activation checks

Open the existing briefing in the account's task manager and append the addendum. From the scheduler itself, confirm read access for the target repository and the ability to create a branch, write a single packet and open a draft PR. The GitHub identity used by the scheduler needs repository contents read/write and pull request read/write or equivalent capabilities. Keep access scoped to this repository. A successful connection in an interactive chat does not establish access from a scheduled run.

Use a supplied, previously discussed source for a dry run. Verify that a new item produces a draft with only the packet, an identical replay returns that draft, an edition conflict stays pending, metadata-only material stays a lead, and a quiet run writes nothing. On denied access, verify that the briefing contains the copyable packet and the action that failed. In both paths, keep the human local preview and import gate in place.
