"""just-repos: open pull requests and issues across your GitHub repositories."""


def main():
    """Entry point for the `just-repos` command."""
    from just_repos.app import main as _main

    _main()
