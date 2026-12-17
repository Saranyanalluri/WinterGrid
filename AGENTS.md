# WinterGrid contributor instructions

- Use [STATE](docs/STATE.md) for current progress and [ROADMAP](docs/ROADMAP.md) for phase boundaries. Stop at the authorized phase boundary.
- Keep one Python backend and one React frontend. Use Python 3.11 and the pinned dependencies. Keep Windows and Linux commands equivalent through `scripts/dev.py`.
- Keep local development independent of cloud credentials, paid services, and LLMs. Keep secrets, local overrides, generated artifacts, and sensitive operational data out of Git.
- Label synthetic data explicitly. Track provenance, retrieval time, and applicable attribution for real data. Record measured results with their commands and environment.
- Run the relevant checks in [TESTING](docs/TESTING.md). Update [STATE](docs/STATE.md) and [DEVELOPMENT_LOG](DEVELOPMENT_LOG.md) with results and blockers. Record architectural choices in [DECISIONS](docs/DECISIONS.md).
- Deployment and remote pushes require separate authorization.
