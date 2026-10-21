import io
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gifweb import Settings, create_app  # noqa: E402


class InlineExecutor:
    """Runs submitted jobs synchronously so tests need no polling."""

    def submit(self, fn, *args, **kwargs):
        fn(*args, **kwargs)

    def shutdown(self, *args, **kwargs):
        pass


@pytest.fixture()
def settings(tmp_path):
    return Settings(upload_dir=tmp_path / "uploads", output_dir=tmp_path / "outputs",
                    data_dir=tmp_path / "data", log_dir=tmp_path / "logs", max_upload_mb=20, max_frames=40)


@pytest.fixture()
def app(settings):
    application = create_app(settings, start_background=False)
    application.extensions["gifweb"].executor = InlineExecutor()
    application.config["TESTING"] = True
    return application


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def services(app):
    return app.extensions["gifweb"]


def make_frame(color, size=(64, 48), alpha=255) -> Image.Image:
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(image).ellipse((8, 8, size[0] - 8, size[1] - 8), fill=(*color, alpha))
    return image


def png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def gif_bytes(frames: int = 4) -> bytes:
    images = [make_frame((40 * i % 255, 120, 200)).convert("P") for i in range(1, frames + 1)]
    buffer = io.BytesIO()
    images[0].save(buffer, format="GIF", save_all=True, append_images=images[1:], duration=100, loop=0)
    return buffer.getvalue()
