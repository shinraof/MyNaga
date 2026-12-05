"""Human-readable and XKB/AZERTY layout-aware key token formatting for the GUI."""

from collections.abc import Mapping

_SPECIAL_LABELS: dict[str, str] = {
    "left_alt": "Left Alt",
    "right_alt": "Right Alt",
    "left_ctrl": "Left Ctrl",
    "right_ctrl": "Right Ctrl",
    "left_shift": "Left Shift",
    "right_shift": "Right Shift",
    "left_super": "Left Super",
    "right_super": "Right Super",
    "page_up": "Page Up",
    "page_down": "Page Down",
    "left_brace": "[",
    "right_brace": "]",
    "caps_lock": "Caps Lock",
    "num_lock": "Num Lock",
    "scroll_lock": "Scroll Lock",
    "print_screen": "Print Screen",
    "102nd": "ISO <>",
    "volume_up": "Volume Up",
    "volume_down": "Volume Down",
    "volume_mute": "Mute",
    "mic_mute": "Mic Mute",
    "media_play_pause": "Play/Pause",
    "media_next": "Next Track",
    "media_prev": "Prev Track",
    "media_stop": "Stop",
}

AZERTY_FR_SYMBOLS: dict[str, str] = {
    "1": "&",
    "2": "é",
    "3": '"',
    "4": "'",
    "5": "(",
    "6": "-",
    "7": "è",
    "8": "_",
    "9": "ç",
    "0": "à",
    "minus": ")",
    "q": "a",
    "w": "z",
    "a": "q",
    "z": "w",
    "semicolon": "m",
}


def format_key_token(
    token: str, layout_symbols: Mapping[str, str] | None = None
) -> str:
    """Format a physical evdev key token with optional XKB layout symbol annotation."""
    if token in _SPECIAL_LABELS:
        base = _SPECIAL_LABELS[token]
    elif token.startswith("kp_"):
        base = f"Numpad {token[3:].replace('_', ' ').title()}"
    elif token.startswith("f") and token[1:].isdigit():
        base = token.upper()
    else:
        base = token.replace("_", " ").title() if len(token) > 1 else token.upper()

    if layout_symbols and token in layout_symbols:
        symbol = layout_symbols[token]
        if symbol.lower() != base.lower():
            return f"{base} ({symbol})"
    return base
