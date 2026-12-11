"""Central Unicode typography for Nexus Bot's outgoing Telegram text.

Only presentation strings are transformed. Commands, HTML tags, URLs, entities,
and text inside <code>/<pre> blocks remain unchanged.
"""
import json
import re

_UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_LOWER = "abcdefghijklmnopqrstuvwxyz"
_STYLED = (
    "𝑨𝑩𝑪𝑫𝑬𝑭𝑮𝑯𝑰𝑱𝑲𝑳𝑴𝑵𝑶𝑷𝑸𝑹𝑺𝑻𝑼𝑽𝑾𝑿𝒀𝒁"
    "𝒂𝒃𝒄𝒅𝒆𝒇𝒈𝒉𝒊𝒋𝒌𝒍𝒎𝒏𝒐𝒑𝒒𝒓𝒔𝒕𝒖𝒗𝒘𝒙𝒚𝒛"
)
_TRANSLATION = str.maketrans(_UPPER + _LOWER, _STYLED)

_PROTECTED = re.compile(
    r"(<code\b[^>]*>.*?</code>|<pre\b[^>]*>.*?</pre>|<[^>]+>|"
    r"https?://[^\s<>]+|&(?:#[0-9]+|#x[0-9a-f]+|[a-z][a-z0-9]+);|"
    r"(?<![\w])/[A-Za-z][A-Za-z0-9_]*)",
    re.IGNORECASE | re.DOTALL,
)


def style_text(value):
    """Convert Latin letters to the Nexus bold-italic Unicode alphabet."""
    if not isinstance(value, str) or not value:
        return value
    parts = _PROTECTED.split(value)
    return "".join(
        part if index % 2 else part.translate(_TRANSLATION)
        for index, part in enumerate(parts)
    )


def _style_nested(value):
    if isinstance(value, list):
        return [_style_nested(item) for item in value]
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if key in {"text", "caption", "question"} and isinstance(item, str):
                result[key] = style_text(item)
            else:
                result[key] = _style_nested(item)
        return result
    return value


def _style_markup(value):
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except (TypeError, ValueError):
            return value
        return json.dumps(_style_nested(decoded), ensure_ascii=False)
    if isinstance(value, dict):
        return _style_nested(value)
    if hasattr(value, "to_dict"):
        try:
            return json.dumps(_style_nested(value.to_dict()), ensure_ascii=False)
        except Exception:
            return value
    return value


def install_font_style(bot):
    """Install one outgoing-message formatter for all Nexus feature modules."""
    from telegram import Bot

    if getattr(Bot, "_nexus_font_style_installed", False):
        return

    original_post = Bot._post

    async def styled_post(self, endpoint, data=None, *args, **kwargs):
        if isinstance(data, dict):
            data = dict(data)
            if isinstance(data.get("text"), str) and not data.get("entities"):
                data["text"] = style_text(data["text"])
            if isinstance(data.get("caption"), str) and not data.get("caption_entities"):
                data["caption"] = style_text(data["caption"])
            if "reply_markup" in data:
                data["reply_markup"] = _style_markup(data["reply_markup"])
            if isinstance(data.get("media"), str):
                try:
                    media = json.loads(data["media"])
                    data["media"] = json.dumps(_style_nested(media), ensure_ascii=False)
                except (TypeError, ValueError):
                    pass
        return await original_post(self, endpoint, data, *args, **kwargs)

    Bot._post = styled_post
    Bot._nexus_font_style_installed = True

    # Style InlineKeyboardButton labels too; callback data and URLs are untouched.
    try:
        from telegram import InlineKeyboardButton

        if not getattr(InlineKeyboardButton, "_nexus_font_style_installed", False):
            original_init = InlineKeyboardButton.__init__

            def styled_button_init(self, *args, **kwargs):
                args = list(args)
                if args and isinstance(args[0], str):
                    args[0] = style_text(args[0])
                elif isinstance(kwargs.get("text"), str):
                    kwargs["text"] = style_text(kwargs["text"])
                return original_init(self, *args, **kwargs)

            InlineKeyboardButton.__init__ = styled_button_init
            InlineKeyboardButton._nexus_font_style_installed = True
    except Exception:
        # Message typography still works if the installed PTB version differs.
        pass
