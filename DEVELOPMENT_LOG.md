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

## December 17, 2026 · P3

- Moved the allocation milestone to P3 per the requested phase scope. Implemented the four CP-SAT objectives, proof-aware stage stops, independent validation, deterministic explanations, baseline scoring, and the JSON CLI.
- OR-Tools 9.12.4544 was absent from the Python environments and cached wheels. The pinned installation failed and direct access to the package hosts was unavailable. Added an optional pinned installation and enabled it in the CI matrix. Local native tests for solver optimality, timeouts and scale were skipped.
- Ran the tiny exhaustive oracle over 170 feasible allocations. The reference objective tuple was weighted unmet 16, fairness 5,000, allocation distance cost 13, and rank cost 16.
- Ran six seed-42 comparisons. All eighteen FIFO, nearest-first and urgency-first plans passed validation. Each comparison explicitly reported the missing solver. The [allocation report](docs/OPTIMIZATION.md) records measured values, timings, and reproduction commands. The small CP-SAT timing target has no local measurement.
- Windows regression with Python 3.11.9 and Node.js 26.15.0 passed with 128 Pytest passes, 9 dependency skips, 1 Vitest pass, Ruff, pip check, and the TypeScript/Vite production build. No P4 work, pushes, or deployments occurred.

## December 17, 2026 · P3 native verification

- The root virtual environment now has OR-Tools 9.15.6755. Ran all 137 tests in 9.62 seconds with zero skips using a fresh project-local `--basetemp` under the ignored `test-results/` directory. No permission changes were needed. Ruff, pip check, Vitest, and the frontend production build passed.
- The native solver matched the exhaustive tiny-instance reference tuple `(16, 5000, 13, 16)`. Verified timeout behavior before and after obtaining a solver incumbent.
- Independently validated 28 exported CP-SAT and baseline plans in seven seed-42 comparisons. Small proved all four objectives in 0.686 seconds, with 1.427 seconds end to end for the comparison CLI. Medium proved all four in 1.063 seconds. Large retained its validated first-stage result at the 3-second budget and proved all four objectives in 20.240 seconds with a 30-second budget.
- The [allocation report](docs/OPTIMIZATION.md) records objectives, statuses, runtimes, and artifact locations. Native verification used the installed version because the pinned 9.12.4544 wheel was unavailable. The pin and allocator code were left unchanged.
