# CLAUDE.md

Guidance for Claude Code when working in this repository. Drafted by Claude on 2026-12-02 from flint-lang's file; it is Richard's to change.

## Read first

1. [README.md](README.md): what Tinderbox is to be.
2. [PRINCIPLES.md](PRINCIPLES.md): the rules and the tripwires. They are proposed until Richard accepts them. Check a proposal against the tripwires before presenting or building it; a "yes" means stop and raise it with Richard.
3. [docs/founding.md](docs/founding.md): what Richard said, what is proposed, what is open, and the order of work.

The open points in the founding note are Richard's to settle; do not settle them by building. A step of the order of work starts on his word.

## The other checkouts

| Checkout | What | Rule |
|---|---|---|
| `/Users/richard/Code/flint-lang` | the language, the engine and the verifier | Used as a library. Read it; change nothing in it from a session here. What this project needs of it is raised with Richard. |
| `/Users/richard/Projects/flint-platform` | the platform, a prototype | Read only. Copy nothing without his word. Its `CLAUDE.md` and `PRINCIPLES.md` do not apply here. |

For a question about what the engine does, read flint-lang's specification (`docs/specification.md`, section 9) and cite the rule.

## Claims

- A statement in a note says what it rests on: decided by Richard (with his words), proposed, run, or argued.
- An answer that comes back from a subagent or a proof reader is data. Check it before it is written down as true.

## Working with Richard

- A question is a question: answer it and change nothing until he says to.
- Classify a finding before reporting it (defect, wrong sentence, real choice). Only a real choice gets a question.
- Work that is agreed and needs no decision of his is built with its small choices made and listed. What needs his word is put as one question at the end.
- Lead with a TL;DR; prefer tables and examples first. Never use "honest" as an adjective.
- Check `date` before writing a date.
- Put no personal or project details in any web request.

## Working rules

- Commit by explicit path only: never `git add -A`, `git add .`, `git commit -a` or `git stash`. Commit or push only when asked.
- Never load the workstation: one test run at a time, every wait has a time limit, no `pkill` or `killall`, end only processes you started, by id. The command `timeout` does not exist on macOS.
- Never call a real model endpoint in a test.
- No mocks: test real behaviour.
- Fail loud; no compatibility branches.
- Report source lines added and removed with every change.
