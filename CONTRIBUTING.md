# Contributing

Thanks for wanting to help. A few things first.

## Licence and CLA

afkLite is **source-available** under [PolyForm Shield 1.0.0](LICENSE), not open source.

Every contributor signs the [Contributor License Agreement](CLA.md) once. You keep your copyright; the CLA lets the project ship your work under its licence today and under other terms later (for example a commercial edition). The CLA bot asks on your first pull request; reply with the sentence it gives you. A pull request can't be merged until it's signed.

## Before you open a pull request

- Open an issue first for anything larger than a small fix, so we agree on the approach before you spend time on it.
- Keep the scope tight: one change per pull request.
- No new third-party runtime dependencies without discussing it in the issue first.
- It must work on Windows, macOS and Linux.
- Tests: `pip install -e . pytest && python -m pytest -q tests/unit`. Add a test for any bug fix or new behaviour.
- New config options go in `src/agentickit/settings_schema.py`; then run `python tools/gen_config_ref.py` so CONFIG.md stays in sync (CI checks it).
- Note the change in `CHANGELOG.md` under an "Unreleased" heading.

## How a pull request lands

1. **Fork** the repo (you have read access, so you can't push here) and open a pull request from your fork.
2. **CI waits** until the maintainer approves it for your pull request, then runs the tests on Ubuntu and Windows.
3. **Nothing is merged in this repo.** This repo is a snapshot of the main one. The maintainer reviews your change, brings it into the main repo, and tests it there on every OS. It then ships in the next preview update.
4. Your pull request is then closed with a link to the update that contains it, and you're credited in `CHANGELOG.md`.

## Reporting bugs

Use the **Bug** issue template. Include: OS, Python version, `claude --version`, `afk --version`, what you ran, what you expected and what happened. Strip tokens, paths and anything private from logs before pasting them.

## Security issues

See [SECURITY.md](SECURITY.md).
