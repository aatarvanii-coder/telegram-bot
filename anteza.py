"""
Anteza Userbot + Control Bot (Telethon + Aiogram) [MODE PILIH GRUP VIA NOMOR]
------------------------------------------------------------------
Fitur:
- Pilih mode: Manual / Saved Message / Forward.
- Pilih grup tujuan dengan input nomor (misal: 1,2,3).
- Info grup terpilih dikirim sebelum lanjut.
- Input jeda (delay) setelah grup dipilih.
- Konfirmasi sebelum broadcast.
- Stop/batal broadcast.
- Statistik dan watermark.

Persiapan:
- pip install telethon aiogram python-dotenv
- Buat bot via @BotFather (ambil BOT_TOKEN).
- Isi API_ID & API_HASH dari https://my.telegram.org/apps
- Jalankan: python anteza.py
"""
import asyncio
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional

from aiogram import Bot, Dispatcher, F
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from telethon import TelegramClient
from telethon.tl.types import Dialog, PeerChannel
from telethon.tl.functions.messages import GetHistoryRequest, ForwardMessagesRequest
from telethon.errors.rpcerrorlist import MessageIdInvalidError

# ====== CONFIG ======
API_ID = int(os.getenv("API_ID", "26981350"))
API_HASH = os.getenv("API_HASH", "9b87a68263c5ef1a28607f7a42892546")
BOT_TOKEN = os.getenv("BOT_TOKEN", "8019551175:AAEj8cOo8fjp4GcEw4uCwvz4_aDbAjg14bs")
OWNER_ID = int(os.getenv("OWNER_ID", "1965456211"))
WATERMARK_DEFAULT = "\n— Ubot by @disycels"
SESSION_NAME = os.getenv("SESSION_NAME", "session_user")
STATE_FILE = os.getenv("STATE_FILE", "state.json")
LOG_FILE = os.getenv("LOG_FILE", "log.txt")
MEDIA_DIR = "media"

@dataclass
class CampaignState:
    active: bool = False
    delay_sec: int = 5
    selected_group_ids: List[int] = field(default_factory=list)
    selected_group_names: List[str] = field(default_factory=list)
    mode: str = ""
    manual_text: str = ""
    manual_media_path: Optional[str] = None
    saved_full: bool = False
    saved_text: str = ""
    saved_entities: Optional[list] = None
    saved_media: Optional[object] = None
    forward_from: Optional[object] = None
    forward_msg_id: Optional[int] = None
    task: Optional[asyncio.Task] = None
    pending_confirmation: bool = False

@dataclass
class AppState:
    watermark: str = WATERMARK_DEFAULT
    total_sent: int = 0
    last_started: Optional[str] = None

campaign = CampaignState()
app_state = AppState()

def write_log(message: str):
    with open(LOG_FILE, 'a', encoding='utf-8') as f:
        f.write(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | {message}\n")

def save_state():
    data = {
        "watermark": app_state.watermark,
        "total_sent": app_state.total_sent,
        "last_started": app_state.last_started,
    }
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            app_state.watermark = WATERMARK_DEFAULT
            app_state.total_sent = int(data.get("total_sent", 0))
            app_state.last_started = data.get("last_started")
        except Exception:
            pass

def ensure_media_dir():
    os.makedirs(MEDIA_DIR, exist_ok=True)

telethon_client: Optional[TelegramClient] = None

async def get_groups(client: TelegramClient) -> List[Dialog]:
    dialogs = await client.get_dialogs()
    groups = [d for d in dialogs if d.is_group]
    return groups

async def ensure_telethon():
    global telethon_client
    if telethon_client is None:
        telethon_client = TelegramClient(SESSION_NAME, API_ID, API_HASH)
        await telethon_client.connect()
        if not await telethon_client.is_user_authorized():
            await telethon_client.start()
    return telethon_client

from aiogram.client.default import DefaultBotProperties
bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()

async def owner_only(message: Message) -> bool:
    if message.from_user and message.from_user.id == OWNER_ID:
        return True
    await message.answer("❌ Kamu tidak punya akses.")
    return False

async def owner_only_cb(cb: CallbackQuery) -> bool:
    if cb.from_user and cb.from_user.id == OWNER_ID:
        return True
    await cb.answer("Kamu bukan owner.", show_alert=True)
    return False

def kb_main_stop():
    kb = InlineKeyboardBuilder()
    kb.button(text="⛔ Stop", callback_data="ctrl:stop")
    return kb.as_markup()

def kb_pick_mode():
    kb = InlineKeyboardBuilder()
    kb.button(text="📝 Manual", callback_data="mode:manual")
    kb.button(text="⭐ Saved Message", callback_data="mode:saved")
    kb.button(text="🔁 Forward", callback_data="mode:forward")
    kb.adjust(1)
    return kb.as_markup()

def kb_confirm_broadcast():
    kb = InlineKeyboardBuilder()
    kb.button(text="🚀 Mulai", callback_data="broadcast:go")
    kb.button(text="❌ Batal", callback_data="broadcast:cancel")
    kb.adjust(2)
    return kb.as_markup()

def parse_t_me_link(s: str):
    s = s.strip()
    m = re.search(r"t\.me/(c/)?([\w_]+)/([0-9]+)", s)
    if not m:
        return None
    username_or_cid = m.group(2)
    msg_id = int(m.group(3))
    return username_or_cid, msg_id

async def build_message_text(base_text: str, watermark: str) -> str:
    if watermark and watermark.strip():
        if base_text and base_text.endswith(watermark):
            return base_text
        return f"{base_text}{watermark}"
    return base_text

async def send_group_list(message, groups):
    text = "List grup tersedia:\n"
    for idx, d in enumerate(groups, 1):
        text += f"{idx}. {d.name or '(no name)'}\n"
    text += "\nKirim nomor grup yang dipilih (misal: 1,3,5)\n"
    await message.answer(text)

async def sender_loop():
    global campaign, app_state
    client = await ensure_telethon()
    write_log("Sender loop mulai")
    while campaign.active:
        for gid in list(campaign.selected_group_ids):
            if not campaign.active:
                break
            try:
                entity = await client.get_entity(PeerChannel(gid))
            except Exception:
                try:
                    entity = await client.get_entity(gid)
                except Exception as e:
                    write_log(f"Gagal get_entity {gid}: {e}")
                    await asyncio.sleep(1)
                    continue
            try:
                if campaign.mode == "forward" and campaign.forward_from and campaign.forward_msg_id:
                    await client(ForwardMessagesRequest(from_peer=campaign.forward_from,
                                                        id=[campaign.forward_msg_id],
                                                        to_peer=entity))
                elif campaign.mode in ("manual", "saved"):
                    text = campaign.manual_text if campaign.mode == "manual" else campaign.saved_text
                    text = await build_message_text(text, app_state.watermark)
                    if campaign.mode == "saved" and campaign.saved_full:
                        if campaign.saved_media:
                            await client.send_file(entity, file=campaign.saved_media,
                                                   caption=text,
                                                   formatting_entities=campaign.saved_entities)
                        else:
                            await client.send_message(entity, text,
                                                      formatting_entities=campaign.saved_entities)
                    else:
                        if campaign.manual_media_path:
                            await client.send_file(entity, file=campaign.manual_media_path, caption=text)
                        else:
                            await client.send_message(entity, text)
                app_state.total_sent += 1
                save_state()
                await asyncio.sleep(campaign.delay_sec)
            except MessageIdInvalidError:
                write_log("MessageIdInvalid saat forward; mungkin msg_id salah/terhapus")
            except Exception as e:
                write_log(f"Error kirim ke {gid}: {e}")
                await asyncio.sleep(2)
    write_log("Sender loop selesai")

@dp.message(Command("start"))
async def cmd_start(message: Message):
    if not await owner_only(message):
        return
    await ensure_telethon()
    await message.answer(
        "👋 Bot kontrol siap.\n\nPerintah:\n"
        "• /statistik — lihat status & total kirim\n"
        "• /sebar — mulai workflow penyebaran\n"
        "• /stop — hentikan penyebaran aktif\n",
    )

@dp.message(Command("statistik"))
async def cmd_statistik(message: Message):
    if not await owner_only(message):
        return
    client = await ensure_telethon()
    groups = await get_groups(client)
    status = "🟢 Aktif" if campaign.active else "🔴 Tidak aktif"
    await message.answer(
        f"Status: <b>{status}</b>\n"
        f"Jumlah grup terdeteksi: <b>{len(groups)}</b>\n"
        f"Total pesan terkirim: <b>{app_state.total_sent}</b>\n"
        f"Watermark saat ini: <code>{app_state.watermark}</code>",
        reply_markup=kb_main_stop() if campaign.active else None,
    )

@dp.message(Command("stop"))
async def cmd_stop(message: Message):
    if not await owner_only(message):
        return
    if campaign.active:
        campaign.active = False
        if campaign.task and not campaign.task.done():
            campaign.task.cancel()
            try:
                await campaign.task
            except Exception:
                pass
        campaign.task = None
        await message.answer("⛔ Penyebaran dihentikan.\nBot sudah berhenti beroperasi.")
    else:
        await message.answer("Sudah tidak aktif.\nBot sudah berhenti beroperasi.")

@dp.message(Command("sebar"))
async def cmd_sebar(message: Message):
    if not await owner_only(message):
        return
    global campaign
    if campaign.active:
        await message.answer("Sedang aktif. Hentikan dulu dengan /stop.")
        return
    campaign = CampaignState()
    await message.answer("Pilih jenis pesan yang akan disebar:", reply_markup=kb_pick_mode())

@dp.callback_query(F.data.startswith("mode:"))
async def cb_mode(cb: CallbackQuery):
    if not await owner_only_cb(cb):
        return
    mode = cb.data.split(":", 1)[1]
    campaign.mode = mode
    client = await ensure_telethon()
    if mode == "manual":
        await cb.message.edit_text(
            "Kirim pesan yang akan disebar.\n\n• Bisa teks saja\n• Atau kirim media (foto/video/file) dengan caption teks.\n\nSetelah terkirim, balas dengan <b>OK</b> kalau mau pakai pesan terakhir itu.")
    elif mode == "saved":
        await cb.message.edit_text("Mengambil pesan terakhir dari Saved Messages...")
        saved = await client(GetHistoryRequest(peer='me', limit=1, offset_date=None,
                                               offset_id=0, add_offset=0, max_id=0, min_id=0, hash=0))
        if saved.messages:
            msg = saved.messages[0]
            campaign.saved_full = True
            campaign.saved_text = msg.message or ""
            campaign.saved_entities = msg.entities
            campaign.saved_media = msg.media
            await cb.message.edit_text("✅ Pesan terakhir dari Saved Messages akan digunakan.\nLanjut pilih grup tujuan:")
            groups = await get_groups(client)
            await send_group_list(cb.message, groups)
        else:
            await cb.message.edit_text("Saved Messages kosong. Ulangi /sebar dan pilih mode lain.")
    elif mode == "forward":
        await cb.message.edit_text(
            "Kirim link pesan yang akan di-forward (contoh: https://t.me/username/123)\natau ketik: <code>@username 123</code>")

@dp.message()
async def handler_message(message: Message):
    if not (message.from_user and message.from_user.id == OWNER_ID):
        return
    client = await ensure_telethon()
    groups = await get_groups(client)

    # Mode manual: input pesan
    if campaign.mode == "manual" and not campaign.selected_group_ids:
        if message.text and message.text.strip().lower() == "ok":
            if not campaign.manual_text and not campaign.manual_media_path:
                await message.answer("Belum ada pesan/media sebelumnya. Kirim teks atau media dulu.")
                return
            await send_group_list(message, groups)
            return
        ensure_media_dir()
        if message.photo or message.video or message.document or message.animation or message.audio:
            path = await bot.download(message, destination_dir=MEDIA_DIR)
            campaign.manual_media_path = path if isinstance(path, str) else str(path)
            campaign.manual_text = (message.caption or "").strip()
            await message.answer("✅ Media & caption tersimpan. Balas dengan <b>OK</b> untuk lanjut pilih grup.")
        else:
            campaign.manual_text = (message.text or "").strip()
            await message.answer("✅ Teks tersimpan. Balas dengan <b>OK</b> untuk lanjut pilih grup.")
        return

    # Mode forward: input link
    if campaign.mode == "forward" and campaign.forward_msg_id is None and not campaign.selected_group_ids:
        content = (message.text or "").strip()
        username = None
        msg_id = None
        if content.startswith("http") and "t.me/" in content:
            parsed = parse_t_me_link(content)
            if parsed:
                username, msg_id = parsed
        else:
            m = re.match(r"@?(\w+)\s+(\d+)", content)
            if m:
                username, msg_id = m.group(1), int(m.group(2))
        if not username or not msg_id:
            await message.answer("Format tidak dikenali. Kirim link t.me/username/123 atau @username 123")
            return
        try:
            entity = await client.get_entity(username)
            test = await client.get_messages(entity, ids=msg_id)
            if not test:
                await message.answer("Pesan tidak ditemukan.")
                return
        except Exception as e:
            await message.answer(f"Gagal akses channel/pesan: {e}")
            return
        campaign.forward_from = entity
        campaign.forward_msg_id = int(msg_id)
        await send_group_list(message, groups)
        return

    # Pilih grup dengan nomor (SEMUA MODE)
    if (campaign.mode in ("manual", "saved", "forward")
        and not campaign.selected_group_ids
        and (campaign.manual_text or campaign.saved_text or campaign.forward_msg_id)):
        content = (message.text or "").strip().replace(' ', '')
        if re.match(r"^\d+(,\d+)*$", content):
            nums = [int(x) for x in content.split(',')]
            selected_ids, selected_names = [], []
            for num in nums:
                if 1 <= num <= len(groups):
                    selected_ids.append(groups[num-1].entity.id)
                    selected_names.append(groups[num-1].name or "(no name)")
            if not selected_ids:
                await message.answer("Nomor grup tidak valid, ulangi lagi.")
                await send_group_list(message, groups)
                return
            campaign.selected_group_ids = selected_ids
            campaign.selected_group_names = selected_names
            info = "\n".join([f"- {n}" for n in selected_names])
            await message.answer(f"Grup terpilih:\n{info}\n\nSekarang masukkan jeda waktu antar kirim (detik), misal: 5")
            return
        else:
            await message.answer("Kirim nomor grup yang dipilih (misal: 1,3,5)")
            await send_group_list(message, groups)
            return

    # Setelah grup dipilih: input delay
    if campaign.selected_group_ids and not campaign.active and not campaign.pending_confirmation:
        txt = (message.text or "").strip()
        if not txt.isdigit():
            await message.answer("Masukkan angka detik. Contoh: 5")
            return
        delay = int(txt)
        if delay <= 0:
            await message.answer("Detik harus > 0")
            return
        campaign.delay_sec = delay
        campaign.pending_confirmation = True
        info_grup = "\n".join([f"- {name}" for name in campaign.selected_group_names]) or "-"
        await message.answer(
            f"Konfirmasi penyebaran:\n"
            f"Mode: <b>{campaign.mode}</b>\n"
            f"Grup tujuan:\n{info_grup}\n"
            f"Delay: <b>{campaign.delay_sec}s</b>\n\n"
            "Tekan <b>Mulai</b> untuk broadcast, atau <b>Batal</b> untuk membatalkan.",
            reply_markup=kb_confirm_broadcast()
        )

@dp.callback_query(F.data == "broadcast:go")
async def cb_broadcast_go(cb: CallbackQuery):
    if not await owner_only_cb(cb):
        return
    campaign.active = True
    campaign.pending_confirmation = False
    app_state.last_started = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    save_state()
    loop = asyncio.get_running_loop()
    campaign.task = loop.create_task(sender_loop())
    info_grup = "\n".join([f"- {name}" for name in campaign.selected_group_names]) or "-"
    await cb.message.edit_text(
        f"🚀 Penyebaran dimulai.\nMode: <b>{campaign.mode}</b>\nGrup:\n{info_grup}\nDelay: <b>{campaign.delay_sec}s</b>",
        reply_markup=kb_main_stop(),
    )

@dp.callback_query(F.data == "broadcast:cancel")
async def cb_broadcast_cancel(cb: CallbackQuery):
    if not await owner_only_cb(cb):
        return
    campaign.active = False
    campaign.pending_confirmation = False
    campaign.task = None
    await cb.message.edit_text("❌ Penyebaran dibatalkan.")

@dp.callback_query(F.data == "ctrl:stop")
async def cb_stop(cb: CallbackQuery):
    if not await owner_only_cb(cb):
        return
    if campaign.active:
        campaign.active = False
        if campaign.task and not campaign.task.done():
            campaign.task.cancel()
            try:
                await campaign.task
            except Exception:
                pass
        campaign.task = None
        await cb.message.edit_text("⛔ Penyebaran dihentikan.\nBot sudah berhenti beroperasi.")
    else:
        await cb.answer("Tidak aktif.\nBot sudah berhenti beroperasi.", show_alert=True)

async def main():
    ensure_media_dir()
    load_state()
    await ensure_telethon()
    write_log("Bot kontrol start")
    await dp.start_polling(bot, allowed_updates=["message", "callback_query"])

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        write_log("Bot berhenti oleh signal")