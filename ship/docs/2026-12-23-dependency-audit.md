# Dependency audit, 2026-12-23

Standards rule Q8 asks for a recorded audit of the dependencies at least every 90 days. The record before this one is `ship/docs/2026-12-20-dependency-audit.md`. The next audit is due on 2027-03-23 at the latest.

This audit came before the build of the site from the commit `93c06ea`. It found no known vulnerability.

## Command

On 2026-12-23 at 13:58 UTC, `uv audit --frozen --preview-features audit` read `uv.lock` (uv 0.11.12, service OSV). The command sends the name and the version of each package. It audited 49 packages and found no known vulnerability (exit code 0).

At the same time, `uv audit --frozen --no-group docs --preview-features audit` audited the 26 packages of the app and of the tests. It also found no known vulnerability (exit code 0).

## Result

No package changes. Since the last audit, only the version of Pitwall itself is different in `uv.lock`. It is now 0.5.0.

The audit reads the lock file, not an environment. The environment that built the site held only the docs group. Each of its 29 packages had the release of `uv.lock`.

The audit of 2026-12-03 found known vulnerabilities in `anyio`, `certifi`, `mkdocs-material`, `pymdown-extensions` and `urllib3`. `tests/test_dependency_floors.py` fails when `uv.lock` goes back to a release of these packages from before the fix.

## A risk to plan for

`mkdocs-material` reaches its end of life on 2027-05-05. Critical fixes and security updates continue until that date. The build of the site prints this notice, and it names Zensical as the successor.

## Before the next build of the site

1. Run the full audit command again.
2. If it finds a package of the site, run `uv lock --upgrade-package <name>==<release>`. Select a release that is at least 7 days old, if such a release has the fix.
3. Add the result to a new record in this folder.

## Limits

- An install from PyPI does not use `uv.lock`. The installer selects the releases that `pyproject.toml` permits.
- The audit did not count the maintainers of a package.
- The audit does not cover the GitHub actions of the workflows.
