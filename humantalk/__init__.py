"""HumanTalk: local inference for the HumanTalk Chinese polishing model."""

__version__ = "0.1.0"

from .core import Polisher  # noqa: E402
from .prompt import SYSTEM_PROMPT  # noqa: E402

__all__ = ["Polisher", "SYSTEM_PROMPT", "__version__"]
