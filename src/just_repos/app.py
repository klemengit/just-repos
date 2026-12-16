"""Terminal list of open pull requests and issues across GitHub owners.

Data: the GitHub GraphQL API through `gh`, cached in ~/.cache/just-repos. Config:
~/.config/just-repos/config.toml. Seen times: ~/.local/state/just-repos/seen.json.
All three honour XDG_CONFIG_HOME, XDG_STATE_HOME and XDG_CACHE_HOME.
"""

import argparse
import json
import os
import re
import subprocess
import tomllib
from datetime import datetime, timedelta, UTC
from pathlib import Path
from threading import Thread

from rich.text import Text
from textual.app import App
from textual.binding import Binding
from textual.geometry import Size
from textual.message import Message
from textual.screen import Screen
from textual.scroll_view import ScrollView
from textual.strip import Strip
from textual.widgets import Input, Static

CONFIG_KEYS = ("owners", "pinned", "hidden")
REPOS_QUERY = ("query($login: String!, $after: String) { repositoryOwner(login: $login) { "
               "repositories(first: 100, after: $after, isArchived: false, ownerAffiliations: OWNER) { "
               "pageInfo { hasNextPage endCursor } nodes { nameWithOwner url pushedAt } } } }")
ITEM = "{ number title url updatedAt author { login } repository { nameWithOwner } }"
SEARCH_QUERY = ("query($q: String!, $after: String) { search(query: $q, type: ISSUE, first: 100, after: $after) { "
                "pageInfo { hasNextPage endCursor } nodes { __typename ... on Issue " + ITEM +
                " ... on PullRequest " + ITEM + " } } }")
CONTROL = re.compile("[\x00-\x1f\x7f-\x9f‎‏‪-‮⁦-⁩]")


# ---- files ---------------------------------------------------------------------------------

def xdg(var, default):
    """Return the app folder under an XDG base folder (or its default under $HOME)."""
    return Path(os.environ.get(var) or Path.home() / default) / "just-repos"


def atomic_write(path, text):
    """Write `text` to `path` through a temporary file, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


class ConfigError(Exception):
    """The config file exists but cannot be read."""


def own_login():
    """Login name of the user that gh is logged in as."""
    try:
        p = subprocess.run(["gh", "api", "user", "--jq", ".login"], capture_output=True, text=True, timeout=20)
        if p.returncode == 0 and p.stdout.strip():
            return p.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    raise ConfigError("cannot get your GitHub login: install gh, run `gh auth login`, then press r")


def load_config(path):
    """Read the config; on the first run create it for the gh user; raise ConfigError if malformed."""
    if not path.exists():
        cfg = {"owners": [own_login()], "pinned": [], "hidden": []}
        save_config(path, cfg)
        return cfg
    try:
        raw = tomllib.loads(path.read_text())
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise ConfigError(f"{path}: {e}") from None
    cfg = {k: raw.get(k, []) for k in CONFIG_KEYS}
    for k, v in cfg.items():
        if not isinstance(v, list) or not all(isinstance(s, str) for s in v):
            raise ConfigError(f"{path}: '{k}' must be a list of strings")
    return cfg


def save_config(path, cfg):
    """Write the config as TOML (comments in a hand-edited file are not kept)."""
    lines = []
    for k in CONFIG_KEYS:
        lines.append(f"{k} = [" + "".join(f"\n  {json.dumps(s)}," for s in cfg[k]) + ("\n]" if cfg[k] else "]"))
    atomic_write(path, "\n".join(lines) + "\n")


def read_json(path, default):
    """Read a JSON file; return `default` if it is missing or broken."""
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


# ---- data ----------------------------------------------------------------------------------

class FetchError(Exception):
    """gh failed or GitHub answered with an error."""


def gh_graphql(label, field, query, *args, after=None):
    """Run one GraphQL request through gh and return its `field`; `label` names it in errors."""
    cmd = ["gh", "api", "graphql", "-f", f"query={query}", *args]
    if after:
        cmd += ["-f", f"after={after}"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        out = json.loads(p.stdout) if p.stdout.strip() else {}
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        raise FetchError(f"{label}: {type(e).__name__}") from None
    found = (out.get("data") or {}).get(field)
    if not found:
        msg = ((p.stderr.strip().splitlines() or [""])[0] or json.dumps(out.get("errors", "not found")))[:120]
        raise FetchError(f"{label}: {clean(msg)}")
    return found


def search_items(label, terms):
    """Return all open issues and pull requests that match `terms`, newest update first (GitHub gives at most 1000)."""
    q, nodes, after = f"is:open archived:false sort:updated-desc {terms}", [], None
    while True:
        page = gh_graphql(label, "search", SEARCH_QUERY, "-f", f"q={q}", after=after)
        nodes += [n for n in page["nodes"] if n]
        if not page["pageInfo"]["hasNextPage"]:
            return nodes
        after = page["pageInfo"]["endCursor"]


def fetch_mine(owners):
    """Return the URLs of open items where the logged-in user is assigned or mentioned."""
    where = " ".join(f"user:{o}" for o in owners)
    return {kind: [n["url"] for n in search_items(kind, f"{term} {where}")]
            for kind, term in (("assigned", "assignee:@me"), ("mentioned", "mentions:@me"))}


def fetch_owner(login):
    """Return all non-archived repos owned by `login`, each with its open pull requests and issues."""
    repos, after = {}, None
    while True:
        page = gh_graphql(login, "repositoryOwner", REPOS_QUERY, "-f", f"login={login}", after=after)["repositories"]
        for r in page["nodes"]:
            repos[r["nameWithOwner"]] = {"name": r["nameWithOwner"], "url": r["url"], "pushed": r["pushedAt"],
                                         "prs": {"total": 0, "items": []}, "issues": {"total": 0, "items": []}}
        if not page["pageInfo"]["hasNextPage"]:
            break
        after = page["pageInfo"]["endCursor"]
    for n in search_items(login, f"user:{login}"):
        if repo := repos.get(n["repository"]["nameWithOwner"]):
            part = repo["prs" if n["__typename"] == "PullRequest" else "issues"]
            part["total"] += 1
            part["items"].append({"number": n["number"], "title": n["title"], "url": n["url"],
                                  "updated": n["updatedAt"], "author": (n["author"] or {}).get("login", "ghost")})
    return list(repos.values())


def all_items(repo):
    """Return the pull requests and issues of a repo as one list."""
    return repo["prs"]["items"] + repo["issues"]["items"]


def newest(repo):
    """Newest GitHub time among the open items (the push time if there are none)."""
    return max([i["updated"] for i in all_items(repo)] or [repo["pushed"]])


def activity(repo):
    """Last activity: the newer of the push time and the newest item update."""
    return max(repo["pushed"], newest(repo))


def is_new(item, seen):
    """An item is new when it was updated after the repo's seen time (no seen time: all new)."""
    return seen is None or item["updated"] > seen


def group(repos, cfg, query=""):
    """Split repos into (pinned in config order, others by last activity). Hidden are dropped.

    Others without open items are left out, unless a filter is active.
    """
    q = query.lower()
    ok = [r for r in repos if r["name"] not in cfg["hidden"] and q in r["name"].lower()]
    by = {r["name"]: r for r in ok}
    pinned = [by[n] for n in cfg["pinned"] if n in by]
    others = [r for r in ok if r["name"] not in cfg["pinned"] and (q or r["prs"]["total"] or r["issues"]["total"])]
    return pinned, sorted(others, key=activity, reverse=True)


def clean(s):
    """Replace control characters of untrusted text by spaces."""
    return CONTROL.sub(" ", str(s))


def age(iso, now=None):
    """Format the time since `iso` as '5 m', '3 h' or '12 d'."""
    s = ((now or datetime.now(UTC)) - datetime.fromisoformat(iso)).total_seconds()
    return f"{max(int(s // 60), 0)} m" if s < 3600 else f"{int(s // 3600)} h" if s < 172800 else f"{int(s // 86400)} d"


def open_url(url):
    """Open a GitHub URL in the browser, detached. Returns False for any other URL."""
    if not url.startswith("https://github.com/"):
        return False
    subprocess.Popen(["xdg-open", url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return True


def demo_data():
    """Invented repos, seen times and assigned/mentioned URLs for --demo."""
    now = datetime.now(UTC)
    ago = lambda h: (now - timedelta(hours=h)).isoformat()

    def repo(name, pushed, prs, issues):
        def part(kind, rows):
            return {"total": len(rows), "items": [
                {"number": 10 + n, "title": t, "url": f"https://github.com/{name}/{kind}/{10 + n}",
                 "updated": ago(h), "author": a} for n, (t, a, h) in enumerate(rows)]}
        return {"name": name, "url": f"https://github.com/{name}", "pushed": ago(pushed),
                "prs": part("pull", prs), "issues": part("issues", issues)}
    data = {"demo-user": [
        repo("demo-user/notes", 3, [("Add full-text search", "ana", 3), ("Use a lock file", "bob", 50)],
             [("Crash on an empty file", "carl", 9)]),
        repo("demo-user/quiet", 400, [], []),
        repo("demo-user/plotter", 90, [], [("Log axis labels overlap", "ivy", 90), ("Export to SVG", "jan", 150)]),
        repo("demo-user/old-tool", 900, [], [("Support Python 3.14", "dee", 700)])],
        "demo-org": [
        repo("demo-org/widgets", 30, [("Fix the layout on small screens", "eve", 30)],
             [("Dark theme", "fay", 100), ("Typo in the install docs", "gus", 20)]),
        repo("demo-org/engine", 70, [("Speed up the parser", "hal", 70), ("Drop the old API", "ian", 200)], []),
        repo("demo-org/website", 300, [], [("Broken link on the front page", "kim", 310)])]}
    seen = {"demo-user/notes": ago(20), "demo-org/widgets": ago(60), "demo-org/engine": ago(100),
            "demo-user/plotter": ago(80), "demo-user/old-tool": ago(600), "demo-org/website": ago(200)}
    url = "https://github.com/demo-org/widgets/"
    mine = {"assigned": [url + "issues/10", url + "issues/11"], "mentioned": [url + "pull/10", url + "issues/11"]}
    return data, seen, mine


# ---- widgets -------------------------------------------------------------------------------

class Table(ScrollView, can_focus=True):
    """Row table that draws its own lines; the cursor skips heading rows (key 'hdr:...').

    Line 0 is the column header and stays in place; row i is on line i + 1 minus the scroll offset.
    """

    BINDINGS = [Binding("j,down", "step(1)", show=False), Binding("k,up", "step(-1)", show=False),
                Binding("pagedown", "step(20)", show=False), Binding("pageup", "step(-20)", show=False),
                Binding("enter", "select", "open")]
    COMPONENT_CLASSES = {"table--cursor", "table--header"}
    DEFAULT_CSS = """
    Table { height: 1fr; overflow-x: hidden; }
    Table > .table--cursor { background: $block-cursor-background; color: $block-cursor-foreground; }
    Table > .table--header { color: $foreground; text-style: bold; background: $panel; }
    """

    class Selected(Message):
        """Enter, or a click on the row under the cursor."""

    def __init__(self):
        super().__init__()
        self.columns, self.rows, self.cursor, self.lines = [], [], 0, {}

    def key(self):
        """Key of the row under the cursor, or None."""
        return self.rows[self.cursor][0] if self.rows else None

    def fill(self, columns, rows):
        """Show `rows` [(key, cells)] under `columns` [(label, width)]; keep the cursor on its row."""
        if (columns, rows) == (self.columns, self.rows):
            return
        keep = self.key()
        self.columns, self.rows, self.lines = columns, rows, {}
        real = [i for i, (k, _) in enumerate(rows) if not k.startswith("hdr:")]
        same = [i for i in real if rows[i][0] == keep]
        self.cursor = (same or sorted(real, key=lambda i: abs(i - self.cursor)) or [0])[0]
        self.virtual_size = Size(self.size.width, len(rows) + 1)
        self.show_cursor()
        self.refresh()

    def show_cursor(self):
        """Scroll as little as needed to have the cursor row on screen (and a heading just above it)."""
        page, top = max(self.size.height - 1, 1), self.scroll_offset.y
        first = self.cursor - 1 if self.cursor and self.rows[self.cursor - 1][0].startswith("hdr:") else self.cursor
        y = min(max(top, self.cursor - page + 1), first)
        if y != top:
            self.scroll_to(y=y, animate=False, immediate=True)

    def action_step(self, d):
        """Move the cursor `d` rows; headings are skipped, and it stops at the first and last row."""
        real = [i for i, (k, _) in enumerate(self.rows) if not k.startswith("hdr:")]
        if not real:
            return
        ahead = [i for i in real if (i >= self.cursor + d if d > 0 else i <= self.cursor + d)]
        old, self.cursor = self.cursor, (ahead[0] if d > 0 else ahead[-1]) if ahead else real[-1 if d > 0 else 0]
        for row in (old, self.cursor):
            self.refresh_line(row + 1)
        self.show_cursor()

    def action_select(self):
        self.post_message(self.Selected())

    def on_click(self, event):
        i = event.y - 1 + self.scroll_offset.y
        if event.y and 0 <= i < len(self.rows) and not self.rows[i][0].startswith("hdr:"):
            if i == self.cursor:
                return self.action_select()
            self.action_step(i - self.cursor)

    def on_resize(self):
        self.lines = {}
        if self.rows:
            self.show_cursor()

    def notify_style_update(self):
        super().notify_style_update()
        self.lines = {}

    def render_line(self, y):
        """Return screen line `y`; drawn lines are kept until the rows or the size change."""
        i = y - 1 + self.scroll_offset.y if y else -1
        if i >= len(self.rows):
            return Strip.blank(self.size.width, self.rich_style)
        at = (i, i == self.cursor)
        if at not in self.lines:
            cells = self.rows[i][1] if y else [Text(label) for label, _ in self.columns]
            line = Text(" ", end="")
            for cell, (_, width) in zip(cells, self.columns):
                cell = cell.copy()
                cell.truncate(width, overflow="ellipsis", pad=True)
                line.append_text(cell).append("  ")
            line.pad_right(max(self.size.width - line.cell_len, 0))
            if y == 0 or i == self.cursor:
                line.stylize(self.get_component_rich_style("table--cursor" if y else "table--header"))
            self.lines[at] = Strip(line.render(self.app.console)).adjust_cell_length(self.size.width).apply_style(
                self.rich_style)
        return self.lines[at]


def key_bar(keys, accent):
    """Bottom line that names the keys, from 'key label, key label'."""
    line = Text(no_wrap=True, overflow="ellipsis")
    for item in keys.split(", "):
        key, label = item.split(" ", 1)
        line.append(key, style=f"bold {accent}").append(f" {label}  ")
    return Static(line, classes="keys")


def heading(text, n, at=0):
    """A section heading row of n cells, with the text in cell `at`."""
    cells = [Text("")] * n
    cells[at] = Text(text, style="bold")
    return ("hdr:" + text, cells)


def count(total, new, accent):
    """Cell text '12 +3' where '+3' is the number of new items."""
    t = Text(str(total))
    if new:
        t.append(f" +{new}", style=f"bold {accent}")
    return t


# ---- screens -------------------------------------------------------------------------------

class HomeScreen(Screen):
    """Screen 1: the package list."""

    BINDINGS = [
        Binding("l", "open", show=False), Binding("p", "pin", "pin"), Binding("J", "move(1)", "move", key_display="J/K"),
        Binding("K", "move(-1)", show=False), Binding("x", "hide", "hide"), Binding("slash", "filter", "filter", key_display="/"),
        Binding("m", "app.show_next", "mine"),
        Binding("o", "browser", "browser"), Binding("a", "all_seen", "all seen"), Binding("r", "refresh", "refresh"),
        Binding("q", "app.quit", "quit"), Binding("escape", "escape", show=False),
    ]
    needle = ""

    def compose(self):
        yield Static(id="status")
        yield Input(placeholder="filter by name", id="filter")
        yield Table()
        yield key_bar("l open, p pin, J/K move, x hide, / filter, m mine, o browser, a all seen, r refresh, q quit",
                      self.app.current_theme.accent)

    def on_mount(self):
        self.query_one(Input).display = False
        self.query_one(Table).focus()
        self.build()

    def on_screen_resume(self):
        self.build()

    def on_resize(self):
        self.build()

    def build(self):
        """Redraw status line and table from the app state."""
        app = self.app
        status = Text("just-repos  ", style="bold")
        status.append(app.status)
        status.append(app.show_label(), style=f"bold {app.current_theme.accent}")
        if app.errors:
            status.append("  " + "; ".join(app.errors), style="bold red")
        self.query_one("#status", Static).update(status)
        pinned, others = group(app.shown_repos(), app.cfg, self.needle)
        acc, w = app.current_theme.accent, max(app.size.width, 40)
        rows = []
        for title, repos in (("PINNED", pinned), ("OTHERS", others)):
            if not repos:
                continue
            rows.append(heading(title, 5))
            for r in repos:
                seen = app.seen.get(r["name"])
                owner, name = r["name"].split("/", 1)
                cells = [Text.assemble((owner + "/", "dim"), name)]
                for part in ("prs", "issues"):
                    cells.append(count(r[part]["total"], sum(is_new(i, seen) for i in r[part]["items"]), acc))
                you = sum(app.is_mine(i) for i in all_items(r))
                cells += [Text(str(you or ""), style=f"bold {acc}"), Text(age(activity(r)))]
                rows.append((r["name"], cells))
        cols = [("package", min(max(w - 42, 20), 60)), ("PRs", 8), ("issues", 8), ("you", 4), ("last", 8)]
        self.query_one(Table).fill(cols, rows)

    def current(self):
        """The repo under the cursor, or None."""
        key = self.query_one(Table).key()
        return next((r for r in self.app.repos() if r["name"] == key), None)

    def on_table_selected(self):
        self.action_open()

    def action_open(self):
        if r := self.current():
            self.app.push_screen(PackageScreen(r["name"]))

    def action_pin(self):
        if r := self.current():
            n = r["name"]
            self.app.edit_config(lambda c: c["pinned"].remove(n) if n in c["pinned"] else c["pinned"].append(n))
            self.build()

    def action_move(self, d):
        if (r := self.current()) and r["name"] in self.app.cfg["pinned"]:
            def move(c):
                p, i = c["pinned"], c["pinned"].index(r["name"])
                if 0 <= i + d < len(p):
                    p[i], p[i + d] = p[i + d], p[i]
            self.app.edit_config(move)
            self.build()

    def action_hide(self):
        if r := self.current():
            n = r["name"]
            self.app.edit_config(lambda c: (c["pinned"].remove(n) if n in c["pinned"] else None, c["hidden"].append(n)))
            self.build()

    def action_filter(self):
        box = self.query_one(Input)
        box.display = True
        box.focus()

    def on_input_changed(self, e):
        self.needle = e.value
        self.build()

    def on_input_submitted(self):
        self.query_one(Table).focus()

    def action_escape(self):
        """Clear the filters; with none active, quit."""
        box = self.query_one(Input)
        if not box.display and self.app.show == "all":
            return self.app.exit()
        self.app.show = "all"
        box.value, box.display, self.needle = "", False, ""
        self.query_one(Table).focus()
        self.build()

    def action_browser(self):
        if r := self.current():
            self.app.browse(r["url"], r["name"])

    def action_all_seen(self):
        for r in self.app.repos():
            self.app.set_seen(r["name"], newest(r))
        self.build()

    def action_refresh(self):
        self.app.refresh_data()


class PackageScreen(Screen):
    """Screen 2: pull requests and issues of one package."""

    BINDINGS = [Binding("o", "browser", "browser"), Binding("m", "app.show_next", "mine"),
                Binding("h", "back", "back"), Binding("q,escape", "quit", "quit")]

    def __init__(self, repo_name):
        super().__init__()
        self.repo_name = repo_name
        self.baseline = None
        self.items = {}

    def compose(self):
        yield Static(id="head")
        yield Table()
        yield key_bar("o browser, m mine, h back, q quit", self.app.current_theme.accent)

    def on_mount(self):
        self.query_one(Table).focus()
        self.baseline = self.app.seen.get(self.repo_name)  # markers stay until we leave
        self.refresh_view()
        self.mark_seen()

    def on_resize(self):
        self.refresh_view()

    def repo(self):
        """Current data of this repo (it can change in a background refresh)."""
        return next((r for r in self.app.repos() if r["name"] == self.repo_name), None)

    def mark_seen(self):
        """Store the newest item time as seen, unless a filter hides some of the items."""
        if self.app.show == "all" and (r := self.repo()):
            self.app.set_seen(self.repo_name, newest(r))

    def refresh_view(self):
        """Redraw the rows; items that arrive in a refresh show up as new."""
        r = self.repo()
        if not r:
            return
        r = self.app.only_shown(r)
        owner, name = r["name"].split("/", 1)
        self.query_one("#head", Static).update(Text.assemble(
            (owner + "/", "dim"), (name, "bold"), (self.app.show_label(), f"bold {self.app.current_theme.accent}")))
        acc, w = self.app.current_theme.accent, max(self.app.size.width, 40)
        rows, self.items = [], {}
        for title, part, kind in (("PULL REQUESTS", "prs", "pr"), ("ISSUES", "issues", "is")):
            rows.append(heading(f"{title} ({r[part]['total']})", 6, at=2))
            for i in r[part]["items"]:
                key = f"{kind}:{i['number']}"
                self.items[key] = i
                mark = Text("●", style=f"bold {acc}") if is_new(i, self.baseline) else Text(" ")
                you = Text("assigned " if i["url"] in self.app.mine["assigned"] else "", style=f"bold {acc}")
                you.append("@you" if i["url"] in self.app.mine["mentioned"] else "")
                rows.append((key, [mark, Text(f"#{i['number']}"), Text(clean(i["title"]), no_wrap=True, overflow="ellipsis"),
                                   you, Text(clean(i["author"]), style="dim"), Text(age(i["updated"]))]))
        cols = [("", 1), ("#", 6), ("title", max(w - 61, 20)), ("you", 13), ("author", 16), ("age", 6)]
        self.query_one(Table).fill(cols, rows)

    def on_table_selected(self):
        self.action_browser()

    def action_browser(self):
        if i := self.items.get(self.query_one(Table).key()):
            self.app.browse(i["url"], f"{self.repo_name} #{i['number']}")

    def action_back(self):
        self.mark_seen()
        self.app.pop_screen()

    def action_quit(self):
        self.mark_seen()
        self.app.exit()


# ---- app -----------------------------------------------------------------------------------

class JustRepos(App):
    """The application: holds config, data and seen times; fetches in the background."""

    TITLE = "just-repos"
    CSS = "#status, #head { padding: 0 1; height: 1; } #filter { margin: 0 1; } .keys { padding: 0 1; height: 1; background: $panel; }"
    ENABLE_COMMAND_PALETTE = False

    def __init__(self, demo=False):
        super().__init__()
        self.demo = demo
        self.cfg = {k: [] for k in CONFIG_KEYS}
        self.cfg_error = None
        self.data, self.seen, self.owners_seen = {}, {}, []
        self.mine = {"assigned": [], "mentioned": []}
        self.show = "all"  # or "assigned" or "mentioned"
        self.status, self.errors = "", []
        self.fetching = False

    @property
    def paths(self):
        """Config, seen and cache file paths (looked up each time so tests can change XDG_*)."""
        return (xdg("XDG_CONFIG_HOME", ".config") / "config.toml", xdg("XDG_STATE_HOME", ".local/state") / "seen.json",
                xdg("XDG_CACHE_HOME", ".cache") / "data.json")

    def on_mount(self):
        self.theme = "tokyo-night"
        _, seen_path, cache_path = self.paths
        if self.demo:
            self.cfg = {"owners": ["demo-user", "demo-org"], "pinned": ["demo-org/widgets", "demo-user/notes", "demo-user/quiet"],
                        "hidden": []}
            self.data, self.seen, self.mine = demo_data()
            self.status = "demo data"
        else:
            self.load_cfg()
            state = read_json(seen_path, {})
            self.owners_seen, self.seen = state.get("owners", []), state.get("repos", {})
            cache = read_json(cache_path, {})
            self.data = cache.get("data", {}) if isinstance(cache.get("data"), dict) else {}
            self.mine = cache.get("mine", self.mine)
            self.status = f"cached {cache['fetched']}" if "fetched" in cache else "no data yet"
        self.push_screen(HomeScreen())
        self.refresh_data()

    def load_cfg(self):
        """Read the config file; on a malformed file keep it untouched and show the error."""
        try:
            self.cfg, self.cfg_error = load_config(self.paths[0]), None
        except ConfigError as e:
            self.cfg_error = str(e)

    def repos(self):
        """Repos of all configured owners."""
        return [r for o in self.cfg["owners"] for r in self.data.get(o, [])]

    def is_mine(self, item):
        """Whether the user is assigned to the item or mentioned in it."""
        return item["url"] in self.mine["assigned"] or item["url"] in self.mine["mentioned"]

    def only_shown(self, repo):
        """Copy of a repo with only the items that the `m` filter lets through."""
        if self.show == "all":
            return repo
        parts = {}
        for part in ("prs", "issues"):
            items = [i for i in repo[part]["items"] if i["url"] in self.mine[self.show]]
            parts[part] = {"total": len(items), "items": items}
        return {**repo, **parts}

    def shown_repos(self):
        """Repos for the package list; with the `m` filter on, only those with matching items."""
        repos = [self.only_shown(r) for r in self.repos()]
        return repos if self.show == "all" else [r for r in repos if all_items(r)]

    def show_label(self):
        """Text for the top line that names the active `m` filter."""
        return {"all": "", "assigned": "  only assigned to you", "mentioned": "  only mentioning you"}[self.show]

    def action_show_next(self):
        """Switch between all, assigned and mentioned items."""
        order = ["all", "assigned", "mentioned"]
        self.show = order[(order.index(self.show) + 1) % 3]
        self.redraw()

    def edit_config(self, fn):
        """Re-read the config (it may have been hand edited), apply `fn`, write it back."""
        if self.demo:
            fn(self.cfg)
            return
        self.load_cfg()
        if self.cfg_error:
            self.notify("no change: the config cannot be read", severity="error", markup=False)
            return
        fn(self.cfg)
        save_config(self.paths[0], self.cfg)

    def set_seen(self, name, time):
        """Move the seen time of a repo forward (never back) and store it."""
        if time > self.seen.get(name, ""):
            self.seen[name] = time
            self.save_seen()

    def save_seen(self):
        if not self.demo:
            atomic_write(self.paths[1], json.dumps({"owners": self.owners_seen, "repos": self.seen}, indent=1))

    def browse(self, url, name):
        """Open a GitHub URL and say so (demo: only say so)."""
        try:
            ok = self.demo or open_url(url)
        except OSError as e:
            return self.notify(f"cannot start xdg-open: {e.strerror}", severity="error", markup=False)
        if ok:
            self.notify(f"{'demo: would open' if self.demo else 'Opening'} {name} in the browser", timeout=3, markup=False)
        else:
            self.notify("refused: not a github.com URL", severity="error", markup=False)

    def refresh_data(self):
        """Reload the config and fetch all owners in the background."""
        if self.demo or self.fetching:
            return
        self.load_cfg()
        self.errors = [clean(self.cfg_error)[:200]] if self.cfg_error else []
        if self.cfg_error:
            return self.redraw()
        self.fetching = True
        self.status = self.status.split(" · ")[0] + " · refreshing"
        self.redraw()
        owners = list(self.cfg["owners"])
        Thread(target=self.fetch_all, args=(owners,), daemon=True).start()

    def fetch_all(self, owners):
        """Fetch everything in parallel, then hand the results to the UI thread.

        Runs in daemon threads, which do not hold up quitting the app.
        """
        results = {}

        def run(name, fetch, arg):
            try:
                results[name] = fetch(arg)
            except Exception as e:
                results[name] = str(e) or type(e).__name__
        jobs = [Thread(target=run, args=(o, fetch_owner, o), daemon=True) for o in owners]
        jobs.append(Thread(target=run, args=("", fetch_mine, owners), daemon=True))
        for job in jobs:
            job.start()
        for job in jobs:
            job.join()
        mine = results.pop("")
        if self.is_running:
            self.call_from_thread(self.got_data, results, mine)

    def got_data(self, results, mine):
        """Merge fetched data; whatever failed (then it is an error text) keeps its old value."""
        self.fetching = False
        self.errors = [clean(v)[:80] for v in [*results.values(), mine] if isinstance(v, str)]
        if not isinstance(mine, str):
            self.mine = mine
        ok = {o: v for o, v in results.items() if not isinstance(v, str)}
        for o, repos in ok.items():
            self.data[o] = repos
            if o not in self.owners_seen:  # first time we see this owner: everything counts as seen
                self.owners_seen.append(o)
                self.seen.update({r["name"]: newest(r) for r in repos})
        base = self.status.split(" · ")[0]
        if ok:
            self.save_seen()
            base = f"updated {datetime.now():%H:%M}"
            atomic_write(self.paths[2], json.dumps({"fetched": f"{datetime.now():%H:%M}", "data": self.data,
                                                    "mine": self.mine}))
        self.status = base
        self.redraw()

    def redraw(self):
        """Redraw every open screen."""
        for s in self.screen_stack:
            if not s.is_mounted:
                continue
            if isinstance(s, HomeScreen):
                s.build()
            elif isinstance(s, PackageScreen):
                s.refresh_view()


def main():
    """Parse arguments and run the app."""
    ap = argparse.ArgumentParser(prog="just-repos", description="Open PRs and issues across your GitHub repositories.")
    ap.add_argument("--demo", action="store_true", help="invented data; no network, no files")
    JustRepos(demo=ap.parse_args().demo).run()
