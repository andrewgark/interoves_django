"""MTProto (Telethon) user-session helpers for channel scheduled posts."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from io import BytesIO
from typing import Any, Callable

from django.conf import settings

logger = logging.getLogger('application')


def telegram_user_configured() -> bool:
    return bool(
        getattr(settings, 'TELEGRAM_API_ID', 0)
        and getattr(settings, 'TELEGRAM_API_HASH', '')
        and getattr(settings, 'TELEGRAM_USER_SESSION', '')
    )


def _build_client():
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    api_id = int(settings.TELEGRAM_API_ID)
    api_hash = settings.TELEGRAM_API_HASH
    session = StringSession(settings.TELEGRAM_USER_SESSION)
    return TelegramClient(session, api_id, api_hash)


# Telegram's own photo copy tops out at 1280px on the long side, so a
# downscaled retry loses nothing a viewer sees in the channel.
FALLBACK_PHOTO_MAX_SIDE = 1280


def downscale_photo(photo_bytes: bytes, max_side: int = FALLBACK_PHOTO_MAX_SIDE) -> bytes:
    """Fit a PNG/JPEG into ``max_side`` px and re-encode it as PNG."""
    from PIL import Image

    image = Image.open(BytesIO(photo_bytes))
    image.thumbnail((max_side, max_side), Image.LANCZOS)
    out = BytesIO()
    image.save(out, 'PNG', optimize=True)
    return out.getvalue()


def _named_photo(photo_bytes: bytes, filename: str) -> BytesIO:
    photo = BytesIO(photo_bytes)
    photo.name = filename
    return photo


async def _retry_downscaled(send, photo_bytes: bytes, filename: str):
    """Call ``send(photo)``; on IMAGE_PROCESS_FAILED retry once at 1280px.

    Telegram sometimes rejects ~1800px teasers for hours (2026-11-22: the
    same PNG passed and failed minutes apart) while 1280px uploads pass.
    """
    from telethon.errors import ImageProcessFailedError

    try:
        return await send(_named_photo(photo_bytes, filename))
    except ImageProcessFailedError:
        logger.warning('Telegram IMAGE_PROCESS_FAILED for %s; retrying downscaled', filename)
        return await send(_named_photo(downscale_photo(photo_bytes), filename))


def run_sync(coro_factory: Callable[[], Any]):
    """Run an async Telethon coroutine from sync Django code."""
    return asyncio.run(coro_factory())


async def schedule_channel_photo(
    *,
    chat: str,
    photo_bytes: bytes,
    caption: str,
    schedule_at: datetime | None,
    filename: str = 'ladder.png',
) -> dict[str, Any]:
    """
    Post a photo to a channel via user MTProto.

    schedule_at — aware datetime; if set, message lands in Telegram's scheduled queue
    (visible in the channel's «Отложенные»). Bots cannot do this; user session can.
    """
    from telethon.tl.types import MessageMediaPhoto

    if not telegram_user_configured():
        raise RuntimeError('TELEGRAM_API_ID / TELEGRAM_API_HASH / TELEGRAM_USER_SESSION not configured')

    client = _build_client()
    async with client:
        me = await client.get_me()
        if me is None or getattr(me, 'bot', False):
            raise RuntimeError('Session must be a user account (not a bot)')

        entity = await client.get_entity(chat)
        message = await _retry_downscaled(
            lambda photo: client.send_file(
                entity,
                file=photo,
                caption=caption or None,
                parse_mode='html',
                force_document=False,
                schedule=schedule_at,
            ),
            photo_bytes,
            filename,
        )
        if isinstance(message, list):
            message = message[0] if message else None
        if message is None:
            raise RuntimeError('send_file returned empty result')

        return {
            'message_id': message.id,
            'date': getattr(message, 'date', None),
            'scheduled': schedule_at is not None,
            'media': isinstance(getattr(message, 'media', None), MessageMediaPhoto),
            'user_id': me.id,
        }


def schedule_channel_photo_sync(**kwargs) -> dict[str, Any]:
    return run_sync(lambda: schedule_channel_photo(**kwargs))


async def schedule_channel_album(
    *,
    chat: str,
    photos: list[bytes],
    caption: str,
    schedule_at: datetime | None,
    filename: str = 'photo{}.png',
) -> dict[str, Any]:
    """Post 2-10 photos to a channel as one album via user MTProto.

    With ``schedule_at`` the album lands in the channel's «Отложенные».
    The caption (HTML) goes under the first photo.
    """
    if not telegram_user_configured():
        raise RuntimeError('TELEGRAM_API_ID / TELEGRAM_API_HASH / TELEGRAM_USER_SESSION not configured')

    client = _build_client()
    async with client:
        me = await client.get_me()
        if me is None or getattr(me, 'bot', False):
            raise RuntimeError('Session must be a user account (not a bot)')
        entity = await client.get_entity(chat)
        files = [_named_photo(photo, filename.format(index)) for index, photo in enumerate(photos)]
        messages = await client.send_file(
            entity,
            file=files,
            caption=caption or None,
            parse_mode='html',
            force_document=False,
            schedule=schedule_at,
        )
        if not isinstance(messages, list):
            messages = [messages] if messages is not None else []
        if not messages:
            raise RuntimeError('send_file returned empty result')
        return {
            'message_ids': [message.id for message in messages],
            'scheduled': schedule_at is not None,
        }


def schedule_channel_album_sync(**kwargs) -> dict[str, Any]:
    return run_sync(lambda: schedule_channel_album(**kwargs))


async def delete_channel_messages(*, chat: str, message_ids: list[int]) -> int:
    """Delete published channel messages; scheduled ones need
    ``delete_scheduled_channel_messages``."""
    if not message_ids:
        return 0
    if not telegram_user_configured():
        raise RuntimeError('TELEGRAM_API_ID / TELEGRAM_API_HASH / TELEGRAM_USER_SESSION not configured')

    client = _build_client()
    async with client:
        entity = await client.get_entity(chat)
        ok = await client.delete_messages(entity, message_ids)
        if isinstance(ok, list):
            return len(ok)
        return int(ok or 0)


def delete_channel_messages_sync(*, chat: str, message_ids: list[int]) -> int:
    return run_sync(lambda: delete_channel_messages(chat=chat, message_ids=message_ids))


async def delete_scheduled_channel_messages(*, chat: str, message_ids: list[int]) -> int:
    """Delete messages from the channel's scheduled («Отложенные») queue.

    Scheduled messages have their own ids, and ``delete_messages`` does not
    reach them. Returns how many of ``message_ids`` were still scheduled;
    an id already published (it then has a new id) or deleted counts 0.
    """
    if not message_ids:
        return 0
    if not telegram_user_configured():
        raise RuntimeError('TELEGRAM_API_ID / TELEGRAM_API_HASH / TELEGRAM_USER_SESSION not configured')

    from telethon.tl.functions.messages import (
        DeleteScheduledMessagesRequest,
        GetScheduledMessagesRequest,
    )

    ids = [int(message_id) for message_id in message_ids]
    client = _build_client()
    async with client:
        entity = await client.get_entity(chat)
        scheduled = await client(GetScheduledMessagesRequest(peer=entity, id=ids))
        found = sorted({
            candidate.id for candidate in (getattr(scheduled, 'messages', None) or [])
            if getattr(candidate, 'id', None) in ids
        })
        if found:
            await client(DeleteScheduledMessagesRequest(peer=entity, id=found))
        return len(found)


def delete_scheduled_channel_messages_sync(*, chat: str, message_ids: list[int]) -> int:
    return run_sync(lambda: delete_scheduled_channel_messages(chat=chat, message_ids=message_ids))


async def fetch_scheduled_message(*, chat: str, message_id: int) -> dict[str, Any] | None:
    """Read one message from the channel's scheduled («Отложенные») queue.

    Returns the current caption (as HTML, reconstructed from message entities so
    formatting/links survive) or None if the message is no longer scheduled
    (e.g. already published or deleted).
    """
    if not telegram_user_configured():
        raise RuntimeError('TELEGRAM_API_ID / TELEGRAM_API_HASH / TELEGRAM_USER_SESSION not configured')

    from telethon.extensions import html as tl_html
    from telethon.tl.functions.messages import GetScheduledMessagesRequest

    client = _build_client()
    async with client:
        entity = await client.get_entity(chat)
        result = await client(
            GetScheduledMessagesRequest(peer=entity, id=[int(message_id)])
        )
        messages = getattr(result, 'messages', None) or []
        message = None
        for candidate in messages:
            if getattr(candidate, 'id', None) == int(message_id):
                message = candidate
                break
        if message is None:
            return None

        raw_text = getattr(message, 'message', '') or ''
        entities = getattr(message, 'entities', None)
        try:
            caption_html = tl_html.unparse(raw_text, entities)
        except Exception:
            caption_html = raw_text

        return {
            'message_id': getattr(message, 'id', message_id),
            'caption': caption_html,
            'caption_plain': raw_text,
            'date': getattr(message, 'date', None),
        }


def fetch_scheduled_message_sync(*, chat: str, message_id: int) -> dict[str, Any] | None:
    return run_sync(lambda: fetch_scheduled_message(chat=chat, message_id=message_id))


async def edit_scheduled_photo(
    *, chat: str, message_id: int, photo_bytes: bytes, filename: str,
) -> bool:
    from telethon.tl.functions.messages import EditMessageRequest, GetScheduledMessagesRequest
    from telethon.tl.types import InputMediaUploadedPhoto

    if not telegram_user_configured():
        raise RuntimeError('TELEGRAM_API_ID / TELEGRAM_API_HASH / TELEGRAM_USER_SESSION not configured')

    client = _build_client()
    async with client:
        entity = await client.get_entity(chat)
        scheduled = await client(GetScheduledMessagesRequest(peer=entity, id=[int(message_id)]))
        message = next((
            candidate for candidate in (getattr(scheduled, 'messages', None) or [])
            if getattr(candidate, 'id', None) == int(message_id)
        ), None)
        if message is None:
            # Already published or deleted from «Отложенные»: nothing to edit.
            return False

        async def edit(photo):
            uploaded = await client.upload_file(photo)
            await client(EditMessageRequest(
                peer=entity,
                id=int(message_id),
                message=getattr(message, 'message', '') or '',
                entities=getattr(message, 'entities', None) or None,
                media=InputMediaUploadedPhoto(file=uploaded),
            ))

        await _retry_downscaled(edit, photo_bytes, filename)
    return True


def edit_scheduled_photo_sync(**kwargs) -> bool:
    return run_sync(lambda: edit_scheduled_photo(**kwargs))
