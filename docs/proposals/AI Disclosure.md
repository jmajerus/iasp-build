# Proposal: AI Disclosure and Provenance in iasp-build

*Status, 2026-11-27:*

- *Phase 1 (`ai-disclosure`) is implemented; see Build Pipeline → AI Disclosure Statement.*
- *Phase 2 (`provenance`) is implemented for book builds (EPUB, PDF, DOCX/RTF): a Python port passing provenance-mcp's 130 conformance cases, the vendored schema-1 match table, build warnings and the credit-line fallback. The article/Ghost path, `placement: inline` and `technical-note` are not done yet.*

**The shared design is canonical in provenance-mcp: [`docs/DESIGN.md`](../../../provenance-mcp/docs/DESIGN.md)** (repository `provenance-mcp`, commit 5156bda). It covers:

- the `provenance` object and its collaboration rules;
- contributor and model matching (`generative-systems` in terminology-mcp, models.dev ids, the model overlay);
- `resolve` and its warning codes;
- the credit templates;
- the match table (schema 1);
- the conformance fixtures.

This document covers only what is specific to iasp-build. Where the two differ, provenance-mcp's document wins. The earlier, longer version of this proposal is kept in provenance-mcp as `docs/AI Disclosure.md`, for history.

## Authors and contributors in a book

In a book, `author` feeds `dc:creator`, the title page, store listings and copyright notices. Those carry legal and retail meaning, and publishing ethics (COPE, ICMJE) and US copyright law tie them to human responsibility. So iasp-build keeps them apart:

- `author` names the humans responsible for the work.
- `provenance.contributors` credits everyone who contributed, human or generative (shared design).
- A credit line generated from `provenance` can name generative contributors without making them authors.

iasp-build won't stop anyone from putting a generative system in `author`; it is the author's call. The build only warns when an `author` is missing from `provenance.contributors`.

## Phase 1: `ai-disclosure` (implemented)

```yaml
ai-disclosure:
  statement: |
    Generative AI assistants were used during drafting and editing. All text
    was reviewed and revised by the author, who takes full responsibility for
    the content.
  placement: copyright   # copyright | titlepage | none (default)
```

- `copyright`: written to `build/ai-disclosure.md` for a page to include with `::: {.include path="build/ai-disclosure.md"}`. The file is empty in builds without such a statement, so a shared include renders nothing instead of an error.
- `titlepage`: printed below the `titlepage-notice` on the PDF `\maketitle` page and in the EPUB `title_page.xhtml`.
- Nothing is written beside the outputs.
- The Ghost article export uses `statement` verbatim in place of the legacy `.ai.json` turn template.

Details are in Build Pipeline → AI Disclosure Statement.

### Additions planned with phase 2

Both come from coordination with iasp-mcp.

| Field | Meaning |
|-------|---------|
| `placement: inline` | The article disclosure box in Ghost/Markdown output |
| `technical-note` | A pipeline credit (for example "Published via the IASP build pipeline"), which isn't attribution. It is printed after the statement, in the same block. |

**What gets printed**, in order of precedence:

1. `ai-disclosure.statement`.
2. The legacy `.ai.json` `ai_disclosure` text, read-only during the transition.
3. The credit line generated from `provenance` with the canonical templates.
4. Otherwise, nothing.

## Phase 2: `provenance` in iasp-build

The `provenance` key and its semantics are defined in provenance-mcp's design document. iasp-build's part:

**Where it's read.** From the book's `metadata.yaml`, a profile's metadata file, or an article's front matter, like any other pandoc metadata. A profile's metadata file **replaces** `provenance` rather than merging it, because pandoc does not merge lists. An annex with different contributors sets its own.

**The Python port.** A small module in iasp-build (for example `iasp_tooling/provenance/`) implements only the build-time subset:

- system matching;
- model resolution, including overlay labels;
- kind;
- collaboration inference and validation;
- `renderProvenanceL1`.

Stamping and client identity stay JavaScript-only in provenance-mcp.

**Service first, built-in rules second.** A build asks provenance-mcp for the credit line (`POST /api/credit`), because pinned rules and models fell behind the service (changed 2026-12-29). iasp-build is also published for people who don't run provenance-mcp, so the Python port stays as the fallback, and the package ships:

- a copy of the served match table, used when the service can't be reached;
- every conformance file except `stamp.json`.

Builds still work without the network. iasp-build's pytest suite runs the vendored fixtures, and a CI drift check compares them with provenance-mcp's. A project can pin a table with `provenance.table` in `iasp-config.yaml`.

**Recorded in every build.** The build log prints the table's `sources`: the `generative-systems` version and log, the models.dev snapshot date and the overlay revision. That records which vocabulary each build matched against.

**Defaults.** `mixedDefault` is `humanPrimary` for books and articles, as in iasp-mcp. Concept Clusters uses `aiPrimary`.

**Credit lines.** They use the canonical templates from the match table. A local override is possible only by declaring it by name in `iasp-config.yaml`, and the build logs it every time.

**Warnings, never failures.** The `resolve` warning codes and the validation codes are printed as build warnings with their stable codes, for example `unknownModel` or `generativeTailUnknownName`. A build never fails over provenance. `unlisted: true` on a contributor silences `unknownModel` for a model that models.dev doesn't list yet.

**Machine-readable output.** Nothing is written beside the outputs. Any machine-readable form goes inside them (EPUB package metadata, PDF XMP), and only once there is a target worth writing to.

## Articles and the iasp-mcp transition

- Articles carry `provenance` and `ai-disclosure` in front matter.
- The `.ai.json` sidecar is deprecated and read-only:
  - iasp-build and iasp-mcp keep reading it during the transition;
  - iasp-mcp's `ai_disclosure` tool writes front matter instead;
  - its turn-count fields end with it.
- iasp-mcp's front-matter reader (`extractFrontmatter`) is flat `key: value` only. It needs a real YAML parser before it can read nested `provenance`.
- Naming conventions:
  - metadata keys are kebab-case (`ai-disclosure`, `technical-note`);
  - enum values follow the shared camelCase (`humanPrimary`);
  - legacy `.ai.json` fields stay snake_case and are not extended.
- The name `provenance` also appears in iasp-mcp for quote-to-source binding (`provenance-manifest`, a `render_document` result field). The keys differ, so nothing collides; docs in both repos note the overlap.

## Commits

For manuscript repositories, the docs recommend an `Assisted-by: <model> [tools]` commit trailer, following the Linux kernel's convention. It's guidance only. Commit history is the manuscript's equivalent of Concept Clusters' assistance stamps, and it is the practical way to build the per-contribution record that later phases (roles, extent) would need.

## Open questions (iasp-build only)

1. **Placement default:** is `none` right, or should a statement or credit line print on the copyright page by default once set?
2. **EPUB contributor metadata:** EPUB can list contributors (`dc:contributor`) with MARC relator roles, but there is no relator code for a generative system. Should generative contributors appear there with a generic role, or stay out of package metadata until a standard code exists?

## Background sources

- provenance-mcp `docs/DESIGN.md` (canonical), `docs/handoff-from-terminology-mcp.md`, `docs/migration-from-concept-clusters.md`
- COPE position statement on authorship and AI tools: https://publicationethics.org/cope-position-statements/ai-author
- US Copyright Office, Copyright and Artificial Intelligence: https://www.copyright.gov/ai/
- Linux kernel, AI coding assistants: https://docs.kernel.org/next/process/coding-assistants.html
- models.dev: https://models.dev
