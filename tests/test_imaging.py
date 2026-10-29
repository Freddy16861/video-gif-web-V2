import numpy as np
from PIL import Image

from conftest import make_frame
from gifweb.services import imaging


def test_build_crop_box_clamps_margins():
    assert imaging.build_crop_box(100, 80, 0, 0, 0, 0) == (0, 0, 100, 80)
    assert imaging.build_crop_box(100, 80, 10, 5, 20, 15) == (10, 5, 80, 65)
    # margins larger than the image still leave at least one pixel
    left, top, right, bottom = imaging.build_crop_box(100, 80, 500, 500, 500, 500)
    assert right > left and bottom > top


def test_crop_to_margins_crops():
    image = Image.new("RGBA", (100, 80), (255, 0, 0, 255))
    assert imaging.crop_to_margins(image, {"left": 10, "top": 10, "right": 0, "bottom": 0}).size == (90, 70)


def test_crop_to_margins_noop():
    image = Image.new("RGBA", (10, 10))
    assert imaging.crop_to_margins(image, {}) is image


def test_alpha_threshold_removes_faint_pixels():
    image = Image.new("RGBA", (2, 1))
    image.putpixel((0, 0), (255, 0, 0, 40))
    image.putpixel((1, 0), (255, 0, 0, 200))
    out = imaging.apply_alpha_threshold(image, 128)
    assert out.getpixel((0, 0))[3] == 0 and out.getpixel((1, 0))[3] == 200


def test_alpha_grow_expands_shape():
    image = make_frame((255, 0, 0))
    before = np.array(image.getchannel("A")).astype(bool).sum()
    after = np.array(imaging.apply_alpha_adjust(image.copy(), 0, 3).getchannel("A")).astype(bool).sum()
    assert after > before


def test_component_bbox_clears_outside():
    image = Image.new("RGBA", (10, 10), (1, 2, 3, 255))
    out = imaging.apply_component_bbox(image, [2, 2, 5, 5])
    alpha = np.array(out.getchannel("A"))
    assert alpha[3, 3] == 255 and alpha[0, 0] == 0 and alpha[9, 9] == 0


def test_detect_components_finds_blob():
    image = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
    image.paste((255, 255, 255, 255), (10, 10, 50, 50))
    components = imaging.detect_components(image, 128, min_area=100)
    assert len(components) == 1 and components[0]["bbox"] == [10, 10, 50, 50]


def test_smooth_alpha_values_reduces_flicker_but_keeps_motion():
    flat = np.full((4, 4), 200.0, dtype=np.float32)
    flicker = flat.copy()
    flicker[0, 0] = 100.0
    out = imaging.smooth_alpha_values([flat, flicker, flat], 1.0)
    assert out[1][0, 0] == 200.0  # flicker removed
    moving = imaging.smooth_alpha_values([np.zeros((4, 4), np.float32), flat, np.full((4, 4), 255.0, np.float32)], 1.0)
    assert moving[1][0, 0] == 200.0  # neighbours disagree -> untouched


def test_smooth_alpha_sequence_rewrites_files(tmp_path):
    paths = []
    for i, alpha in enumerate((200, 100, 200)):
        path = tmp_path / f"f{i}.png"
        Image.new("RGBA", (4, 4), (10, 20, 30, alpha)).save(path)
        paths.append(path)
    imaging.smooth_alpha_sequence(paths, 1.0)
    assert Image.open(paths[1]).getpixel((0, 0))[3] == 200


def test_bound_alpha_clears_far_pixels_and_fills_the_core():
    from gifweb.services.video_matting import bound_alpha
    mask = np.zeros((100, 100), bool)
    mask[30:70, 30:70] = True
    alpha = np.zeros((100, 100), np.float32)
    alpha[0:5, 0:5] = 1.0       # stray blob far from the tracked subject
    alpha[68:72, 50] = 0.5      # soft edge right at the mask border
    out = bound_alpha(alpha, mask)
    assert out[2, 2] == 0.0
    assert out[50, 50] == 1.0   # solid interior kept even though MatAnyone said 0
    assert 0.3 < out[70, 50] <= 0.5
    assert not bound_alpha(alpha, np.zeros_like(mask)).any()
