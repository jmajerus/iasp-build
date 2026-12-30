# Vendored match table

`match-table.json` is the match table served by provenance-mcp at
`GET http://provenance-mcp.localdomain:8000/api/match-table`, stored unchanged
(schema 1). The served table is provenance-mcp's committed table plus the live
generative-systems systems and the model overlay edited on the service's admin
page (`sources.overlay.source: "service"`). The repo's `tables/match-table.json`
only changes on provenance-mcp deploys, so it can lag the overlay.

Its `sources` field records the vocabulary it was built from, and every build
prints it. The `clients` section (MCP client identification for stamping) is not
used at build time. `systems[].sets` is read only for "provider-bound", and
`crosswalk` only to join that system's provider to a maker; together they give
the `modelMakerMismatch` warning.

The release command refreshes it: `python3 -m iasp_tooling.scripts.release`
downloads the served table and, if it changed, commits it to `main` before it
starts the release (see "Releasing" in the README). The notes of each GitHub
Release after 0.1.10 say which models.dev date and overlay revision it ships.

To refresh it between releases, together with the conformance fixtures, run:

    python3 -m iasp_tooling.scripts.vendor_provenance_conformance /path/to/provenance-mcp

then run the test suite. If the service is unreachable, `--table-from-repo`
copies the checkout's `tables/match-table.json` instead.

This copy is only a fallback. Builds ask provenance-mcp for the credit line, and
use this copy with iasp-build's own rules when the service can't be reached or
`PROVENANCE_BASE=off`. Releases ship a current one for people who don't run the
service.
