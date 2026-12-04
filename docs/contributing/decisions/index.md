# Decision records

One short record for each decision that is worth defending later. The template is [template.md](template.md), which is Richard's, word for word.

**Status, 2026-12-03:** the discipline was set up on 2026-12-02 at Richard's word, with the list of primitives that a record names. The first record is of 2026-12-03.

## What a record is

Taken from the template:

| Point | |
|---|---|
| **The usual record is a no.** | "We will not build X", with the name of the existing primitive that covers the need. |
| **It is written after the decision.** | It records what was decided. It is not a design brief for a change that is still to come. |
| **It is short.** | Context, decision, consequences. Half a page is enough. |
| **It says when to reopen it.** | The consequences end with a **revisit-if**: the concrete condition that would bring the question back. |
| **It has one of two statuses.** | `accepted`, or `superseded by` the record that replaced it. |

## When not to write one

Also from the template. Not for:

- a layout or UI tweak;
- a library pick that the code already encodes;
- the fact that a change shipped.

Those are read from the code and its history. A record is for what the code cannot show: the thing that was left out, and why.

## How to write one

The steps below are Claude's, for Richard to change.

1. **Decide first.** A question that is Richard's is put to him. The record is written when he has answered.
2. **Copy the template** to `NNNN-short-title.md` in this folder. `NNNN` is the next number, four digits, from `0001`. The title names the no.
3. **Fill the three sections,** with links to the code or the document that the decision is about. Where the decision is Richard's, his words are quoted with the date.
4. **Add it to the list below.**
5. **Add its path to the primitive's `adrs`** in [primitives.yaml](../architecture/primitives.yaml), as the template says: the path from the root of the repository, `docs/contributing/decisions/NNNN-short-title.md`.

## Changing a record

- A record that is accepted is not edited, beyond a fault of spelling or a link that moved.
- A decision that is reversed gets a new record. The old one's status becomes `superseded by [NNNN](./NNNN-slug.md)`, and nothing else in it changes. Each primitive that listed the old record lists the new one.
- A record that is superseded is history. It is not an instruction.

## What came before

The decisions of the first days are in [the founding note](../../founding.md), with Richard's words and the dates, and in the "Choices" and "Known limits" of each package's document. They stay there. None of them has been written again as a record here.

## The records

| Number | Decision | Status | Date |
|---|---|---|---|
| [0001](0001-the-dispatcher-does-not-wait-for-the-knowledge-base.md) | The dispatcher does not wait for the knowledge base. It states the consistency model, and the strengthening that was left out. | accepted | 2026-12-03 |
| [0002](0002-a-trajectory-is-not-in-the-log.md) | A trajectory is not in the log. What an agent did inside a turn is kept beside the log, by a plugin, under the name of the turn. | accepted | 2026-12-04 |

## The primitives

[primitives.yaml](../architecture/primitives.yaml) is a small map of the system: each primitive with its group, a summary, the roots of its code, its documents, and under `adrs` the records that define or shape it. Its shape is Richard's.

- **A record that says no names a primitive:** "we will not build X, because this covers it". Its path goes in that primitive's `adrs`, from the root of the repository.
- **Only the current record is listed.** When a record is superseded, the entries that named it name the new one, in the same change.
- **A record goes in `adrs`, never in `docs`.**
- **If no primitive covers the need,** the answer is not a no of this kind. Either something is missing and is built, or the need is out of scope and the record says so plainly.
- **Nothing checks the file yet.** A path that is missing, superseded or in the wrong place is found by reading.

Which primitives there are, their groups and their code roots are Claude's first cut (2026-12-02) and Richard's to change.
