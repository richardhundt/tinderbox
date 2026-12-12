"""The knowledge service (``docs/server.md``, SERVICE-1 to SERVICE-8).  No
key and no token is printed here."""

from __future__ import annotations

import copy
import json
import stat
from pathlib import Path
from typing import Any

import pytest
from service_data import SHOP
from charter.model.models import RuleBroken

from tinderbox.gate import Gate, Scopes, SqliteGrantStore, UnknownNounError, UnknownRoleError
from tinderbox.identity import Identity, InvalidCredentialsError, InvalidTokenError, RoleNotBoundError, SqlitePrincipalStore, Tokens
from tinderbox.knowledge import KnowledgeBase, Ontology, SchemaViolationError, SqliteStore
from tinderbox.service import OWNED, KnowledgeService, PermissionDeniedError, RoleRemovedError
from tinderbox.service.__main__ import main


async def test_service_1_a_deployment_is_a_directory_with_a_file_for_each_store_and_a_secret(tmp_path: Path) -> None:
    where, ontology = tmp_path / "deployment", Ontology.model_validate(SHOP)
    with KnowledgeService.create(where, ontology) as made:
        files = sorted(file.name for file in where.iterdir() if not file.name.endswith(("-wal", "-shm")))
        assert files == ["grants.sqlite", "knowledge.sqlite", "principals.sqlite", "token.secret"]
        # Only its owner reads the secret, and it is long enough to sign with.
        assert stat.S_IMODE((where / "token.secret").stat().st_mode) == 0o600 and len((where / "token.secret").read_text()) == 64
        key = await made.administration.add("loader")
        await made.administration.bind("loader", "loader")
        token = await made.token("loader", key)
    with KnowledgeService.open(where) as again:
        # Nothing is handed over: the ontology is the store's, and the secret is the directory's.
        assert again.knowledge.ontology == ontology and (await again.claims(token.text)).principal == "loader"
        # The gate has the entity types as its nouns, and is told of the nouns that are the three components' own.
        assert again.gate.nouns == {"Customer", "Order", "Ticket"} and again.gate.owned == OWNED
        assert OWNED == {"knowledge": {"ontology", "marks", "silver", "gold"}, "gate": {"grants"}, "identity": {"principals"}}
    with pytest.raises(FileExistsError, match="is not empty"):
        KnowledgeService.create(where, ontology)
    with pytest.raises(FileNotFoundError, match="is no deployment"):
        KnowledgeService.open(tmp_path)
    # An entity type can have any name: a component's own noun has its component before a dot, and the label of a type has no dot.
    same = {"entity_types": [{"label": "grants", "properties": [{"name": "id", "identity": True}]}]}
    with KnowledgeService.create(tmp_path / "other", Ontology.model_validate(same)) as other:
        await other.administration.grant("loader", "grants:read")
        assert (await other.scopes("loader")).allows("read", "grants") and not (await other.scopes("loader")).allows("read", "gate.grants")
        await other.administration.grant("loader", "gate.grants:read")
        assert (await other.scopes("loader")).allows("read", "gate.grants")
        # A noun of a component that the gate was told of is one that the component has; of another owner it is not checked.
        with pytest.raises(UnknownNounError, match="'gate.grant' of 'gate.grant:read' is not a noun of 'gate': it has grants"):
            await other.administration.grant("loader", "gate.grant:read")
        with pytest.raises(UnknownNounError, match="'knowledge.mark' of 'knowledge.mark:write' is not a noun of 'knowledge': it has gold, marks, ontology"):
            await other.administration.grant("loader", "knowledge.mark:write")
        await other.administration.grant("loader", "elsewhere.thing:read")


async def test_service_2_a_principal_signs_in_and_sees_the_knowledge_as_its_role_may(service: KnowledgeService) -> None:
    admin = service.administration
    key = await admin.add("desk-agent")
    await admin.bind("desk-agent", "Refund/support")
    await admin.grant("Refund/support", "Order:read")
    token = await service.token("desk-agent", key, "Refund/support")
    claims = await service.claims(token.text)
    assert (claims.principal, claims.role) == ("desk-agent", "Refund/support")
    seen = await service.for_role(claims.role)
    assert (await seen.get("Order", "O-1")).properties["price"] == "89.90"
    with pytest.raises(PermissionDeniedError, match="Customer:read"):
        await seen.get("Customer", "C-1")
    with pytest.raises(InvalidCredentialsError):
        await service.token("desk-agent", "not the key")
    with pytest.raises(RoleNotBoundError):
        await service.token("desk-agent", key, "Refund/finance")
    with pytest.raises(InvalidTokenError):
        await service.claims("not a token")
    # A grant that is taken is gone from the next view; the token is as good as before.
    await admin.revoke("Refund/support", "Order:read")
    with pytest.raises(PermissionDeniedError, match="Order:read"):
        await (await service.for_role(claims.role)).get("Order", "O-1")
    assert (await service.claims(token.text)).role == "Refund/support"


async def test_service_3_the_administration_is_behind_three_nouns_of_its_own(service: KnowledgeService, document: Any) -> None:
    admin = service.administration
    for role, scopes in (("auditor", ["gate.grants:read", "identity.principals:read"]), ("registrar", ["identity.principals:write"]), ("warden", ["gate.grants:*", "knowledge.ontology:write"])):
        for scope in scopes:
            await admin.grant(role, scope)
    auditor, registrar, warden = await service.administer("auditor"), await service.administer("registrar"), await service.administer("warden")

    assert "Refund/support" in await auditor.roles() and "auditor" in await auditor.grants() and await auditor.stale() == []
    assert await auditor.principals() == []
    for asked, takes in (
        (auditor.grant("auditor", "Order:read"), "gate.grants:write"),
        (auditor.revoke("auditor", "gate.grants:read"), "gate.grants:write"),
        (auditor.load(document), "gate.grants:write"),
        (auditor.forget("Refund"), "gate.grants:write"),
        (auditor.add("x"), "identity.principals:write"),
        (auditor.rekey("x"), "identity.principals:write"),
        (auditor.remove("x"), "identity.principals:write"),
        (auditor.bind("x", "auditor"), "identity.principals:write"),
        (auditor.unbind("x", "auditor"), "identity.principals:write"),
        (auditor.replace_ontology(service.knowledge.ontology), "knowledge.ontology:write"),
        (registrar.principals(), "identity.principals:read"),
        (registrar.roles(), "gate.grants:read"),
        (registrar.grants(), "gate.grants:read"),
        (registrar.stale(), "gate.grants:read"),
    ):
        with pytest.raises(PermissionDeniedError, match=f"it takes {takes}"):
            await asked

    key = await registrar.add("desk-agent")
    await registrar.bind("desk-agent", "Refund/support")
    assert [(one.name, one.roles) for one in await auditor.principals()] == [("desk-agent", ("Refund/support",))]
    assert await registrar.rekey("desk-agent") != key
    await registrar.unbind("desk-agent", "Refund/support")
    await registrar.remove("desk-agent")
    await warden.grant("Refund/support", "Order:read")
    await warden.revoke("Refund/support", "Order:read")
    await warden.forget("Refund")
    assert await warden.load(document) == "Refund" and len(await warden.roles()) == 5
    await warden.replace_ontology(service.knowledge.ontology)


async def test_service_4_a_star_is_every_entity_type_and_none_of_the_services_own_nouns(service: KnowledgeService) -> None:
    admin = service.administration
    await admin.grant("loader", "*:*")
    loader = await service.administer("loader")
    # Whoever may write every type may not grant itself the rest.
    for asked in (loader.grant("loader", "gate.grants:write"), loader.add("x"), loader.replace_ontology(service.knowledge.ontology), loader.roles(), loader.principals()):
        with pytest.raises(PermissionDeniedError):
            await asked
    assert (await (await service.for_role("loader")).get("Order", "O-1")).id == "O-1"
    # And the service's own nouns say nothing of the knowledge.
    await admin.grant("warden", "gate.grants:*")
    with pytest.raises(PermissionDeniedError, match="Order:read"):
        await (await service.for_role("warden")).get("Order", "O-1")
    assert await service.scopes("warden") == Scopes(["gate.grants:*"])


async def test_service_5_the_ontology_is_replaced_and_the_nouns_of_the_gate_follow(service: KnowledgeService) -> None:
    admin = service.administration
    await admin.grant("Refund/support", "Ticket:read")
    with pytest.raises(ValueError, match="'Return' of 'Return:read' is not a noun here"):
        await admin.grant("Refund/support", "Return:read")
    wider = copy.deepcopy(SHOP)
    wider["entity_types"].append({"label": "Return", "properties": [{"name": "return_id", "identity": True}]})
    await admin.replace_ontology(Ontology.model_validate(wider))
    await admin.grant("Refund/support", "Return:read")
    assert (await service.for_role("Refund/support")).ontology == Ontology.model_validate(wider)
    # What is there has to fit: a ticket is there, so its type stays.
    gone = copy.deepcopy(wider)
    gone["entity_types"] = [one for one in gone["entity_types"] if one["label"] != "Ticket"]
    gone["relationships"] = [gone["relationships"][0]]
    with pytest.raises(SchemaViolationError, match="Ticket 'T-1'"):
        await admin.replace_ontology(Ontology.model_validate(gone))
    assert service.knowledge.ontology == Ontology.model_validate(wider) and await admin.stale() == []
    # With the ticket deleted the type can go, and the grant on it is stale.
    await service.knowledge.delete("Ticket", "T-1")
    await admin.replace_ontology(Ontology.model_validate(gone))
    assert await admin.stale() == [("Refund/support", "Ticket:read")] and "Ticket" not in service.gate.nouns


async def test_service_6_a_protocol_is_loaded_with_its_verdict_and_a_role_is_one_that_the_gate_has(service: KnowledgeService, document: Any) -> None:
    admin = service.administration
    assert await admin.roles() == ["Refund/carrier", "Refund/customer", "Refund/finance", "Refund/payments", "Refund/support"]
    unshown = copy.deepcopy(document)
    unshown["head"]["verdicts"] = []
    with pytest.raises(RuleBroken, match="is not shown safe"):
        await admin.load(unshown)
    key = await admin.add("desk-agent")
    with pytest.raises(UnknownRoleError, match="'clerk' is not a role of protocol 'Refund'"):
        await admin.bind("desk-agent", "Refund/clerk")
    await admin.bind("desk-agent", "Refund/support")
    await admin.bind("desk-agent", "loader")
    token = await service.token("desk-agent", key, "Refund/support")
    # The protocol is forgotten: the token is read, and its role is no role.
    await admin.forget("Refund")
    role = (await service.claims(token.text)).role
    for asked in (service.for_role(role), service.administer(role), service.scopes(role)):
        with pytest.raises(RoleRemovedError, match="'Refund/support' is no role any more") as gone:
            await asked
        assert isinstance(gone.value, PermissionError)


async def test_service_7_a_service_is_made_from_the_components_whatever_their_stores_are(tmp_path: Path) -> None:
    with SqliteStore.create(tmp_path / "a.db") as knowledge, SqliteGrantStore.create(tmp_path / "b.db") as grants, SqlitePrincipalStore.create(tmp_path / "c.db") as principals:
        made = KnowledgeService(
            KnowledgeBase.create(knowledge, Ontology.model_validate(SHOP)),
            Gate(grants, nouns=()),
            Identity(principals, Tokens(Tokens.new_secret())),
        )
        await made.administration.grant("loader", "Order:*")
        key = await made.administration.add("loader")
        await made.administration.bind("loader", "loader")
        seen = await made.for_role((await made.claims((await made.token("loader", key)).text)).role)
        assert (await seen.put("Order", {"order_id": "O-1", "price": "1.00"})).id == "O-1"
        # It did not open the stores, so it does not close them.
        made.close()
        assert principals.principals() == ["loader"]


async def test_service_8_the_operators_commands(tmp_path: Path, document: Any, capsys: pytest.CaptureFixture[str]) -> None:
    where = str(tmp_path / "deployment")
    (tmp_path / "ontology.json").write_text(json.dumps(SHOP))
    (tmp_path / "refund.json").write_text(json.dumps(document))

    def run(*arguments: str) -> list[str]:
        assert main(list(arguments)) == 0, capsys.readouterr().err
        return capsys.readouterr().out.splitlines()

    import asyncio

    def commands() -> str:
        """The commands run outside the loop of this test, as from a shell.  The key comes back and is not shown."""
        assert run("create", where, "--ontology", str(tmp_path / "ontology.json")) == []
        assert run("load", where, str(tmp_path / "refund.json")) == ["Refund"]
        assert len(run("roles", where)) == 5
        assert run("grant", where, "Refund/support", "Order:read") == [] and run("grant", where, "Refund/support", "Ticket:read") == []
        assert run("revoke", where, "Refund/support", "Ticket:read") == []
        assert run("grants", where) == ["Refund/support Order:read"] and run("stale", where) == []
        (key,) = run("add", where, "desk-agent")
        (other,) = run("add", where, "loader")
        assert run("bind", where, "desk-agent", "Refund/support") == [] and run("bind", where, "loader", "loader") == []
        assert run("principals", where) == ["desk-agent Refund/support", "loader loader"]
        assert run("unbind", where, "loader", "loader") == [] and run("remove", where, "loader") == []
        (key,) = run("rekey", where, "desk-agent")
        assert Ontology.model_validate_json("\n".join(run("ontology", where))) == Ontology.model_validate(SHOP)
        assert run("replace", where, str(tmp_path / "ontology.json")) == []
        # What is refused is said on the error stream, and the command fails.
        assert main(["grant", where, "Refund/clerk", "Order:read"]) == 1
        assert "UnknownRoleError: 'clerk' is not a role of protocol 'Refund'" in capsys.readouterr().err
        assert main(["create", where, "--ontology", str(tmp_path / "ontology.json")]) == 1 and "is not empty" in capsys.readouterr().err
        assert main(["roles", str(tmp_path / "nowhere")]) == 1 and "is no deployment" in capsys.readouterr().err
        assert run("forget", where, "Refund") == [] and run("roles", where) == [] and run("stale", where) == ["Refund/support Order:read"]
        return key

    key = await asyncio.to_thread(commands)
    with KnowledgeService.open(where) as service:
        await service.administration.load(document)
        token = await service.token("desk-agent", key)
        assert (await service.claims(token.text)).role == "Refund/support"


async def test_service_cli_password_and_password_stdin(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """``add`` and ``rekey`` accept ``--password-stdin`` and ``--password`` without printing the chosen password."""
    import asyncio
    import io

    where = str(tmp_path / "pw-service")
    (tmp_path / "ontology.json").write_text(json.dumps(SHOP))
    assert await asyncio.to_thread(main, ["create", where, "--ontology", str(tmp_path / "ontology.json")]) == 0

    # Add with --password-stdin: nothing echoed to stdout.
    monkeypatch.setattr("sys.stdin", io.StringIO("my-chosen-secret\n"))
    assert await asyncio.to_thread(main, ["add", where, "alice", "--password-stdin"]) == 0
    assert capsys.readouterr().out == ""
    assert await asyncio.to_thread(main, ["bind", where, "alice", "operator"]) == 0

    with KnowledgeService.open(where) as service:
        tok = await service.token("alice", "my-chosen-secret")
        assert (await service.claims(tok.text)).role == "operator"

    # Rekey with --password (interactive getpass prompt): confirms match and does not echo.
    answers = iter(["new-secret-pw", "new-secret-pw"])
    monkeypatch.setattr("getpass.getpass", lambda _prompt="": next(answers))
    assert await asyncio.to_thread(main, ["rekey", where, "alice", "--password"]) == 0
    assert capsys.readouterr().out == ""

    with KnowledgeService.open(where) as service:
        tok2 = await service.token("alice", "new-secret-pw")
        assert (await service.claims(tok2.text)).role == "operator"

    # Mismatched --password confirmation fails cleanly.
    mismatch = iter(["one", "two"])
    monkeypatch.setattr("getpass.getpass", lambda _prompt="": next(mismatch))
    assert await asyncio.to_thread(main, ["rekey", where, "alice", "--password"]) == 1
    assert "passwords do not match" in capsys.readouterr().err


async def test_service_cli_accepts_yaml_ontology(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """``create --ontology`` and ``replace`` accept ``.yml`` / ``.yaml`` ontology files."""
    import asyncio
    import yaml

    where = str(tmp_path / "yaml-service")
    yml_file = tmp_path / "ontology.yml"
    yml_file.write_text("# YAML ontology with comments\n" + yaml.safe_dump(SHOP, sort_keys=False), encoding="utf-8")

    assert await asyncio.to_thread(main, ["create", where, "--ontology", str(yml_file)]) == 0
    assert await asyncio.to_thread(main, ["ontology", where]) == 0
    assert Ontology.model_validate_json(capsys.readouterr().out) == Ontology.model_validate(SHOP)

    yaml_file = tmp_path / "ontology.yaml"
    yaml_file.write_text(yaml.safe_dump(SHOP, sort_keys=False), encoding="utf-8")
    assert await asyncio.to_thread(main, ["replace", where, str(yaml_file)]) == 0

    bad = tmp_path / "bad.yml"
    bad.write_text("- not-a-mapping\n", encoding="utf-8")
    assert await asyncio.to_thread(main, ["replace", where, str(bad)]) == 1
    assert "expected a YAML mapping" in capsys.readouterr().err
