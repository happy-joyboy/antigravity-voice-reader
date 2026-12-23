"""Voice Reader: modular, cross-platform local TTS with pluggable backends."""

from .backends import TTSBackend, create_backends
from .cleaner import clean_and_split, parse_block_selection
from .config import apply_config_patch, load_config, save_config
from .player import BlockPlayer, save_blocks_wav

__all__ = [
    "BlockPlayer",
    "TTSBackend",
    "apply_config_patch",
    "clean_and_split",
    "create_backends",
    "load_config",
    "parse_block_selection",
    "save_blocks_wav",
    "save_config",
]
