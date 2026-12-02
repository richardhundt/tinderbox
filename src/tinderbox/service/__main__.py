"""The knowledge service from a shell: what its operator does.

    python -m tinderbox.service create DIR --ontology ontology.json
    python -m tinderbox.service load DIR refund.protocol.json
    python -m tinderbox.service grant DIR Refund/support Order:read
    python -m tinderbox.service add DIR desk-agent            # prints the key, this once
    python -m tinderbox.service bind DIR desk-agent Refund/support

Whoever can write the files of a deployment is its operator: nothing here
asks for a token.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from tinderbox.knowledge import Ontology
from tinderbox.service.service import KnowledgeService


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tinderbox.service", description="A knowledge base for agents: its operator's commands.")
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name: str, said: str, *arguments: str) -> argparse.ArgumentParser:
        made = commands.add_parser(name, help=said)
        made.add_argument("directory")
        for argument in arguments:
            made.add_argument(argument)
        return made

    command("create", "make a deployment in a new or empty directory").add_argument("--ontology", required=True, help="the file of the ontology, as JSON")
    command("ontology", "print the ontology")
    command("replace", "replace the ontology by the one in a file, when what is there fits it", "file")
    command("load", "load a protocol from the file of its document, so that its roles can hold grants", "file")
    command("forget", "forget the roles of a protocol", "protocol")
    command("roles", "print each role of the protocols that are loaded")
    command("grant", "give a role a scope, noun:verb", "role", "scope")
    command("revoke", "take a scope from a role", "role", "scope")
    command("grants", "print each grant")
    command("stale", "print the grants that the protocols and the ontology no longer bear")
    command("add", "make a principal and print its key, this once", "name")
    command("rekey", "give a principal another key and print it, this once", "name")
    command("remove", "remove a principal", "name")
    command("bind", "let a principal act as a role", "name", "role")
    command("unbind", "take a role from a principal", "name", "role")
    command("principals", "print each principal and its roles")
    return parser


def _read(file: str) -> Any:
    return json.loads(Path(file).read_text(encoding="utf-8"))


async def _run(service: KnowledgeService, options: argparse.Namespace) -> list[str]:
    """Do the command, and give the lines to print."""
    admin = service.administration
    match options.command:
        case "ontology":
            return [service.knowledge.ontology.model_dump_json(indent=2)]
        case "replace":
            await admin.replace_ontology(Ontology.model_validate(_read(options.file)))
        case "load":
            return [await admin.load(_read(options.file))]
        case "forget":
            await admin.forget(options.protocol)
        case "roles":
            return await admin.roles()
        case "grant":
            await admin.grant(options.role, options.scope)
        case "revoke":
            await admin.revoke(options.role, options.scope)
        case "grants":
            return [f"{role} {scope}" for role, scopes in (await admin.grants()).items() for scope in scopes]
        case "stale":
            return [f"{role} {scope}" for role, scope in await admin.stale()]
        case "add":
            return [await admin.add(options.name)]
        case "rekey":
            return [await admin.rekey(options.name)]
        case "remove":
            await admin.remove(options.name)
        case "bind":
            await admin.bind(options.name, options.role)
        case "unbind":
            await admin.unbind(options.name, options.role)
        case "principals":
            return [" ".join([one.name, *one.roles]) for one in await admin.principals()]
        case _:
            raise ValueError(f"'{options.command}' is no command")
    return []


def main(arguments: Sequence[str] | None = None) -> int:
    options = _parser().parse_args(arguments)
    try:
        if options.command == "create":
            KnowledgeService.create(options.directory, Ontology.model_validate(_read(options.ontology))).close()
            return 0
        with KnowledgeService.open(options.directory) as service:
            for line in asyncio.run(_run(service, options)):
                print(line)
    except (OSError, LookupError, ValueError, PermissionError) as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
