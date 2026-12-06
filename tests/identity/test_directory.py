"""An identity in a directory of its own (``docs/identity.md``, ID-8 and
ID-9): for a deployment that has no knowledge service to keep it."""

from __future__ import annotations

import asyncio
import stat
from pathlib import Path

import pytest

from tinderbox.identity import PRINCIPALS, SECRET, Identity, InvalidTokenError, RoleNotBoundError
from tinderbox.identity.__main__ import main


async def test_id_8_an_identity_lives_in_a_directory_with_its_principals_and_its_secret(tmp_path: Path) -> None:
    where = tmp_path / "who"
    with Identity.create(where) as identity:
        key = await identity.add("alice")
        await identity.bind("alice", "Refund/support")
        token = await identity.token("alice", key)
    # The principal store, and a secret that only its owner can read.
    assert sorted(path.name for path in where.iterdir() if not path.name.endswith(("-wal", "-shm"))) == [PRINCIPALS, SECRET]
    assert stat.S_IMODE((where / SECRET).stat().st_mode) == 0o600 and len((where / SECRET).read_text()) >= 32
    # Opened again: the principals are there, and a token that the first signed is good.
    with Identity.open(where) as again:
        said = await again.claims(token.text)
        assert (said.principal, said.role) == ("alice", "Refund/support")
        assert (await again.token("alice", key)).text != ""
    # A directory that is not empty is not made into one, and one with no secret is no identity.
    with pytest.raises(FileExistsError, match="is not empty"):
        Identity.create(where)
    (tmp_path / "empty").mkdir()
    with pytest.raises(FileNotFoundError, match="has no identity"):
        Identity.open(tmp_path / "empty")
    with pytest.raises(FileNotFoundError, match="has no identity"):
        Identity.open(tmp_path / "nowhere")
    # Another directory has another secret: its tokens are not this one's.
    with Identity.create(tmp_path / "other") as other:
        with pytest.raises(InvalidTokenError):
            await other.claims(token.text)
    assert (tmp_path / "other" / SECRET).read_text() != (where / SECRET).read_text()


def test_id_9_the_principals_of_a_directory_from_a_shell(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    where = str(tmp_path / "who")
    assert main(["create", where]) == 0 and capsys.readouterr().out == ""
    assert main(["add", where, "alice"]) == 0
    key = capsys.readouterr().out.strip()
    assert len(key) >= 32
    assert main(["bind", where, "alice", "Refund/support"]) == 0 and main(["bind", where, "alice", "operator"]) == 0
    assert main(["add", where, "bob"]) == 0
    capsys.readouterr()
    assert main(["principals", where]) == 0 and capsys.readouterr().out.splitlines() == ["alice Refund/support operator", "bob"]

    async def signs_in(with_key: str, role: str) -> str:
        with Identity.open(where) as identity:
            return (await identity.claims((await identity.token("alice", with_key, role)).text)).role

    assert asyncio.run(signs_in(key, "operator")) == "operator"
    # A role that is taken, another key, and a principal that is removed.
    assert main(["unbind", where, "alice", "operator"]) == 0
    with pytest.raises(RoleNotBoundError):
        asyncio.run(signs_in(key, "operator"))
    assert main(["rekey", where, "alice"]) == 0
    new = capsys.readouterr().out.strip()
    assert new != key and asyncio.run(signs_in(new, "Refund/support")) == "Refund/support"
    assert main(["remove", where, "bob"]) == 0 and main(["principals", where]) == 0 and capsys.readouterr().out.splitlines() == ["alice Refund/support"]
    # What is wrong is said, and the command ends with 1.
    for arguments, said in ((["add", where, "alice"], "PrincipalExistsError"), (["bind", where, "nobody", "x"], "UnknownPrincipalError"), (["principals", str(tmp_path / "nowhere")], "FileNotFoundError"), (["create", where], "FileExistsError")):
        assert main(arguments) == 1 and said in capsys.readouterr().err
