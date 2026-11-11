from typing import List, Optional

from mcdreforged.api.all import ServerInterface
from openai import OpenAI

from .config import DEFAULT_SYSTEM_PROMPT

config = None

_LANGUAGE_NAMES = {
    "zh_cn": "Chinese (Simplified)",
    "zh_tw": "Chinese (Traditional)",
    "en_us": "English",
    "en_gb": "English",
    "ja_jp": "Japanese",
    "ko_kr": "Korean",
    "ru_ru": "Russian",
    "de_de": "German",
    "fr_fr": "French",
    "es_es": "Spanish",
    "es_mx": "Spanish",
    "pt_br": "Portuguese",
    "pt_pt": "Portuguese",
    "it_it": "Italian",
    "nl_nl": "Dutch",
    "pl_pl": "Polish",
    "tr_tr": "Turkish",
    "uk_ua": "Ukrainian",
    "vi_vn": "Vietnamese",
    "th_th": "Thai",
}

_ECHO_RETRY_PROMPT = (
    "You repeated the source text instead of translating it. "
    "Translate the user's message into the other language now. "
    "Output only the translation, without the source text, labels, quotes or explanations."
)


def language_label(code: Optional[str]) -> str:
    """Turn a language code like zh_cn into a model-friendly label like Chinese (Simplified) (zh_cn)."""
    code = "" if code is None else str(code).strip()
    if code == "":
        return ""
    name = _LANGUAGE_NAMES.get(code.lower())
    if name is None:
        return code
    return f"{name} ({code})"


def build_system_content() -> str:
    prompt = (config.system_prompt or "").strip() or DEFAULT_SYSTEM_PROMPT
    return prompt.replace(
        "{first_language}", language_label(config.first_language)
    ).replace(
        "{secondary_language}", language_label(config.secondary_language)
    )


def build_messages(message: str) -> List[dict]:
    messages = []
    if config.enable_system_prompt:
        messages.append({"role": "system", "content": build_system_content()})
    messages.append({"role": "user", "content": message})
    return messages


class LLM:
    @staticmethod
    def get_client():
        client = OpenAI(api_key=config.api_key, base_url=config.base_url, timeout=30)
        return client

    @staticmethod
    def complete(client, messages):
        response = client.chat.completions.create(
            model=config.model,
            messages=messages,
            temperature=0.2,
            stream=False,
        )
        content = response.choices[0].message.content
        return "" if content is None else content

    @staticmethod
    def use(message):
        message = "" if message is None else str(message)
        if message.strip() == "":
            return ""

        try:
            client = LLM.get_client()
            messages = build_messages(message)
            result = LLM.complete(client, messages)
            if result.strip() == message.strip():
                # 模型复读了原文，补一条明确指令后重试一次
                messages.append({"role": "assistant", "content": result})
                messages.append({"role": "user", "content": _ECHO_RETRY_PROMPT})
                result = LLM.complete(client, messages)
            return result
        except Exception as e:
            server = ServerInterface.get_instance()
            if server is not None:
                server.logger.error(
                    f"[llm-translator] Translation request failed: {e}", exc_info=True
                )
            return "§cTranslation service is temporarily unavailable"
