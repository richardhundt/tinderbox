# The log

A log is a durable list of JSON values. It is the first piece of Tinderbox, and it depends on nothing: not on flint-lang, and not on another piece.

**Status, 2026-12-02:** built, with one log, in a SQLite file. Richard has not reviewed the rules.

## The port

```python
log.append(value) -> int            # the offset of the new entry
log.read(start, limit) -> [Entry]   # Entry(offset, value)
log.end() -> int                    # the offset that the next entry gets
log.wait(offset, timeout) -> bool   # True as soon as there is an entry at offset

follow(log, start, timeout=None)    # each entry from start, with what is added later
```

`follow` is written once, over the four functions. A second log, on Kafka, gives the four functions and gets `follow`.

## The rules

Each log keeps these. `tests/log/log_rules.py` has a test for each, written against the port, so that a second log is held to the same tests.

| Rule | |
|---|---|
| LOG-1 | An entry is a JSON value. `append` refuses a value that is not one, with a `ValueError`, and writes nothing. The test: the JSON text of the value, read back, is equal to the value. So a tuple, a member whose name is not a string, a number that is not finite, and a string with half a surrogate pair are refused. |
| LOG-2 | `append` returns the offset of the entry. The first offset is 0, and each next offset is one more. There is no gap. |
| LOG-3 | When `append` returns, the entry is durable, and each reader has it: another handle, another process, and a process that starts later. |
| LOG-4 | An entry never changes and is never removed. The port has no function for it. |
| LOG-5 | `read(start, limit)` returns the entries from the offset `start`, in order, `limit` of them at most. It returns none when `start` is the end or past it. `start` is a whole number of 0 or more, and `limit` of 1 or more. |
| LOG-6 | `end()` is the offset that the next entry gets. It is the count of the entries. |
| LOG-7 | `wait(offset, timeout)` returns `True` as soon as the log has an entry at `offset`, and `False` when it has none after `timeout` seconds. |
| LOG-8 | `follow` gives each entry from its start once, in order, with the entries that are added later by this process or by another. |
| LOG-9 | Appends at the same time, from several threads or several processes, each get an offset of their own. None is lost. |
| LOG-10 | Making a log and opening one are two functions. Making refuses a file that is there. Opening refuses a path with no file, and a file that is not a log. |

A log does not read its entries. What an entry means is its writer's and its readers'.

## The log in a SQLite file

`SqliteLog.create(path)` and `SqliteLog.open(path)`. One table, `entry(offset, value)`, with the JSON text of each value. The file is marked as a log (`application_id`) and has a form number (`user_version`), and `open` checks both.

- **LOG-4 is in the file.** Two triggers refuse an `UPDATE` and a `DELETE` of an entry, also for a program that writes to the file without this package.
- **LOG-9.** Each append is one transaction that takes the write lock, reads the end and inserts there.
- **LOG-7.** An append through the same object wakes a wait at once. An append by another process is seen at the next look; the looks are 50 ms apart.

### What "durable" rests on

| | |
|---|---|
| Run | An entry is there after the process that appended it is killed (`tests/log/test_command_line.py`). |
| Not run | A loss of power. |
| Known limit | The file is in WAL mode with `synchronous = FULL`: a commit returns after the operating system's sync. On Linux that sync reaches the disk. On macOS it does not, unless SQLite's `fullfsync` is on, which this log does not set. Measured on this machine, 2026-12-02: 44 µs for an append as built, 3.45 ms with `fullfsync`. |

## From a shell

One JSON value on each line, in and out. A refusal is one line on the error output and a status of 1.

```bash
python -m tinderbox.log create log.sqlite
echo '{"a": 1}' | python -m tinderbox.log append log.sqlite     # prints 0
python -m tinderbox.log end log.sqlite                           # prints 1
python -m tinderbox.log read log.sqlite --from 0 --limit 10      # {"offset":0,"entry":{"a":1}}
python -m tinderbox.log follow log.sqlite --from 0 --timeout 5   # ends after 5 seconds with no entry
```

## What the port does not have

Each is left out until a piece needs it.

- **An append that holds only if the end is where the writer saw it.** The host puts the sends of one record in order (flint-lang's principle 3). Whether it needs this from the log, or does it in one process, is for the step that builds the host.
- **A name or a key on an entry**, to read the entries of one record without reading the others.
- **Several entries in one append.**
- **Functions for `asyncio`.** The four functions block for a short time. A caller that runs an event loop calls them in a thread.
