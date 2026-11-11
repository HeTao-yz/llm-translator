from mcdreforged.api.all import *
from .proxy_other_server import *
from .sign_and_book import *
from .config import Config, DEFAULT_SYSTEM_PROMPT, is_legacy_system_prompt
from .llm import *


config = None


def on_load(server: PluginServerInterface, prev_module):
    global config
    config = server.load_config_simple(target_class=Config)
    if is_legacy_system_prompt(config.system_prompt):
        config.system_prompt = DEFAULT_SYSTEM_PROMPT
        server.save_config_simple(config)
        server.logger.info(
            "[llm-translator] Replaced the legacy built-in system prompt with the concise one"
        )
    send_config()
    server.register_help_message(
        "t [translate-message]",
        "用大模型翻译聊天消息 / Translate chat messages with an LLM",
    )
    server.register_help_message(
        "!!tr <x> <y> <z>",
        "翻译指定坐标处的木牌或讲台上的书 / Translate the sign or lectern book at the given coordinates",
    )
    server.register_help_message(
        "!!tr",
        "翻译视线指向的木牌或讲台上的书 / Translate the sign or lectern book you are looking at",
    )

    builder = SimpleCommandBuilder()
    builder.command("!!tr", translate_looking_at)
    builder.command("!!tr <x> <y> <z>", send_nbt)

    builder.arg("x", QuotableText)
    builder.arg("y", QuotableText)
    builder.arg("z", QuotableText)

    builder.register(server)


def send_config():
    from . import llm

    llm.config = config
    from . import proxy_other_server

    proxy_other_server.config = config
    from . import sign_and_book

    sign_and_book.config = config


@new_thread
def send_nbt(source: InfoCommandSource, dic: dict):
    import minecraft_data_api as api

    server = source.get_server()
    re_dim_convert = {
        0: "minecraft:overworld",
        -1: "minecraft:the_nether",
        1: "minecraft:the_end",
    }
    player = source.get_info().player
    dim = api.get_player_dimension(player)
    coordinate = api.get_player_coordinate(player)

    for key in "xyz":
        if dic[key] == "~":
            cord = getattr(coordinate, key)
            dic[key] = int(cord) if cord >= 0 else int(cord - 1)

    server.execute(
        f"execute in {re_dim_convert[dim]} run data get block {dic['x']} {dic['y']} {dic['z']}"
    )


def on_user_info(server: ServerInterface, info: Info):
    if info.content.startswith("t "):
        translator_messages = LLM.use(info.content[2:])
        server.say(f"§7[T]<{info.player}> " + f"§f{translator_messages}")
        if config.is_proxy_to_other_servers:
            proxy_message(info.player, translator_messages)


def on_info(server: PluginServerInterface, info: Info):
    if "has the following block data:" in info.content and len(info.content) > 80:
        if not info.is_player:
            nbt = info.content
            get_messages_and_translate(nbt)
