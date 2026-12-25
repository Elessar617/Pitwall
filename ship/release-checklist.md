# Release checklist

Use this list for a release of the package `pitwall-f1`. The owner does each step that needs an account, a setting or a push. The workflow `.github/workflows/release.yml` does the build and the upload.

## One time, before the first release

1. Open <https://pypi.org/simple/pitwall-f1/>. The page must not exist. If it exists, another person owns the name. Then stop, and select a new name. Do this step again on the day of the release.
2. Make a PyPI account, and turn on two-factor authentication.
3. In the PyPI account, add a pending trusted publisher with these values:

   | Field | Value |
   |---|---|
   | PyPI project name | `pitwall-f1` |
   | Owner | `Elessar617` |
   | Repository name | `Pitwall` |
   | Workflow name | `release.yml` |
   | Environment name | `pypi` |

   PyPI deletes a pending publisher after 30 days without an upload. Then add it again.

4. In the settings of the GitHub repository, make the environment `pypi`. Add yourself as a required reviewer. Permit only tags that start with `v`.
5. In the same settings, add a ruleset for the tags that start with `v`. The ruleset blocks an update and a deletion. It does not block a creation, because each release makes a new tag.

## Each release

1. Merge the release into `main`, and push `main` to GitHub. Then get the newest commit of `main`, and read its CI run.

   ```bash
   git fetch origin
   gh run list --workflow ci.yml --event push --commit "$(git rev-parse origin/main)" --json headSha,conclusion
   ```

   The `conclusion` must be `success`. If the list or the `conclusion` is empty, CI did not end. Then wait, and run both commands again. Use the commit in `headSha` for steps 2 to 5. The release stops when the commit of the tag is not on `main`.

2. Make sure that `pyproject.toml`, `src/pitwall/__init__.py` and `ship/changelog/v0.5.0.md` give the same version.
3. In a clean checkout of this commit, run the package check. It must end with exit code 0.

   ```bash
   uv run python scripts/check_wheel.py
   ```

4. Run the dependency audit. It must end with exit code 0. The record of the last audit is `ship/docs/2026-12-24-dependency-audit.md`.

   ```bash
   uv audit --frozen --no-group docs --preview-features audit
   ```

5. Make the tag. In the command, write the value of `headSha` in the place of `COMMIT`.

   ```bash
   git tag -a v0.5.0 -m "v0.5.0" COMMIT
   ```

6. Push the tag.

   ```bash
   git push origin v0.5.0
   ```

7. Open the run of `release.yml` on GitHub. It runs the job `gates`, then the job `build`, then the job `publish`. The job `build` makes the two archives, and it checks their names and their metadata. When GitHub asks for a review, approve the job `publish`.
8. Start the published package. It must print `pitwall 0.5.0`.

   ```bash
   uvx pitwall-f1@0.5.0 --version
   ```

9. Open <https://pypi.org/project/pitwall-f1/>. The text and the images of the README must show.
10. On GitHub, make a release from the tag. Use the text of `ship/changelog/v0.5.0.md`.

## If a job of the release fails

1. Read the log of the job.
2. If the job `publish` reports a wrong trusted publisher, correct the values on PyPI. Then run the failed job again.
3. If the cause is in the code, correct the code on `main` and raise the version. Then run `uv run pytest`. It fails until each place that needs the new version has it. Then start again at "Each release".
4. Do not move a tag that is on GitHub. PyPI does not accept the same file name two times.

## If you change the release workflow

1. For a new release of an action, read the commit of its tag. Change the name and the tag in this command.

   ```bash
   gh api repos/actions/checkout/commits/v4 --jq .sha
   ```

2. For a new release of uv, read the SHA-256 of its Linux archive. Change the version in this command.

   ```bash
   gh api repos/astral-sh/uv/releases/tags/0.11.12 --jq '.assets[] | select(.name == "uv-x86_64-unknown-linux-gnu.tar.gz") | .digest'
   ```

3. Change `.github/workflows/release.yml` and the values in `tests/test_release_workflow.py`.
4. Get a review of the change. Then set `REVIEWED_SHA256` to the value that the failed test prints.

## If you change the version of the build backend

A build does not read `uv.lock`. When uv runs in a checkout, it takes the versions of the backend and of its packages from `pyproject.toml`. In another folder, an install of the source archive uses the version of `hatchling`, and the newest releases of the other packages.

1. Open <https://pypi.org/project/hatchling/#history>, and select a release that is at least 7 days old.
2. Write its version in the two places with `hatchling==` in `pyproject.toml`, and in `tests/test_package_metadata.py`.
3. Update the lock file. Then print the packages that the new release needs.

   ```bash
   uv lock
   uv export --frozen --only-group build --no-hashes --no-annotate --no-header
   ```

4. Make the list `build-constraint-dependencies` of `pyproject.toml` and the list `BUILD_PACKAGES` of `tests/test_package_metadata.py` equal to the printed lines, without the line of `hatchling`. Then update the lock file again.

   ```bash
   uv lock
   ```

5. Run the dependency audit and the package check. Each must end with exit code 0.

   ```bash
   uv audit --frozen --no-group docs --preview-features audit
   uv run python scripts/check_wheel.py
   ```

`uv lock` keeps the version of each other package that still fits. To change only one of these packages, skip steps 1 and 2. In step 3, use this command in the place of `uv lock`. Write the package and its new version in the place of `NAME` and `VERSION`.

```bash
uv lock --upgrade-package 'NAME==VERSION'
```

## After the first release

To publish the site without a release, do only steps 3 and 4.

1. In `README.md`, `www/index.md` and `www/getting-started.md`, add the command `uvx pitwall-f1`.
2. In `ROADMAP.md`, change the row "PyPI release". Change its test in `tests/test_release_checklist.py` in the same commit.
3. Do the three steps of the section "Before the next build of the site" in `ship/docs/2026-12-24-dependency-audit.md`.
4. Publish the site from `main` to the branch `gh-pages`. GitHub Pages shows this branch.

   ```bash
   uv run --group docs mkdocs gh-deploy
   ```
