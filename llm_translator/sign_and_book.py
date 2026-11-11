import json
import math
from typing import Optional

from mcdreforged.api.all import *
from nbtlib import Compound, parse_nbt

from .llm import LLM

config = None

SIGN_BLOCK_IDS = ("minecraft:sign", "minecraft:hanging_sign")
REPLACEABLE_BLOCK_TAG = "#minecraft:replaceable"
LOOK_QUERY_STEP = 0.25
# 条件成立时附加命令一定会输出非空文本，条件不成立时整条命令静默失败。
# 不能靠 "Test failed" 判断：/execute as 下条件失败的反馈会被游戏吞掉（MC-125823），
# 导致 RCON 收到空串，从而误判为"视线畅通"。
LOOK_PROBE_SUFFIX = f"if block ~ ~ ~ {REPLACEABLE_BLOCK_TAG} run time query gametime"

NOT_FOUND_MESSAGE = "§7No sign or lectern book in sight"
SIGN_FRONT_HEADER = "§7---- front ----"
SIGN_BACK_HEADER = "§7---- back ----"
SIGN_EMPTY_MESSAGE = "§7[sign] This sign is empty"


class RconQueryError(Exception):
    pass


def _text_from_component(component) -> str:
    if component is None:
        return ""
    if isinstance(component, str):
        return component
    if isinstance(component, (list, tuple)):
        return "".join(_text_from_component(item) for item in component)
    if isinstance(component, dict):
        text = _text_from_component(component.get("text"))
        if "translate" in component:
            text += str(component["translate"])
        text += _text_from_component(component.get("extra"))
        return text
    return str(component)


def component_to_text(component) -> str:
    """Extract human-readable text from a sign text component."""
    if component is None:
        return ""
    if isinstance(component, str):
        try:
            component = json.loads(component)
        except ValueError:
            return component
    return _text_from_component(component)


def get_sign_side_text(block_nbt, side: str) -> str:
    """Return the non-empty lines of one sign side, joined by newlines."""
    side_nbt = block_nbt.get(side)
    if side_nbt is None:
        return ""
    messages = side_nbt.get("messages")
    if messages is None:
        return ""
    lines = [component_to_text(row).strip() for row in messages]
    return "\n".join(line for line in lines if line != "")



def parse_block_nbt(text: str) -> Optional[Compound]:
    start = text.find("{")
    if start < 0:
        return None
    return parse_nbt(remove_all_newlines(text[start:]))


def get_book_pages(book) -> list:
    components = book.get("components")
    if components is None:
        return []
    content = components.get(str(book.get("id")) + "_content")
    if content is None:
        return []
    pages = []
    for page in content.get("pages", []):
        raw = page.get("raw") if isinstance(page, Compound) else page
        pages.append("" if raw is None else str(raw))
    return pages


def translate_block_nbt(block_nbt) -> bool:
    """Translate a sign or a book on a lectern. Return False for other blocks."""
    server = ServerInterface.get_instance()
    if block_nbt.get("id") in SIGN_BLOCK_IDS:
        server.say("§7[sign] Translating...")
        sides = (
            ("front_text", SIGN_FRONT_HEADER),
            ("back_text", SIGN_BACK_HEADER),
        )
        translated_any = False
        for side_nbt_key, header in sides:
            side_text = get_sign_side_text(block_nbt, side_nbt_key)
            if side_text == "":
                continue
            server.say(header)
            server.say(LLM.use(side_text))
            translated_any = True
        if not translated_any:
            server.say(SIGN_EMPTY_MESSAGE)
        return True

    book = block_nbt.get("Book")
    if book is not None:
        pages = get_book_pages(book)
        if pages:
            server.say("§7[book] Translating...")
            for page_num, page in enumerate(pages, start=1):
                if page != "":
                    server.say(f"§7-------------- Page {page_num} --------------")
                    server.say(LLM.use(page))
        return True

    return False


@new_thread
def get_messages_and_translate(nbt: str):
    server = ServerInterface.get_instance()
    try:
        block_nbt = parse_block_nbt(nbt)
    except Exception:
        return
    if block_nbt is None:
        return
    if not translate_block_nbt(block_nbt):
        server.say("§7Unsupported block. Please choose a sign or a lectern book.")


def rcon_query(server, command: str) -> str:
    response = server.rcon_query(command)
    if response is None:
        raise RconQueryError()
    return response


def look_command(player: str, distance: float, suffix: str) -> str:
    return (
        f"execute as {player} at @s anchored eyes "
        f"positioned ^ ^ ^{distance:g} "
        f"{suffix}"
    )


def query_looked_block_nbt(server, player: str, distance: float) -> Optional[Compound]:
    response = rcon_query(
        server, look_command(player, distance, "run data get block ~ ~ ~")
    )
    if "{" not in response:
        return None
    try:
        return parse_block_nbt(response)
    except Exception:
        return None


@new_thread
def translate_looking_at(source: InfoCommandSource):
    server = source.get_server()
    if not source.is_player:
        source.reply("§cThis command can only be used by in-game players")
        return
    if not server.is_rcon_running():
        source.reply(
            "§cRCON is not enabled; cannot read the targeted block. "
            "Please check the RCON configuration"
        )
        return

    player = source.get_info().player
    max_distance = config.look_translate_max_distance
    sample_count = max(1, int(math.ceil(max_distance / LOOK_QUERY_STEP)))

    for index in range(1, sample_count + 1):
        distance = min(index * LOOK_QUERY_STEP, max_distance)
        try:
            # 非空输出 = 该采样点是可替换方块（视线可穿过）；空输出 = 命中方块
            response = rcon_query(
                server, look_command(player, distance, LOOK_PROBE_SUFFIX)
            ).strip()
            if response:
                continue
            block_nbt = query_looked_block_nbt(server, player, distance)
        except RconQueryError:
            source.reply("§cRCON query failed; cannot translate the targeted block")
            return

        if block_nbt is None:
            source.reply(NOT_FOUND_MESSAGE)
            return
        if translate_block_nbt(block_nbt):
            return
        source.reply(NOT_FOUND_MESSAGE)
        return

    source.reply(NOT_FOUND_MESSAGE)


def remove_all_newlines(text: str):
    if not text:
        return text

    text = text.replace("\n", "")
    text = text.replace("\\n", "")
    text = text.replace("\r", "")
    text = text.replace("\\r", "")
    text = text.replace("\t", " ")
    text = text.replace("\\t", " ")

    return text
