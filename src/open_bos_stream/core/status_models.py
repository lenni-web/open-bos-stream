"""Statusmodelle: Zustand von Streamer, MediaMTX und System (keine Konfiguration)."""

from pydantic import BaseModel


# ---------------------------------------------------------
# Statusmodelle
# ---------------------------------------------------------

class ComponentStatus(BaseModel):
    name: str
    online: bool


class StreamStatus(BaseModel):
    running: bool
    pid: int | None = None


class SystemStatus(BaseModel):
    cpu: float = 0
    ram: float = 0
    temperature: float | None = None


class MediaMTXStatus(BaseModel):
    online: bool
    publisher: bool

    path: str | None = None

    readers: int = 0

    ready: bool = False

    source: str | None = None

    tracks: int = 0

    codec: str | None = None

    width: int = 0

    height: int = 0

    bytes_received: int = 0

    bytes_sent: int = 0

    online_time: str | None = None

# ---------------------------------------------------------
# Streaminformationen
# ---------------------------------------------------------

class StreamInfo(BaseModel):
    online: bool
    protocol: str = "offline"
    viewers: int = 0
    recording: bool = False


class HealthStatus(BaseModel):
    capture: ComponentStatus
    ffmpeg: ComponentStatus
    mediamtx: MediaMTXStatus
    stream: StreamStatus
    system: SystemStatus

# ---------------------------------------------------------
# System Info
# ---------------------------------------------------------

class NetworkInfo(BaseModel):
    hostname: str
    interface: str
    ipv4: str
    ipv6: str
    mac: str

class ApplicationInfo(BaseModel):
    name: str
    version: str


class HardwareInfo(BaseModel):
    model: str
    architecture: str


class OperatingSystemInfo(BaseModel):
    system: str
    distribution: str
    kernel: str

class RuntimeInfo(BaseModel):
    python: str
    ffmpeg: str
    mediamtx: str = "Unknown"


class SystemInfo(BaseModel):
    application: ApplicationInfo
    hardware: HardwareInfo
    operating_system: OperatingSystemInfo
    runtime: RuntimeInfo
    network: NetworkInfo
