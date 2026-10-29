import zipfile

import pytest
from PIL import Image

from conftest import make_frame
from gifweb.config import Settings
from gifweb.options import JobOptions, parse_options
from gifweb.presets import PresetStore
from gifweb.services import outputs


@pytest.fixture()
def frame_files(tmp_path):
    paths = []
    for i in range(4):
        path = tmp_path / f"frame_{i}.png"
        make_frame((60 * i, 90, 200), alpha=180).save(path)
        paths.append(path)
    return paths


def test_pingpong_sequence():
    assert outputs.pingpong_sequence([1, 2, 3, 4]) == [1, 2, 3, 4, 3, 2]
    assert outputs.pingpong_sequence([1]) == [1]


def test_gif_has_transparency_and_frames(tmp_path, frame_files):
    out = tmp_path / "a.gif"
    outputs.write_output("gif", frame_files, out, fps=10, pingpong=True)
    with Image.open(out) as img:
        assert img.n_frames == 6 and img.info.get("transparency") == 255
        assert img.info["duration"] == 100


def test_webp_is_animated_with_alpha(tmp_path, frame_files):
    out = tmp_path / "a.webp"
    outputs.write_output("webp", frame_files, out, fps=10)
    with Image.open(out) as img:
        assert img.n_frames == 4 and img.convert("RGBA").getpixel((32, 24))[3] == 180


def test_apng_is_animated_with_alpha(tmp_path, frame_files):
    out = tmp_path / "a.png"
    outputs.write_output("apng", frame_files, out, fps=10)
    with Image.open(out) as img:
        assert img.n_frames == 4 and img.convert("RGBA").getpixel((32, 24))[3] == 180


def test_png_sequence_zip_and_single(tmp_path, frame_files):
    zpath = tmp_path / "a.zip"
    outputs.write_output("png", frame_files, zpath)
    assert len(zipfile.ZipFile(zpath).namelist()) == 4
    single = tmp_path / "one.png"
    outputs.write_output("png", frame_files[:1], single)
    assert Image.open(single).size == (64, 48)
    assert outputs.extension_for("png", 1) == ".png" and outputs.extension_for("png", 3) == ".zip"


def test_no_frames_is_an_error(tmp_path):
    with pytest.raises(outputs.OutputError):
        outputs.write_output("gif", [], tmp_path / "x.gif")


# ---------------------------------------------------------------- options
def test_parse_options_clamps_and_defaults():
    settings = Settings(max_width=1000)
    opts = parse_options({"fps": "999", "width": "5000", "threshold": "-4", "grow": "50",
                          "model": "../../evil", "output_mode": "exe", "smooth": "3"}, settings)
    assert opts.fps == 60 and opts.width == 1000 and opts.threshold == 0 and opts.grow == 10
    from gifweb.services import device
    assert opts.model == device.default_model() and opts.output_mode == "gif" and opts.smooth == 1.0


def test_parse_options_rejects_garbage():
    with pytest.raises(ValueError):
        parse_options({"fps": "abc"}, Settings())


def test_parse_options_image_forces_png():
    opts = parse_options({"output_mode": "webp"}, Settings(), file_type="image")
    assert opts.output_mode == "png"


def test_job_options_roundtrip():
    opts = JobOptions(fps=7, subject_points=[[1, 2, 1]])
    assert JobOptions.from_dict({**opts.to_dict(), "unknown": 1}) == opts


# ---------------------------------------------------------------- presets
def test_presets_filter_fields_and_limit(tmp_path):
    store = PresetStore(tmp_path / "p.json")
    saved = store.save("我的预设", {"fps": 8, "evil": "x", "optimize": True, "nested": {"a": 1}})
    assert saved == {"fps": 8, "optimize": True}
    assert "我的预设" in store.list()
    with pytest.raises(ValueError):
        store.save("", {})
    assert store.delete("我的预设") and not store.delete("我的预设")


def test_parse_options_clip_range_and_unknown_model_falls_back():
    opts = parse_options({"start": "2.5", "duration": "-3", "model": "nope"}, Settings())
    assert opts.start == 2.5 and opts.duration == 0.0
    from gifweb.services import device
    assert opts.model == device.default_model()


def test_resize_never_upscales():
    from gifweb.services.media import resize_to_width
    image = Image.new("RGBA", (100, 50))
    assert resize_to_width(image, 400).size == (100, 50)
    assert resize_to_width(image, 40).size == (40, 20)


def test_subject_points_are_parsed_and_shifted_by_the_crop():
    opts = parse_options({"subject_points": "[[10, 20, 1], [5.6, 7, 0], [1, 2], [-3, 4, 1], \"x\"]",
                          "component_bbox": "[1, 2, 30, 40]", "crop_left": "100", "crop_top": "50"}, Settings())
    assert opts.subject_points == [[10, 20, 1], [6, 7, 0]]
    assert opts.frame_points() == [[110, 70, 1], [106, 57, 0]]
    assert opts.frame_bbox() == [101, 52, 130, 90]
    assert parse_options({"subject_points": "not json"}, Settings()).subject_points == []


def test_video_engine_falls_back_when_unavailable(monkeypatch):
    from gifweb.config import VIDEO_ENGINE
    from gifweb.services import background, device
    monkeypatch.setattr(device, "_info", {"device": "cpu", "providers": device.CPU, "video_engine": False,
                                          "default_model": device.CPU_DEFAULT_MODEL})
    assert background.normalize_model(VIDEO_ENGINE) == device.CPU_DEFAULT_MODEL
    assert VIDEO_ENGINE not in [value for value, _label, _help in device.model_choices()]
    monkeypatch.setattr(device, "_info", {"device": "cuda", "providers": device.CUDA, "video_engine": True,
                                          "default_model": VIDEO_ENGINE})
    assert background.normalize_model(VIDEO_ENGINE) == VIDEO_ENGINE
    assert background.rembg_model(VIDEO_ENGINE) == device.GPU_DEFAULT_MODEL


def test_removed_models_fall_back_to_the_default():
    from gifweb.services import device
    for name in ("u2net", "u2net_human_seg", "u2netp", "birefnet-general"):
        assert parse_options({"model": name}, Settings()).model == device.default_model()
    assert parse_options({"model": "isnet-anime"}, Settings()).model == "isnet-anime"
