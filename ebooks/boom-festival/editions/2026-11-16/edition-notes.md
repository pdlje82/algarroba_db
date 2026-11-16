# Boom Festival and Rural Enterprise — edition notes

Edition: 16 November 2026. Language: English. Editor: Algarroba Knowledge Project, prepared with OpenAI Codex.

Length: 29 chapters, 15,444 words including the title material; approximately 1 hour 47 minutes at 145 words per minute. Actual narration length depends on the selected voice and speed.

## Open the edition

- [EPUB for ElevenReader](boom-festival-al20.epub)
- [HTML listening edition](listening.html)
- [Plain listening text](listening.txt)
- [Editable manuscript](manuscript.md)
- [Complete reference companion: HTML](reference-companion.html) or [Markdown](reference-companion.md)
- [Coverage map](coverage.json) and [validation results](validation.json)
- [Library originals](../../../../doc_library/Boom%20Festival/README.md)

## Scope and adaptation

The 29 chapters cover all 222 functions in BOOM-001: 155 documented activities or facilities and 67 inferred supporting roles. Each functional chapter separates these groups so their evidence status remains audible. A documented activity does not establish a separate paid contractor. Historical credits and descriptions or invitations concerning 2027 retain their timing qualifications.

The second part explains the strategy and programme distinctions, conditions for investment and new self-employment, agricultural and nonproductive operations, and all 35 commercial and five public/nonprofit cards from BOOM-002. Proposed operating models and customer tests remain proposals. The book does not infer an award or available balance from strategy alignment.

The narrative is an adaptation, rather than a verbatim reading of tables. It expands abbreviations, expresses programme numbers as spoken words, rewrites table cells into sentences and groups related work. Role IDs and opportunity IDs remain in the machine-readable coverage map. The separate companion includes the complete research reports and resolves their source references into clickable links. Exact codes, PDF page citations, legal locators, amounts, evidence qualifiers and bibliography remain available there and in the unchanged library reports. The companion is outside the EPUB spine so that a narration application does not read it as an extra chapter.

The EPUB is reflowable EPUB 3 with English language metadata, a native contents document, NCX navigation for compatible readers, one XHTML file per chapter and no scripts, tables, audio files, media overlays or special speech markup. The title page and 29 chapters form its reading order. Native chapter navigation avoids a second spoken contents list in the main text. The HTML edition provides an additional local reading fallback.

This is a text publication prepared for reader-generated speech. No audio was generated, no file was uploaded to an ElevenLabs account, and playback inside ElevenReader has not been tested. Import the `.epub` through ElevenReader's document import controls and choose the application's voice and playback settings.

## Sources and limitations

The sources are the two research syntheses checked on 16 November 2026, now catalogued as BOOM-001 and BOOM-002 in `doc_library/Boom Festival/`. Their exact hashes are in validation.json and the library accession ledger. The underlying EDLL is the 544-page V1, SHA-256 `1c5b293d640dd3c8213aa314d6b791754ba8e82c3a0db32639236402adc4c796`. This publication does not re-audit the research or represent a new funding decision. Rules and call status can change; assess the actual operation and applicant against the applicable documents.

No accepted graph records, source registrations, original evidence files or prior ebook editions were changed. The library catalogue and ebook index gained links to this work. Publication and preservation checks are recorded [in the publication record](../../../../research/boom-festival-publication-20261116/validation.json).

The official ElevenReader guide lists EPUB among supported formats and explains that tables, diagrams, equations and image text may translate poorly to speech. That supports the prose-and-companion arrangement used here. These are authoring choices, rather than a claim that the app suppresses citations automatically. See [the official guide](https://elevenlabs.io/docs/help-center/product/mobile-apps/elevenreader/how-to-guides-for-elevenreader/how-to-listen-to-lecture-notes-and-slides), checked 16 November 2026.

The [official maximum-length page](https://elevenlabs.io/docs/help-center/product/mobile-apps/elevenreader/what-is-the-maximum-file-length-supported-in-elevenreader), checked on the same date, states a 500-page upload limit. Reflowable EPUB page counts vary with the reader; no fixed pagination or import-limit guarantee is asserted here.

## Rebuild and verification

From the repository root, run `.venv\Scripts\python.exe ebooks\boom-festival\editions\2026-11-16\make_manuscript.py`, then the same interpreter with `build_edition.py` in that folder. Both use only Python's standard library. The manuscript generator reads the two library reports and the builder reads the chapter files. Original library reports are inputs only.

The builder checks ZIP integrity, first uncompressed mimetype, XML parsing, manifest/spine/contents consistency, internal EPUB targets, unique XML IDs and exact paragraph/heading parity between chapters, EPUB and listening HTML. The coverage map must contain 222 unique role IDs and 40 unique opportunity IDs. Independent Calibre extraction and browser checks are recorded in the publication record. EPUBCheck and actual ElevenReader import have not been performed.
