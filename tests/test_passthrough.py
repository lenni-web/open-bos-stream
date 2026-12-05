from pathlib import Path

from open_bos_stream.core.config import ConfigLoader
from open_bos_stream.core.models import (
    AppConfig,
    SourceConfig,
)
from open_bos_stream.core.status_models import MediaMTXStatus
from open_bos_stream.stream.command import FFmpegCommandBuilder
from open_bos_stream.stream.service import StreamService
from open_bos_stream.stream.inputs.rtmp import repair_input_url
from open_bos_stream.recording.command import RecordingCommandBuilder
from open_bos_stream.stream_output.command import (
    StreamOutputCommandBuilder,
)


class FakeMediaMTXService:
    def __init__(self, ready: bool) -> None:
        self.ready = ready
        self.requested_paths: list[str] = []

    def status(self, path: str) -> MediaMTXStatus:
        self.requested_paths.append(path)

        return MediaMTXStatus(
            online=True,
            publisher=self.ready,
            path=path,
            ready=self.ready,
        )


def test_repair_input_url_only_mirrors_local_mediamtx() -> None:
    assert repair_input_url(
        "rtmp://127.0.0.1:1935/live/drohne"
    ) == (
        "rtsp://127.0.0.1:8554/live/drohne",
        True,
    )
    assert repair_input_url(
        "rtmp://example.test/live/drohne"
    ) == (
        "rtmp://example.test/live/drohne",
        False,
    )


def test_passthrough_uses_mediamtx_path_without_pid() -> None:
    config = ConfigLoader().load()
    mediamtx = FakeMediaMTXService(ready=True)
    service = StreamService(
        config=config,
        mediamtx_service=mediamtx,
    )

    assert config.stream.passthrough is True
    assert service.managed is False
    assert service.running is True
    assert service.pid is None
    assert mediamtx.requested_paths == ["quelle-1"]


def test_passthrough_waits_for_external_publisher() -> None:
    config = ConfigLoader().load()
    service = StreamService(
        config=config,
        mediamtx_service=FakeMediaMTXService(ready=False),
    )

    try:
        service.start()
    except RuntimeError as exc:
        assert "Warte auf einen Publisher" in str(exc)
    else:
        raise AssertionError("start() must wait for the external publisher")


def test_capture_card_always_uses_managed_streamer() -> None:
    config = ConfigLoader().load()
    config.sources[0].type = "v4l2"
    config.sources[0].profile = "transcode"

    service = StreamService(
        config=config,
        mediamtx_service=FakeMediaMTXService(ready=False),
    )

    assert config.passthrough_active is False
    assert service.managed is True


def test_capture_card_config_is_normalized() -> None:
    data = ConfigLoader().load().model_dump()
    data["sources"] = []
    data["source_profile"] = "capture_card"
    data["input"]["type"] = "v4l2"
    data["input"]["mode"] = "copy"
    data["encoder"]["codec"] = "copy"
    data["stream"]["passthrough"] = True
    data["stream"]["name"] = "live/drohne"
    data["stream"]["rtsp_url"] = (
        "rtsp://127.0.0.1:8554/live/drohne"
    )

    config = AppConfig(**data)

    assert config.input.mode == "transcode"
    assert config.encoder.codec == "h264_v4l2m2m"
    assert config.stream.passthrough is False
    assert config.stream.name == "drohne"
    assert config.stream.rtsp_url == (
        "rtsp://127.0.0.1:8554/drohne"
    )


def test_rtmp_passthrough_profile_is_normalized() -> None:
    data = ConfigLoader().load().model_dump()
    data["sources"] = []
    data["source_profile"] = "rtmp_passthrough"
    data["input"]["type"] = "v4l2"
    data["encoder"]["codec"] = "h264_v4l2m2m"
    data["stream"]["name"] = "drohne"
    data["stream"]["passthrough"] = False

    config = AppConfig(**data)

    assert config.input.type == "rtmp"
    assert config.input.mode == "copy"
    assert config.encoder.codec == "copy"
    assert config.stream.passthrough is True
    assert config.stream.name == "live/drohne"
    assert config.input.url == (
        "rtmp://127.0.0.1:1935/live/drohne"
    )


def test_rtmp_repair_profile_uses_managed_copy_relay() -> None:
    data = ConfigLoader().load().model_dump()
    data["sources"] = []
    data["source_profile"] = "rtmp_repair"
    data["input"]["url"] = (
        "rtmp://127.0.0.1:1935/live/drohne"
    )
    data["stream"]["name"] = "live/drohne"

    config = AppConfig(**data)
    service = StreamService(
        config=config,
        mediamtx_service=FakeMediaMTXService(ready=False),
    )

    assert config.input.type == "rtmp"
    assert config.input.mode == "copy_repair"
    assert config.encoder.codec == "copy"
    assert config.stream.passthrough is False
    assert config.stream.name == "drohne"
    assert config.stream.rtsp_url == (
        "rtsp://127.0.0.1:8554/drohne"
    )
    assert service.managed is True


def test_rtmp_repair_command_normalizes_timestamps_without_transcoding() -> None:
    data = ConfigLoader().load().model_dump()
    data["sources"] = []
    data["source_profile"] = "rtmp_repair"
    data["input"]["url"] = (
        "rtmp://127.0.0.1:1935/live/drohne"
    )
    config = AppConfig(**data)

    command = FFmpegCommandBuilder(config).build()

    assert ["-c:v", "copy"] == command[
        command.index("-c:v"):command.index("-c:v") + 2
    ]
    assert "+genpts+discardcorrupt+nobuffer" in command
    assert ["-flags", "low_delay"] == command[
        command.index("-flags"):
        command.index("-flags") + 2
    ]
    assert (
        "rtsp://127.0.0.1:8554/live/drohne"
        in command
    )
    assert (
        "rtmp://127.0.0.1:1935/live/drohne"
        not in command
    )
    input_index = command.index(
        "rtsp://127.0.0.1:8554/live/drohne"
    )
    assert command[input_index - 5:input_index] == [
        "-rtsp_transport",
        "tcp",
        "-max_delay",
        "0",
        "-i",
    ]
    assert ["-use_wallclock_as_timestamps", "1"] == command[
        command.index("-use_wallclock_as_timestamps"):
        command.index("-use_wallclock_as_timestamps") + 2
    ]
    assert ["-max_delay", "0"] == command[
        command.index("-max_delay"):
        command.index("-max_delay") + 2
    ]
    assert ["-max_interleave_delta", "100000"] == command[
        command.index("-max_interleave_delta"):
        command.index("-max_interleave_delta") + 2
    ]
    assert ["-flush_packets", "1"] == command[
        command.index("-flush_packets"):
        command.index("-flush_packets") + 2
    ]
    assert ["-muxdelay", "0"] == command[
        command.index("-muxdelay"):
        command.index("-muxdelay") + 2
    ]
    assert ["-map", "0:a:0?", "-c:a", "copy"] == command[
        command.index("0:a:0?") - 1:
        command.index("0:a:0?") + 3
    ]
    assert "-vf" not in command
    assert "-filter_complex" not in command


def test_custom_v4l2_cannot_enable_passthrough() -> None:
    data = ConfigLoader().load().model_dump()
    data["sources"] = []
    data["source_profile"] = "custom"
    data["input"]["type"] = "v4l2"
    data["encoder"]["codec"] = "copy"
    data["stream"]["passthrough"] = True

    config = AppConfig(**data)

    assert config.source_profile == "custom"
    assert config.input.mode == "transcode"
    assert config.encoder.codec == "h264_v4l2m2m"
    assert config.stream.passthrough is False


def test_transcoding_rtsp_output_uses_tcp() -> None:
    config = ConfigLoader().load()
    config.stream.passthrough = False
    config.encoder.codec = "libx264"

    command = FFmpegCommandBuilder(config).build()
    output_index = command.index(config.stream.rtsp_url)

    assert command[output_index - 4:output_index] == [
        "-rtsp_transport",
        "tcp",
        "-f",
        "rtsp",
    ]


def test_source_transcoding_overrides_global_encoder_options() -> None:
    config = ConfigLoader().load()
    config.encoder.codec = "h264_v4l2m2m"
    config.encoder.bitrate = "8M"
    source = SourceConfig(
        id="kamera-1",
        name="Kamera 1",
        type="rtsp",
        url="rtsp://192.0.2.10/Preview_01_main",
        profile="transcode",
        codec="libx264",
        bitrate="3M",
        pixel_format="yuv420p",
        gop=50,
        preset="veryfast",
        tune="zerolatency",
    )

    command = FFmpegCommandBuilder(config).build_source(source)

    assert command[command.index("-c:v") + 1] == "libx264"
    assert command[command.index("-b:v") + 1] == "3M"
    assert command[command.index("-g") + 1] == "50"
    assert command[command.index("-preset") + 1] == "veryfast"


def test_copy_mode_never_builds_video_filters_or_overlay() -> None:
    config = ConfigLoader().load()
    config.encoder.codec = "copy"
    config.stream.overlay.source = "clock"

    command = FFmpegCommandBuilder(config).build()

    assert "-vf" not in command
    assert "-filter_complex" not in command
    assert config.stream.overlay.font not in " ".join(command)


def test_recording_tolerates_corrupt_input_packets() -> None:
    command = RecordingCommandBuilder().build(
        Path("recording.mp4"),
        "rtsp://127.0.0.1:8554/quelle-1",
        transcode_video=True,
    )

    assert "+genpts+discardcorrupt" in command
    assert ["-err_detect", "ignore_err"] == command[
        command.index("-err_detect"):command.index("-err_detect") + 2
    ]


def test_srt_output_command_is_flat_and_uses_direct_stream() -> None:
    config = ConfigLoader().load()
    output = next(
        item
        for item in config.stream_outputs
        if item.type == "srt"
    )

    command = StreamOutputCommandBuilder(config).build(output)

    assert all(isinstance(item, str) for item in command)
    assert config.stream.rtsp_url in command
    assert ["-c:v", "copy"] == command[
        command.index("-c:v"):command.index("-c:v") + 2
    ]
    assert ["-c:a", "copy"] == command[
        command.index("-c:a"):command.index("-c:a") + 2
    ]
    assert "streamid=" not in command[-1]


def test_stream_output_uses_its_selected_source() -> None:
    config = ConfigLoader().load()
    selected = SourceConfig(
        id="kamera-zwei",
        name="Kamera zwei",
        type="rtsp",
        url="rtsp://192.0.2.20/main",
        profile="direct",
    )
    config.sources.append(selected)
    output = config.stream_outputs[0].model_copy(
        update={"source_id": selected.id},
        deep=True,
    )

    command = StreamOutputCommandBuilder(config).build(output)

    assert command[command.index("-i") + 1] == (
        "rtsp://127.0.0.1:8554/kamera-zwei-view"
    )


def test_srt_output_preserves_custom_connection_parameters() -> None:
    config = ConfigLoader().load()
    output = next(
        item
        for item in config.stream_outputs
        if item.type == "srt"
    ).model_copy(deep=True)
    output.url = (
        "srt://example.test:8890"
        "?streamid=publish:custom&latency=200"
    )

    command = StreamOutputCommandBuilder(config).build(output)
    target = command[-1]

    assert target.count("streamid=") == 1
    assert "streamid=publish%3Acustom" in target
    assert "latency=200" in target
    assert "mode=caller" in target


def test_copied_hevc_recording_is_tagged_for_apple_players() -> None:
    copied = RecordingCommandBuilder().build(
        Path("recording.mp4"),
        "rtsp://127.0.0.1:8554/quelle-1",
        hevc=True,
    )
    h264 = RecordingCommandBuilder().build(
        Path("recording.mp4"),
        "rtsp://127.0.0.1:8554/quelle-1",
    )

    assert ["-c:v", "copy"] == copied[
        copied.index("-c:v"):copied.index("-c:v") + 2
    ]
    assert ["-tag:v", "hvc1"] == copied[
        copied.index("-tag:v"):copied.index("-tag:v") + 2
    ]
    assert "-tag:v" not in h264


def test_rtsp_output_publishes_source_without_reencoding() -> None:
    from open_bos_stream.core.models import StreamOutputConfig

    config = ConfigLoader().load()
    output = StreamOutputConfig(
        type="rtsp",
        name="RTSP-Test",
        url="rtsp://media.example.test:8554/einsatz",
    )

    command = StreamOutputCommandBuilder(config).build(output)

    assert command[-1] == "rtsp://media.example.test:8554/einsatz"
    assert ["-f", "rtsp"] == command[command.index("-f"):command.index("-f") + 2]
    assert ["-c:v", "copy"] == command[command.index("-c:v"):command.index("-c:v") + 2]


def test_output_type_and_scheme_are_validated() -> None:
    import pytest
    from pydantic import ValidationError

    from open_bos_stream.core.models import StreamOutputConfig
    from open_bos_stream.stream.exceptions import ConfigurationError

    with pytest.raises(ValidationError):
        StreamOutputConfig(type="hls", name="x", url="http://x")
    output = StreamOutputConfig(type="rtsp", name="x", url="rtmp://falsch")
    with pytest.raises(ConfigurationError):
        StreamOutputCommandBuilder(ConfigLoader().load()).build(output)
