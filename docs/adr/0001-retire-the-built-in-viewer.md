---
status: accepted
date: 2026-12-09
deciders: [smk762]
supersedes: []
superseded-by: []
tags: [ui, viewer, architecture, security]
---

# 0001. Retire the built-in viewer: argus-sightline is survey's UI

## Context and problem

`argus-survey serve` served a single-page viewer at `/viewer` (`server/static/viewer.html`): MapLibre map views, a
COPC point cloud in three.js, the job's CRS and warnings, and a profile tool. The suite's rule is that UIs are thin
clients in their own repos and services serve no pages (SUITE.md: "UIs are thin clients: the service decides";
ai-code-auditor's `ui_in_worker` rule flagged `HTMLResponse` in `server/app.py`). argus-sightline is survey's UI
(SUITE.md: survey ↔ sightline) and already has the map views, a COPC point view (`PointView.tsx`) and the steps.

Keeping two UIs meant a second set of browser code on the API's origin to keep safe and current:

- the viewer's own audit findings: CDN script integrity, HTML sinks, `?api=` pointing the viewer at another server's
  data, profile error handling;
- the library pins (MapLibre 5 UMD, three, copc, laz-perf) and the headless-Chrome check after every bump;
- three "Must never happen" rows in INVARIANTS.md that existed only for the viewer.

## Decision

Remove the viewer. The API serves JSON, Server-Sent Events and product files only; `/` redirects to FastAPI's `/docs`.
The map-view routes (`GET /jobs/{id}/web/{kind}`, `…/image`) stay: they are API, and argus-sightline uses them.

The INVARIANTS.md rows for the viewer's CDN integrity, module pins and HTML sinks go with it. One row replaces them:
the service serves no HTML page (`test_rules::test_the_service_serves_no_pages`), the only HTML it returns being a
sandboxed product (`report.html`) or FastAPI's `/docs`.

## Consequences

- `make up` / `docker compose up serve` start the API only. Seeing a job in a browser means running argus-sightline
  against it.
- The viewer's open audit packs close with it: their code is gone.
- The README screenshot of the viewer is removed; sightline's docs pull drops the image with the reference.
- Bringing a page back into survey means superseding this ADR.
