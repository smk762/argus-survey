"""Ground classification: outlier flagging then SMRF (default) or CSF, per buffered tile.

Every point is kept — classification changes, nothing is dropped (SPEC §6.3).
By default existing classes are reset to 1 (unclassified) first, so the result
doesn't mix a vendor's ground with ours; ``keep_classes=True`` skips that.
Statistical outliers become class 7 (low point / noise) and are ignored by the
ground filter. Photogrammetry clouds carry ``ReturnNumber = 0``, which LAS 1.4
doesn't allow and which SMRF's return filter would reject wholesale, so their
returns are normalised to 1-of-1 (recorded).

The ground density reported here bounds the DTM resolution: a cell with fewer
than ~1 ground point on average is interpolated, not measured.
"""

from __future__ import annotations

import math
import os
from typing import Any, Literal

import structlog

from argus_survey import tiling
from argus_survey.ingest import parse_stats
from argus_survey.jobs import Job
from argus_survey.models import Bounds3D, GroundReport, SurveyError
from argus_survey.qa import OUTLIER_PARAMS
from argus_survey.tools import pdal_pipeline

log = structlog.get_logger(__name__)

STEP = "ground"
CLASSIFIED_NAME = "ground.copc.laz"

SMRF_DEFAULTS: dict[str, Any] = {"slope": 0.15, "window": 18.0, "threshold": 0.5, "scalar": 1.25, "cell": 1.0}
CSF_DEFAULTS: dict[str, Any] = {
    "resolution": 1.0,
    "threshold": 0.5,
    "rigidness": 3,
    "smooth": True,
    "step": 0.65,
    "iterations": 500,
}

# Named parameter sets, layered over the method defaults (explicit parameters still win).
# "stockpile": SMRF's default slope (0.15 ≈ 8.5°) cuts the crest off a pile — 8 % of a 1:2 cone, 30 % of a
# 39° one in the synthetic scene. Slope 1.0 (45°) clears the angle of repose of loose material (≈ 30–40°)
# yet still rejects vertical walls and canopy. CSF's cloth drapes over a pile whatever its rigidness (it
# kept ~20 % of the same cone), so there is no CSF stockpile preset.
PRESETS: dict[str, dict[str, dict[str, Any]]] = {
    "stockpile": {"smrf": {"slope": 1.0}},
}


def filter_params(method: str, params: dict[str, Any] | None = None, preset: str | None = None) -> dict[str, Any]:
    """The ground filter's parameters: method defaults, then *preset*, then explicit *params*; refuses bad input.

    Cheap and job-free, so ``run`` can check its arguments before an expensive ingest.
    """
    if method not in ("smrf", "csf"):
        raise SurveyError(f"unknown ground method {method!r}; choose smrf or csf")
    defaults = SMRF_DEFAULTS if method == "smrf" else CSF_DEFAULTS
    unknown = set(params or {}) - set(defaults)
    if unknown:
        raise SurveyError(f"unknown {method} parameter(s): {', '.join(sorted(unknown))}")
    base = dict(defaults)
    if preset is not None:
        if preset not in PRESETS:
            raise SurveyError(f"unknown ground preset {preset!r}; choose from {', '.join(sorted(PRESETS))}")
        if method not in PRESETS[preset]:
            raise SurveyError(f"preset {preset!r} is for {', '.join(PRESETS[preset])} only, not {method}")
        base.update(PRESETS[preset][method])
    return {**base, **{k: v for k, v in (params or {}).items() if v is not None}}


def ground(
    job: Job,
    *,
    method: Literal["smrf", "csf"] = "smrf",
    params: dict[str, Any] | None = None,
    preset: str | None = None,
    keep_classes: bool = False,
    workers: int | None = None,
) -> GroundReport:
    job.require_crs(STEP, height=False)
    copc = job.product_path("copc", needed_by=STEP)
    ingest = job.sidecar.ingest
    assert ingest is not None
    chosen = filter_params(method, params, preset)

    rn = next((s for s in ingest.stats if s.name == "ReturnNumber"), None)
    normalise = rn is not None and rn.maximum == 0
    bounds = Bounds3D(**job.sidecar.products["copc"].meta["bounds"])
    total = ingest.output_count
    # the filter must see a full window of terrain past the tile edge
    buffer = max(25.0, 1.5 * float(chosen.get("window", chosen.get("resolution", 1.0) * 20)))
    plan = tiling.plan(bounds, total, buffer=buffer)

    def middle(_tile: tiling.Tile) -> list[dict[str, Any]]:
        stages: list[dict[str, Any]] = []
        assign: list[str] = []
        if not keep_classes:
            assign.append("Classification = 1")
        if normalise:
            assign += ["ReturnNumber = 1", "NumberOfReturns = 1"]
        if assign:
            stages.append({"type": "filters.assign", "value": assign})
        stages.append({"type": "filters.outlier", **OUTLIER_PARAMS})
        if method == "smrf":
            stages.append({"type": "filters.smrf", "ignore": "Classification[7:7]", "returns": "last,only", **chosen})
        else:
            stages.append({"type": "filters.csf", "ignore": "Classification[7:7]", **chosen})
        return stages

    with job.step(STEP):
        final = job.path(CLASSIFIED_NAME)
        # Classify into a hidden sibling and replace the real file only after the checks below pass, so a
        # failed re-run leaves the earlier cloud in place, still matching its sidecar records.
        out = final.with_name(f".pending-{CLASSIFIED_NAME}")
        try:
            tiling.run_tiles(job, copc, plan, middle, step=STEP, out=out, expected_count=total, workers=workers)
            meta = pdal_pipeline(
                [
                    {"type": "readers.copc", "filename": str(out)},
                    {"type": "filters.stats", "dimensions": "Classification", "count": "Classification"},
                ],
                step=STEP,
                sink=job.sink,
                stream=True,
            )
            cls = next((s for s in parse_stats(meta) if s.name == "Classification"), None)
            counts = cls.counts if cls else {}
            n_ground = counts.get("2", 0)
            n_noise = counts.get("7", 0)
            if n_ground == 0:
                raise SurveyError(f"{method} found no ground points — check the parameters (and the data's units)")
            area = job.sidecar.qa.coverage_area_m2 if job.sidecar.qa else bounds.area
            if not area > 0:
                raise SurveyError(f"{STEP}: the points cover no area, so they have no ground density or spacing")
            g_density = n_ground / area
            report = GroundReport(
                method=method,
                preset=preset,
                params=chosen,
                outlier_params=OUTLIER_PARAMS,
                points=total,
                ground_points=n_ground,
                ground_percent=round(100.0 * n_ground / total, 3),
                noise_points=n_noise,
                ground_density=round(g_density, 3),
                ground_spacing=round(1.0 / math.sqrt(g_density), 3),
                reset_classes=not keep_classes,
                normalised_returns=normalise,
                tiles=len(plan.tiles),
                tile_size=round(plan.size, 3),
                tile_buffer=buffer,
            )
            os.replace(out, final)
        finally:
            out.unlink(missing_ok=True)
        job.sidecar.ground = report
        job.add_product(
            "classified", CLASSIFIED_NAME, step=STEP, description=f"Point cloud classified by {method.upper()} (COPC)"
        )
        if normalise:
            job.warn("Photogrammetry cloud: ReturnNumber/NumberOfReturns were 0 and are written as 1-of-1")
        if not job.sidecar.qa:
            job.warn("Ground density uses the bounding-box area because QA has not run; run `qa` for coverage area")
    return report
