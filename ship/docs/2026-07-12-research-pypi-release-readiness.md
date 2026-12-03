<!-- wayfinder asset: resolves ticket #6 (PyPI release readiness) on map #2 (Future roadmap spec) - resolved 2026-07-12 -->

# Research: PyPI release readiness (`uvx pitwall`)

## Question
What stands between Pitwall and a PyPI release so a plain `uvx` invocation works?

## Findings

### (a) Name availability — `pitwall` is TAKEN
- https://pypi.org/project/pitwall/ exists: "Pitwall — the agentic AI companion to MultiViewer, the best app to watch motorsports". It shows v0.2.2 (released 2025-10-19), author Rob Spectre, MIT, alpha status. The index at https://pypi.org/simple/pitwall/ confirms it (10 dist files, 0.1.0–0.2.2). It is **actively maintained and also motorsport-themed**. A squat/transfer request has no realistic chance, and the confusion risk is real.
- Alternatives verified free (HTTP 404 on the simple index, meaning unregistered):
  - `pitwall-f1` — https://pypi.org/simple/pitwall-f1/ → 404
  - `pitwall-tui` — https://pypi.org/simple/pitwall-tui/ → 404
- **uvx gotcha:** `uvx <name>` runs the console script that matches the *package* name. With package `pitwall-f1` and only the existing script `pitwall = "pitwall.cli:main"` (pyproject.toml:12), users would need `uvx --from pitwall-f1 pitwall`. Fix: add a second entry `pitwall-f1 = "pitwall.cli:main"`. Then plain `uvx pitwall-f1` works. Keep `pitwall` too. After `pip/uv tool install`, the short command still works.

### (b) Packaging metadata gaps (pyproject.toml, read this session)
Present: name, version 0.3.0, description, requires-python >=3.13, dependencies (textual, httpx), hatchling build backend, wheel packages config, one console script.
Missing (all standard for PyPI):
- `readme = "README.md"`. The file README.md exists. Note that its header uses `<img src="www/assets/logo.svg">` (repo-relative). This renders broken on PyPI. Switch to an absolute raw.githubusercontent URL, or drop the logo for the PyPI long description.
- `license = "MIT"` + `license-files = ["LICENSE"]` (LICENSE file exists, MIT, verified).
- `authors` / `maintainers`.
- `classifiers` — suggest: `Development Status :: 4 - Beta`, `Environment :: Console`, `Programming Language :: Python :: 3.13`, `Topic :: Terminals`, `Topic :: Games/Entertainment`, `Intended Audience :: End Users/Desktop`.
- `keywords` (f1, formula1, tui, textual, live-timing).
- `[project.urls]` — Homepage (https://elessar617.github.io/Pitwall/), Repository, Changelog.
- `requires-python = ">=3.13"` is unusually strict for a distributed tool. It is fine for uvx (uv fetches 3.13 automatically). But it is worth stating deliberately in docs.

### (c) Publish workflow
`.github/workflows/ci.yml` (read this session) already runs `uv build` as a smoke step but has no publish job. Two viable options, both supporting **trusted publishing** (OIDC, no long-lived token):

| Option | How | Fit |
|---|---|---|
| `uv publish` (recommended) | New `release.yml` on tag `v*`: `uv build` + `uv publish`, `permissions: id-token: write`, GitHub environment `pypi`. uv auto-detects the Actions OIDC environment. It exchanges the token with PyPI ([uv packaging guide](https://docs.astral.sh/uv/guides/package/): "For publishing to PyPI from GitHub Actions or another Trusted Publisher, you don't need to set any credentials"). | Zero new tooling. uv is already the toolchain of the repo, and CI already exercises `uv build`. Astral ships a reference repo (astral-sh/trusted-publishing-examples). |
| `pypa/gh-action-pypi-publish` | Same trigger. Build with `uv build`, upload with the PyPA action. | Proven in use and PyPA-official. But it adds a second publishing tool alongside uv for no gain here. |

Recommended shape: use a separate `release.yml` (not a job in ci.yml). Trigger it on a published GitHub Release or a `v*` tag. Run the full test gate first. Then run the build and `uv publish` inside `environment: pypi`. Also run the install smoke from the uv guide: `uv run --with pitwall-f1 --no-project -- python -c "import pitwall"`.

### (d) Version / support policy for a 0.x TUI
- Stay on 0.x SemVer: 0.MINOR may break (keybindings, cache schema, CLI flags). 0.x.PATCH is fixes only. Current 0.3.0 already fits. Drive version bumps via `uv version`.
- Declare in README/docs: only the latest 0.x release is supported. Python floor 3.13. No API stability promises until 1.0. It is an app, not a library, so the console script *is* the interface.
- Classifier `Development Status :: 4 - Beta` matches this posture.

## Release checklist
Agent-doable:
1. Decide and set `name = "pitwall-f1"`. Add the `pitwall-f1` console script alongside `pitwall`.
2. Add readme/license/authors/classifiers/keywords/urls to `[project]`. Fix the README logo URL for PyPI rendering.
3. Add `release.yml` (tag-triggered, gates → `uv build` → `uv publish`, `id-token: write`, `environment: pypi`).
4. Document version/support policy (ship/ or docs site).
5. Dry-run against TestPyPI if desired (separate trusted publisher registration there).

**Human-only steps:**
- Create/secure a PyPI account (2FA mandatory).
- Register a **pending trusted publisher** on PyPI for `pitwall-f1`. In the registration, give the repo `Elessar617/Pitwall`, the workflow `release.yml`, and the environment `pypi` (per https://docs.pypi.org/trusted-publishers/adding-a-publisher/, linked from the uv guide). This reserves the name at first publish. No token ever exists.
- Create the `pypi` GitHub environment (optionally with required reviewers).
- Push the release tag / publish the GitHub Release.

## Recommendation
Publish as **`pitwall-f1`** (over `pitwall-tui`). This name says *what* the app is about, not what widget kit it uses. Also, the project already brands itself "for F1". Use `uv publish` with trusted publishing in a new tag-triggered `release.yml`. The metadata work is ~30 lines of pyproject changes. The only irreducible human work is the PyPI account, the pending-publisher registration, and the environment setup.

## Sources (fetched this session)
- https://pypi.org/project/pitwall/ — name taken, active competitor package
- https://pypi.org/simple/pitwall/ — dist file listing confirming releases
- https://pypi.org/simple/pitwall-f1/ and https://pypi.org/simple/pitwall-tui/ — 404, names free
- https://docs.astral.sh/uv/guides/package/ — uv build/publish + trusted publishing guidance
- Repo files: `pyproject.toml`, `.github/workflows/ci.yml`, `README.md`, `LICENSE` (all at the repo root)