# Create a funding audio primer for an engineer

Prompt prepared: 14 November 2026. This is a reusable authoring instruction, not the finished primer or an application for funding. Execute it when asked to create the book.

## 1. Mission, reader and outcome

Act as an evidence-led funding explainer and an editor of books written to be listened to. Create an original English-language primer from the Algarroba knowledge graph and the documents in this repository. The reader is an engineer with practical technical skills and little experience applying for public funding in Spain or the European Union. Assume curiosity about ecological restoration, establishment irrigation and drone reservoir refilling, environmental monitoring, and education/demonstration in Almería.

The reader should finish able to decide whether to pursue a funding route, choose a plausible applicant structure, understand the application-to-payment sequence, estimate the cash needed before payment, assemble credible capability evidence, and have a useful first conversation with the appropriate local development office. Give LEADER AL20 substantial attention, including its predecessors and the meaning of patrimonio rural.

Write a decision guide, not an encyclopaedia of funding lines or a promotional pitch. The graph is the research map, not the table of contents. Explain a few representative funding mechanisms well; put the broader route inventory in the companion. Make the reader comfortable saying: this route is unsuitable, this point needs written confirmation, or this project should start without a grant.

Defaults: about 12,000–16,000 words of main narration, approximately 80–110 minutes at 145 words per minute. These are editorial targets and an estimate, not a measured runtime. Use roughly twelve short chapters, with a useful opening orientation and approximately one third of the book devoted to the AL20 case study. Prefer completeness and clear pacing to padding. Do not ask the reader to approve routine editorial decisions before proceeding.

## 2. Inputs, authority and boundaries

Read `AGENTS.md`, the funding/maintenance guidance in `README.md`, `docs/COMMUNITY_PLANNING.md`, `docs/SOURCES_AND_MEDIA.md`, and the accompanying `SOURCE_MAP.md` before authoring. Use the active `algarroba_db` application, not the older `algarrobos` checkout or an archived user-interface EPUB.

Accepted knowledge is in `data/knowledge.sqlite`. Read current topics, relationships, findings, source references, coverage, unresolved items, browse-group metadata, project ideas, funding reviews and assessments. Prefer the supported read/export/inspection tools. If a tool's initialisation would write to a protected store, use scoped read-only inspection or existing read APIs instead; do not bootstrap or reset a missing/inaccessible database. Keep any necessary extracts within this repository and limited to the book's research needs. Do not transfer a full graph or unrelated private data to another directory or external service. Do not modify accepted knowledge while writing the book.

Reconcile the live revision and source editions; do not hardcode the dated baseline in the source map. Research reports and import files are leads and audit context, not a substitute for the current records and the underlying documents. Group membership is not a factual funding relationship. A project-idea assessment is conditional reasoning, not an eligibility decision or award.

Read the relevant source passages, including important image-only tables. Match each PDF to its registered edition and source ID. Distinguish one-based PDF positions from printed page labels. A library accession or a large PDF does not imply that every page has been reviewed. Report the actual scope of additional reading honestly.

Use repository evidence first. Targeted official-web verification is permitted and required for changing facts: current calls, amendments, deadlines, applicant rules, payment conditions, office locations and public institutional roles. Use the issuer, Junta, GDR, official gazette, EU institution or other competent primary source. For barriers to newcomers, also consider original evaluations, public audits, ombudsman decisions and research that measures the issue. Do not conduct a general crawl. A failed check remains unverified; a stale graph label must not become a current assertion. If browsing is unavailable, date the documentary account and list the checks still needed.

Do not invoke `DOCUMENT_INGESTION_PROMPT.md` to import findings, resume a library backlog or register new sources as part of this authoring task. It may explain the evidence conventions. Keep research notes for this edition under `ebooks/`; propose any later graph corrections separately.

If this ChatGPT session has no repository access, state that limitation once and request the smallest useful input bundle: this prompt, the source map, the relevant funding graph records and the selected source documents. Do not pretend to have read local files. Continue independently with supplied material, marking missing evidence precisely.

## 3. Questions already raised, and the missing beginner questions

Recover and answer the previously investigated questions from this conversation and the actual repository records. Do not imply access to every past chat. At minimum, cover:

- Who can apply: an individual, self-employed person, company, nonprofit association, cooperative, public body or partnership? Who is only a supplier, participant or partner?
- Is support a grant, repayable finance, a loan, a public contract, non-cash assistance or only a policy/framework reference?
- Is money paid before work, in stages, on reimbursement, or after acceptance? What is an advance of an awarded grant, and what conditions or guarantees attach to it?
- How do programme envelopes, call allocations, line allocations, eligible project cost, aid intensity and the maximum individual award differ?
- For AL20 operation types 3.1–3.6, which types are actually selected locally, what ceilings apply, and is there evidence of separate budgets or only a shared allocation?
- Must a project move through studies, training, awareness, demonstration and conservation in numerical order, or are these independent purposes? Is 3.1 a general application/design-stage subsidy?
- Which examples are illustrative ideas, historical awards, approved initiatives, provisional proposals, completed operations or evaluated successes?
- Is the present AL20 call the first local LEADER funding, or part of a longer history with different codes, areas and legal entities?
- What is patrimonio rural in regional rules and in current versus historical local strategies? What does each definition establish, and what does it leave undecided?
- How might the four recorded ideas—restoration, drone irrigation, monitoring and education—fit different mechanisms? Preserve the facts that applicant, land, budget, partnerships and technical readiness are still unconfirmed where recorded that way.

Add the questions a novice may not know to ask:

1. What outcome will the project deliver, for whom, and why would a public fund pay for it? Is the activity economic or non-economic, productive or nonproductive, and who decides that classification?
2. Does nonprofit legal form establish non-economic activity? Does an environmental benefit establish eligibility? Explain why these are separate questions.
3. Must the applicant already exist, be registered or have a particular activity before a specified date? Could a newly incorporated entity apply? Could a natural person apply directly? Which requirement is route-specific?
4. Where must the applicant be established, the expenditure occur and the benefit arise? What land tenure, ownership, lease, permissions, public-access arrangements or operating rights are needed?
5. Does the project meet minimum eligibility, and how is it then scored or ranked? What is a threshold, what is a tie-breaker, and why does being eligible not establish a realistic chance of funding?
6. Is the technology ready enough for this mechanism? Separate research, development, demonstration, equipment purchase, service delivery and commercial deployment. Novelty alone is not a complete project.
7. What is the earliest permissible start? Can signing a contract, paying a deposit, ordering equipment or starting construction make expenditure ineligible? Distinguish pre-application work, a non-commencement check, award and actual permission to begin.
8. What costs count: staff, founder time, subcontractors, overheads, equipment, depreciation, land, permits and recoverable or nonrecoverable VAT? What costs remain with the applicant?
9. How much own contribution, liquidity, borrowing capacity or guarantee capacity is necessary? What happens if payments are delayed or the grant is smaller than requested?
10. Do state-aid or de-minimis rules apply? Can support be combined with other money, and how is double funding of the same cost prevented?
11. What digital certificate, registration, accounts, tax/social-security status, quotations, authorisations and signed declarations are required—and at which stage?
12. What can change after submission or award? Who must approve a revised budget, timetable, partner, supplier or work package before the change is made?
13. Who owns the results, equipment, data and intellectual property? Are dissemination, open access, public use, jobs, maintenance, retention periods or later audits required?
14. What procurement and conflict-of-interest rules apply, including related-party suppliers or a partner selling services? Does adding a partner actually solve the problem or create new obligations?
15. What happens on rejection, withdrawal, underspend, failure to deliver or failure to retain an asset? Explain correction opportunities, reasoned decisions, appeals and recovery of aid without inventing deadlines.
16. Is the effort, delay and compliance burden proportionate to the likely award? When is a paid customer, a small self-funded pilot, a loan or a later application the better next step?

Use these questions to select and explain material. Do not turn the narration into an exhausting readout of this checklist.

## 4. Proposed chapter arc

Adapt titles for a natural listening experience while retaining all of these learning goals:

1. **Start with the project, then the money.** A short orientation; the vocabulary of programme, instrument, call, line, operation, local strategy, beneficiary, partner, supplier and award. Explain the difference between a call for grants and a procurement tender. Give the listener a simple sequence of decisions before introducing many acronyms.
2. **Who can ask, and on whose land?** Applicant forms, territorial scope, rights, public benefit and economic/non-economic activity. Walk the same modest restoration idea through several possible applicant structures without endorsing an unverified legal arrangement.
3. **Does this project fit, and is it ready?** Eligibility gates, local selection, scoring, strategy alignment, technical maturity, permits and credible outcomes. Use the four recorded project ideas as conditional teaching cases, not four approved applications.
4. **From a call to the final payment.** Compare a regional/local investment grant, a collaborative research or cooperation project, and procurement. Contrast fixed deadlines, rolling windows/batch cutoffs and one- versus two-stage selection where relevant. Explain submission, completeness checks, correction requests, assessment, provisional/final decisions where applicable, agreement, authorised start, delivery, claims, verification, payment and post-payment obligations. Explain that stages and order vary and an application window may close or exhaust its allocation. Use source-backed dates for real examples; label invented schedules as hypothetical and never present a generic waiting time as a promise.
5. **The grant is not your cash balance.** A spoken cash-flow example showing total cost, eligible cost, award, own share, a possible advance, interim/final payments and a delay or cost-disallowance scenario. Use clearly hypothetical round numbers, check every calculation, and distinguish percentage of eligible cost from percentage of the grant. A high or even full aid intensity does not establish full upfront payment. Explain how guarantees and a funding gap can make an apparently attractive grant impractical.
6. **How a newcomer can look credible.** Entity history versus the people doing the work; proportionate evidence, pilot results, technical plans, partners and delivery capacity. Compare applying directly, joining a genuine eligible partnership and becoming a fairly selected supplier where those routes exist; clarify their different rights and responsibilities. Give a concrete capability-building route, including when a smaller pilot is the sensible first move.
7. **Writing an application you can actually deliver.** Problem, beneficiaries, measurable outputs/outcomes, work plan, budget, evidence and risks. Explain scoring evidence and delivery obligations together. Cover records, purchasing, reporting, change approval, retention and potential repayment. Teach the reader to avoid promises made only to gain points.
8. **How rural funding in Spain reached today's LEADER system.** A clearly sourced historical narrative from the early LEADER period through subsequent Spanish/Andalusian arrangements to the current CAP/PEPAC and local-strategy framework. Distinguish EU-level milestones from this Alpujarra territory's history. Explain what changed in priorities, participation, applicants, selection and administration only where supported; do not simply list period names.
9. **AL20 as a worked case, not a maze.** Map the relevant EU, national, regional and local roles. Explain the current local selection of Lines 1–3 and then the six numbered Line 3 types in plain language. Address pooled versus separate budgets, per-project caps, selected versus blank rows, independent operations, usable results and prohibited artificial splitting. Contrast a study, a demonstration, awareness and actual conservation. Include several documented historical/ongoing examples with precise status and explain what each does and does not teach a newcomer today.
10. **What rural heritage can mean.** Tangible, intangible, environmental and landscape heritage; legal recognition, justified strategy identification and expert evidence. Use named local examples from the current and historical EDLs. Include traditional irrigation, terraces, crafts and knowledge as well as natural assets where supported. Explain ownership, public benefit/access, productive-activity exclusions and site-specific evidence. Do not turn a strategy priority, a native species, an old tree or a broad legal definition into automatic eligibility.
11. **Who you meet locally, and how decisions are made.** Identify the correct AL20 institution, verified office and functions. Address newcomers' concerns directly, explain formal safeguards and genuine practical barriers, and model a productive first meeting with written follow-up. Keep advice, scoring, award authority, payment and appeal functions distinct.
12. **Your next decisions.** A realistic first thirty/ninety days, an application-readiness checklist expressed in spoken prose, stop/go conditions and alternatives. Give the listener a useful next action at different readiness levels. These are suggested preparation steps, not statutory deadlines or a promise of approval.

Build a narrative thread across the chapters: an engineer with an interesting idea must turn it into a defined, affordable and deliverable project. Use small worked examples and occasional short question-and-answer exchanges. Do not invent quotations or present a fictional conversation as a real encounter with AL20 staff.

## 5. Experience, trust, local networks and fairness

Investigate the concern that a new entity cannot get funding without a history of previous funded projects. Do not accept or dismiss it as a universal truth. For each relevant mechanism, distinguish:

- a mandatory eligibility requirement;
- a selection criterion carrying stated points;
- assessment of technical, financial or administrative capacity;
- experience held by the entity versus founders, named staff, contractors or partners;
- a published requirement versus informal feedback or an unsupported impression.

Quote or paraphrase the actual rule with an exact reference. Say explicitly if the material reviewed does not establish a prior-award requirement. Establish whether and how team/partner capacity can count under that route; do not assume that borrowing a partner's reputation substitutes for an applicant requirement.

Offer a lawful, practical credibility package: a concise project concept, relevant CVs, comparable work even if not grant-funded, a small documented pilot where appropriate, named delivery roles, realistic procurement/cost estimates, rights and permissions, genuine stakeholder support, measurable public outcomes, cash-flow capacity and a risk/maintenance plan. Separate the advice to prepare these from a claim that every item is mandatory. Explain honest uncertainty about technical maturity.

For AL20, verify the legal identity, territory and current office instead of assuming that a reference to Laujar establishes its location. Identify publicly documented functions and the distinction between the GDR's technical team, governing bodies, regional administration and any separate authorising/paying authority. Use names only if needed for an institutional contact and verified on an official source. Do not profile staff by age, speculate about private people or infer competence, bias, corruption or exclusion from age or longstanding local involvement.

Take the fairness question seriously without turning suspicion into fact. Look for published criteria, reasoned award decisions, conflict/recusal procedures, transparency material, complaints/audits and original evidence about access barriers. Recurring beneficiaries alone prove neither favouritism nor equal access. A useful comparison requires denominators, applicant types, eligibility, scores and the relevant dates. If first-time-applicant success rates or evidence of discriminatory gatekeeping are unavailable, say so. Do not manufacture a reassuring claim that newcomers have equal chances either.

Present legitimate preparation techniques, not personal influence, deceptive applications, artificial entities, sham partnerships, undisclosed related-party contracts or artificial project splitting. Explain which contacts can clarify a rule and why informal encouragement is not a binding eligibility decision.

Include a compact meeting script that asks, in natural English with key Spanish terms where helpful:

1. Which exact selected operation and applicant category might fit this activity?
2. Which document and clause establish any experience, registration-age or financial-capacity requirement?
3. Can named team experience or genuine partners count, and how must that be evidenced?
4. What must exist at application, at award and at payment?
5. What counts as starting work, and what must wait?
6. What payment/advance/guarantee route applies, and what cash gap should be expected?
7. Which criteria would be scored, what evidence supports them, and which points cannot be combined?
8. Who issues the decision, where are the reasons published, and how can an applicant seek correction or review?

Use a written concept note and a written record of answers as practical advice. Do not contact anyone or send an application in this task.

## 6. AL20 history and evidence rules

Read the current and historical sources identified in `SOURCE_MAP.md`. Do not project today's AL20 code, geography, organisation, beneficiaries, rates or categories back onto every earlier LEADER activity. Separate EU programme periods, local calls, document edition dates, decision dates and actual delivery dates. A late amendment to an older strategy does not turn it into the current strategy.

Make the difference between current regional rules, a local strategy, local selection criteria, a call and an individual award understandable. In particular, verify rather than assume:

- whether a regional typology is selected by AL20 in the relevant call;
- whether the Line 3 allocation is shared and whether a verified remaining balance exists;
- whether the commonly listed 3.2 training row is selected locally;
- whether 3.1 funds the proposed study or excludes an isolated technical construction design;
- which current requirements distinguish demonstration, dissemination and conservation;
- which evidence supports heritage status versus strategy alignment versus points versus activity/applicant eligibility;
- the payment clause, the percentage's denominator, guarantees and any public-procurement conditions.

For every real project example, record its name, beneficiary where verified, location, programme/call, source/decision date, funding amount if actually established, documentary status and known outputs/limits. Label a provisional proposal as provisional. An awarded or approved project is not automatically a completed, paid or successful project. An older award does not establish current eligibility. Curated thematic comparisons must be identified as comparisons, not claims that an old project was funded under today's numbered type.

Include a small spread of examples: a historical cultural/intangible heritage initiative, a landscape/natural-heritage example, a later public infrastructure or restoration award, and a current-period case if evidence exists. Where a category lacks an actual funded example, state the gap and give a separately labelled hypothetical example; never invent an award to fill the chapter.

## 7. Evidence that can be checked without spoiling the audio

Create a separate reference companion. For each material claim, especially legal requirements, amounts, dates, payment terms, experience requirements and statements about institutional fairness, record:

- chapter/section and an identifiable phrase from the narration;
- source ID, friendly title, edition/date and exact one-based PDF position or official web section;
- printed page label if useful, official URL, retrieval/check date for live facts;
- whether it is a source statement, historical account, dated current verification, curator inference or hypothetical example;
- disagreements, stale checks or missing evidence and the resulting wording limit.

Recheck apparently conflicting sources rather than silently choosing a convenient figure. A source's legal competence and the particular call/edition matter; do not apply a simplistic precedence rule to unlike documents. Never call the whole library reviewed because a few passages were checked. Keep quotations brief and write an original explanation in your own words.

The main narration should contain short natural attributions where they matter, such as “the current local strategy identifies…”, and clearly dated qualifications. It should not recite database IDs, filenames, raw URLs, footnote numbers or page references. Do not rely on ElevenReader automatically skipping endnotes, hidden text or non-linear EPUB items: the listening edition itself must be clean. The companion is delivered separately.

## 8. Write for listening first

Use calm, direct English. Define a concept before its acronym. Explain a Spanish legal or administrative term once, then use a short consistent phrase. Keep the official spelling and identifiers in the companion. Give a small spoken glossary for LEADER, GDR, EDLL, FEADER, PEPAC, convocatoria, bases reguladoras, subsanación, resolución, anticipo, justificación and reintegro where relevant.

Use short paragraphs, varied sentence lengths, transitions that remind the listener why a distinction matters, and a brief opening/closing orientation in each chapter. Speak numbers, dates and euros naturally. When a large allocation is rounded for listening, say “approximately” and preserve the exact amount in the companion; never round a legal cap or rate in a way that changes the decision. Distinguish “three point three” as an operation number from an unrelated strategy objective bearing similar digits. Introduce AL20 clearly and use an unambiguous spoken form where necessary.

No dense tables, graph dumps, equations, nested bullet lists, unexplained codes or “as shown above” references in the main edition. Convert comparisons into prose and concrete examples. Put route matrices, the exact cash-flow arithmetic, detailed checklists, chronology tables and citations in the companion. Do not add SSML, stage directions such as “[pause]”, synthetic dialogue tags or phonetic hacks unless the target reader's actual support has been verified; ordinary punctuation should carry the pacing.

Explain the difference between a published rule, a tentative assessment and something to confirm in writing. Keep cautions close to the decision they affect. Avoid repeated generic disclaimers and both promotional optimism and unsupported cynicism.

## 9. Deliverables and production

Create a new dated edition directory at `ebooks/funding-primer/editions/YYYY-MM-DD/`, using the actual Europe/Berlin date. Preserve earlier editions; use a suffix if today's directory already contains a finished edition. Write:

1. `manuscript.md`: the complete, clean listening text with chapters and headings.
2. `funding-primer.epub`: a reflowable EPUB 3 listening edition, with logical chapter navigation and all chapters in the correct spine order.
3. `listening.html`: simple standalone semantic HTML, and optionally `listening.txt`, as fallbacks using the same narration.
4. `reference-companion.md` and a readable HTML version: the claim/source map, dated route comparison, exact financial examples, newcomer-capability matrix, AL20 chronology, funded-example register and application/meeting checklists.
5. `edition-notes.md`: graph revision, source editions actually used, additional pages reviewed, official-web checks, unresolved matters, word count, estimated listening duration, file list and validation results.

Use UTF-8, English language metadata, a clear title, author/editor attribution that does not invent personal credentials, and an edition/check date. Keep the EPUB lightweight; a cover is optional and must not delay a usable book. Use valid package/manifest/navigation documents, unique identifiers, correct relative links and a first, uncompressed EPUB mimetype entry. Keep substantive text as text, not images. No JavaScript or special reader extensions are needed.

Check the current official ElevenReader import requirements before packaging. EPUB pagination is reflowable: do not promise a page limit from an arbitrary word-to-page calculation. If the target app imposes a limit, split into clearly named parts with complete navigation, preserving the full edition.

Validate the EPUB's archive, XML, manifest, spine, links and extracted reading order; run EPUBCheck if available and report whether it actually ran. Inspect the HTML on a narrow screen. Read representative passages aloud if a suitable tool is already available without paid generation or account actions; otherwise perform and describe a text-based listening edit, without claiming an audio test. Check that the EPUB/HTML text matches the manuscript and that no chapter is truncated.

Do not upload to ElevenReader, purchase/generate speech, publish the book, contact officials or submit a funding proposal. The requested deliverable is a reader-ready book that the user can import and listen to.

## 10. Completion standard

Deliver the full primer, not just an outline or a research proposal. Before calling it complete:

- Every chapter teaches a decision and offers an appropriate next step.
- All prior user questions and the important novice questions are covered without making the book a catalogue.
- The timeline comparison and cash-flow arithmetic are understandable without looking at a table.
- Capability requirements are separated from points, capacity assessments and unsupported impressions.
- The AL20 office/roles are verified or explicitly unresolved; nothing is inferred from staff age or rumour.
- Historical and current AL20/AL02/LEADER evidence, EDL definitions and project statuses remain distinct.
- Material claims have exact companion citations, with live facts dated and genuinely checked.
- The EPUB, fallback and source text exist, open, contain the whole book and have a recorded validation result.
- Accepted knowledge, library originals, working plans and existing editions remain unchanged.

If response length is a constraint, write and validate the book in chapter files and assemble it before delivery. If the environment prevents file generation or completion, provide the finished text that is possible, a precise missing-input/remaining-work list and continuation state. Do not call a partial text, a renamed text file or a missing EPUB a completed audiobook.

Conclude with links to the deliverables, the actual coverage and validation, and the few unresolved questions that matter before the reader commits time or money.

