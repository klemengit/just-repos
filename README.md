# just-repos

Terminal list of the open pull requests and issues in your GitHub repositories, with a marker for what is new since you last looked. One Python module (`src/just_repos/app.py`), Textual only.

## Install

Needs Python 3.13+, [uv](https://docs.astral.sh/uv/) and the GitHub CLI `gh`, already logged in.

    uv tool install --editable /data/projects/just-repos
    just-repos            # or: just-repos --demo  (invented data, no network, no files)

## Keys

Package list: `j`/`k` or arrows move, `l` or `Enter` open, `p` pin/unpin, `J`/`K` move a pinned package down/up, `x` hide, `/` filter by name, `m` switch between all, assigned to you and mentioning you, `o` open the repo in the browser, `a` mark all as seen, `r` refresh, `q` quit, `Esc` clear the filters or, with none active, quit. The "you" column counts the items where you are assigned or mentioned.

One package: `j`/`k` move, `Enter` or `o` open the item in the browser, `m` filter as above, `h` back, `q` or `Esc` quit. Opening a package with the `m` filter on does not mark it as seen. The "you" column shows `assigned` when the item is assigned to you and `@you` when you are mentioned in it.

`+N` beside a count (and a dot on screen 2) marks items updated since you last opened that package.

## Files

Folders follow `XDG_CONFIG_HOME`, `XDG_STATE_HOME`, `XDG_CACHE_HOME`.

- `~/.config/just-repos/config.toml`: `owners`, `pinned` (ordered), `hidden`. Created on first run; the p, J, K and x keys rewrite it (comments are not kept). A malformed file is reported and never overwritten.
- `~/.local/state/just-repos/seen.json`: when you last saw each repo.
- `~/.cache/just-repos/data.json`: last fetched data, shown at once on start.

## Tests

    uv run pytest
