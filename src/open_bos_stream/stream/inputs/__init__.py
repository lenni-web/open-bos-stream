from .registry import registry

#
# Builder laden: Jedes Modul registriert sich beim Import in ``registry``.
#

from . import v4l2  # noqa: F401
from . import rtsp  # noqa: F401
from . import rtmp  # noqa: F401
from . import srt  # noqa: F401
from . import udp  # noqa: F401
from . import http  # noqa: F401
from . import hls  # noqa: F401

__all__ = [
    "registry",
]