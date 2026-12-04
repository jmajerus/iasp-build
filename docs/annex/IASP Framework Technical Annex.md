# IASP Framework Technical Annex

This annex bundles the Informative Authoring Semantics Profile (IASP) framework
documentation into a single distributable document. IASP is the semantic
vocabulary and Pandoc-based build pipeline developed for *The Struggle Against
Dehumanization*—though the framework itself is reusable for any long-form
nonfiction project.

This annex is generated from the documentation in the iasp-build repository.

::: {.note}
**Note on internal links**: Some included documents contain cross-references
intended for browsing the iasp-build documentation on GitHub. Use the table
of contents below to navigate this edition.
:::

------

## Table of Contents

- [Part I: Getting Started](#part-getting-started)
  - [1.1 Prerequisites & First Build](#section-getting-started)
  - [1.2 Authoring Quick Start](#section-authoring-quickstart)
- [Part II: Semantic Vocabulary](#part-semantic-vocabulary)
  - [2.1 IASP Delivery Roles & Modifiers](#section-vocabulary)
- [Part III: Build Pipeline](#part-build-pipeline)
  - [3.1 Scripts, Tasks & Profiles](#section-build-pipeline)
  - [3.2 Include Directives](#section-includes)
  - [3.3 Table of Contents Generation](#section-toc)
  - [3.4 Part & Series Naming](#section-part-naming)
- [Part IV: Output Styling](#part-output-styling)
  - [4.1 PDF Styling & LaTeX Environments](#section-pdf-styling)
- [Part V: Technical Reference](#part-technical-reference)
  - [5.1 Structured Data Specification](#section-structured-data)
- [Appendix: Full Workflow Reference](#appendix-workflow)

------

# Part I: Getting Started {#part-getting-started}

## 1.1 Prerequisites & First Build {#section-getting-started}

::: {.include path="Getting Started.md" separator="rule"}
:::

## 1.2 Authoring Quick Start {#section-authoring-quickstart}

::: {.include path="Authoring Quick Start.md" separator="rule"}
:::

------

# Part II: Semantic Vocabulary {#part-semantic-vocabulary}

## 2.1 IASP Delivery Roles & Modifiers {#section-vocabulary}

IASP's delivery roles and modifiers are defined in IASP Core, which is maintained in the iasp repository: <https://github.com/jmajerus/iasp/blob/main/core.md>.

------

# Part III: Build Pipeline {#part-build-pipeline}

## 3.1 Scripts, Tasks & Profiles {#section-build-pipeline}

::: {.include path="Build Pipeline.md" separator="rule"}
:::

## 3.2 Include Directives {#section-includes}

::: {.include path="Include Directives.md" separator="rule"}
:::

## 3.3 Table of Contents Generation {#section-toc}

::: {.include path="Table of Contents.md" separator="rule"}
:::

## 3.4 Part & Series Naming {#section-part-naming}

::: {.include path="Part Naming.md" separator="rule"}
:::

------

# Part IV: Output Styling {#part-output-styling}

## 4.1 PDF Styling & LaTeX Environments {#section-pdf-styling}

::: {.include path="PDF Styling.md" separator="rule"}
:::

------

# Part V: Technical Reference {#part-technical-reference}

## 5.1 Structured Data Specification {#section-structured-data}

::: {.include path="Technical/STRUCTURED_DATA_TECHNICAL.md" separator="rule"}
:::

------

# Appendix: Full Workflow Reference {#appendix-workflow}

The following is the complete Pandoc workflow reference, preserved for historical
context and deep-dive troubleshooting.

::: {.include path="PANDOC-WORKFLOW.md" separator="rule"}
:::
