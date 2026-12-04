# Importer agent instructions

- Separate repository from its website consumer (veranstaltungen-bonn.de). Push the importer first; never bump the consumer's gitlink before the importer commit exists. Never repeat a production import after a prepared release package activates.
- Read `docs/ARCHITECTURE.md` before changing code: it says which module owns what.
- Never invent dates, prices, venues or descriptions; keep source identity and provenance. Change a source URL only with primary evidence.
- Add standard iCal/JSON-LD/HTML sources as `scripts/nrw_events/sources/registry.json` entries; write a parser only when the format needs one. Fixtures copy the exact upstream shape.
- No all-source live fetches while editing; the tests are offline.
- `python3 scripts/agent_tools.py context [TOPIC or SOURCE_ID]` lists owning files and tests. Final gate: `bash scripts/test.sh --agent`.
