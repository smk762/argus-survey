# INVARIANTS.md — argus-survey

Each row is a rule and the check that enforces it. [CLAUDE.md](CLAUDE.md) keeps only what no check catches. Tests
marked `tools` run only in the image (`make test-docker`, CI `image-test`), and
`test_rules::test_must_never_table_names_real_tests` fails when a test cited here no longer exists.

| Never | Enforced by |
|---|---|
| A height step (surfaces, contours, volume, cutfill, change, accuracy, profile) without a vertical datum, or an assumed datum that isn't recorded and shown red | `test_jobs::test_height_steps_refuse_without_vertical`, `test_report::test_assumed_vertical_gets_a_red_banner` |
| PROJ picking the transformation at run time: `filters.reprojection`, or a ballpark operation when a grid is missing | `test_crs_operations::test_select_refuses_when_only_grid_operations_lack_grids`, `::test_parse_optional_grid_marker_is_treated_as_required`, `test_rules::test_no_banned_pdal_stages`; for any projinfo output, `test_properties::test_projinfo_output_parses_without_raising`, `::test_projinfo_operations_come_back_as_printed` |
| A grid fetched mid-job (`PROJ_NETWORK` on for a child process) | `test_tools::test_run_forces_proj_network_off` |
| A PDAL run that exits 0 after points failed to reproject, accepted as success | `test_tools::test_fatal_stderr_turns_exit_zero_into_failure` (ingest passes `TRANSFORM_FATAL`) |
| An external command not in `job.json` (failed, missing or timed-out ones included), or run outside `tools.run` | `test_tools::test_run_failure_is_recorded_and_raised_with_stderr_tail`, `::test_run_missing_tool_is_recorded`, `::test_run_timeout_is_recorded_with_stderr`; ruff `TID251` bans `subprocess`, `os.system`, `os.popen` and asyncio subprocesses outside `tools.py` |
| The host's data or jobs root in an API response (`GET /jobs/{id}`, SSE frames): they read `$SURVEY_DATA_DIR` / `$SURVEY_JOBS_DIR`, while `job.json` on disk stays exact | `test_server::test_the_api_names_files_under_the_roots_not_the_hosts_layout`; for any text, `test_properties::test_no_redacted_string_names_a_root_and_redacting_twice_changes_nothing`, `::test_a_path_is_named_under_its_root_and_a_longer_sibling_is_left_alone` |
| A route that takes a filesystem path, an input outside `SURVEY_DATA_DIR`, or a job id outside `^[A-Za-z0-9][A-Za-z0-9._-]*$` | `test_server::test_path_fence`, `::test_ids_and_steps_validated`, `test_config::test_resolve_under_root_refuses_escape`, `::test_resolve_under_root_refuses_symlink_out`, `test_jobs::test_unsafe_ids`; on generated trees of links, `test_properties::test_a_resolved_path_is_the_root_or_under_it`, `::test_any_text_resolves_under_the_root_or_is_refused` |
| A CRS definition a tool would read as an option, a file or a URL (`@path`, a path, a URL, `+init=path:key`, or a `nadgrids`/`geoidgrids`/`grids`/`xy_grids`/`z_grids`/`file`/`model` value, WKT `PARAMETERFILE` or PROJJSON parameter file that isn't a bare grid name) | `test_crs_records::test_option_or_file_definitions_are_refused`, `::test_real_definitions_pass_the_check`; for generated definitions, `test_properties::test_a_definition_is_returned_stripped_or_refused`, `::test_a_proj_string_never_names_a_grid_by_path`, `::test_init_only_names_an_authority_code`, `::test_projjson_never_names_a_grid_by_path`, `::test_wkt_never_names_a_grid_by_path` |
| A POST accepted without `SURVEY_ALLOW_PROCESS` | `test_server::test_process_routes_403_when_read_only` |
| A GET that changes `job.json` (map views are cached in `<job>/.web/`, never recorded) | `test_server::test_reads_never_change_the_sidecar` |
| A `job.json` that can't be opened again (NaN, infinity or undecodable text in the record) replacing one that can | `test_properties::test_a_saved_sidecar_loads_back_the_same`, `::test_a_sidecar_that_would_not_load_never_replaces_one_that_does`, `test_ingest::test_ingest_ellipsoidal_to_mga_ahd_matches_original` (`tools`) |
| Two steps running on one job at once | `test_server::test_one_step_per_job_at_a_time` (409) |
| A request that reads `job.json` before it holds the job (it would save a stale copy over a step that finished meanwhile) | `test_server::test_a_request_takes_the_job_before_it_reads_the_sidecar`, `::test_a_job_is_freed_when_it_cannot_be_opened` |
| A file named by `job.json` outside the job dir served, hashed or unlinked as a product (`..`, an absolute path, a symlink out) | `test_jobs::test_a_job_names_only_files_under_its_own_dir`, `::test_a_product_path_from_the_sidecar_cannot_leave_the_job`, `test_server::test_a_product_named_outside_the_job_is_not_served` |
| A request for a ground method `job.json` could not record (anything but `smrf` or `csf`) | `test_server::test_an_unknown_ground_method_is_refused_as_a_request` |
| An input written to | `compose.yaml` mounts `/data/in` `read_only: true`; `test_server::test_run_over_sse_then_read_products` (`tools`: a full run leaves the input's bytes and mtime unchanged) |
| Tiles merged when their parts don't add up to the source's point count | `test_tiling_units::test_parts_that_miss_points_are_refused_before_the_merge`, `::test_cores_partition_the_padded_extent` |
| A raster grid that misses its bounds or sits off the multiples of its resolution, so two epochs don't share cells | `test_properties::test_a_snapped_grid_holds_its_bounds_on_multiples_of_the_resolution`, `::test_two_epochs_snapped_at_one_resolution_share_cells`, `::test_snap_grids_or_refuses` |
| Voids silently counted as zero volume | `test_volumes_analytic::test_voids_refused_unless_allowed` (`tools`) |
| An accuracy statement with a 95 % figure (ASPRS ed. 2 is RMSE only) | `test_report::test_report_covers_every_step_and_product` (`tools`) |
| An accuracy statement that contradicts the RMSE it prints, or a blunder list that changes with the order or the units of the residuals | `test_properties::test_the_class_test_agrees_with_the_figure_in_the_statement`, `::test_a_class_met_stays_met_for_a_smaller_error_or_a_wider_class`, `::test_blunders_ignore_order_and_units` |
| A profile whose axis bounds stop the SVG being drawn | `test_properties::test_ticks_are_ordered_and_few_for_any_bounds`, `::test_ticks_cover_a_drawable_range` |
| JavaScript in `report.html` | `test_report::test_report_is_self_contained` (`tools`) |
| PDAL, GDAL, rasterio, laspy, pyproj or fiona as Python packages | `test_rules::test_no_python_gis_bindings_in_the_lock`, `::test_no_pip_install_of_gis_bindings_in_the_image` |
| `writers.copc` (it buffers the whole cloud; untwine builds the COPC) | `test_rules::test_no_banned_pdal_stages` |
| A workflow (`.yml` or `.yaml`) whose top-level token can write (`write-all`, `read-all`, any `: write` scope) or is the repository default; a release re-run that fails on files already on PyPI | `test_rules::test_workflows_declare_least_privilege_permissions`, `::test_a_rerun_release_can_get_past_pypi` |
| A GitHub Action or reusable workflow referenced by tag or branch, not a commit SHA, or a dependabot ecosystem without a 7-day cooldown | `test_rules::test_workflow_actions_are_pinned_to_commit_shas`, `::test_dependabot_waits_a_week_for_new_releases` |
| An HTML page served by the service (its UI is argus-sightline: ADR-0001); the only HTML it returns is a sandboxed product or FastAPI's `/docs` | `test_rules::test_the_service_serves_no_pages`, `test_server::test_the_viewer_is_retired_for_sightline` |
| An HTML or SVG product served without a CSP sandbox (it opens inline from the API's origin) | `test_server::test_inline_products_are_sandboxed` |
| A binary file committed under `tests/` | `test_rules::test_no_binary_files_under_tests` |
| Private IPs, home or server paths, or non-noreply emails in `README.md` or `docs/` | CI `docs-check` (argus-ci `docs-check.yml`, hygiene job) |
| A stale `docs/cli.md`, or a lost heading that argus-sightline links to | `test_docs::test_cli_reference_is_current`, `::test_linked_headings_exist`; CI `docs-check` |
| A stale `schema/survey-wire.schema.json` | `test_wire::test_committed_schema_is_current` |
| A tracked file left out of the Docker build context, or an image that doesn't report its tag | `test_dockerignore::test_build_context_keeps_every_tracked_file`, `::test_git_reads_dockerignore_the_same_way`, `::test_matcher_follows_docker_rules`; `release.yml` "The built image reports the tag at /health" |
| An image whose runtime stage runs as root (no non-root last `USER`) | `test_rules::test_the_image_does_not_run_as_root`, `::test_the_user_guard_reads_stages` |
| A file the image build downloads (micromamba, datum grids) used before its pinned hash is checked | `test_dockerfile_pins::test_micromamba_is_checked_before_it_is_unpacked`, `::test_the_lock_script_uses_the_same_pinned_micromamba`; the grids by `sha256sum -c env/proj-grids.sha256` |
| A package pinned in the conda lock when `env/lock.sh` had no hash from outside the archive to check it against (the channel's sha256 on a fresh resolve, the old lock's on `--rehash`) | `test_dockerfile_pins::test_the_lock_script_pins_no_archive_it_could_not_check` |
| A release tag without its `## [X.Y.Z]` CHANGELOG section | `release.yml` build job, before anything publishes |
| A release built or published from a tag on neither `dev` nor `main` | `test_release_workflow::test_only_a_commit_on_dev_or_main_is_released`, `::test_every_release_job_waits_for_the_build` |
| An open PR retargeted to `main` without the branch rules being checked again | `test_release_workflow::test_the_branch_rules_run_again_when_a_pr_is_retargeted` |
| A CHANGELOG version with a category heading twice | `test_changelog::test_each_version_lists_its_categories_once_each` |
| Work on `main` that `dev` lacks, or a PR into `main` other than the release PR from `dev` | CI `branches` job |
| A commit on `main` whose tree `dev` never had, under a tip that matches `dev` (the check walks every commit `main` has and `dev` lacks) | `scripts/check-main-on-dev.sh`; `test_ci_workflows::test_a_commit_dev_lacks_under_a_tip_that_matches_dev_is_refused`, `::test_the_branches_job_checks_every_commit_main_has` |
| A `dist` artifact built from a `main` commit that fails the `branches` check | `test_ci_workflows::test_no_dist_artifact_from_a_main_commit_that_fails_the_branches_check` |
| A release image pushed to GHCR (its version tag, or `:latest`) before it answered `/health` with the tag's version | `test_ci_workflows::test_the_image_is_pushed_only_after_it_reports_its_version`, `::test_the_push_guard_reads_the_order_of_steps` |
| A PR into `main` from a fork's own branch named `dev` passing as the release PR | `test_ci_branches::test_release_pr_gate_requires_this_repos_dev` |
