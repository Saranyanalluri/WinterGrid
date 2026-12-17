# Testing

Run `py -3.11 scripts/dev.py check` on Windows or `python3.11 scripts/dev.py check` on Linux after setup.

| Check | Coverage |
| --- | --- |
| Ruff | Python source and dev scripts |
| pip check | Compatibility of the installed Python dependency graph |
| Pytest | A real loopback HTTP request to `/api/health`, checking status, content type, and JSON |
| Vitest | React markup renders the landing heading and initial accessible status |
| Production build | TypeScript checking and Vite/Tailwind asset generation |
| Compose config | Static Compose configuration validation on Linux CI |
| DynamoDB Local probe | Optional signed `ListTables` request, followed locally using the README commands |

CI defines a Windows/Linux matrix. Automated browser workflows, integration tests for reservations and event replay, and benchmark comparison tests are scheduled in the [roadmap](ROADMAP.md). Run later benchmark comparisons using unchanged inputs and constraints for baseline and optimizer, and record seeds, commands, dependency versions, and observed outputs.
