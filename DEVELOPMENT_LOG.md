# Development log

## December 17, 2026 · P0

- Initialized an empty Git repository on `main`. Added the Python health endpoint, React status page, cross-platform launcher, DynamoDB Local Compose service, CI matrix, smoke tests, and P0–P16 planning documents.
- Located Python 3.11.9 outside the launcher registry. The default Python was 3.12.10. Verified with Python 3.11.9, Node.js 26.15.0, npm 11.6.2, and Docker Compose 5.8.1 on Windows.
- Direct PyPI and npm registry requests failed. Setup succeeded with a wheelhouse from the local pip cache and `npm ci` from the local npm cache. Reused a matching resolution of public npm packages for the lockfile and verified a clean offline install. The Linux x64 native entries for Rolldown, Tailwind Oxide, and Lightning CSS are present in the lockfile.
- Fixed an offline wheel filename for Colorama and a Ruff line-length failure. Reran `scripts/dev.py check` successfully. Pytest ran one passing test, Vitest ran one passing test, the TypeScript/Vite build completed, Ruff passed, and `pip check` reported no broken requirements.
- Started both local processes for an HTTP check. The Vite landing page loaded and its proxied API health request returned the expected JSON with HTTP 200.
- Compose config validated successfully. Starting DynamoDB Local failed because the Docker engine pipe was absent. No loopback listener was present on port 8000, and the probe reported AWS CLI v2 missing. The standalone download was also unreachable, and the Java on PATH was version 8. DynamoDB Local runtime verification remains pending.
- Hosted CI and Linux execution were unverified. P0 stopped here with [P1–P16](docs/ROADMAP.md) pending.

## December 17, 2026 · P1

- Read the P0 project records and reviewed 31 P0 files for common secret signatures, binary or generated files, and unexpected package registries. The review found none. Verified that Git ignores local dependency caches, build output, and `.env`.
- Inspected the Git configuration and hook directory. There was no configured hook path and the directory contained only inactive sample hooks. The Docker Desktop status command emitted a logging-hook permission error and could not report a running engine. The requested Git hook failure could not be reproduced.
- Reran P0 before editing. Pytest 1/1, Vitest 1/1, production build, Ruff, and pip check passed. The P0 staging command failed with permission denied creating `.git/index.lock`. The workspace protects `.git`, which also blocks the requested P1 commit. Both phases remain in the working tree, and hook configuration was left intact.
- Added versioned Pydantic domain snapshots, quantity and capacity checks, lifecycle commands, reservation stock accounting, and six event contracts. The [domain reference](docs/DOMAIN.md) records transition graphs, units, version scope, and event behavior.
- Ran the full Windows regression after implementation. Pytest 72/72, Vitest 1/1, TypeScript and Vite production build, Ruff, and pip check passed. Ruff formatting passed for the eight new Python files.
- Used installed Python 3.11.9 and Node.js 26.15.0. Node.js 24 was unavailable through the accessible installations and cache. The Node.js download host was unreachable and the installed `fnm` executable failed to run.
- Compose configuration passed. DynamoDB Local runtime remained unavailable because the Docker engine pipe was missing and AWS CLI v2 was absent. Linux and hosted CI remain unverified. P2 has not started.

## December 17, 2026 · P2

- Added ten seeded synthetic presets using P1 models, UTC demand deadlines and future events, configurable resources and scarcity, and offline Haversine travel matrices with explicitly estimated durations.
- Added versioned JSON import and export, a generate/validate CLI, and the [seed-42 demo and dataset guide](docs/DATASETS.md). Added validation for references, timeline, matrix consistency, and named preset conditions.
- Verified the demo regenerates byte for byte and that the CLI rejects malformed JSON datasets. Generated 50 preset and seed combinations during a supplemental smoke run.
- Ran the full regression on Windows with Python 3.11.9 and Node.js 26.15.0. Pytest 111/111, Vitest 1/1, Ruff, pip check, and the TypeScript/Vite build passed.
- Observed local commit `959bfe3` appear during P2 with P0, P1, and initial P2 files. An unrelated untracked root file also appeared and was preserved. The session's read-only Git metadata prevented a P2 commit attempt. No remotes are configured.
- DynamoDB Local connectivity, Linux execution, and hosted CI remain unverified. P3 has not started.
