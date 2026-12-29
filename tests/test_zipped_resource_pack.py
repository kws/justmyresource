"""Tests for ZippedResourcePack using real package files and ZIP readers."""

from __future__ import annotations

import gc
import json
import pickle
import zipfile
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from unittest.mock import patch

import pytest

from justmyresource.pack_utils import ZippedResourcePack
from justmyresource.types import PackInfo


@pytest.fixture
def package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr("justmyresource.pack_utils.files", lambda name: tmp_path)
    return tmp_path


@pytest.fixture
def icons(package: Path) -> Path:
    path = package / "icons.zip"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("outlined/", b"")
        archive.writestr("outlined/icon3.svg", b"<svg>icon3</svg>")
        archive.writestr("icon2.svg", b"<svg>icon2</svg>")
        archive.writestr("icon1.svg", b"<svg>icon1</svg>")
    return path


@pytest.fixture
def pack(icons: Path) -> Iterator[ZippedResourcePack]:
    pack = ZippedResourcePack("test_package", default_content_type="image/svg+xml")
    yield pack
    pack.close()


def test_lazy_reader_shared_by_reads_listing_and_suggestions(icons: Path) -> None:
    with patch("zipfile.ZipFile", wraps=zipfile.ZipFile) as opened:
        with ZippedResourcePack("test_package") as pack:
            pack.close()
            assert not opened.called
            with pytest.raises(
                ValueError, match=r"not found in pack\. Similar names: icon1.svg"
            ):
                pack.get_resource("icon1")
            expected = ["icon1.svg", "icon2.svg", "outlined/icon3.svg"]
            assert list(pack.list_resources()) == expected
            assert pack.get_resource("icon2.svg").data == b"<svg>icon2</svg>"
            assert pack.get_resource("outlined/icon3.svg").data == b"<svg>icon3</svg>"
            assert pack.get_resource("icon2.svg").data == b"<svg>icon2</svg>"
            with pytest.raises(ValueError, match="not found in pack"):
                pack.get_resource("missing.svg")
            opened.assert_called_once()


def test_listing_is_lazy_and_cached(pack: ZippedResourcePack) -> None:
    original = zipfile.ZipFile.namelist
    with (
        patch.object(zipfile.ZipFile, "read", side_effect=AssertionError),
        patch.object(
            zipfile.ZipFile, "namelist", autospec=True, side_effect=original
        ) as names,
    ):
        listing = pack.list_resources()
        names.assert_not_called()
        assert list(listing) == list(pack.list_resources())
        names.assert_called_once()


def test_close_releases_file_and_refreshes_listing(
    pack: ZippedResourcePack, icons: Path
) -> None:
    with patch("zipfile.ZipFile", wraps=zipfile.ZipFile) as opened:
        assert "icon1.svg" in list(pack.list_resources())
        stream = opened.call_args.args[0]
        assert not stream.closed
        pack.close()
        pack.close()
        assert stream.closed
        opened.assert_called_once()

    with zipfile.ZipFile(icons, "w") as archive:
        archive.writestr("new.svg", b"new")
    assert list(pack.list_resources()) == ["new.svg"]
    assert pack.get_resource("new.svg").data == b"new"


def test_failed_open_can_be_retried(package: Path) -> None:
    path = package / "custom.zip"
    with ZippedResourcePack("test_package", archive_name=path.name) as pack:
        with pytest.raises(FileNotFoundError):
            pack.get_resource("entry")
        path.write_bytes(b"not an archive")
        with (
            patch("zipfile.ZipFile", wraps=zipfile.ZipFile) as opened,
            pytest.raises(zipfile.BadZipFile),
        ):
            list(pack.list_resources())
        assert opened.call_args.args[0].closed
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("entry", b"ok")
        assert pack.get_resource("entry").data == b"ok"


def test_packs_have_independent_readers(pack: ZippedResourcePack, icons: Path) -> None:
    with zipfile.ZipFile(icons.with_name("other.zip"), "w") as archive:
        archive.writestr("icon1.svg", b"other")
    with ZippedResourcePack("test_package", archive_name="other.zip") as other:
        assert pack.get_resource("icon1.svg").text == "<svg>icon1</svg>"
        assert other.get_resource("icon1.svg").data == b"other"
        pack.close()
        assert other.get_resource("icon1.svg").data == b"other"


def test_listing_can_finish_after_close(pack: ZippedResourcePack) -> None:
    listing = pack.list_resources()
    assert next(listing) == "icon1.svg"
    pack.close()
    assert list(listing) == ["icon2.svg", "outlined/icon3.svg"]


def test_concurrent_first_access_uses_one_reader(pack: ZippedResourcePack) -> None:
    start = Barrier(8, timeout=5)

    def access(i: int) -> str:
        start.wait()
        if i % 2:
            return pack.get_resource("icon1.svg").text
        return next(pack.list_resources())

    with (
        patch("zipfile.ZipFile", wraps=zipfile.ZipFile) as opened,
        ThreadPoolExecutor(8) as pool,
    ):
        assert list(pool.map(access, range(8))) == ["icon1.svg", "<svg>icon1</svg>"] * 4
        opened.assert_called_once()


def test_close_waits_for_in_flight_read(pack: ZippedResourcePack) -> None:
    reading, resume, closing = Event(), Event(), Event()
    read = zipfile.ZipFile.read

    def paused_read(archive: zipfile.ZipFile, name: str) -> bytes:
        reading.set()
        assert resume.wait(5)
        return read(archive, name)

    def close() -> None:
        closing.set()
        pack.close()

    with (
        patch.object(zipfile.ZipFile, "read", paused_read),
        ThreadPoolExecutor(2) as pool,
    ):
        result = pool.submit(pack.get_resource, "icon1.svg")
        try:
            assert reading.wait(5)
            done = pool.submit(close)
            assert closing.wait(5)
            assert not done.done()
        finally:
            resume.set()
        assert result.result(timeout=5).text == "<svg>icon1</svg>"
        done.result(timeout=5)
    assert pack.get_resource("icon2.svg").text == "<svg>icon2</svg>"


def test_context_exit_and_collection_release_reader(icons: Path) -> None:
    with patch("zipfile.ZipFile", wraps=zipfile.ZipFile) as opened:
        with (
            pytest.raises(ValueError, match="not found"),
            ZippedResourcePack("test_package") as pack,
        ):
            pack.get_resource("missing")
        assert opened.call_args.args[0].closed
        pack.get_resource("icon1.svg")
        stream = opened.call_args.args[0]
        assert not stream.closed
        del pack
        gc.collect()
        assert stream.closed


def test_pickle_does_not_transfer_an_open_reader(pack: ZippedResourcePack) -> None:
    with patch("zipfile.ZipFile", wraps=zipfile.ZipFile) as opened:
        expected = pack.get_resource("icon1.svg")
        with pickle.loads(pickle.dumps(pack)) as other:
            assert other.get_resource("icon1.svg") == expected
        assert pack.get_resource("icon1.svg") == expected
        assert opened.call_count == 2


def test_process_change_reopens_reader(pack: ZippedResourcePack) -> None:
    with patch("zipfile.ZipFile", wraps=zipfile.ZipFile) as opened:
        expected = pack.get_resource("icon1.svg")
        with patch("os.getpid", return_value=-1):
            assert pack.get_resource("icon1.svg") == expected
            assert pack.get_resource("icon1.svg") == expected
        assert opened.call_count == 2


class IconPack(ZippedResourcePack):
    def _normalize_name(self, name: str) -> str:
        return name.removesuffix(".svg") + ".svg"


def test_normalized_name_and_fresh_metadata(icons: Path) -> None:
    manifest = {"pack": {"version": "1.0.0"}, "contents": {"format": "image/svg+xml"}}
    (icons.parent / "pack_manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    with IconPack("test_package") as pack:
        content = pack.get_resource("icon1")
        assert content.text == "<svg>icon1</svg>"
        assert content.content_type == "image/svg+xml"
        assert content.encoding == "utf-8"
        assert content.metadata == {"pack_version": "1.0.0"}
        content.metadata.clear()
        assert pack.get_resource("icon1.svg").metadata == {"pack_version": "1.0.0"}


@pytest.mark.parametrize(
    ("mime", "encoding"),
    [("text/plain", "utf-8"), ("image/svg+xml", "utf-8"), ("image/png", None)],
)
def test_encoding_detection(icons: Path, mime: str, encoding: str | None) -> None:
    with ZippedResourcePack("test_package", default_content_type=mime) as pack:
        assert pack.get_resource("icon1.svg").encoding == encoding


@pytest.mark.parametrize("invalid", [False, True])
def test_missing_or_invalid_manifest(package: Path, invalid: bool) -> None:
    if invalid:
        (package / "pack_manifest.json").write_text("{", encoding="utf-8")
    pack = ZippedResourcePack("test_package")
    assert pack.get_manifest() == {}
    assert pack.get_pack_info() == PackInfo(description="Resource pack")
    assert pack.default_content_type == "application/octet-stream"
    assert pack.get_prefixes() == []
    assert pack._normalize_name("icon") == "icon"
    assert pack._normalize_name("icon.svg") == "icon.svg"


def test_manifest_defaults_and_explicit_overrides(package: Path) -> None:
    manifest = {
        "pack": {
            "name": "test-pack",
            "version": "1.0.0",
            "prefixes": ["test", "t"],
            "description": "Pack from manifest",
            "source_url": "https://example.com/manifest",
            "upstream_license": "ISC",
        },
        "contents": {"format": "image/svg+xml"},
    }
    (package / "pack_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    pack = ZippedResourcePack("test_package")
    assert pack.get_manifest() == manifest
    assert pack.get_prefixes() == ["test", "t"]
    assert pack.get_pack_info() == PackInfo(
        "Pack from manifest", "https://example.com/manifest", "ISC"
    )
    assert pack.default_content_type == "image/svg+xml"

    info = PackInfo("Explicit pack info", "https://example.com/explicit", "MIT")
    custom = ZippedResourcePack(
        "test_package",
        prefixes=["custom"],
        pack_info=info,
        default_content_type="image/png",
    )
    assert custom.get_prefixes() == ["custom"]
    assert custom.get_pack_info() == info
    assert custom.default_content_type == "image/png"
