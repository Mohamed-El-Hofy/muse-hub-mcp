"""Multi-account dialogue relay and broadcast orchestration engine."""

from __future__ import annotations

import asyncio
from typing import Any, Protocol

from .config import HubConfig, validate_account_id
from .store import HubStore


class MessageSender(Protocol):
    async def send_message(
        self,
        account_id: str,
        message: str,
        wait_for_reply: bool = True,
        timeout_sec: int | None = None,
        new_chat: bool = False,
        chat_url: str | None = None,
    ) -> dict[str, Any]: ...


class RelayEngine:
    """Coordinates structured multi-turn conversations and broadcasts across Muse accounts."""

    def __init__(self, config: HubConfig, store: HubStore, adapter: MessageSender) -> None:
        self.config = config
        self.store = store
        self.adapter = adapter

    def _build_turn_prompt(
        self,
        speaker_id: str,
        speaker_role: str,
        topic: str,
        round_num: int,
        max_rounds: int,
        last_sender: str,
        last_message: str,
        stop_token: str,
    ) -> str:
        role_line = f"Your assigned role: {speaker_role}\n" if speaker_role else ""
        return (
            f"[Multi-Account Muse Hub | Round {round_num}/{max_rounds}]\n"
            f"You are account '{speaker_id}'.\n"
            f"{role_line}"
            f"Shared Topic: {topic}\n"
            f"Message from '{last_sender}':\n"
            f"---\n"
            f"{last_message}\n"
            f"---\n"
            f"Reply directly and concisely to '{last_sender}'. "
            f"If the goal is completely resolved and no further turns are needed, include {stop_token} at the end."
        )

    async def relay_dialogue(
        self,
        participants: list[str],
        topic: str,
        initial_message: str | None = None,
        max_rounds: int = 3,
        room_id: str | None = None,
        stop_token: str = "[DONE]",
        timeout_sec: int | None = None,
        new_chat: bool = False,
    ) -> dict[str, Any]:
        """Run a round-robin multi-turn conversation across 2..N Muse accounts."""
        if len(participants) < 2:
            raise ValueError("relay_dialogue requires at least 2 participant account_ids.")
        if max_rounds < 1 or max_rounds > 20:
            raise ValueError("max_rounds must be between 1 and 20.")

        clean_participants = [validate_account_id(aid) for aid in participants]
        roles: dict[str, str] = {}
        for aid in clean_participants:
            acct = self.store.get_account(aid) or self.store.upsert_account(aid)
            roles[aid] = acct.get("role", "")

        room = self.store.ensure_room(room_id or "", name=room_id or topic[:48], topic=topic)
        rid = room["room_id"]
        run = self.store.create_relay_run(
            room_id=rid,
            participants=clean_participants,
            topic=topic,
            max_rounds=max_rounds,
            stop_token=stop_token,
        )
        run_id = run["run_id"]

        seed_text = (initial_message or topic).strip()
        self.store.add_message(
            room_id=rid,
            relay_run_id=run_id,
            round_num=0,
            from_account="orchestrator",
            to_account=clean_participants[0],
            content=seed_text,
            status="ok",
        )

        last_sender = "orchestrator"
        last_message = seed_text
        transcript: list[dict[str, Any]] = []
        final_status = "completed"
        stop_reason = "max_rounds_reached"

        for round_num in range(1, max_rounds + 1):
            for idx, speaker in enumerate(clean_participants):
                next_speaker = clean_participants[(idx + 1) % len(clean_participants)]
                prompt = self._build_turn_prompt(
                    speaker_id=speaker,
                    speaker_role=roles[speaker],
                    topic=topic,
                    round_num=round_num,
                    max_rounds=max_rounds,
                    last_sender=last_sender,
                    last_message=last_message,
                    stop_token=stop_token,
                )

                result = await self.adapter.send_message(
                    account_id=speaker,
                    message=prompt,
                    wait_for_reply=True,
                    timeout_sec=timeout_sec,
                    new_chat=(new_chat and round_num == 1),
                )

                reply_text = (result.get("reply") or "").strip()
                status = result.get("status", "error")

                saved = self.store.add_message(
                    room_id=rid,
                    relay_run_id=run_id,
                    round_num=round_num,
                    from_account=speaker,
                    to_account=next_speaker,
                    content=reply_text or result.get("error", "") or result.get("note", ""),
                    status=status,
                )
                transcript.append(saved)
                self.store.update_relay_run(run_id, current_round=round_num, status="running")

                if status != "ok":
                    final_status = f"paused_{status}"
                    stop_reason = f"Account '{speaker}' returned status '{status}'."
                    self.store.update_relay_run(run_id, current_round=round_num, status=final_status, finished=True)
                    return {
                        "run_id": run_id,
                        "room_id": rid,
                        "status": final_status,
                        "stop_reason": stop_reason,
                        "rounds_completed": round_num,
                        "transcript": transcript,
                    }

                last_sender = speaker
                last_message = reply_text

                if stop_token and stop_token in reply_text:
                    final_status = "completed"
                    stop_reason = f"stop_token '{stop_token}' emitted by '{speaker}' on round {round_num}."
                    self.store.update_relay_run(run_id, current_round=round_num, status=final_status, finished=True)
                    return {
                        "run_id": run_id,
                        "room_id": rid,
                        "status": final_status,
                        "stop_reason": stop_reason,
                        "rounds_completed": round_num,
                        "transcript": transcript,
                    }

        self.store.update_relay_run(run_id, current_round=max_rounds, status=final_status, finished=True)
        return {
            "run_id": run_id,
            "room_id": rid,
            "status": final_status,
            "stop_reason": stop_reason,
            "rounds_completed": max_rounds,
            "transcript": transcript,
        }

    async def broadcast(
        self,
        account_ids: list[str],
        message: str,
        room_id: str | None = None,
        wait_for_reply: bool = True,
        parallel: bool = True,
        timeout_sec: int | None = None,
        new_chat: bool = False,
    ) -> dict[str, Any]:
        """Send one message to multiple accounts (chunked by max_open_browsers for RAM safety)."""
        if not account_ids:
            raise ValueError("broadcast requires at least 1 account_id.")

        clean_ids = [validate_account_id(aid) for aid in account_ids]
        room = self.store.ensure_room(room_id or "", name=room_id or "broadcast", topic=message[:80])
        rid = room["room_id"]

        self.store.add_message(
            room_id=rid,
            from_account="orchestrator",
            to_account=",".join(clean_ids),
            content=message,
            status="ok",
        )

        async def _send_one(aid: str) -> dict[str, Any]:
            res = await self.adapter.send_message(
                account_id=aid,
                message=message,
                wait_for_reply=wait_for_reply,
                timeout_sec=timeout_sec,
                new_chat=new_chat,
            )
            self.store.add_message(
                room_id=rid,
                from_account=aid,
                to_account="orchestrator",
                content=(res.get("reply") or res.get("error") or res.get("note") or ""),
                status=res.get("status", "error"),
            )
            return res

        results: list[dict[str, Any]] = []
        if not parallel:
            for aid in clean_ids:
                results.append(await _send_one(aid))
        else:
            batch_size = max(1, self.config.max_open_browsers)
            for i in range(0, len(clean_ids), batch_size):
                batch = clean_ids[i : i + batch_size]
                batch_results = await asyncio.gather(*(_send_one(aid) for aid in batch))
                results.extend(batch_results)

        return {
            "room_id": rid,
            "sent_count": len(results),
            "results": results,
        }
