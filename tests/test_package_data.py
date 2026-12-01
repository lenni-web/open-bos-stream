from pathlib import Path

import open_bos_stream


def test_runtime_map_resources_are_packaged() -> None:
    package_root = Path(open_bos_stream.__file__).parent

    assert (
        package_root / "map" / "styles" / "basic.json"
    ).is_file()
    assert (
        package_root / "map" / "layers" / "hydranten.geojson"
    ).is_file()
    assert (
        package_root
        / "map"
        / "glyphs"
        / "open-sans-regular"
        / "0-255.pbf"
    ).is_file()
    assert (
        package_root / "static" / "css" / "modern.css"
    ).is_file()


def test_every_package_file_is_installed() -> None:
    """Jede versionierte Datei im Paketordner landet auch im installierten Paket.

    Der Server installiert die Anwendung als Paket ins venv und liest
    Templates und statische Dateien aus dieser Kopie (core/paths.py). Was in
    ``package-data`` fehlt, liefert dort 404 – so fehlten in 0.28.12 die
    Icons und das Web-App-Manifest.
    """

    import subprocess
    import tomllib
    from pathlib import PurePosixPath

    import pytest

    repo = Path(__file__).resolve().parent.parent
    pyproject = tomllib.loads((repo / "pyproject.toml").read_text(encoding="utf-8"))
    patterns = pyproject["tool"]["setuptools"]["package-data"]["open_bos_stream"]
    try:
        listed = subprocess.run(
            ["git", "ls-files", "src/open_bos_stream"],
            cwd=repo, capture_output=True, text=True, check=True,
        ).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("Kein Git-Arbeitsverzeichnis.")

    missing = []
    for name in listed:
        relative = PurePosixPath(name).relative_to("src/open_bos_stream")
        if relative.suffix == ".py":
            continue
        if not any(relative.full_match(pattern) for pattern in patterns):
            missing.append(str(relative))
    assert missing == [], "In pyproject.toml unter package-data ergänzen: " + ", ".join(missing)
