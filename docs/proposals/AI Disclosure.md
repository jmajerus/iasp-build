# Proposal: AI Disclosure Metadata

*Status: phase 1 (statement only) implemented, 2026-11-24; see Build Pipeline → AI Disclosure Statement. The deferred structured fields are not implemented.*

## Problem

iasp-build has no general way to say how generative AI contributed to a work.

- Articles can carry an `articles/<name>.ai.json` sidecar (turn counts, template lines), but only the Ghost export reads it.
- Books and annexes have nothing, so disclosure is a hand-written front-matter page.
- Nothing machine-readable is recorded in the outputs.

There is no adopted standard to implement yet. The principles are settled: AI is not an author, and its use must be disclosed (ICMJE, COPE). But the vocabularies for describing that use are still proposals. So the aim is a **small, provisional format** that borrows from the leading proposals and can be mapped onto a standard later.

## What we borrow, and from where

| Need | Source | Status | What we take |
|------|--------|--------|--------------|
| *What* was delegated | GAIDeT (Suchikova et al., *Accountability in Research*, 2025; modelled on CRediT) | Peer-reviewed taxonomy, has a generator tool and a LaTeX package (`aidisclose`) | Role names for `contributors[].roles` |
| *How much* AI did | Xexéo, "A Faceted Proposal for Transparent Attribution of AI-Assisted Text Production" (arXiv 2604.25346, 2026) | Single-author position paper | Optional core triple: Form F0–F4, Generation G0–G5, Evaluation E0–E4 |
| Code commits | Linux kernel and Fedora contribution policies | In use | `Assisted-by:` commit trailer |

Deliberately **not** adopted yet:

- the W3C Community Group `ai-disclosure` HTML attribute (a CG draft, not a W3C standard);
- any schema.org property (none exists; the issue is still open);
- EPUB-specific metadata (none found).

## Scope: statement only, for now

Only the free-text statement is in scope for now. The structured `contributors` list (who, in what role, to what extent) needs a record of which agent and model did what. That record doesn't exist for the current manuscript, and filling the fields in after the fact would give false precision. A plain statement states what is actually known.

Structured fields are listed under *Deferred* below so they can be added later without changing the key.

## Proposed metadata

One optional key, set wherever other metadata lives: the book's `metadata.yaml`, an annex's metadata file, or an article sidecar.

```yaml
ai-disclosure:
  statement: |
    Generative AI assistants were used during drafting and editing. All text
    was reviewed and revised by the author, who takes full responsibility for
    the content.
  placement: copyright   # copyright | titlepage | none (default: none)
```

| Field | Required | Meaning |
|-------|----------|---------|
| `statement` | yes | Markdown prose, written by the author and printed as written |
| `placement` | no | Where the statement is printed. The default is `none`, so printing is opt-in. |

`ai-disclosure` is a mapping, not a bare string, so the deferred fields can be added beside `statement` later without changing existing metadata.

If the key is absent, builds don't change.

## Rendering and output

1. **Printed statement.**
   - `placement: titlepage` reuses the `titlepage-notice` machinery: small and centered in the PDF, a `<div class="ai-disclosure">` in the EPUB.
   - `placement: copyright` emits a Markdown fragment that the copyright page can include, for example `::: {.include path="build/ai-disclosure.md"}`. Authors keep control of the surrounding page.
2. **Articles.** The Ghost exporter uses `ai-disclosure.statement` when it is present, and keeps reading the old sidecar fields (`turns`, `ai_disclosure`, `technical_note`) so existing articles still work.

## Model: authors and contributors

"Author" bundles two things that this design keeps apart:

- **Contribution**: who produced the text, structure and ideas. Human and generative contributors can be mixed and matched per work, and describing that honestly is the point of this proposal.
- **Responsibility and rights**: who approves the final text, answers for errors and conflicts of interest, and holds the copyright. Publishing ethics (COPE, ICMJE) say an AI cannot be an author for this reason. US copyright protects only human authorship; the Copyright Office registers only the human-made parts of a work, and *Thaler v. Perlmutter* (D.C. Cir. 2025) upheld that.

So:

| Metadata | Who | Why |
|----------|-----|-----|
| `author` (and `creator`) | Humans only | Feeds `dc:creator`, the title page, store listings and copyright notices, all of which carry legal and retail meaning |
| `contributors` (deferred) | Humans and AI systems, each with roles | Credits who did what without claiming authorship for a system that can't take responsibility |
| `ai-disclosure.statement` (now) | Prose | Can name AI contributors today, e.g. "Written by Jane Doe, with drafting assistance from Claude and ChatGPT" |

iasp-build won't stop anyone from putting an AI system in `author`; it is the author's call. But the docs will recommend this split, and any generated credit lines will follow it.

## Deferred: structured fields

These are for a later phase. They assume contributions are recorded as work happens, for example in `Assisted-by:` commit trailers or a session log, rather than reconstructed afterwards.

The structured form is a `contributors` list beside `statement`. Humans and AI systems use the same shape, which is the mix-and-match in data:

```yaml
ai-disclosure:
  statement: |
    ...
  contributors:
    - name: "Jane Doe"
      kind: human
      roles: [conceptualization, drafting, editing, review]
    - name: "Claude"
      kind: ai
      version: "Opus 5.5"
      roles: [drafting, editing, structure]
      extent: "F3 G4 E3"
    - name: "ChatGPT"
      kind: ai
      roles: [literature-search]
```

| Field | Meaning | Borrowed from |
|-------|---------|---------------|
| `name` | Person or system name | — |
| `kind` | `human` or `ai` | — |
| `version` | Model or product version (AI only) | — |
| `roles` | What this contributor did (conceptualization, drafting, editing, translation, structure, literature-search, data-analysis, code, ideation, review) | CRediT roles, extended with GAIDeT's delegated tasks |
| `extent` | How much an AI contributor did, e.g. `F3 G4 E3` | Xexéo's Form / Generation / Evaluation facets |

Humans are listed too, so the record shows the whole collaboration, not only the AI part. Listing a human here doesn't replace `author`.

When these fields are added, a machine-readable form could carry them and point to the borrowed taxonomies. It would go inside the outputs (EPUB package metadata, PDF XMP), not in separate files beside them. `update_ai_turns.py` would gain `--extent` and `--role`.

## Commits

Document an `Assisted-by: <model> [tools]` trailer, following the kernel's convention, as the recommended form for projects using iasp-build. This is guidance only; nothing in the tooling enforces it. Recording assistance at commit time is also the most practical way to build up the record the deferred fields need.

## Open questions

1. **Placement default:** is `none` right, or should a statement print on the copyright page by default once it's set?
2. **Statement scope:** one statement for the whole book, or should annexes and articles each carry their own? The metadata model allows both.
3. **Deferred fields (later):** use GAIDeT's exact task names, or a shorter role list mapped to CRediT and GAIDeT? Should `extent` be per work or per part?
4. **EPUB contributor metadata (later):** EPUB can list contributors (`dc:contributor`) with MARC relator roles, but there is no relator code for an AI system. Should AI contributors appear there with a generic role, or stay out of package metadata until a standard code exists?

## Sources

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
