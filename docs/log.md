# The log

A log is an append-only, durable sequence of JSON values. It is the first component of Tinderbox and has no internal dependencies: it imports neither `flint-lang` nor any other Tinderbox package (only the CLI entry point `tinderbox.log.__main__` imports Typer).

## The port

```python
log.append(value) -> int            # appends value and returns its 0-based offset
log.read(start, limit) -> [Entry]   # Entry(offset, value)
log.end() -> int                    # next offset to be assigned (equal to entry count)
log.wait(offset, timeout) -> bool   # True as soon as an entry exists at offset

follow(log, start=0, *, timeout=None, batch=100)  # yields entries from start onward, including future appends
```

The `Log` protocol defines four methods (`append`, `read`, `end`, `wait`), and `Entry` pairs an `offset` with its decoded JSON `value` (with `Entry.as_json()` returning `{"offset": self.offset, "entry": self.value}` for JSON-line output). `follow` is implemented once against the `Log` protocol, so any additional backend (such as Kafka) implements the four methods and automatically gets `follow`.

Two validation helpers in `tinderbox.log.port` are shared across backends:

- `serialize_entry(value)` encodes `value` to compact UTF-8 JSON and verifies round-trip equality (`LOG-1`), raising `ValueError` on invalid input.
- `validate_int(name, value, minimum)` validates that `value` is a non-boolean integer greater than or equal to `minimum`, raising `ValueError` otherwise.

## Rules

Every `Log` implementation satisfies these rules. `tests/log/log_rules.py` defines a contract test for each rule against the `Log` protocol so any new backend is verified against the same suite.

| Rule | Guarantee |
|---|---|
| LOG-1 | Every entry is a JSON value. `append` rejects non-JSON values with `ValueError` and writes nothing. Validation checks that deserializing the encoded JSON text reproduces a value equal to the input; tuples, dicts with non-string keys, non-finite numbers, and strings with unpaired surrogates are rejected. |
| LOG-2 | `append` returns the assigned offset. Offsets start at 0 and increment by 1 with no gaps. |
| LOG-3 | When `append` returns, the entry is durable and immediately visible to all readers: other handles, other processes, and processes that start later. |
| LOG-4 | Entries are immutable and cannot be deleted. The `Log` protocol exposes no update or delete operation. |
| LOG-5 | `read(start, limit)` returns up to `limit` entries starting from offset `start`, in offset order. It returns an empty list if `start` is at or past the end of the log. `start` must be an integer >= 0 and `limit` must be an integer >= 1. |
| LOG-6 | `end()` returns the next offset to be assigned, which equals the total number of entries. |
| LOG-7 | `wait(offset, timeout)` returns `True` as soon as an entry exists at `offset`, or `False` if `timeout` seconds elapse first. |
| LOG-8 | `follow` yields each entry from `start` once in offset order, including entries appended later by the same process or another process. |
| LOG-9 | Concurrent appends from multiple threads or processes each receive a distinct offset, and no entry is lost. |
| LOG-10 | Creating a log and opening an existing log are separate operations. Creation fails (`FileExistsError`) if a file already exists at the path; opening fails if no file exists (`FileNotFoundError`) or if the file is not a valid log (`InvalidLogError`). |

The log does not interpret its entries; entry semantics belong to its writers and readers.

## SQLite implementation

`SqliteLog` stores the log in a single SQLite file and provides `SqliteLog.create(path, *, poll=0.05)` and `SqliteLog.open(path, *, poll=0.05)` (along with `close()` and context-manager support). It uses one table, `entry(offset, value)`, storing each entry as JSON text. The file header is tagged with an `application_id` (`0x464C4C47`, ASCII `"FLLG"`) and schema version `user_version` (`1`). `SqliteLog.open` checks both and raises `InvalidLogError` if the file is not a valid Tinderbox log of the expected version.

- **LOG-4 enforced in the database:** two SQLite triggers (`entry_never_changes` and `entry_is_never_removed`) abort any `UPDATE` or `DELETE` on `entry`, even from external tools accessing the file directly.
- **LOG-9 concurrency:** each `append` runs in a `BEGIN IMMEDIATE` transaction that acquires SQLite's write lock, reads the current end offset, and inserts at that offset.
- **LOG-7 wakeups:** an `append` on the same `SqliteLog` instance wakes waiting threads immediately via a condition variable. Appends from other processes are detected on the next poll (every 50 ms by default, controlled by `poll`).

### Durability guarantees

| Category | Details |
|---|---|
| Tested | Appended entries survive killing the writing process (`tests/log/test_command_line.py`). |
| Not tested | Hardware power loss. |
| Known limit | The SQLite database uses WAL mode with `PRAGMA synchronous = FULL`, so commits wait for an OS sync before returning. On Linux this reaches disk; on macOS it does not flush drive caches unless SQLite's `fullfsync` pragma is enabled, which `SqliteLog` does not set. Measured on this machine (2026-12-02): 44 µs per append as built, versus 3.45 ms with `fullfsync`. |

## Command-line interface

The CLI (`python -m tinderbox.log`) reads and writes newline-delimited JSON. Handled errors (`FileExistsError`, `FileNotFoundError`, `InvalidLogError`, `ValueError`) print a single line to stderr and exit with status 1 (argument errors exit with status 2).

```bash
python -m tinderbox.log create log.sqlite
echo '{"a": 1}' | python -m tinderbox.log append log.sqlite     # prints 0
python -m tinderbox.log end log.sqlite                           # prints 1
python -m tinderbox.log read log.sqlite --from 0 --limit 10      # {"offset":0,"entry":{"a":1}}
python -m tinderbox.log follow log.sqlite --from 0 --timeout 5   # exits after 5 seconds with no new entry
```

## Intentionally omitted features

Each feature below is omitted until a higher layer requires it:

- **Compare-and-swap (conditional) append:** an append that succeeds only if the log end still matches an expected offset. The host serializes sends per record (`flint-lang` principle 3); whether to enforce this in the log or in a single host process was deferred to the host design (see [host.md](host.md)).
- **Entry keys or partitions:** indexing entries by record key to avoid scanning unrelated entries.
- **Batch append:** appending multiple entries in a single call.
- **Native `asyncio` methods:** the four `Log` methods are short blocking calls; async callers offload blocking waits to a worker thread.
