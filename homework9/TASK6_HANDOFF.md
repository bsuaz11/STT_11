# HW9 Task 6 (git flow): handoff to Brett

Tasks 1–5 are done; see [README.md](README.md). Task 6 is the git-flow evidence. You author it because you're the repo admin; Megan (or Hannah) approves, since the approver must not be the PR's author.

**What the grader wants:** `main` and `develop` protected; one feature merged into `develop` by a PR that uses the what / why / how tested / rollback template, with **a red CI run then a green one on the same PR** and a non-author approval; a release tagged **v1.1.0** with its `CHANGELOG.md` line; a **hotfix** off `main`, tagged as a PATCH (**v1.1.1**), merged back into `develop`. Submit the PR link, `git tag -n1`, and `git log --graph --oneline --decorate --all`. The feature must sit behind a flag that is **OFF by default**, with a test proving the OFF path is unchanged.

Setup on a fresh machine: `pip install -r requirements.txt pytest-cov` (on an Intel Mac, add `--prefer-binary` if `pyarrow` fails to build). Run the tests with `PYTHONPATH=engine:. python -m pytest tests/ -q`.

---

## 0. Get Megan's work onto `main` (before turning on protection)

Merge the PR **`megan_branch` → `main`** (HW9 Tasks 1–5). Also decide on Hannah's open PR #37 before `develop` is cut.

## 1. Protect `main` and `develop`

Create `develop` first, so the rule has something to attach to:

```bash
git checkout main && git pull
git checkout -b develop && git push -u origin develop
```

Then on GitHub: **Settings → Branches → Add branch protection rule** (or **Rules → Rulesets**). Do it once for `main` and once for `develop`:
- Require a pull request before merging, with **1 approval**
- Require status checks to pass, and pick **`test`** (the job in `checks.yml`)
- Do not allow bypassing the settings, so it applies to admins too

Take a screenshot of each rule.

## 2. The feature PR: `feature/order-notional-cap` → `develop`

**Feature (tiny, flag OFF by default):** an optional per-order notional cap in `gate()`, set by `STT_MAX_ORDER_NOTIONAL` (dollars; unset or `0` = off).

In `team/trader.py`, next to `MAX_ORDER_SHARES`:

```python
# HW9 feature flag: per-order notional cap in dollars. Unset/0 = OFF (unchanged).
MAX_ORDER_NOTIONAL = float(os.environ.get("STT_MAX_ORDER_NOTIONAL", "0") or 0)
```

In `gate()`, right after the `MAX_ORDER_SHARES` check (`if qty > MAX_ORDER_SHARES: …`):

```python
        if MAX_ORDER_NOTIONAL > 0 and not closing and qty * px > MAX_ORDER_NOTIONAL:
            qty, cut = int(MAX_ORDER_NOTIONAL // px), f"order notional cap ${MAX_ORDER_NOTIONAL:,.0f}"
```

**Tests** (`tests/test_hw_feature_flag.py`):
- **OFF path unchanged:** with the env var unset, `gate()` returns exactly the same orders as without the feature, across a parametrized set (small buy, 500-share buy, sell, closing order).
- **ON:** with `monkeypatch.setattr(team.trader, "MAX_ORDER_NOTIONAL", 10_000)`, a 100-share order at $300 is cut to 33 shares, and a closing order is never cut.
- Copy the `bot` fixture and `FakeMarket` from `tests/test_hw_finale_suite.py`.

**Red then green, honestly (test first):**

```bash
git checkout develop && git pull && git checkout -b feature/order-notional-cap
# commit 1: the tests only (the ON test fails: nothing implements the flag yet)
git add tests/test_hw_feature_flag.py && git commit -m "Feature flag: tests for an optional per-order notional cap (OFF by default)"
git push -u origin feature/order-notional-cap
gh pr create --base develop --title "Optional per-order notional cap behind STT_MAX_ORDER_NOTIONAL (off by default)" --body-file pr_body.md
#   -> CI on the PR goes RED
# commit 2: the implementation
git add team/trader.py && git commit -m "Feature flag: per-order notional cap in gate(), off unless STT_MAX_ORDER_NOTIONAL is set"
git push
#   -> CI on the same PR goes GREEN
```

**`pr_body.md`** (the required template):

```markdown
## What
Optional per-order notional cap in `MyTrader.gate()`, behind `STT_MAX_ORDER_NOTIONAL` (dollars). OFF by default.

## Why
A fat-finger guard in dollars, on top of the 500-share cap: 500 shares of a $700 stock is $350k in one IOC.

## How tested
`tests/test_hw_feature_flag.py`: with the flag OFF, gate() output is identical to before across buys, sells and closes; with it ON, a $30k order is cut to the cap and a closing order is never cut. Full suite and coverage floor in CI.

## Rollback
Unset `STT_MAX_ORDER_NOTIONAL` (instant, no deploy). To remove the code, revert the merge commit on `develop`.
```

Then **Megan approves**: the PR → Files changed → Review changes → Approve. Merge with **"Create a merge commit"** (not squash), so the graph shows the branch.

## 3. Release v1.1.0: `develop` → `main`

```bash
git checkout develop && git pull && git checkout -b release/v1.1.0
```

Create `CHANGELOG.md`:

```markdown
# Changelog

## v1.1.0 (2026-12-XX)
HW9: pytest suite (failure injection, async, sim integration, determinism), kill switch first in on_tick with tests, CI with a 70% coverage floor and sim smoke, offline risk-adjusted run, run-book; fixes for NaN-priced and stale-quote orders; optional per-order notional cap (STT_MAX_ORDER_NOTIONAL, off by default).
```

```bash
git add CHANGELOG.md && git commit -m "Release v1.1.0: changelog" && git push -u origin release/v1.1.0
gh pr create --base main --title "Release v1.1.0" --body "Release of develop: see CHANGELOG.md."
# Megan approves -> merge (merge commit)
git checkout main && git pull
git tag -a v1.1.0 -m "v1.1.0: HW9 release (tests, kill switch, CI, run-book, notional-cap flag)"
git push origin v1.1.0
# bring main back into develop
gh pr create --base develop --head main --title "Back-merge v1.1.0 into develop" --body "Keeps develop level with the release."
# Megan approves -> merge
```

## 4. Hotfix v1.1.1: off `main`, merged back into `develop`

A real one: CI shows a "Node.js 20 is deprecated" warning for `actions/checkout@v4` and `actions/setup-python@v5`.

```bash
git checkout main && git pull && git checkout -b hotfix/v1.1.1
# .github/workflows/checks.yml: actions/checkout@v4 -> @v5, actions/setup-python@v5 -> @v6
# CHANGELOG.md, above v1.1.0:  ## v1.1.1 (2026-12-XX)  CI: move to Node 24 actions (checkout v5, setup-python v6).
git commit -am "Hotfix v1.1.1: CI actions on Node 24 (checkout v5, setup-python v6)"
git push -u origin hotfix/v1.1.1
gh pr create --base main --title "Hotfix v1.1.1: CI actions on Node 24" --body "What/why: clears the Node 20 deprecation warning. How tested: CI green on this PR. Rollback: revert the merge commit."
# Megan approves -> merge
git checkout main && git pull
git tag -a v1.1.1 -m "v1.1.1: hotfix, CI actions on Node 24"
git push origin v1.1.1
gh pr create --base develop --head hotfix/v1.1.1 --title "Merge hotfix v1.1.1 into develop" --body "Back-merge of the hotfix."
# Megan approves -> merge
```

## 5. Evidence for the submission

```bash
git fetch --all --tags
git tag -n1 > homework9/git_tags.txt
git log --graph --oneline --decorate --all > homework9/git_graph.txt
```

Collect:
- screenshots of the feature PR's checks (red, then green) and its approval
- screenshots of the two protection rules

Then add a **"6. Git flow"** section to `homework9/README.md` with the PR link, the two tag lines and the graph, and mark row 6 done.
