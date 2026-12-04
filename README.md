# NRW Events

Standard-library Python importer for Bonn and surrounding NRW events. It publishes
validated event snapshots with source health, provenance, stable occurrence IDs,
series and highlights. The website consumer is `veranstaltungen-bonn.de`.

## Develop

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.lock
bash scripts/test.sh --agent                        # canonical offline gate
bash scripts/test.sh --agent tests.test_report      # focused tests while editing
python3 scripts/agent_tools.py context source bonn-de-events
python3 scripts/agent_tools.py inspect EVENT_ID --snapshot /path/to/snapshot.json
```

## References

- [Architecture and ownership](docs/ARCHITECTURE.md)
- [Usage, sources and output (German)](docs/reference.md)
- [Event discovery workflow](docs/discovery.md)
- [Generated source inventory](docs/sources.md)
- Settings: [.env.example](.env.example)

Licensed under [MIT](LICENSE). Source links remain authoritative; imported details
can change and should not be fabricated when unavailable.
