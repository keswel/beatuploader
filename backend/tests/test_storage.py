"""Stored upload files keep the producer's file names (platforms show them)."""
from __future__ import annotations

import pytest

from app.config import get_settings
from app.services import storage


@pytest.fixture(autouse=True)
def _storage_in_tmp(monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "storage_dir", str(tmp_path))


def test_upload_keeps_the_producers_file_name(tmp_path):
    path = storage.upload_path(1, 7, "tascam [129bpm, E min].mp3", role="tagged")

    assert path.name == "tascam [129bpm, E min].mp3"
    assert path == tmp_path / "1" / "7" / "tagged" / "tascam [129bpm, E min].mp3"
    assert path.parent.is_dir()


def test_one_jobs_files_with_the_same_name_do_not_collide():
    master = storage.upload_path(1, 7, "beat.wav", role="master")
    stems = storage.upload_path(1, 7, "beat.wav", role="stems")

    assert master != stems
    assert master.name == stems.name == "beat.wav"


@pytest.mark.parametrize(
    ("given", "stored"),
    [
        ('a:b*c?"d<e>f|g.mp3', "abcdefg.mp3"),
        ("C# min [140bpm].wav", "C# min [140bpm].wav"),
        (r"..\..\evil.mp3", "evil.mp3"),  # no climbing out of the role folder
        ("../../evil.mp3", "evil.mp3"),
        ("..", "upload.bin"),
        ("", "upload.bin"),
    ],
)
def test_names_lose_only_what_windows_refuses(given, stored):
    assert storage.upload_path(1, 7, given, role="tagged").name == stored


def test_remove_upload_drops_the_empty_job_folders(tmp_path):
    tagged = storage.upload_path(1, 7, "beat.mp3", role="tagged")
    master = storage.upload_path(1, 7, "beat.wav", role="master")
    tagged.write_bytes(b"x")
    master.write_bytes(b"x")

    storage.remove_upload(str(tagged))
    assert not tagged.parent.exists()
    assert master.exists()  # the job folder still holds the master

    storage.remove_upload(str(master))
    assert not (tmp_path / "1" / "7").exists()
    assert (tmp_path / "1").is_dir()


def test_remove_upload_leaves_old_flat_layout_folders_alone(tmp_path):
    user_dir = tmp_path / "1"
    user_dir.mkdir()
    old = user_dir / "7_tagged_beat.mp3"
    old.write_bytes(b"x")

    storage.remove_upload(str(old))

    assert not old.exists()
    assert user_dir.is_dir()
