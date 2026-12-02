"""Probe a configured room or resume one existing public research receipt."""
import argparse
import asyncio
import json

import httpx

from app.team.upstream import _config, review_public_research, verify_room
from app.team.upstream_store import database


async def main(args):
    base, room, manager, token, timeout = _config()
    async with httpx.AsyncClient(base_url=base, headers={"Authorization": "Bearer " + token},
                                 trust_env=False, timeout=timeout) as client:
        user = await verify_room(client, room, manager)
    if not args.resume:
        return {"status": "room_verified", "user_id": user, "room_id": room, "manager_id": manager}
    with database() as conn:
        row = conn.execute("""
            SELECT r.session_id, r.turn_id, p.payload FROM review r
            JOIN public_snapshot p ON p.id = r.snapshot WHERE r.txn=? AND r.room=?
        """, (args.resume, room)).fetchone()
    if not row:
        raise ValueError("未找到此房间的公开行情研究回执")
    symbol = json.loads(row["payload"])["metadata"]["symbol"]
    # Refuse a changed server/manager configuration that would dispatch a new turn.
    from app.team.upstream import transaction_id
    if transaction_id(base, room, manager, row["session_id"], row["turn_id"], symbol) != args.resume:
        raise ValueError("上游地址或经理与原回执不符")
    return await review_public_research(session_id=row["session_id"], turn_id=row["turn_id"], symbol=symbol)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume", metavar="TRANSACTION_ID")
    args = parser.parse_args()
    try:
        result = asyncio.run(main(args))
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        parser.exit(1, f"探测失败（{type(exc).__name__}）。请核对专用房间、身份和连接配置。\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result and result["status"] in ("room_verified", "received") else 1)
