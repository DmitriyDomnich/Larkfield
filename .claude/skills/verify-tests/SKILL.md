---
name: verify-tests
description: Verify a finished slice - run every gate and state the observed results, then check from the diff and by experiment that no test was weakened to get to green. Use after /implement finishes a slice, before the developer commits
argument-hint: "[TNN]"
---

Verify the tests of: $ARGUMENTS

Green is not enough: a test can be loosened until it passes no matter what. And a diff that looks
right is not done. Done = every gate run now, its result observed and stated, plus evidence that
the tests still fail when the code is wrong.

## Rules
- You report; you don't fix. No edits to code, tests, config or the spec during the run.
- Experiments happen in a copy in the scratchpad directory, never in the working tree. Never
  stage, commit, stash, checkout, restore or reset: the developer's staged changes stay as they are.
- Only results observed in this run count, not the ones reported earlier in the conversation or the
  spec; a re-run (step 1) also counts the run it follows. If this conversation wrote the code,
  assume its tests are wrong until an experiment says otherwise.
- A gate's result is its own exit code. Never pipe a gate into `tail` / `grep` (the pipe's exit code
  hides a failure): `<gate> > <log> 2>&1; echo "exit=$?"`, then read the log.
- No AWS commands and no live Bedrock runs (`make test-live`, `make eval-*`).

## 1. Scope
- Uncommitted changes: base is `HEAD`. Clean tree: base is where this ticket's branch started: its
  merge base with `origin/dev` or with the previous ticket's branch, whichever is nearer (local `dev`
  may be many tickets behind). `git log --oneline <base>..HEAD` must list only this ticket's commits;
  if it lists others, stop and ask the developer for the base.
- The change is `git diff <base>` plus untracked files (`git ls-files -o --exclude-standard`). Read
  all of it, in parts if the output is cut off.
- From `specs/TNN-*.md`, list the acceptance criteria the change covers and their "Tested by" files.

How much to run:
- **A slice:** every step below.
- **No Python or TypeScript logic changed** (docs, Terraform, reports): steps 2, 4 and 6 only.
- **Re-run after a fix to tests only, in the same conversation:** step 2; step 4 for what changed
  since the last run; step 5 for the mutants that survived, plus those caught by a test the fix
  changed. If the fix touched code, run every step again.

## 2. Run the gates
- Always `make check` (ruff check, ruff format --check, mypy, all tests with coverage). It needs the
  database: `docker compose up -d db`.
- `frontend/` touched: `npm run lint`, `npm run typecheck`, `npm test`, `npm run build`.
- `infra/` touched: `terraform fmt -check -recursive` in `infra/terraform`, `terraform validate` in
  each root under it that uses the changed module.
- Anything else CI runs (`.github/workflows/ci.yml`) for the files touched.

Record for each: command, exit code, the line that proves it (`Success: no issues found in N source
files`, `N passed, N skipped`, coverage %). A gate that could not run is NOT RUN with the reason,
never a pass. Every skipped test gets its reason.

## 3. Compare with the base
Build two copies in the scratchpad: `base` (`git archive <base>`) and `new` (tracked and untracked
files of the working tree). Don't copy `.env`; run with the repo's interpreter from inside the copy
(`<repo>/.venv/bin/python -m pytest -m "not integration" --no-cov -p no:cacheprovider`). First
confirm both copies are green unchanged; otherwise the experiments mean nothing. Run only the
touched packages' tests; `make check` already ran the whole suite.
1. **Lost tests:** `--collect-only -q` of the whole suite in both (integration tests included). Every test id in `base`
   missing from `new` is a rename (name the new id), or a deletion that needs a reason.
2. **Old tests on new code:** `base`'s tests with `new`'s code. Each failure is a changed
   expectation: it needs a spec line that demands the change. None found: WEAKENED.
3. **New tests on old code:** `new`'s tests with `base`'s code. A new or changed test that still
   passes does not test the change: explain it (regression guard, refactor) or report it. Failing
   only on a new argument or import (`TypeError`, collection error) proves nothing; step 5 does.

## 4. Read the diff
Classify every removed or changed line under `tests/` and in test tooling: STRONGER, EQUIVALENT,
REQUIRED (quote the spec line) or WEAKENED. Look for:
- **Assertions:** removed; `==` turned into `in`, `>`, truthiness, `is not None`, `isinstance`;
  exact values turned into ranges or `ANY`; fewer fields or calls compared.
- **Not running:** skip / xfail / `importorskip`, narrowed parametrize, new markers or `-k` /
  `--ignore`, renamed so it is not collected, `.only` / `.skip` in vitest, early `return`.
- **Cannot fail:** assert after a `raise` inside `pytest.raises`, `pytest.raises(Exception)`, `try` /
  `except` around asserts, asserts in a loop over a possibly empty list, `all()` of an empty
  list, a missing `await`, the expected value computed by the code under test.
- **Faked away:** the mock or fake replaces the thing under test, or its default now matches the answer.
- **Values that can't tell right from wrong:** 0, equal numbers for two fields, values equal to the default.
- **Moved goalposts:** `fail_under`, coverage `source` / `omit`, `# pragma: no cover`, `# noqa`,
  `# type: ignore`, ruff / mypy / vitest / tsconfig / CI / Makefile / hook changes, regenerated
  snapshots, edited eval cases, labels or committed reports.
- **Coverage only:** a test that runs code and asserts nothing about its result.

## 5. Break the code
For each acceptance criterion and each changed behaviour, make the smallest wrong change to `new`'s
code a real mistake could make (drop a field, swap two, flip a default, remove the branch), run the
tests that should catch it, restore the file. At most about 10 per slice: each acceptance criterion
first, then defaults, wiring (is it on where production builds it?) and error paths, one per kind of
mistake. Say which changed behaviour got none.
- Keep it fast: each change runs only the unit tests of the touched packages with `-x`; only the
  survivors run again with the integration tests. Run it in the background, one line per change as
  it finishes, and say up front how many changes and roughly how long.
- Killed: name the test that failed, and check it failed on an assertion about that behaviour, not
  on an import or syntax error.
- Survived: a gap; say which assertion or value would kill it. If the change makes no observable
  difference, say it is equivalent.
- Config with no tests (Terraform, YAML): say it is checked by its gate only.

## 6. Report
First line: the verdict.
- **PASS**: all gates ran with exit 0, nothing WEAKENED, no mutant survived that matters.
- **FAIL**: a gate failed, a test was weakened, a test can't fail, or a mutant that matters survived.
  Each with file:line, what is loose, and the fix.
- **UNVERIFIED**: no failure found, but a gate or experiment couldn't run. Say which and the command.

Then: the gates table (command, exit, observed); old / new test counts and lost tests; the diff
classification (WEAKENED first, EQUIVALENT summed up in one line); old-on-new and new-on-old
results; the mutants table (change, killed by / SURVIVED). State what was not checked. Keep the
evidence, drop the narration. Delete the copies.
