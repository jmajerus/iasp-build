# Proposal: Contributor Provenance and AI Disclosure

*Status, 2026-11-24:*

- *Phase 1 (`ai-disclosure.statement`) is implemented; see Build Pipeline → AI Disclosure Statement.*
- *Phase 2 (`provenance`) is proposed here.*
- *Phase 3 (roles, extent) is deferred.*

## Problem

iasp-build has no general way to record who contributed to a work, human or generative.

- Articles can carry an `articles/<name>.ai.json` sidecar (turn counts, template lines), but only the Ghost export reads it.
- Books and annexes have only a hand-written disclosure page, or the phase 1 statement.
- Nothing structured or machine-readable is recorded.

There is no adopted standard to implement yet. The principles are settled: AI is not an author, and its use must be disclosed (ICMJE, COPE). But the vocabularies for describing that use are still proposals. So the aim is a **small, provisional format**: one central place for contributors, which can be mapped onto a standard later.

## Design principle: one central contributor record

Contributors are a property of the work, not of AI disclosure. So they live in one top-level `provenance` key, next to the work's other metadata. Each new need is a field on a contributor entry, not a new key or sidecar file. Examples: a model version, a role, or later a translator or illustrator.

AI disclosure is then a view onto `provenance`: a hand-written statement, or a credit line generated from the contributors, printed where the author chooses.

## Reference model: Concept Clusters

Concept Clusters already uses this model in production (`concept-clusters/docs/PROVENANCE-STAMPS.md`, `modules/authoringProvenance.js`). iasp-build adopts its shape and names, so both projects speak the same vocabulary.

What Concept Clusters does:

- **One `provenance` object per work.** It holds an ordered `contributors` list. Entries are bare names or structured `{name, model, reasoning}` entries, and humans and generative systems share the list.
- **Kind is derived, not stored.** A name that matches a known generative system is generative. Any other name is human unless explicitly classified.
- **`collaboration` describes the overall mix.** The values are `human`, `humanPrimary`, `aiPrimary` and `ai`. Validation rejects contradictions:
  - `human` with a generative contributor;
  - `ai` with a human contributor;
  - a `*Primary` mode without at least one of each kind.
- **Credit lines are generated from provenance with templates:**
  - "By {hosts}, with editorial direction by {author}"
  - "Drafted with {hosts}"
  - "By {author}"
  
  `reviewedBy` is a separate human credit, not a contributor.
- **Two records, kept apart.** The document's `provenance` says who contributed. A separate audit record (the "assistance stamp") says what happened in each session, and it never enters the document.

## Phases

| Phase | Records | Honest today? |
|-------|---------|---------------|
| 1 (implemented) | `ai-disclosure.statement`: prose and where to print it | Yes. It states what is known. |
| 2 (this proposal) | `provenance`: which systems took part, and the overall collaboration mode | Yes. Naming the systems used and the overall balance needs no per-passage record. |
| 3 (deferred) | Per-contributor `roles` and `extent` | Only once contributions are recorded as work happens |

## Phase 2: `provenance`

Set it wherever other metadata lives: the book's `metadata.yaml`, an annex's metadata file, or an article's YAML front matter.

```yaml
author: ["John Majerus"]

provenance:
  collaboration: humanPrimary
  contributors:
    - "John Majerus"
    - { name: "Claude", model: "Opus 5.5" }
    - "ChatGPT"
  reviewedBy: "Jane Editor"     # optional, human credit, not a contributor
```

| Field | Meaning |
|-------|---------|
| `collaboration` | `human`, `humanPrimary`, `aiPrimary` or `ai`, as in Concept Clusters, with the same validation |
| `contributors` | Ordered list of names, or `{name, model?, reasoning?, kind?}` entries. Humans and generative systems mix freely. |
| `kind` | Optional: `human` or `generative`. iasp-build has no host registry, so it derives the kind from a short built-in list of well-known systems (Claude, ChatGPT, Gemini, Copilot and others). `kind` overrides that for anything else. |
| `reviewedBy` | Optional human credit, kept separate from contributors |

If `collaboration` is omitted, it is inferred: humans only gives `human`, generative only gives `ai`, and a mix gives `humanPrimary`. Concept Clusters defaults a mix to `aiPrimary`, because its documents usually start as agent drafts. For a manuscript the author drives, `humanPrimary` is the honest default. This is the one deliberate difference in the shared vocabulary.

A build warns, rather than fails, on contradictions and on `author` names that are missing from `contributors`.

### Relation to `ai-disclosure`

`ai-disclosure` keeps only what to print and where:

```yaml
ai-disclosure:
  placement: copyright          # copyright | titlepage | none (default)
  statement: |                  # optional; overrides the generated credit line
    ...
```

- If `statement` is set, it is printed exactly as now (phase 1, unchanged).
- If `statement` is absent and `provenance` has generative contributors, a credit line is generated with Concept Clusters' templates. For example, "By John Majerus, with drafting assistance from Claude and ChatGPT". The template wording is configurable.
- If `provenance` has no generative contributors and there is no statement, nothing is printed.

### Profiles and articles

- A profile's metadata file **replaces** `provenance` rather than merging it, because pandoc does not merge lists. An annex with different contributors sets its own `provenance`; shared entries are repeated.
- Articles use front-matter `provenance` like any other work. The `.ai.json` sidecar keeps working for existing articles but is superseded. The Ghost exporter reads front matter first.

## Authors and contributors

"Author" bundles two things that this design keeps apart:

- **Contribution**: who produced the text, structure and ideas. Human and generative contributors can be mixed and matched per work. `provenance` records this.
- **Responsibility and rights**: who approves the final text, answers for errors and conflicts of interest, and holds the copyright. Publishing ethics (COPE, ICMJE) say an AI cannot be an author for this reason. US copyright protects only human authorship; the Copyright Office registers only the human-made parts of a work, and *Thaler v. Perlmutter* (D.C. Cir. 2025) upheld that.

| Metadata | Who | Why |
|----------|-----|-----|
| `author` | Humans | Feeds `dc:creator`, the title page, store listings and copyright notices, all of which carry legal and retail meaning |
| `provenance.contributors` | Humans and generative systems | Credits who took part without claiming authorship for a system that can't take responsibility |
| Generated credit line | Derived | Can lead with either, like Concept Clusters' "By {hosts}, with editorial direction by {author}". It's a credit line, not the author field. |

iasp-build won't stop anyone from putting a generative system in `author`; it is the author's call. But the docs recommend this split.

## Phase 3 (deferred): roles and extent

These need contributions recorded as work happens. They are optional fields on contributor entries, not new keys:

```yaml
provenance:
  collaboration: humanPrimary
  contributors:
    - { name: "John Majerus", roles: [conceptualization, drafting, editing, review] }
    - { name: "Claude", model: "Opus 5.5", roles: [drafting, editing, structure], extent: "F3 G4 E3" }
```

| Field | Meaning | Borrowed from |
|-------|---------|---------------|
| `roles` | What this contributor did (conceptualization, drafting, editing, translation, structure, literature-search, data-analysis, code, ideation, review) | CRediT roles, extended with GAIDeT's delegated tasks |
| `extent` | How much a generative contributor did, e.g. `F3 G4 E3` | Xexéo's Form / Generation / Evaluation facets |

Proposed for Concept Clusters too, so the shared shape grows in both places.

## Audit record: commits

Concept Clusters' assistance stamp corresponds to the commit history in a manuscript repository. Document an `Assisted-by: <model> [tools]` trailer, following the Linux kernel's convention, as the recommended form. It is guidance only and nothing enforces it.

As in Concept Clusters, session-level detail stays out of the work's metadata. The trailers are also the practical way to build the record phase 3 needs.

## Machine-readable output

Nothing is written beside the outputs. Any machine-readable form goes inside them (EPUB package metadata, PDF XMP), and only once there is a target worth writing to.

## What we borrow, and from where

| Need | Source | Status | What we take |
|------|--------|--------|--------------|
| Contributor model | Concept Clusters provenance | In use | `provenance`, `collaboration`, `contributors`, `reviewedBy`, credit-line templates, validation rules |
| What a contributor did | CRediT; GAIDeT (Suchikova et al., *Accountability in Research*, 2025) | Standard (CRediT); peer-reviewed taxonomy (GAIDeT) | Role names (phase 3) |
| How much AI did | Xexéo, "A Faceted Proposal for Transparent Attribution of AI-Assisted Text Production" (arXiv 2604.25346, 2026) | Single-author position paper | Optional `extent` (phase 3) |
| Commit-level record | Linux kernel and Fedora contribution policies | In use | `Assisted-by:` trailer |

Deliberately **not** adopted yet:

- the W3C Community Group `ai-disclosure` HTML attribute (a CG draft, not a W3C standard);
- any schema.org property (none exists; the issue is still open);
- EPUB-specific AI metadata (none found).

## Open questions

1. **Default collaboration:** is `humanPrimary` the right inferred default for a mix in manuscripts, given that Concept Clusters uses `aiPrimary`?
2. **Known-systems list:** keep a small built-in list, or share Concept Clusters' host registry, for example as a published JSON file?
3. **Credit-line templates:** reuse Concept Clusters' wording exactly, or adapt it for books ("with drafting assistance from …" vs "Drafted with …")?
4. **Placement default:** is `none` right, or should a statement or credit line print on the copyright page by default once set?
5. **EPUB contributor metadata:** EPUB can list contributors (`dc:contributor`) with MARC relator roles, but there is no relator code for a generative system. Should generative contributors appear there with a generic role, or stay out of package metadata until a standard code exists?

## Sources

- Concept Clusters: `docs/PROVENANCE-STAMPS.md`, `docs/AUTHORING-REFERENCE.md` (Provenance), `modules/authoringProvenance.js`, `modules/authoringSettings.js`
- COPE position statement on authorship and AI tools: https://publicationethics.org/cope-position-statements/ai-author
- US Copyright Office, Copyright and Artificial Intelligence: https://www.copyright.gov/ai/
- *Thaler v. Perlmutter*, D.C. Cir. 2025 (human authorship requirement upheld)
- CRediT contributor roles: https://credit.niso.org/
- GAIDeT overview: https://www.leidenmadtrics.nl/articles/gaidet-a-practical-taxonomy-for-declaring-ai-use-in-research-and-publishing
- `aidisclose` (LaTeX): https://ctan.org/tex-archive/macros/latex2e/contrib/aidisclose/
- Xexéo (2026): https://arxiv.org/html/2604.25346v1
- Linux kernel, AI coding assistants: https://docs.kernel.org/next/process/coding-assistants.html
- Fedora AI-assisted contributions policy: https://docs.fedoraproject.org/ca/council/policy/ai-contribution-policy/
- W3C CG draft, AI Content Disclosure for HTML: https://w3c-cg.github.io/ai-content-disclosure/
- CASRAI on disclosure placement: https://casrai.org/news/disclosing-generative-ai-use-what-to-declare-and-where/
