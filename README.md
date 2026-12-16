# just-repos

The open pull requests and issues of all your GitHub repositories in one
terminal list, with a mark for what is new since you last looked.

![The package list: pinned repositories on top, each with its open pull requests and issues and the number of new ones](docs/img/packages.png)

## Features

- **All your repositories in one list**, yours and those of your
  organisations. Pinned ones stay on top in your order, also when nothing is
  open. The others show when they have open items, newest activity first.
- **`+N` for new items**: opened or updated since you last opened that
  repository.
- **What concerns you**: the "you" column counts the items where you are
  assigned or mentioned, and `m` shows only those.
- **One key to the browser.** There is no preview, reply or merge here.
- **Starts at once** with the saved list and refreshes in the background.
- Tokyo Night colours, vim keys, one Python module.

![One repository: its pull requests and issues, with new items marked and a column that says assigned or @you](docs/img/package.png)

## Install

Needs Linux, Python 3.13 or newer, [uv](https://docs.astral.sh/uv/) and the
[GitHub CLI](https://cli.github.com/) `gh`, logged in (`gh auth login`).

```bash
uv tool install git+https://github.com/klemengit/just-repos
just-repos
```

`just-repos --demo` shows invented data, without network or files.

The first start lists the repositories of your own account. To add
organisations or other users, edit `owners` in
`~/.config/just-repos/config.toml` and press `r`:

```toml
owners = ["alice", "my-org"]
pinned = ["my-org/engine", "alice/notes"]
hidden = []
```

Repositories of a newly added owner start without `+N` marks.

## Keys

| Key | Package list | One package |
| --- | --- | --- |
| `j` / `k`, arrows | move | move |
| `l` | open the package | |
| `Enter` | open the package | open the item in the browser |
| `h` | | back |
| `o` | open the repository in the browser | open the item in the browser |
| `m` | all items, assigned to you, mentioning you | same |
| `/` | filter by name | |
| `p` | pin or unpin | |
| `J` / `K` | move a pinned package down or up | |
| `x` | hide the package | |
| `a` | mark everything as seen | |
| `r` | refresh | |
| `q` | quit | quit |
| `Esc` | clear the filters, or quit when there are none | quit |

To pin a repository with nothing open, find it with `/` first. To show a hidden
one again, remove it from `hidden` in the config. Opening a package while the
`m` filter is on does not mark it as seen, as some items are not shown.

### As an hc-tui popup

Bind it to a key in `~/.config/herdr/config.toml`:

```toml
[[keys.command]]
key = "alt+i"
type = "popup"
command = "just-repos"
description = "repos: PRs and issues"
machine = "local"
width = "90%"
height = "90%"
```

## Files

- `~/.config/just-repos/config.toml`: the settings above. The `p`, `J`, `K` and
  `x` keys rewrite it without its comments. A file with an error is reported and
  left as it is.
- `~/.local/state/just-repos/seen.json`: up to when you have seen each repository.
- `~/.cache/just-repos/data.json`: the last fetched data.

`XDG_CONFIG_HOME`, `XDG_STATE_HOME` and `XDG_CACHE_HOME` are respected.

## Limits

- Archived repositories are left out.
- GitHub's search returns at most 1000 open items per owner.
- Your own comments and edits count as updates too.

## Development

```bash
git clone https://github.com/klemengit/just-repos
cd just-repos
uv run pytest
uv run python scripts/screenshots.py   # needs Chromium
```

## License

MIT, see [LICENSE](LICENSE).
