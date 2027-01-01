"""The wire contract UIs generate their types from: committed schema, request bodies, SSE events."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from argus_survey import models

SCHEMA = Path(__file__).resolve().parents[1] / "schema" / "survey-wire.schema.json"


def test_committed_schema_is_current() -> None:
    pytest.importorskip("argus_cortex")
    assert SCHEMA.read_text(encoding="utf-8") == models.wire_schema_text(), (
        "schema/survey-wire.schema.json is stale: run `argus-survey schema` and commit it"
    )


def test_schema_names_every_wire_model() -> None:
    pytest.importorskip("argus_cortex")
    defs = json.loads(models.wire_schema_text())["$defs"]
    for model in models.WIRE_MODELS:
        assert model.__name__ in defs


def test_volume_body_takes_a_file_or_a_drawn_polygon() -> None:
    ring = [[115.9, -31.9], [115.901, -31.9], [115.901, -31.901], [115.9, -31.9]]
    body = models.VolumeBody(polygon_geojson={"type": "Polygon", "coordinates": [ring]}, name="pile A")
    assert body.polygon is None and body.name == "pile A"
    assert models.VolumeBody(polygon="pile.geojson").polygon_geojson is None
    with pytest.raises(ValidationError):
        models.VolumeBody(polygon="p.geojson", bogus=1)  # type: ignore[call-arg]


def test_event_payloads_round_trip() -> None:
    assert models.StepEvent(step="qa", state="start").model_dump(exclude_none=True) == {"step": "qa", "state": "start"}
    cmd = models.CommandEvent(index=3, step="ingest", tool="pdal", seconds=1.25, returncode=0)
    assert models.CommandEvent.model_validate(cmd.model_dump()) == cmd
    assert models.ErrorEvent(message="no").model_dump(exclude_none=True) == {"message": "no"}


def test_zone_areas_and_volumes_are_never_negative_on_the_wire() -> None:
    """`ZoneVolume` says so in words; the model and the schema clients validate with must hold it too."""
    pytest.importorskip("argus_cortex")
    zone = {"name": "a", "area_m2": 4.0, "above_m3": 0.0, "below_m3": 3.0, "net_m3": -3.0}
    zone |= {"area_above_m2": 0.0, "area_below_m2": 4.0, "void_percent": 0.0, "base": "plane"}
    ground = {"ground_area_m2": 4.0, "ground_above_m3": 0.0, "ground_below_m3": 3.0, "ground_net_m3": -3.0}
    assert models.ZoneVolume(**zone, **ground).net_m3 == -3.0  # the net volumes are signed
    props = json.loads(models.wire_schema_text())["$defs"]["ZoneVolume"]["properties"]
    unsigned = {k for k in zone | ground if k.endswith(("_m2", "_m3")) and "net" not in k}
    assert len(unsigned) == 8
    for name in unsigned:
        with pytest.raises(ValidationError):
            models.ZoneVolume(**{**zone, **ground, name: -0.001})
        kinds = props[name].get("anyOf", [props[name]])
        assert next(k for k in kinds if k["type"] == "number")["minimum"] == 0, name
    assert "minimum" not in props["net_m3"]


def test_the_gap_percentage_names_its_denominator() -> None:
    """Two coverage measures are in qa.json; a client reading the schema must see which one the percentage uses."""
    defs = json.loads(SCHEMA.read_text(encoding="utf-8"))["$defs"]
    percent = defs["GapStats"]["properties"]["percent_of_coverage"]["description"]
    assert "density.covered_cells" in percent and "Not area_m2 / coverage_area_m2" in percent
    assert "density.covered_cells" in defs["QaReport"]["properties"]["coverage_area_m2"]["description"]
    assert "coverage_area_m2" in defs["DensityStats"]["properties"]["covered_cells"]["description"]
