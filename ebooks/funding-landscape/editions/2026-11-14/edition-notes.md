# Edition notes — Sixteen Routes to Restore a Landscape

Completed **14 November 2026**, Europe/Berlin.

## Publication

- [EPUB for ElevenReader](funding-landscape.epub)
- [Listening HTML](listening.html), [plain text](listening.txt) and [editable manuscript](manuscript.md)
- [Separate reference companion](reference-companion.html), also [Markdown](reference-companion.md)

The listening edition contains **20 chapters and 13,002 words**, including title text. Estimated duration at 145 words per minute: **89.7 minutes**, approximately 1 hour 30 minutes.

The new book follows **all 16 branches** under the live Funding structure at graph revision **62**. Every branch has a substantive chapter. The European Commission chapter also explains LIFE, Horizon Europe, EIC, Erasmus+, European Solidarity Corps and the nature-credit roadmap. Fundación Biodiversidad's chapter distinguishes restoration, education, skills and urban renaturalisation. FEADER/PEPAC/LEADER occupies one chapter in the broader comparison.

The project thread concerns reforestation and ecological restoration of rural heritage, supported by drone irrigation and monitoring. Explanations move from overview to programme purposes, then to initial and following phases. The last chapters develop restoration, technology-business and research pathways. The prose uses ordinary language and general explanations; the separate companion carries tables, dated call examples and citations. No disclaimer section is included.

## Evidence work

A scoped reading extract covers funding topics, reviews, sources and hierarchy records inside this book's repository research folder. It contains no unrelated graph export. The sixteen-branch inventory is recorded in [programme-map.json](programme-map.json) and checked against the stored Funding structure membership.

The research preparation extracted **47 positions from 17 existing PDFs** for targeted review. The extraction ledger records preparation, while the companion identifies the passage locators supporting the narrative. This was selected-passage review, not whole-library ingestion. Existing AL20 and payment research was reused where relevant. Euro-MED PDF position 20 and Water4All national-regulations position 59 were additionally rendered and visually inspected for partnership, land-readiness and company-role statements.

Official-web checks on 14 November covered the Junta BINDIFO announcement; LIFE calendar; EIC 2027 opportunities; Erasmus+ cooperation rules; Corps calls; BiodivFuture; Water4All; Euro-MED; Sudoe; NEXT MED; PRIMA; ENISA; MITECO carbon registration and municipal wildfire proposal; Natura 2000 finance; and CDTI PID. The companion records the dated rounds separately from programme purpose. Interreg Europe's live application page returned 403, so the repository's managed official 10 November capture supports its recorded programme-period status. A first EIC URL failed; the correct official 2027 opportunities page was then retrieved successfully.

Detailed source identities, editions, PDF positions and official sections are in the companion and [source hash register](research/used-source-hashes.json). Phase assignments, project scenarios and proposed pathways are editorial teaching examples. No new funding facts were imported into accepted knowledge.

## Checks

- All sixteen captured live branch identities map to chapters 3–18; the coverage check passes.
- EPUB archive CRC, first uncompressed mimetype, 25 XML-family documents, manifest, navigation, spine, unique IDs and 90 internal links pass.
- All **374 narration heading/paragraph blocks** match across manuscript, EPUB and HTML.
- Calibre independently opens the EPUB, recognises all twenty chapters and extracts text matching the entire manuscript fallback: **88,613 normalised characters**.
- Desktop 1200×900 and phone 390×844 checks pass for book and companion HTML, plus phone dark mode for the book. Keyboard Contents navigation works, all six companion tables are present, and their narrow-screen scrolling works. No page errors or page-level horizontal overflow were found. Representative previews were visually inspected.
- The accepted SQLite SHA-256, the original AL20 primer EPUB and all **41 cited source-file hashes** are unchanged.
- EPUBCheck was not run because Java/EPUBCheck were unavailable. ElevenReader import/playback and speech generation were not performed. The format choices follow the official ElevenReader EPUB/HTML guidance checked on this date.

Machine-readable results: [publication validation](validation.json), [external text and preservation checks](research/preservation-validation.json), [browser checks](research/browser-validation.json).

Previews: [desktop](research/screenshots/listening-1200-light.png), [phone](research/screenshots/listening-390-light.png), [drone-development chapter](research/screenshots/drone-development-mobile.png), [companion](research/screenshots/reference-companion-390-light.png).

No application code, accepted graph, source-library original or working plan changed. The original primer remains in its existing edition folder. The book was not uploaded, published or submitted to a funding organisation.
