# Proposal: AI Disclosure Metadata

*Status: phase 1 (statement only) implemented, 2026-11-24; see Build Pipeline → AI Disclosure Statement. The deferred structured fields are not implemented.*

## Problem

iasp-build has no general way to say how generative AI contributed to a work.

- Articles can carry an `articles/<name>.ai.json` sidecar (turn counts, template lines), but only the Ghost export reads it.
- Books and annexes have nothing, so disclosure is a hand-written front-matter page.
- Nothing machine-readable leaves the build.

There is no adopted standard to implement yet. The principles are settled: AI is not an author, and its use must be disclosed (ICMJE, COPE). But the vocabularies for describing that use are still proposals. So the aim is a **small, provisional format** that borrows from the leading proposals and can be mapped onto a standard later.

## What we borrow, and from where

| Need | Source | Status | What we take |
|------|--------|--------|--------------|
| *What* was delegated | GAIDeT (Suchikova et al., *Accountability in Research*, 2025; modelled on CRediT) | Peer-reviewed taxonomy, has a generator tool and a LaTeX package (`aidisclose`) | Task names for `tasks` |
| *How much* AI did | Xexéo, "A Faceted Proposal for Transparent Attribution of AI-Assisted Text Production" (arXiv 2604.25346, 2026) | Single-author position paper | Optional core triple: Form F0–F4, Generation G0–G5, Evaluation E0–E4 |
| Code commits | Linux kernel and Fedora contribution policies | In use | `Assisted-by:` commit trailer |

Deliberately **not** adopted yet:

- the W3C Community Group `ai-disclosure` HTML attribute (a CG draft, not a W3C standard);
- any schema.org property (none exists; the issue is still open);
- EPUB-specific metadata (none found).

## Scope: statement only, for now

Only the free-text statement is in scope for now. The structured fields (tools, tasks, extent) need a record of which agent and model did what. That record doesn't exist for the current manuscript, and filling the fields in after the fact would give false precision. A plain statement states what is actually known.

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
2. **Machine-readable sidecar.** Each build writes `ai-disclosure.json` next to its outputs (for example `build/annexes/<basename>.ai-disclosure.json`), holding `statement` and `format: "iasp-ai-disclosure/0.1"`.
3. **Articles.** The Ghost exporter uses `ai-disclosure.statement` when it is present, and keeps reading the old sidecar fields (`turns`, `ai_disclosure`, `technical_note`) so existing articles still work.

## Deferred: structured fields

These are for a later phase. They assume contributions are recorded as work happens, for example in commit trailers or a session log, rather than reconstructed afterwards.

| Field | Meaning | Borrowed from |
|-------|---------|---------------|
| `tools` | List of `{name, version}` | — |
| `tasks` | What was delegated (drafting, editing, translation, structure, literature-search, data-analysis, code, ideation) | GAIDeT |
| `extent` | How much AI did, e.g. `F3 G4 E3` | Xexéo's Form / Generation / Evaluation facets |

When they're added, the sidecar would carry them and could point to the borrowed taxonomies. `update_ai_turns.py` would gain `--extent` and `--task`.

## Commits

Document an `Assisted-by: <model> [tools]` trailer, following the kernel's convention, as the recommended form for projects using iasp-build. This is guidance only; nothing in the tooling enforces it. Recording assistance at commit time is also the most practical way to build up the record the deferred fields need.

## Open questions

1. **Placement default:** is `none` right, or should a statement print on the copyright page by default once it's set?
2. **Statement scope:** one statement for the whole book, or should annexes and articles each carry their own? The metadata model allows both.
3. **Deferred fields (later):** use GAIDeT's exact task names, or a shorter project list mapped to them? Should `extent` be per work or per part?

## Sources

- GAIDeT overview: https://www.leidenmadtrics.nl/articles/gaidet-a-practical-taxonomy-for-declaring-ai-use-in-research-and-publishing
- `aidisclose` (LaTeX): https://ctan.org/tex-archive/macros/latex2e/contrib/aidisclose/
- Xexéo (2026): https://arxiv.org/html/2604.25346v1
- Linux kernel, AI coding assistants: https://docs.kernel.org/next/process/coding-assistants.html
- Fedora AI-assisted contributions policy: https://docs.fedoraproject.org/ca/council/policy/ai-contribution-policy/
- W3C CG draft, AI Content Disclosure for HTML: https://w3c-cg.github.io/ai-content-disclosure/
- CASRAI on disclosure placement: https://casrai.org/news/disclosing-generative-ai-use-what-to-declare-and-where/
