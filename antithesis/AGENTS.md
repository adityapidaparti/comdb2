This directory contains files relevant to running tests in Antithesis.

Use the `antithesis-setup` skill to scaffold and manage this directory. Use the `antithesis-research` skill to analyze the system and build a property catalog. Use the `antithesis-workload` skill to implement assertions and test commands. Use the `antithesis-launch` skill to build, validate, and submit Antithesis runs — do not run `snouty run` directly.

**snouty run**
Use `snouty run --webhook basic_test --config antithesis/config` to start an Antithesis run. Always run `compose build` first to ensure images are up to date.

Do **not** submit runs via `snouty api webhook` with `--antithesis.config_image` / `--antithesis.images` pinned to specific digests harvested from prior runs. Honey-whale's registry garbage-collects old config-image digests and the run will die at ~2m with "Cannot find image: 'snouty-config' digest ...". Always go through `snouty run --config` so a fresh config image is built and pushed for each submission.

**snouty validate**
Use this command to quickly validate changes to the Antithesis scaffolding. See `snouty validate --help` for details. The default timeout is too short for the 5-node comdb2 compose — `compose up --detach` alone takes ~90s — so pass `--timeout 300`. A successful run prints `Setup-complete event detected`, lists the discovered scripts (`Found N first, N driver, N anytime, N eventually, N finally`), runs each one, and ends with `Setup validation successful.`

**Antithesis duration vs wall clock**
`--duration N` is fault-injection minutes, not wall clock. Total wall ≈ duration + ~4h for queue/setup + Phase C report-gen. Snouty's `Expect a report email from Antithesis around …` line at submission time is the accurate estimate to quote. A 12h run finishes ~16h after `snouty run` returns.

**"IncompleteTimed out" terminal status**
For a run that hits its full duration cap and completes Phase C, the dashboard shows status `IncompleteTimed out` with elapsed ≈ duration + setup overhead. This is the **normal** terminal status — the report and `hasTriageResults: true` are present. The same label with elapsed `<5m` is a real setup failure (image not found, compose-up wedged, etc.) — distinguish by elapsed time, not by the status string.

**setup-complete.sh**
Inject this script into a Dockerfile to notify Antithesis that setup is complete. This script should only run once the system under test is ready for testing. Antithesis will not run any test commands until it receives this event.

**config**
This directory contains the `docker-compose.yaml` file used to bring up this system within the Antithesis environment, along with any closely related config files. Snouty will push tagged images, consume this config directory, and launch the run.

**scratchbook**
This directory is the Antithesis scratchbook for the codebase. It contains documents such as system analysis, property catalogs, topology plans, per-property evidence files (in `scratchbook/properties/`), property relationship maps, and other persistent integration notes. Keep it up to date as Antithesis-related decisions change.

**test**
This directory contains test templates. A test template is a directory containing test command executable files. Each test command must have a valid prefix: `parallel_driver_, singleton_driver_, serial_driver_, first_, eventually_, finally_, anytime_`. Prefixes constrain when and how commands are composed in a single timeline. Files or subdirectories prefixed with `helper_` are ignored by Antithesis and can be used for helper scripts kept alongside the commands.

**Triage / run status — there is no programmatic API path**
`snouty api` v0.3.6 only exposes `webhook`; there is no `snouty api runs`, `snouty api status`, or similar. Do **not** burn time poking at REST endpoints under `https://<tenant>.antithesis.com/api/...` or trying to use the `~/.antithesis-username` / `~/.antithesis-password` credentials as Basic auth against ad-hoc paths — those endpoints are not part of the supported surface and probing them is noise.

The only supported way to read run status / triage reports from an agent is the web UI at `https://<tenant>.antithesis.com/runs`, driven by `agent-browser` with the `__Host-antithesis_sso_session` SSO cookie. That cookie expires (~8h TTL was observed). When it expires the session redirects to Google sign-in and the agent cannot refresh it from inside the VM. **Ask the user for a fresh cookie** — paste the `v2.public....` token from a logged-in browser session. Do not fall back to scraping unsupported endpoints or to inventing APIs.
