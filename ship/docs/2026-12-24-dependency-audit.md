# Dependency audit, 2026-12-24

Standards rule Q8 asks for a recorded audit of the dependencies at least every 90 days. The record before this one is `ship/docs/2026-12-23-dependency-audit.md`. The next audit is due on 2027-03-24 at the latest.

This audit came before the build of the site with the changes of the pull requests 29, 30 and 31. It found no known vulnerability.

## Command

On 2026-12-24 at 22:06 local time (2026-12-25 at 03:06 UTC), `uv audit --frozen --preview-features audit` read `uv.lock` of the commit `123bc70` (uv 0.11.12, service OSV). The command sends the name and the version of each package. It audited 52 packages and found no known vulnerability (exit code 0).

At the same time, `uv audit --frozen --no-group docs --preview-features audit` audited the 30 packages of the app, of the tests and of the package build. It also found no known vulnerability (exit code 0).

As a control, the first command also read `uv.lock` of the commit `0b917e4` from 2026-12-03. It found 6 known vulnerabilities in 49 packages (exit code 1).

## Result

No package changes its release. Three packages are new in `uv.lock` since the last audit: `hatchling` 1.33.0, `tomlkit` 0.15.3 and `trove-classifiers` 2026.9.21.13. They belong to the build of the package. The app does not use them.

A start with `uvx` from GitHub does not read `uv.lock`. It takes the newest releases that `pyproject.toml` permits. For this reason, the second command also read a lock file with these releases (2026-12-25 at 03:09 UTC). It found no known vulnerability in 29 packages (exit code 0).

The audit reads a lock file, not an environment. The environment for the site holds only the docs group. Each of its 29 packages has the release of `uv.lock`.

The audit of 2026-12-03 found known vulnerabilities in `anyio`, `certifi`, `mkdocs-material`, `pymdown-extensions` and `urllib3`. `tests/test_dependency_floors.py` fails when `uv.lock` goes back to a release of these packages from before the fix.

## A risk to plan for

`mkdocs-material` reaches its end of life on 2027-05-05. Critical fixes and security updates continue until that date. The build of the site prints this notice, and it names Zensical as the successor.

## Before the next build of the site

1. Run the full audit command again.
2. If it finds a package of the site, run `uv lock --upgrade-package <name>==<release>`. Select a release that is at least 7 days old, if such a release has the fix.
3. Add the result to a new record in this folder.

## Limits

- An install from GitHub or from PyPI does not use `uv.lock`. The result for the newest releases is true only for the day of this audit.
- The audit did not count the maintainers of a package.
- The audit does not cover the GitHub actions of the workflows.
