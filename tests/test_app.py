import asyncio

import pytest

from just_repos import app as A


def repo(name, pushed="2026-01-01T00:00:00Z", prs=(), issues=()):
    def part(rows):
        return {"total": len(rows), "items": [
            {"number": n, "title": "t", "url": "https://github.com/x", "updated": u, "author": "a"} for n, u in rows]}
    return {"name": name, "url": "https://github.com/" + name, "pushed": pushed, "prs": part(prs), "issues": part(issues)}


@pytest.fixture
def xdg(tmp_path, monkeypatch):
    for v, d in (("XDG_CONFIG_HOME", "c"), ("XDG_STATE_HOME", "s"), ("XDG_CACHE_HOME", "k")):
        monkeypatch.setenv(v, str(tmp_path / d))
    return tmp_path


def run(coro):
    return asyncio.run(coro)


def test_new_rule():
    item = {"updated": "2026-02-01T00:00:00Z"}
    assert A.is_new(item, "2026-01-01T00:00:00Z")
    assert not A.is_new(item, "2026-02-01T00:00:00Z")
    assert A.is_new(item, None)  # repo without a stored time: everything is new


def test_first_run_marks_everything_seen_then_new_items_show(xdg, monkeypatch):
    monkeypatch.setattr(A, "fetch_owner", lambda login: [])
    monkeypatch.setattr(A, "fetch_mine", lambda owners: {"assigned": [], "mentioned": []})
    async def go():
        app = A.JustRepos()
        old = repo("o/r", prs=[(1, "2026-02-01T00:00:00Z")])
        async with app.run_test():
            app.got_data({"o": [old]}, {"assigned": ["u"], "mentioned": []})
            assert app.seen["o/r"] == "2026-02-01T00:00:00Z"
            newer = repo("o/r", prs=[(1, "2026-02-01T00:00:00Z"), (2, "2026-03-01T00:00:00Z")])
            app.got_data({"o": [newer]}, "mentioned: failed")
            assert app.mine["assigned"] == ["u"] and app.errors == ["mentioned: failed"]
            assert A.is_new(newer["prs"]["items"][1], app.seen["o/r"])
            assert not A.is_new(newer["prs"]["items"][0], app.seen["o/r"])
    run(go())


def test_pin_ordering():
    cfg = {"owners": [], "pinned": ["a/two", "a/one", "a/idle"], "hidden": ["a/gone"]}
    repos = [repo("a/one", prs=[(1, "2026-01-01T00:00:00Z")]), repo("a/two"), repo("a/idle"), repo("a/gone", pushed="2027-01-01T00:00:00Z"),
             repo("b/old", pushed="2026-01-01T00:00:00Z", issues=[(1, "2026-01-02T00:00:00Z")]),
             repo("b/new", pushed="2026-05-01T00:00:00Z", issues=[(1, "2026-05-01T00:00:00Z")]),
             repo("b/empty", pushed="2026-09-01T00:00:00Z")]
    pinned, others = A.group(repos, cfg)
    assert [r["name"] for r in pinned] == ["a/two", "a/one", "a/idle"]  # config order, even with zero items
    assert [r["name"] for r in others] == ["b/new", "b/old"]  # by last activity, empty and hidden left out
    assert [r["name"] for r in A.group(repos, cfg, "EMPTY")[1]] == ["b/empty"]


def test_malformed_config_is_kept(xdg, monkeypatch):
    cfg = xdg / "c" / "just-repos" / "config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("owners = [oops\n")
    monkeypatch.setattr(A, "fetch_owner", lambda login: [])
    monkeypatch.setattr(A, "fetch_mine", lambda owners: {"assigned": [], "mentioned": []})

    async def go():
        app = A.JustRepos()
        async with app.run_test() as pilot:
            app.data = {"alice": [repo("alice/a")]}
            app.screen.build()
            await pilot.press("p", "x", "r")
            assert app.cfg_error and "config.toml" in app.cfg_error
            assert app.errors
    run(go())
    assert cfg.read_text() == "owners = [oops\n"
    with pytest.raises(A.ConfigError):
        A.load_config(cfg)


def test_config_written_and_created(xdg, monkeypatch):
    p = xdg / "c" / "just-repos" / "config.toml"

    def no_login():
        raise A.ConfigError("no login")
    monkeypatch.setattr(A, "own_login", no_login)
    with pytest.raises(A.ConfigError):
        A.load_config(p)
    assert not p.exists()  # the next start tries again
    monkeypatch.setattr(A, "own_login", lambda: "alice")
    assert A.load_config(p) == {"owners": ["alice"], "pinned": [], "hidden": []} and p.exists()
    cfg = A.load_config(p)
    cfg["hidden"].append('we"ird/x')
    A.save_config(p, cfg)
    assert A.load_config(p)["hidden"] == ['we"ird/x']


def test_markup_and_control_characters_in_title(xdg):
    async def go():
        app = A.JustRepos(demo=True)
        async with app.run_test() as pilot:
            notes = next(r for r in app.repos() if r["name"] == "demo-user/notes")
            notes["prs"]["items"][1].update(title="[bold red]Markup[/] in a title", author="[x]bob\x1b[31m")
            await pilot.press("j", "enter")
            t = app.screen.query_one(A.Table)
            cells = [dict(t.rows)["pr:11"][2]]
            assert cells[0].plain == "[bold red]Markup[/] in a title" and not cells[0].spans
            author = dict(t.rows)["pr:11"][4]
            assert author.plain == "[x]bob [31m" and "\x1b" not in author.plain
    run(go())
    assert A.clean("a\x1b[31m\nb") == "a [31m b"
    assert not (xdg / "c").exists() and not (xdg / "s").exists() and not (xdg / "k").exists()


def test_only_github_urls_open(monkeypatch):
    calls = []
    monkeypatch.setattr(A.subprocess, "Popen", lambda *a, **k: calls.append(a))
    for bad in ("https://github.com.evil.example/x", "http://github.com/x", "file:///etc/passwd"):
        assert not A.open_url(bad)
    assert not calls
    assert A.open_url("https://github.com/o/r") and len(calls) == 1


def test_screen_flow_and_markers_stay_until_leaving():
    async def go():
        app = A.JustRepos(demo=True)
        async with app.run_test() as pilot:
            home = app.screen
            t = home.query_one(A.Table)
            assert t.key() == "demo-org/widgets"  # first pinned
            await pilot.press("j")
            assert t.key() == "demo-user/notes"
            await pilot.press("J")  # move pinned down
            assert app.cfg["pinned"] == ["demo-org/widgets", "demo-user/quiet", "demo-user/notes"]
            assert t.key() == "demo-user/notes"  # cursor follows the package
            await pilot.press("l")
            assert isinstance(app.screen, A.PackageScreen)
            before = app.seen["demo-user/notes"]
            t2 = app.screen.query_one(A.Table)
            marks = [c[0].plain for k, c in t2.rows if not k.startswith("hdr:")]
            assert marks == ["●", " ", "●"]  # new: PR 3 h, issue 9 h; not PR 50 h
            await pilot.press("j", "j")
            assert t2.key() == "is:10"
            await pilot.press("h")
            assert app.screen is home
            assert app.seen["demo-user/notes"] == before  # newest item time, GitHub's clock
            assert "+" not in dict(t.rows)["demo-user/notes"][1].plain
            await pilot.press("slash", "w", "i", "d")
            assert len(t.rows) == 2  # PINNED heading + widgets
            await pilot.press("escape")
            assert home.needle == ""
    run(go())


def test_mine_filter_and_quit():
    async def go():
        app = A.JustRepos(demo=True)
        async with app.run_test() as pilot:
            t = app.screen.query_one(A.Table)
            assert dict(t.rows)["demo-org/widgets"][3].plain == "3"
            assert dict(t.rows)["demo-user/notes"][3].plain == ""
            before = app.seen["demo-org/widgets"]
            await pilot.press("m")
            assert app.show == "assigned" and len(t.rows) == 2  # PINNED heading + widgets
            await pilot.press("l")
            keys = [k for k, _ in app.screen.query_one(A.Table).rows]
            assert [k for k in keys if not k.startswith("hdr:")] == ["is:10", "is:11"]
            await pilot.press("h")
            assert app.seen["demo-org/widgets"] == before  # a filtered view hides items: not seen
            await pilot.press("escape")
            assert app.show == "all" and app.is_running
            await pilot.press("l", "escape")
        assert app.seen["demo-org/widgets"] > before and not app.is_running
    run(go())


def test_table_paging_scrolling_and_click():
    async def go():
        app = A.JustRepos(demo=True)
        async with app.run_test(size=(80, 6)) as pilot:  # 3 rows visible under the column header
            t = app.screen.query_one(A.Table)
            await pilot.press("pagedown")
            assert t.key() == "demo-user/old-tool" and t.scroll_offset.y == len(t.rows) - 3
            await pilot.press("j")
            assert t.key() == "demo-user/old-tool"
            await pilot.press("pageup")
            assert t.key() == "demo-org/widgets" and t.scroll_offset.y == 0  # PINNED is visible again
            await pilot.click(A.Table, offset=(5, 3))
            assert t.key() == "demo-user/notes" and app.screen.query(A.Table)
            await pilot.click(A.Table, offset=(5, 3))
            await pilot.pause()
            assert isinstance(app.screen, A.PackageScreen)
    run(go())
