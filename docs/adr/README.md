# Architecture decision records

argus-survey's own decisions, one per file, in the MADR format that argus-cortex ADR-0001 sets out. Suite-wide
decisions live in argus-cortex's `docs/adr/`.

An accepted ADR is never edited: a change of mind is a new ADR that supersedes it, and only the old one's `status` and
`superseded-by` change. Add each new record to this table with the next free number.

| ADR | Title | Status | Date |
|---|---|---|---|
| [0001](0001-retire-the-built-in-viewer.md) | Retire the built-in viewer: argus-sightline is survey's UI | accepted | 2026-12-09 |
| [0002](0002-refuse-an-unlisted-host-on-every-request.md) | Refuse an unlisted Host on every request, and trust survey's own service names | proposed | 2027-01-01 |
