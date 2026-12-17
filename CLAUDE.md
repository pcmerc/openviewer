# CLAUDE.md

Guidance for Claude Code when working in this repository.

## Commits and authorship

- Author and commit as the maintainer, not as Claude:
  ```bash
  git config user.name pcmerc
  git config user.email 7016277+pcmerc@users.noreply.github.com
  ```
- Do not add `Co-Authored-By: Claude` or `Claude-Session:` trailers to commit messages.

## Releases

- To cut a release, bump `VERSION` (`X.Y.Z`, or `X.Y.Z-rc.N`) in its own pull
  request. Merging it makes `.github/workflows/tag-release.yml` tag the merge
  commit and start CI on the tag, which publishes the image and the GitHub
  Release; don't push tags from a session.
  `scripts/check-version.sh` (run in CI) refuses a version that goes backwards.
