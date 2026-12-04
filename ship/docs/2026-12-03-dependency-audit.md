# Dependency audit, 2026-12-03

Standards rule Q8 asks for a recorded audit of the dependencies at least every 90 days. This is the first record. The next audit is due on 2027-03-03 at the latest.

## Command

On 2026-12-04 at 01:42 UTC, `uv audit --frozen --preview-features audit` read `uv.lock` (uv 0.11.12, service OSV). The command sends the name and the version of each package. It audited 49 packages.

## Result

| Package | Advisory | Locked | First fixed | Ships with the app | Decision |
|---|---|---|---|---|---|
| `anyio` | GHSA-5p39-cfhj-2xmp, a process-pool worker can block | 4.13.0 | 4.14.2 | Yes | Updated to 4.16.0. Pitwall uses no process pool. |
| `anyio` | GHSA-82r6-8w77-94w6, the host name of a TLS connection | 4.13.0 | 4.14.2 | Yes | Updated to 4.16.0. Pitwall connects only to ASCII host names. |
| `certifi` | GHSA-6q48-6c7w-9gw2, root certificates with compromised keys | 2026.5.20 | 2026.10.18 | Yes | Updated to 2026.11.20. `httpx` checks each server of the app against this list. |
| `urllib3` | GHSA-8988-9cw3-xx77, GHSA-gh4c-6fx4-qh6g, GHSA-vxq7-64xx-v4gw | 2.7.0 | 2.8.0 | No, docs group | Updated to 2.8.0. |
| `mkdocs-material` | GHSA-xvg9-69gf-fjrf, the search suggestions | 9.7.6 | 9.7.7 | No, docs group | Open. `mkdocs.yml` does not use `search.suggest`. |
| `pymdown-extensions` | GHSA-9xwg-3r6f-jcx2, the extension `b64` | 10.21.3 | 11.0.0 | No, docs group | Open. `mkdocs.yml` does not use this extension. |
| `pymdown-extensions` | GHSA-gm37-52c6-37mw, the extensions `caret`, `tilde`, `betterem` and `magiclink` | 10.21.3 | 11.0.1 | No, docs group | Open. `mkdocs.yml` uses none of these extensions. |

`anyio` 4.16.0 needs `typing-extensions` 4.16.0, so the lock file also goes from 4.15.0 to that release.

After the update, `uv audit --frozen --no-group docs --preview-features audit` finds no known vulnerability in 26 packages (exit code 0). These are the packages of the app and of the tests. The full command still finds the two open packages (exit code 1).

`tests/test_dependency_floors.py` fails when the lock file goes back to a release before the first fixed release.

## Before the next build of the site

1. Run `uv lock --upgrade-package mkdocs-material --upgrade-package pymdown-extensions`.
2. Run the full audit command again.
3. Add the result to a new record in this folder.

## Limits

- An install from PyPI does not use `uv.lock`. The installer selects the releases that `pyproject.toml` permits.
- The audit did not count the maintainers of a package.
- The audit does not cover the GitHub actions of the workflows.
