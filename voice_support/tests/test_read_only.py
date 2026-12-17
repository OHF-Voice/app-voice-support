"""Running as a user who cannot write to the image (#40): non-root, or on a
read-only root filesystem."""

import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from voice import __main__ as entry  # noqa: E402
from voice.kaldi.model import prepare_model  # noqa: E402

pytestmark = pytest.mark.skipif(
    os.geteuid() == 0, reason="root writes to read-only folders regardless"
)


def _model(root: Path) -> Path:
    data_dir = root / "en_US-test"
    model_dir = data_dir / "model"
    (model_dir / "phones").mkdir(parents=True)
    (model_dir / "model").mkdir()
    (model_dir / "model" / "final.mdl").write_bytes(b"mdl")
    conf_dir = model_dir / "online" / "conf"
    conf_dir.mkdir(parents=True)
    (conf_dir / "online.conf").write_text(
        "--mfcc-config=/train/here/model/online/conf/mfcc.conf\n", encoding="utf-8"
    )
    (conf_dir / "mfcc.conf").write_text("--use-energy=false\n", encoding="utf-8")
    # What the shipped model has beside its .conf files, and what #40 hit.
    (conf_dir / "online.conf.bak").write_text("old\n", encoding="utf-8")
    (conf_dir / "splice_opts").write_text("--left-context=3\n", encoding="utf-8")
    return data_dir


def _read_only(path: Path) -> None:
    for folder, _dirs, files in os.walk(path):
        for name in files:
            os.chmod(Path(folder) / name, 0o444)
        os.chmod(folder, 0o555)


def _writable(path: Path) -> None:
    for folder, _dirs, files in os.walk(path):
        os.chmod(folder, 0o755)
        for name in files:
            os.chmod(Path(folder) / name, 0o644)


def test_a_prepared_model_is_not_written_again(tmp_path):
    data_dir = _model(tmp_path)
    work_dir = tmp_path / "train"
    first = prepare_model("en_US-test", data_dir, work_dir)

    # As the image ships it: prepared at build time, then not writable.
    _read_only(work_dir)
    try:
        again = prepare_model("en_US-test", data_dir, work_dir)
    finally:
        _writable(work_dir)

    assert again.online_conf == first.online_conf
    conf_dir = first.online_conf.parent
    assert (conf_dir / "online.conf.bak").read_text(encoding="utf-8") == "old\n"
    assert (conf_dir / "splice_opts").is_file()


def test_a_changed_file_is_copied_again(tmp_path):
    data_dir = _model(tmp_path)
    work_dir = tmp_path / "train"
    first = prepare_model("en_US-test", data_dir, work_dir)
    splice = data_dir / "model" / "online" / "conf" / "splice_opts"
    splice.write_text("--left-context=5\n", encoding="utf-8")

    prepare_model("en_US-test", data_dir, work_dir)

    copied = first.online_conf.parent / "splice_opts"
    assert copied.read_text(encoding="utf-8") == "--left-context=5\n"


@pytest.fixture
def no_temp_dir(monkeypatch):
    """No usable /tmp, as on a read-only root with nothing mounted there."""

    def gettempdir():
        # As tempfile's own: the folder once one is set, else the search.
        if tempfile.tempdir is None:
            raise FileNotFoundError("No usable temporary directory found")
        return tempfile.tempdir

    monkeypatch.setattr(tempfile, "tempdir", None)
    monkeypatch.setattr(tempfile, "gettempdir", gettempdir)


def test_the_data_directory_lends_a_temp_folder(tmp_path, no_temp_dir):
    entry._ensure_temp_dir(tmp_path)

    assert tempfile.tempdir == str(tmp_path / "tmp")
    with tempfile.NamedTemporaryFile(suffix=".wav") as temp:
        assert Path(temp.name).parent == tmp_path / "tmp"


def test_nowhere_to_write_is_logged_not_raised(tmp_path, no_temp_dir, caplog):
    tmp_path.chmod(0o555)
    try:
        entry._ensure_temp_dir(tmp_path)
    finally:
        tmp_path.chmod(0o755)

    assert tempfile.tempdir is None
    assert "Mount a tmpfs at /tmp" in caplog.text


def test_a_usable_temp_folder_is_left_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    entry._ensure_temp_dir(tmp_path / "data")

    assert tempfile.tempdir == str(tmp_path)
    assert not (tmp_path / "data").exists()
