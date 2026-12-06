# Decision records

Short records for architectural decisions worth defending later. Use [template.md](template.md) for all new records.

## Characteristics of a decision record

Summarized from [template.md](template.md):

| Aspect | Rule |
|---|---|
| **Usually records a "no"** | "We will not build X", naming the existing primitive that already covers the need. |
| **Written after the decision** | Captures a settled decision; it is not a design brief or RFC for proposed work. |
| **Concise** | Context, decision, consequences—roughly half a page. |
| **Explicit revisit condition** | Ends with a **revisit-if**: the concrete condition that would reopen the decision. |
| **Two possible statuses** | `accepted`, or `superseded by` the replacement record. |

## When not to write a record

Also from the template—skip an ADR for:

- a layout or UI tweak;
- a library choice already evident in the code;
- the fact that a change shipped.

Code and git history already record what was built. An ADR captures what the code cannot show: what was intentionally omitted and why.

## Writing a record

1. **Decide first.** Maintainers settle open architectural questions before a record is written.
2. **Copy the template** to `NNNN-short-title.md` in this directory, where `NNNN` is the next four-digit sequence number starting at `0001` and the title names the rejected option.
3. **Complete all three sections** (context, decision, consequences) with links to the relevant code and docs, stating the rationale and revisit condition clearly.
4. **Register it in the table below.**
5. **Link it from [primitives.yaml](../architecture/primitives.yaml):** add its repository-relative path (`docs/contributing/decisions/NNNN-short-title.md`) to the `adrs` list of every affected primitive.

## Updating or superseding a record

- Once `accepted`, do not edit a record except to fix typos or broken links.
- To reverse a decision, write a new record. Update the old record's status to `superseded by [NNNN](./NNNN-slug.md)` without altering the rest of its text, and replace the old path with the new one in every affected primitive in `primitives.yaml`.
- Superseded records remain as historical context, not active guidance.

## Earlier decisions

Early design decisions live in [the founding note](../../founding.md) and in each package doc's design choices and "Known limits" sections. They remain there rather than being backfilled as ADRs.

## Records

| Number | Decision | Status | Date |
|---|---|---|---|
| [0001](0001-the-dispatcher-does-not-wait-for-the-knowledge-base.md) | The dispatcher does not wait for the knowledge base. Defines the consistency model and documents the optional wait-for-offset strengthening left out. | accepted | 2026-12-03 |
| [0002](0002-a-trajectory-is-not-in-the-log.md) | A trajectory is not in the log. Per-turn agent activity is stored beside the log by a plugin, keyed by turn. | accepted | 2026-12-04 |

## Relationship to the primitives map

[primitives.yaml](../architecture/primitives.yaml) maps the system's core primitives—each with its group, summary, code roots, docs, and governing `adrs`.

- **A rejection ADR names the covering primitive** ("we will not build X because primitive Y covers it") and registers its repository-relative path under that primitive's `adrs`.
- **Link only active records.** When an ADR is superseded, update all referencing entries in `primitives.yaml` in the same change.
- **Keep ADRs under `adrs`, never `docs`.**
- **If no primitive covers the need,** either a primitive is genuinely missing and should be built, or the requirement is out of scope and the ADR states that directly.
- **Automated validation:** `tests/test_primitives.py` checks that `primitives.yaml` parses cleanly, matches the expected schema, uses valid group IDs, and references only existing file paths. Checking for stale links to superseded ADRs is still manual.
