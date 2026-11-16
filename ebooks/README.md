# E-books and listening primers

This folder holds educational publications derived from the Algarroba knowledge graph and its source documents. Keep these publications here, separate from the evidence library in `doc_library/`. A primer explains the evidence; it does not become a new scientific or legal source for the graph.


## Sixteen programmes and funding branches: the broad primer

The new [Sixteen Routes to Restore a Landscape](funding-landscape/editions/2026-11-14/edition-notes.md)
covers all sixteen branches of Funding structure, with broad explanations of their purposes,
applicants, financial mechanisms and usefulness during initial and following project phases.
Its recurring project combines rural-heritage restoration, reforestation, drone irrigation and monitoring.

- [EPUB for ElevenReader](funding-landscape/editions/2026-11-14/funding-landscape.epub)
- [Separate reference companion and phase map](funding-landscape/editions/2026-11-14/reference-companion.html)
- [HTML listening edition](funding-landscape/editions/2026-11-14/listening.html)

Twenty chapters; 13,002 words; approximately 90 minutes at 145 words per minute.
The earlier AL20-focused book remains below.


## Completed edition: funding for a first-time applicant

The [14 November 2026 edition](funding-primer/editions/2026-11-14/edition-notes.md) is complete:

- [EPUB for ElevenReader](funding-primer/editions/2026-11-14/funding-primer.epub): twelve chapters, about 15,300 words, estimated 1 hour 46 minutes at 145 words per minute.
- [Separate reference companion](funding-primer/editions/2026-11-14/reference-companion.html): exact citations, allocations, conditional project fit, chronology, examples and checklists.
- [HTML listening edition](funding-primer/editions/2026-11-14/listening.html) and [editable manuscript](funding-primer/editions/2026-11-14/manuscript.md).

The book moves from funding basics to practical decisions and a detailed AL20 case study. It includes the EU–Spain–Andalusia–local hierarchy, programme motivations, project-goal alignment, cash flow, newcomer capability and current versus historical rural-heritage strategies. Knowledge and source originals remain unchanged. See the edition notes for checks and unresolved current funding questions; no ElevenReader import or audio generation was performed.

The intended reader is an engineer who understands technical projects but has little experience applying for public funding. The book should explain the decisions behind an application, with a substantial LEADER AL20 case study, and read naturally when listened to in ElevenReader.

- [Reusable creation prompt](funding-primer/CREATE_FUNDING_PRIMER_PROMPT.md): the complete instruction to give a repository-aware ChatGPT/Codex session.
- [Source map and question inventory](funding-primer/SOURCE_MAP.md): where to begin in this repository, which questions have already been investigated, and which need new verification.

### Use the prompt

In a session with access to this repository, say:

> Read ebooks/funding-primer/CREATE_FUNDING_PRIMER_PROMPT.md and SOURCE_MAP.md, then execute the creation prompt. Create the complete listening edition and EPUB under ebooks/funding-primer/editions/. Use the current graph and documents, verify changing details against official sources, and keep exact citations in the separate reference companion.

A normal ChatGPT conversation does not gain filesystem access from a path in a prompt. If that is the environment you choose, provide the prompt, source map, a relevant funding-only graph extract and the selected cited documents through its supported file tools. Supply only the material needed for the book. Do not upload the entire repository or unrelated private project data.

The prompt requests an original, audio-oriented manuscript, an EPUB, a plain HTML fallback and a separate reference/checklist companion. It does not request audio generation, account uploads, publication, grant submissions or changes to accepted knowledge. The completed edition linked above was produced by executing the prompt; the reusable prompt and source map remain available for future editions.

## Listening format

ElevenReader's official guide lists EPUB among its supported imports and explains that tables, diagrams and equations may not translate well to speech. That is why the main edition should use flowing prose and spoken examples, with dense matrices and page citations kept in a companion file. These are authoring choices, not a claim that the app automatically suppresses footnotes or supports special narration markup.

Official references checked on 14 November 2026:

- [How to add/listen to document content, including supported formats](https://elevenlabs.io/docs/help-center/product/mobile-apps/elevenreader/how-to-guides-for-elevenreader/how-to-listen-to-lecture-notes-and-slides).
- [Maximum supported document length](https://elevenlabs.io/docs/help-center/product/mobile-apps/elevenreader/what-is-the-maximum-file-length-supported-in-elevenreader). The page currently states a 500-page upload limit; recheck before delivery and do not translate reflowable EPUB pagination into a guaranteed limit.

