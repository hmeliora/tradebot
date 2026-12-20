"""Telegram Bot Copilot: Actionable Trade Tickets (for manual 0%-fee trading) & secure remote commands."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Awaitable, Callable, Dict, List, Optional

import httpx

from binhphap.config.settings import EnvSettings
from binhphap.core.domain import AuditLogEntry, TradeTicket
from binhphap.core.enums import DefenseSeverity
from binhphap.storage.repository import StorageRepository

logger = logging.getLogger("binhphap.telegram")
# HTTPX includes the full request URL in its INFO records. Telegram bot tokens
# are part of that URL, so keep transport-level request logging disabled.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

CommandCallback = Callable[[], Awaitable[str]]
ArgCommandCallback = Callable[[List[str]], Awaitable[str]]


def _safe_exception_text(exc: Exception, limit: int = 180) -> str:
    """Keep useful command errors while removing Telegram bot tokens and URL credentials."""
    text = str(exc)
    text = re.sub(
        r"(?i)(https?://api\.telegram\.org/bot)\d{6,15}:[A-Za-z0-9_-]{20,90}",
        r"\1[REDACTED]",
        text,
    )
    text = re.sub(r"(?<![A-Za-z0-9_])\d{6,15}:[A-Za-z0-9_-]{20,90}(?![A-Za-z0-9_-])", "[REDACTED]", text)
    return text[:limit]


class TelegramController:
    """Zero-dependency async Telegram Bot API controller with strict numeric user allowlist."""

    def __init__(self, env: EnvSettings, repo: StorageRepository) -> None:
        self._env = env
        self._repo = repo
        self._commands: Dict[str, CommandCallback] = {}
        self._arg_commands: Dict[str, ArgCommandCallback] = {}
        self._menu_commands: List[Dict[str, str]] = []
        self._poll_task: Optional[asyncio.Task[None]] = None
        self._last_update_id: int = 0
        self._sent_history: List[Dict[str, str]] = []

    def set_menu_commands(self, commands: List[Dict[str, str]]) -> None:
        """Configure the native Telegram `/` command menu to be synced via setMyCommands."""
        self._menu_commands = [
            {"command": str(c["command"]).lower().lstrip("/"), "description": str(c["description"])[:256]}
            for c in commands
            if c.get("command") and c.get("description")
        ]

    @staticmethod
    def _build_http_client(timeout_sec: float) -> httpx.AsyncClient:
        """Build an IPv4-preferred AsyncClient so Windows / VN ISP IPv6 blackholes never stall Telegram."""
        try:
            transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0")
            return httpx.AsyncClient(timeout=httpx.Timeout(timeout_sec), transport=transport)
        except Exception:
            return httpx.AsyncClient(timeout=httpx.Timeout(timeout_sec))

    async def sync_bot_commands_menu(self) -> bool:
        """Push the native `/` slash-command menu to Telegram API (`setMyCommands`)."""
        if not (self._env.telegram_bot_token and self._menu_commands):
            return False
        url = f"https://api.telegram.org/bot{self._env.telegram_bot_token}/setMyCommands"
        try:
            async with self._build_http_client(8.0) as client:
                resp = await client.post(url, json={"commands": self._menu_commands})
                ok = resp.status_code == 200 and bool(resp.json().get("ok"))
                if ok:
                    logger.info("Synced %d Telegram / menu commands via setMyCommands.", len(self._menu_commands))
                return ok
        except Exception as exc:
            logger.debug("setMyCommands sync skipped (%s)", type(exc).__name__)
            return False

    @property
    def is_configured(self) -> bool:
        return bool(self._env.telegram_enabled and self._env.telegram_bot_token and self._env.telegram_chat_id)

    @property
    def sent_history(self) -> List[Dict[str, str]]:
        return list(self._sent_history[-30:])

    def register_command(self, name: str, callback: CommandCallback) -> None:
        self._commands[name.lower().lstrip("/")] = callback

    def register_arg_command(self, name: str, callback: ArgCommandCallback) -> None:
        self._arg_commands[name.lower().lstrip("/")] = callback

    @staticmethod
    def sanitize_bot_token(raw: str) -> str:
        """Extract clean BotFather token `<digits>:<alnum_- >` even if user pasted env prefix, quotes, or whole message."""
        import re

        text = str(raw or "").strip()
        if not text:
            return ""
        # Match standard Telegram bot token pattern (handles `TELEGRAM_BOT_TOKEN=...`, `bot123:AA...`, quotes, whitespace)
        m = re.search(r"(?<![A-Za-z0-9_])(\d{6,15}:[A-Za-z0-9_-]{20,90})(?![A-Za-z0-9_-])", text)
        if m:
            return m.group(1)
        cleaned = text.strip().strip('"').strip("'").strip("`").strip()
        if cleaned.lower().startswith("bot") and ":" in cleaned:
            cleaned = cleaned[3:].strip()
        return cleaned

    @staticmethod
    async def verify_and_discover_chat(token: str) -> Dict[str, object]:
        """Production Telegram Bot API handshake: verify token via /getMe and auto-discover chat_id via /getUpdates."""
        cleaned = TelegramController.sanitize_bot_token(token)
        if not cleaned or ":" not in cleaned:
            return {
                "token_valid": False,
                "clean_token": "",
                "bot_username": "",
                "discovered_chat_id": "",
                "discovered_user_id": "",
                "sender_name": "",
                "error": "Token không đúng định dạng (phải là dạng 1234567890:AA... lấy từ @BotFather).",
            }
        base = f"https://api.telegram.org/bot{cleaned}"
        try:
            # Prefer IPv4 transport to prevent Windows/VN ISP IPv6 blackhole timeouts to api.telegram.org
            async with TelegramController._build_http_client(10.0) as client:
                me_resp = await client.get(f"{base}/getMe")
                me_data = me_resp.json() if me_resp.content else {}
                if me_resp.status_code != 200 or not me_data.get("ok"):
                    desc = str(me_data.get("description") or f"HTTP {me_resp.status_code}")
                    return {
                        "token_valid": False,
                        "clean_token": cleaned,
                        "bot_username": "",
                        "discovered_chat_id": "",
                        "discovered_user_id": "",
                        "sender_name": "",
                        "error": f"Telegram từ chối Token: {desc}",
                    }
                bot_info = me_data.get("result") or {}
                bot_username = str(bot_info.get("username") or "").strip()

                upd_resp = await client.get(f"{base}/getUpdates", params={"limit": 25})
                upd_data = upd_resp.json() if upd_resp.status_code == 200 and upd_resp.content else {}
                updates = upd_data.get("result") if isinstance(upd_data.get("result"), list) else []

                discovered_chat_id = ""
                discovered_user_id = ""
                sender_name = ""
                # Scan newest-first, preferring private chat messages (/start or hi)
                for upd in reversed(updates):
                    if not isinstance(upd, dict):
                        continue
                    msg = upd.get("message") or upd.get("edited_message") or upd.get("channel_post") or {}
                    if not isinstance(msg, dict):
                        continue
                    chat = msg.get("chat") or {}
                    frm = msg.get("from") or {}
                    cid = chat.get("id")
                    if cid is None:
                        continue
                    cid_str = str(cid)
                    uid_str = str(frm.get("id") or cid)
                    name_str = str(frm.get("first_name") or chat.get("title") or "").strip()
                    if not discovered_chat_id:
                        discovered_chat_id = cid_str
                        discovered_user_id = uid_str
                        sender_name = name_str
                    if str(chat.get("type") or "") == "private":
                        discovered_chat_id = cid_str
                        discovered_user_id = uid_str
                        sender_name = name_str
                        break

                return {
                    "token_valid": True,
                    "clean_token": cleaned,
                    "bot_username": bot_username,
                    "discovered_chat_id": discovered_chat_id,
                    "discovered_user_id": discovered_user_id,
                    "sender_name": sender_name,
                    "error": "",
                }
        except Exception as exc:
            return {
                "token_valid": False,
                "clean_token": cleaned,
                "bot_username": "",
                "discovered_chat_id": "",
                "discovered_user_id": "",
                "sender_name": "",
                "error": f"Không gọi được Telegram API: {exc}",
            }

    @staticmethod
    def format_trade_ticket(ticket: TradeTicket) -> str:
        """Render an actionable trade ticket optimized for 5-second manual verification on mobile."""
        badge = {
            DefenseSeverity.PASS: "[SIGNAL OK]",
            DefenseSeverity.WARNING: "[CAUTION]",
            DefenseSeverity.BLOCKED: "[BLOCKED]",
            DefenseSeverity.RED_ALERT: "[RED ALERT - DO NOT AUTO-ENTER]",
        }[ticket.defense_severity]

        lines = [
            f"{badge} TRADE PRO MAX | {ticket.symbol}",
            f"Strategy: {ticket.strategy_kind.value} ({ticket.mode.value.upper()})",
            f"Setup: {ticket.title}",
            f"Size: ${ticket.notional_usd:,.2f} | Qty: {ticket.quantity:g} | Leverage: {ticket.leverage:.1f}x",
            f"Entry Primary ({ticket.primary_exchange.upper()}): {ticket.entry_price:g}",
        ]
        if ticket.secondary_exchange and ticket.secondary_entry_price:
            lines.append(
                f"Entry Leg 2 ({ticket.secondary_exchange.upper()}): {ticket.secondary_entry_price:g}"
            )
        if ticket.stop_loss is not None:
            lines.append(f"Hard Stop Loss: {ticket.stop_loss:g}")
        if ticket.take_profit is not None:
            lines.append(f"Take Profit: {ticket.take_profit:g}")

        lines.append(
            f"Est. Round-Trip Fee: {ticket.estimated_fee_pct:.3f}% | Est. Edge: {ticket.expected_edge_pct:.3f}%"
        )
        if ticket.payback_cycles is not None:
            lines.append(f"Break-even Payback: {ticket.payback_cycles:.1f} funding cycles")

        if ticket.semi_auto_manual_hint:
            lines.append(f"Manual 0%-Fee Hint: {ticket.semi_auto_manual_hint}")

        if ticket.defense_summary:
            lines.append("Defenses:")
            for item in ticket.defense_summary[:5]:
                lines.append(f"  - {item}")

        if ticket.ai_briefing:
            lines.append(f"AI Advisor ({ticket.ai_provider or 'LLM'}):\n{ticket.ai_briefing}")

        return "\n".join(lines)

    async def send_ticket(self, ticket: TradeTicket) -> bool:
        message = self.format_trade_ticket(ticket)
        return await self.send_message(message, category=ticket.strategy_kind.value)

    async def send_message(
        self,
        text: str,
        category: str = "system",
        chat_id_override: Optional[str] = None,
        *, reply_to=None, receipt=None,
    ) -> bool:
        target_chat_id = (chat_id_override or "").strip() or self._env.telegram_chat_id
        self._sent_history.append({"category": category, "chat_id": target_chat_id, "text": text})
        if not (self._env.telegram_enabled and self._env.telegram_bot_token and target_chat_id):
            logger.info("Telegram disabled/unconfigured; logged outbound %s alert locally.", category)
            return False

        url = f"https://api.telegram.org/bot{self._env.telegram_bot_token}/sendMessage"
        payload = {
            "chat_id": target_chat_id,
            "text": text[:4000],
            "disable_web_page_preview": True,
        }
        if reply_to is not None:
            payload["reply_parameters"] = {"message_id": reply_to}
        last_exc: Optional[Exception] = None
        for attempt in range(1 if receipt is not None or reply_to else 2):
            try:
                async with self._build_http_client(10.0) as client:
                    resp = await client.post(url, json=payload)
                    if resp.status_code == 200:
                        if receipt is not None:
                            data = resp.json()
                            if not data.get("ok"):
                                return False
                            receipt["message_id"] = data["result"]["message_id"]
                        return True
                    if receipt is not None:
                        if resp.status_code == 429:
                            try:
                                ra = float((resp.json().get("parameters") or {}).get("retry_after",1.5))
                            except Exception:
                                ra = 1.5
                            receipt["retry_after"] = max(1.0,min(5.0,ra))
                            receipt["uncertain"] = False
                        else:
                            receipt["uncertain"] = resp.status_code>=500
                        return False
                    if resp.status_code == 429 and attempt == 0:
                        retry_after = 1.5
                        try:
                            data = resp.json()
                            ra = float((data.get("parameters") or {}).get("retry_after", 1.5))
                            retry_after = max(1.0, min(5.0, ra))
                        except Exception:
                            retry_after = 1.5
                        await asyncio.sleep(retry_after)
                        continue
                    if resp.status_code >= 500 and attempt == 0:
                        await asyncio.sleep(1.0)
                        continue
                    resp.raise_for_status()
                return True
            except Exception as exc:
                last_exc = exc
                if receipt is not None:
                    receipt["uncertain"] = True
                    return False
                if attempt == 0 and isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
                    await asyncio.sleep(1.0)
                    continue
                break

        # HTTP exceptions can stringify to a request URL containing the bot token.
        safe_error = type(last_exc).__name__ if last_exc else "Telegram send failed"
        logger.warning("Failed sending Telegram message (%s)", safe_error)
        self._repo.add_audit_log(
            AuditLogEntry(
                level="WARNING",
                component="telegram",
                event_type="SEND_FAILED",
                message=safe_error,
            )
        )
        return False

    async def handle_incoming_command(self, user_id: int, raw_text: str) -> Optional[str]:
        """Authorize user against strict allowlist and dispatch remote commands."""
        allowed = self._env.allowed_telegram_ids
        if allowed and user_id not in allowed:
            self._repo.add_audit_log(
                AuditLogEntry(
                    level="WARNING",
                    component="telegram",
                    event_type="UNAUTHORIZED_COMMAND",
                    message=f"Rejected command from unauthorized user_id={user_id}",
                )
            )
            return None

        cleaned = raw_text.strip()
        if not cleaned.startswith("/"):
            return None
        parts = cleaned.split()
        cmd = parts[0].lstrip("/").split("@")[0].lower()
        args = parts[1:]

        arg_cb = self._arg_commands.get(cmd)
        if arg_cb is not None:
            try:
                return await arg_cb(args)
            except Exception as exc:
                logger.warning("Telegram command /%s failed (%s)", cmd, type(exc).__name__)
                return f"⚠️ Lệnh /{cmd} gặp lỗi tạm thời: {_safe_exception_text(exc)}"

        callback = self._commands.get(cmd)
        if callback is None:
            return (
                "📌 Lệnh có sẵn (bấm nút / hoặc Menu để chọn nhanh):\n"
                "/scan · /pulse · /watch · /why [COIN] · /news · /score · /sniper [on|off]\n"
                "/status · /top · /pnl · /cleandb · /pause · /resume · /closeall"
            )
        try:
            return await callback()
        except Exception as exc:
            logger.warning("Telegram command /%s failed (%s)", cmd, type(exc).__name__)
            return f"⚠️ Lệnh /{cmd} gặp lỗi tạm thời: {_safe_exception_text(exc)}"

    def start_polling(self) -> None:
        if not self.is_configured or self._poll_task is not None:
            return
        self._poll_task = asyncio.create_task(self._poll_loop(), name="telegram-polling")

    async def stop_polling(self) -> None:
        if self._poll_task is not None:
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
            self._poll_task = None

    async def _poll_loop(self) -> None:
        base_url = f"https://api.telegram.org/bot{self._env.telegram_bot_token}"
        # Auto-sync native `/` command menu with Telegram on poll startup
        await self.sync_bot_commands_menu()
        async with self._build_http_client(35.0) as client:
            while True:
                try:
                    resp = await client.get(
                        f"{base_url}/getUpdates",
                        params={"timeout": 25, "offset": self._last_update_id + 1},
                    )
                    resp.raise_for_status()
                    updates = resp.json().get("result", [])
                    for upd in updates:
                        self._last_update_id = max(self._last_update_id, int(upd.get("update_id", 0)))
                        msg = upd.get("message") or {}
                        text = str(msg.get("text") or "")
                        sender_id = int((msg.get("from") or {}).get("id") or 0)
                        chat_id = str((msg.get("chat") or {}).get("id") or "")
                        reply = await self.handle_incoming_command(sender_id, text)
                        if reply and chat_id:
                            await client.post(
                                f"{base_url}/sendMessage",
                                json={"chat_id": chat_id, "text": reply[:4000]},
                            )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.debug("Telegram poll retry after error (%s)", type(exc).__name__)
                    await asyncio.sleep(3.0)
