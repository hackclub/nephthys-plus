# `knowledge serve` runs the API; the other commands manage spaces, clients and
# grants, which deliberately aren't exposed over HTTP.
#
#     knowledge space create hack-club "Hack Club" --description "General answers"
#     knowledge space create summer-of-making "Summer of Making" --parent hack-club
#     knowledge client create nephthys-help          # prints the key once
#     knowledge grant nephthys-help summer-of-making read,ingest
#     knowledge client act-as nephthys-help slack     # may act for Slack users
#     knowledge person admin slack:U0123 --name "Ada" # first admin; then use the API
#     knowledge list
import argparse
import asyncio
import sys

from knowledge import config


def _serve(args: argparse.Namespace) -> None:
    import uvicorn

    config.require_database_url()
    uvicorn.run(
        "knowledge.api:app",
        host=args.host,
        port=args.port,
        log_level="info" if config.ENVIRONMENT != "production" else "warning",
        proxy_headers=True,
    )


async def _admin(args: argparse.Namespace) -> None:
    from knowledge import auth
    from knowledge.auth import ensure_person
    from knowledge.store import SYSTEM
    from knowledge.store import audit
    from knowledge.tables import DB
    from knowledge.tables import SCOPES
    from knowledge.tables import Client
    from knowledge.tables import Grant
    from knowledge.tables import Person
    from knowledge.tables import Space

    config.require_database_url()
    await DB.start_connection_pool()
    try:
        if args.command == "space" and args.action == "create":
            parent_id = None
            if args.parent:
                parent = (
                    await Space.select(Space.id)
                    .where(Space.slug == args.parent)
                    .first()
                )
                if parent is None:
                    sys.exit(f"No space {args.parent!r}")
                parent_id = parent["id"]
            await Space.insert(
                Space(
                    slug=args.slug,
                    name=args.name,
                    description=args.description,
                    parent_id=parent_id,
                )
            )
            print(f"Created space {args.slug}")

        elif args.command == "client" and args.action == "create":
            key = auth.new_key()
            await Client.insert(
                Client(
                    name=args.name,
                    key_hash=auth.hash_key(key),
                    key_hint=auth.key_hint(key),
                )
            )
            print(f"Created client {args.name}. Its API key (shown only once):\n{key}")

        elif args.command == "client" and args.action == "rotate":
            key = auth.new_key()
            done = (
                await Client.update(
                    {
                        Client.key_hash: auth.hash_key(key),
                        Client.key_hint: auth.key_hint(key),
                    }
                )
                .where(Client.name == args.name)
                .returning(Client.id)
            )
            if not done:
                sys.exit(f"No client {args.name!r}")
            print(
                f"New API key for {args.name} (the old one stops working now):\n{key}"
            )

        elif args.command == "client" and args.action in ("disable", "enable"):
            await Client.update({Client.disabled: args.action == "disable"}).where(
                Client.name == args.name
            )
            print(f"{args.action.title()}d client {args.name}")

        elif args.command == "grant":
            scopes = sorted({s.strip() for s in args.scopes.split(",") if s.strip()})
            bad = [s for s in scopes if s not in SCOPES]
            if bad:
                sys.exit(f"Unknown scope(s) {bad}; use {', '.join(SCOPES)}")
            client = (
                await Client.select(Client.id).where(Client.name == args.client).first()
            )
            space = await Space.select(Space.id).where(Space.slug == args.space).first()
            if client is None or space is None:
                sys.exit("No such client or space")
            await Grant.delete().where(
                (Grant.client_id == client["id"]) & (Grant.space_id == space["id"])
            )
            if scopes:
                await Grant.insert(
                    Grant(client_id=client["id"], space_id=space["id"], scopes=scopes)
                )
            await audit(
                SYSTEM,
                "grant.set",
                space_id=space["id"],
                detail={"client": args.client, "scopes": scopes},
            )
            print(f"{args.client} on {args.space}: {', '.join(scopes) or 'no access'}")

        elif args.command == "client" and args.action == "act-as":
            providers = sorted(
                {p.strip() for p in args.providers.split(",") if p.strip()}
            )
            done = (
                await Client.update({Client.act_as_providers: providers})
                .where(Client.name == args.name)
                .returning(Client.id)
            )
            if not done:
                sys.exit(f"No client {args.name!r}")
            await audit(
                SYSTEM,
                "client.act_as",
                detail={"client": args.name, "providers": providers},
            )
            print(f"{args.name} may act for: {', '.join(providers) or 'nobody'}")

        elif args.command == "person" and args.action == "admin":
            provider, _, external_id = args.identity.partition(":")
            if not provider or not external_id:
                sys.exit("Identities look like provider:id, e.g. slack:U0123")
            person_id = await ensure_person(provider, external_id, args.name)
            await Person.update({Person.is_admin: not args.remove}).where(
                Person.id == person_id
            )
            await audit(
                SYSTEM,
                "person.set",
                detail={"identity": args.identity, "is_admin": not args.remove},
            )
            print(
                f"{args.identity} is {'no longer ' if args.remove else ''}a knowledge base admin"
            )

        elif args.command == "list":
            spaces = await Space.raw(
                "SELECT s.slug, p.slug AS parent, s.name, "
                "(SELECT count(*) FROM kb_entry e WHERE e.space_id = s.id "
                "AND e.status = 'approved') AS entries "
                "FROM kb_space s LEFT JOIN kb_space p ON p.id = s.parent_id ORDER BY s.slug"
            )
            print("Spaces:")
            for s in spaces:
                parent = f" (in {s['parent']})" if s["parent"] else ""
                print(f"  {s['slug']}{parent}: {s['name']}, {s['entries']} entries")
            clients = await Client.raw(
                "SELECT c.name, c.key_hint, c.disabled, c.last_used_at, c.act_as_providers, "
                "coalesce(string_agg(s.slug || '=' || array_to_string(g.scopes, '+'), ' '), '') AS grants "
                "FROM kb_client c LEFT JOIN kb_grant g ON g.client_id = c.id "
                "LEFT JOIN kb_space s ON s.id = g.space_id GROUP BY c.id ORDER BY c.name"
            )
            print("Clients:")
            for c in clients:
                state = " [disabled]" if c["disabled"] else ""
                acts = (
                    f", acts for {'+'.join(c['act_as_providers'])}"
                    if c["act_as_providers"]
                    else ""
                )
                print(
                    f"  {c['name']}{state} {c['key_hint']}: {c['grants'] or 'no grants'}{acts}"
                )
            admins = await Person.raw(
                "SELECT p.name, (SELECT string_agg(i.provider || ':' || i.external_id, ' ') "
                "FROM kb_identity i WHERE i.person_id = p.id) AS ids "
                "FROM kb_person p WHERE p.is_admin ORDER BY p.name"
            )
            print("Admins:")
            for a in admins:
                print(f"  {a['name'] or '(no name)'} {a['ids']}")
    finally:
        await DB.close_connection_pool()


def main() -> None:
    parser = argparse.ArgumentParser(prog="knowledge")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="Run the API")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=config.PORT)

    space = sub.add_parser("space", help="Manage spaces")
    space_sub = space.add_subparsers(dest="action", required=True)
    create = space_sub.add_parser("create")
    create.add_argument("slug")
    create.add_argument("name")
    create.add_argument("--description")
    create.add_argument("--parent", help="Slug of the parent space")

    client = sub.add_parser("client", help="Manage API clients")
    client_sub = client.add_subparsers(dest="action", required=True)
    for action in ("create", "rotate", "disable", "enable"):
        client_sub.add_parser(action).add_argument("name")
    act_as = client_sub.add_parser(
        "act-as", help="Identity providers whose people this client may act for"
    )
    act_as.add_argument("name")
    act_as.add_argument("providers", help="Comma-separated, e.g. slack. Empty: none")

    person = sub.add_parser("person", help="Manage people")
    person_sub = person.add_subparsers(dest="action", required=True)
    admin = person_sub.add_parser("admin", help="Make someone an admin of everything")
    admin.add_argument("identity", help="provider:id, e.g. slack:U0123")
    admin.add_argument("--name")
    admin.add_argument("--remove", action="store_true")

    grant = sub.add_parser("grant", help="Set a client's scopes on a space")
    grant.add_argument("client")
    grant.add_argument("space")
    grant.add_argument(
        "scopes",
        help="Comma-separated: read,read_internal,write,ingest. Empty removes access",
    )

    sub.add_parser("list", help="Show spaces, clients and grants")

    args = parser.parse_args()
    if args.command == "serve":
        _serve(args)
    else:
        asyncio.run(_admin(args))


if __name__ == "__main__":
    main()
