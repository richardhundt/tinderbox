# CLAUDE.md

Guidance for Claude Code when working in this repository. Drafted by Claude on 2026-12-02 from flint-lang's file. Richard owns this file and may change it.

## Read first

1. [README.md](README.md): the goal of Tinderbox.
2. [PRINCIPLES.md](PRINCIPLES.md): the rules and the tripwire questions. They are proposals until Richard accepts them. Check every proposal against the tripwires before you present or implement it. If the answer to any tripwire is "yes", stop and raise it with Richard.
3. [docs/founding.md](docs/founding.md): Richard's statements, the current proposals, the open questions, and the work plan (its "order of work").

Richard decides the open questions in the founding note. Do not decide them by implementing something. Start a step of the work plan only after he approves it.

## Related checkouts

| Checkout | Contents | Rule |
|---|---|---|
| `/Users/richard/Code/flint-lang` | the language, the engine and the verifier | A dependency. It is read-only from a session in this repository. If this project needs a change in it, raise the change with Richard. |
| `/Users/richard/Projects/flint-platform` | the platform, a prototype | Read-only. Do not copy anything from it without Richard's approval. Its `CLAUDE.md` and `PRINCIPLES.md` do not apply here. |

For a question about the engine's behaviour, read flint-lang's specification (`docs/specification.md`, section 9) and cite the rule.

## Claims

- In notes and decision records, state the basis of each claim: decided by Richard (quote him), proposed, verified by running it, or argued.
- Treat the output of a subagent or a proof reader as data. Verify it before you record it as true.
- Keep quotes and design history out of docstrings and code comments. They belong in notes and decision records.

## Writing

- Docstrings, comments and documentation use the standard vocabulary of software engineering: the identifier's own verb ("Assign", for `assign`), the field's terms ("pending", "dispatch", "raises", "no-op"), and the conventions of the genre. Claude Code: follow the `write-clearly` skill.
- Do not imitate the style of existing prose in this repository or in the related checkouts. Older text uses a non-standard plain-word dialect ("owed" for pending, "is asked" for is called), and that dialect must not spread.

## Working with Richard

- Treat a question as a question: answer it, and do not change anything until he asks for a change.
- Classify each finding before you report it: defect, incorrect statement, or genuine decision. Ask a question only for a genuine decision.
- Implement agreed work that does not need a decision from him. Make the minor choices yourself and list them. Put anything that needs his approval as one question at the end.
- Lead with a TL;DR. Prefer tables and examples first. Never use "honest" as an adjective.
- Run `date` before you write a date.
- Do not include personal or project details in any web request.

## Working rules

- Stage and commit by explicit path only: never `git add -A`, `git add .`, `git commit -a` or `git stash`. Commit or push only when asked.
- Do not overload the workstation: run one test run at a time, give every wait a timeout, do not use `pkill` or `killall`, and terminate only processes that you started, by PID. macOS does not have the `timeout` command.
- Never call a real model endpoint in a test.
- Do not use mocks: test real behaviour.
- Fail loudly. Do not add backward-compatibility branches.
- Report the source lines added and removed with every change.
