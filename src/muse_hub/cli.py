"""Zero-friction CLI for Muse Hub (works both locally and inside a Muse Secure VM)."""

from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any

from .server import HubRuntime, run_server


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


async def _dispatch_async(args: argparse.Namespace) -> None:
    rt = HubRuntime()
    try:
        if args.command == "account":
            if args.account_cmd == "add":
                _print_json(
                    rt.store.upsert_account(
                        account_id=args.account_id,
                        label=args.label or args.account_id,
                        role=args.role,
                    )
                )
            elif args.account_cmd == "list":
                _print_json({"accounts": rt.store.list_accounts()})
            elif args.account_cmd == "login":
                _print_json(await rt.adapter.open_login_window(args.account_id))
            elif args.account_cmd == "status":
                _print_json(await rt.adapter.check_status(args.account_id))
            elif args.account_cmd == "close":
                closed = await rt.pool.close_account(args.account_id)
                _print_json({"account_id": args.account_id, "closed": closed})

        elif args.command == "send":
            res = await rt.adapter.send_message(
                account_id=args.account_id,
                message=args.message,
                wait_for_reply=not args.no_wait,
                timeout_sec=args.timeout,
                new_chat=args.new_chat,
            )
            _print_json(res)

        elif args.command == "relay":
            participants = [p.strip() for p in args.participants.split(",") if p.strip()]
            res = await rt.relay.relay_dialogue(
                participants=participants,
                topic=args.topic,
                max_rounds=args.rounds,
                room_id=args.room,
                stop_token=args.stop_token,
                timeout_sec=args.timeout,
                new_chat=args.new_chat,
            )
            _print_json(res)

        elif args.command == "broadcast":
            accounts = [a.strip() for a in args.accounts.split(",") if a.strip()]
            res = await rt.relay.broadcast(
                account_ids=accounts,
                message=args.message,
                room_id=args.room,
                wait_for_reply=not args.no_wait,
                parallel=not args.sequential,
                timeout_sec=args.timeout,
            )
            _print_json(res)

        elif args.command == "room":
            if args.room_cmd == "list":
                _print_json({"rooms": rt.store.list_rooms(limit=args.limit)})
            elif args.room_cmd == "post":
                _print_json(
                    rt.store.add_message(
                        room_id=args.room_id,
                        from_account=args.from_account,
                        to_account=args.to_account,
                        content=args.content,
                    )
                )
            elif args.room_cmd == "history":
                _print_json(
                    {
                        "room_id": args.room_id,
                        "messages": rt.store.get_room_messages(
                            room_id=args.room_id, limit=args.limit, since_id=args.since_id
                        ),
                    }
                )
    finally:
        await rt.shutdown()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="muse-hub", description="Multi-account Meta Muse Hub CLI & MCP Server")
    sub = parser.add_subparsers(dest="command", required=True)

    # serve
    p_serve = sub.add_parser("serve", help="Start the MCP server (stdio or streamable-http)")
    p_serve.add_argument("--transport", choices=["stdio", "http", "streamable-http"], default="stdio")
    p_serve.add_argument("--host", default=None)
    p_serve.add_argument("--port", type=int, default=None)
    p_serve.add_argument("--path", default="/mcp")
    p_serve.add_argument("--token", default=None)

    # account
    p_acct = sub.add_parser("account", help="Manage isolated Muse account profiles")
    acct_sub = p_acct.add_subparsers(dest="account_cmd", required=True)

    p_add = acct_sub.add_parser("add", help="Register or update an account")
    p_add.add_argument("account_id")
    p_add.add_argument("--label", default="")
    p_add.add_argument("--role", default="")

    acct_sub.add_parser("list", help="List registered accounts")

    for cmd in ("login", "status", "close"):
        p_c = acct_sub.add_parser(cmd, help=f"{cmd.title()} an account")
        p_c.add_argument("account_id")

    # send
    p_send = sub.add_parser("send", help="Send a direct message to one Muse account")
    p_send.add_argument("account_id")
    p_send.add_argument("message")
    p_send.add_argument("--no-wait", action="store_true")
    p_send.add_argument("--new-chat", action="store_true")
    p_send.add_argument("--timeout", type=int, default=None)

    # relay
    p_relay = sub.add_parser("relay", help="Run an automated dialogue across 2..N Muse accounts")
    p_relay.add_argument("--participants", required=True, help="Comma-separated account_ids, e.g. acc1,acc2")
    p_relay.add_argument("--topic", required=True)
    p_relay.add_argument("--rounds", type=int, default=3)
    p_relay.add_argument("--room", default=None)
    p_relay.add_argument("--stop-token", default="[DONE]")
    p_relay.add_argument("--timeout", type=int, default=None)
    p_relay.add_argument("--new-chat", action="store_true")

    # broadcast
    p_bc = sub.add_parser("broadcast", help="Send one prompt to multiple Muse accounts")
    p_bc.add_argument("--accounts", required=True, help="Comma-separated account_ids")
    p_bc.add_argument("--message", required=True)
    p_bc.add_argument("--room", default=None)
    p_bc.add_argument("--no-wait", action="store_true")
    p_bc.add_argument("--sequential", action="store_true")
    p_bc.add_argument("--timeout", type=int, default=None)

    # room
    p_room = sub.add_parser("room", help="Inspect or post to shared SQLite rooms")
    room_sub = p_room.add_subparsers(dest="room_cmd", required=True)

    p_rlist = room_sub.add_parser("list", help="List rooms")
    p_rlist.add_argument("--limit", type=int, default=50)

    p_rpost = room_sub.add_parser("post", help="Post a message to a room")
    p_rpost.add_argument("room_id")
    p_rpost.add_argument("from_account")
    p_rpost.add_argument("content")
    p_rpost.add_argument("--to", dest="to_account", default="all")

    p_rhist = room_sub.add_parser("history", help="Read room message history")
    p_rhist.add_argument("room_id")
    p_rhist.add_argument("--limit", type=int, default=50)
    p_rhist.add_argument("--since-id", type=int, default=0)

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "serve":
        run_server(
            transport=args.transport,
            host=args.host,
            port=args.port,
            path=args.path,
            token=args.token,
        )
    else:
        asyncio.run(_dispatch_async(args))


if __name__ == "__main__":
    main()
