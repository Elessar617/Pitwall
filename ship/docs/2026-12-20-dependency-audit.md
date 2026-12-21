# Dependency audit, 2026-12-20

Standards rule Q8 asks for a recorded audit of the dependencies at least every 90 days. The record before this one is `ship/docs/2026-12-03-dependency-audit.md`. The next audit is due on 2027-03-20 at the latest.

This audit comes before a build of the site. It closes the two packages that the last record left open.

## Command

On 2026-12-21 at 03:56 UTC, `uv audit --frozen --preview-features audit` read the updated `uv.lock` (uv 0.11.12, service OSV). The command sends the name and the version of each package. It audited 49 packages and found no known vulnerability (exit code 0).

At the same time, `uv audit --frozen --no-group docs --preview-features audit` audited the 26 packages of the app and of the tests. It also found no known vulnerability (exit code 0).

## Result

| Package | Advisory | Before | Now | Ships with the app | Decision |
|---|---|---|---|---|---|
| `mkdocs-material` | GHSA-xvg9-69gf-fjrf | 9.7.6 | 9.8.2 | No, docs group | Closed. |
| `pymdown-extensions` | GHSA-9xwg-3r6f-jcx2, GHSA-gm37-52c6-37mw | 10.21.3 | 13.0 | No, docs group | Closed. |

No other package changes.

Each selected release was at least 7 days old on the day of the update. PyPI also had `mkdocs-material` 9.8.3 and `pymdown-extensions` 14.0.1. They were less than 7 days old, so the lock file does not use them.

With the old and with the new releases, each of the 9 pages of the site has the same text and the same links. `mkdocs build --strict` ends with exit code 0.

`tests/test_dependency_floors.py` fails when the lock file goes back to a release before the first fixed release.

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
