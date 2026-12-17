"""Uploads of both ComfyUI clients (comfyui_client.py and comfyui_api.py): two
programs working on one server must never get each other's picture. The server
is faked: it keeps files like ComfyUI does, so a reused name overwrites."""

import io
import json
import pathlib
import re
import struct
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins" / "comfyui-service"))
import comfyui_api as api  # noqa: E402
import comfyui_client as client  # noqa: E402

URL = "http://comfy.test"


def form_field(body, name):
    """Value of a multipart text field, None when the form has none."""
    found = re.search(rb'name="%s"\r\n\r\n(.*?)\r\n' % name.encode(), body)
    return found.group(1).decode() if found else None


def png_header(width: int, height: int) -> bytes:
    """Enough of a PNG for png_size()."""
    return b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + struct.pack(">II", width, height)


class FakeUploadServer:
    """ComfyUI's /upload/image route; `files` maps a LoadImage name to its bytes."""

    def __init__(self):
        self.files = {}

    def restart(self) -> None:
        """ComfyUI empties its temp folder when it starts."""
        self.files = {name: png for name, png in self.files.items() if not name.endswith("[temp]")}

    def __call__(self, request, timeout=None):
        body = request.data
        filename = re.search(rb'filename="(.*?)"', body).group(1).decode()
        head, _, rest = body.partition(b"Content-Type: image/png\r\n\r\n")
        subfolder, kind = form_field(head, "subfolder"), form_field(head, "type") or "input"
        self.files[f"{subfolder}/{filename} [{kind}]"] = rest.rsplit(b"\r\n--", 1)[0]
        return io.BytesIO(json.dumps({"name": filename, "subfolder": subfolder, "type": kind}).encode())


class UploadTest(unittest.TestCase):
    def setUp(self):
        self.server = FakeUploadServer()
        for target in (
            mock.patch.object(api, "urlopen", self.server),
            mock.patch("urllib.request.urlopen", self.server),
        ):
            target.start()
            self.addCleanup(target.stop)

    def test_a_second_upload_leaves_the_first_picture_alone(self):
        """ComfyUI reads the file when the job starts, after another program may have uploaded its own."""
        for upload in (client._upload, api.upload_png):
            with self.subTest(upload=upload.__module__):
                first, second = upload(URL, "image.png", b"PAGE 1"), upload(URL, "image.png", b"PAGE 2")
                self.assertEqual(self.server.files[first], b"PAGE 1")
                self.assertEqual(self.server.files[second], b"PAGE 2")

    def test_uploads_go_to_the_folder_comfyui_empties_when_it_starts(self):
        """Names that never repeat would fill the input folder, which is never emptied."""
        for upload in (client._upload, api.upload_png):
            with self.subTest(upload=upload.__module__):
                self.assertTrue(upload(URL, "mask.png", b"MASK").endswith("-mask.png [temp]"))


class RestartBetweenPassesTest(unittest.TestCase):
    """llama-swap may unload ComfyUI between two passes of one fill: each pass
    has to find the picture and the mask it loads."""

    PICTURE = png_header(64, 64)

    def setUp(self) -> None:
        self.server = FakeUploadServer()
        self.passes = 0
        for target in (
            mock.patch("urllib.request.urlopen", self.server),
            mock.patch.object(client, "_run", self.run_then_restart),
            mock.patch.object(client, "_inpaint_graph", lambda _url, _model, image, mask, *_, **__: (image, mask)),
            mock.patch.object(client, "fill_crop", return_value=None),
            mock.patch.object(client, "is_unchanged", return_value=True),
            mock.patch.object(client, "is_flat", return_value=True),
            mock.patch.object(client, "outpaint_strips", return_value=[(0, 0, 64, 32), (0, 32, 64, 32)]),
        ):
            target.start()
            self.addCleanup(target.stop)

    def run_then_restart(self, _url: str, names: tuple[str, str], *_: object) -> dict[str, bytes]:
        for name in names:
            self.assertIn(name, self.server.files, f"pass {self.passes + 1} has lost its upload")
        self.passes += 1
        self.server.restart()
        return {"out": self.PICTURE}

    def test_every_pass_uploads_what_it_loads(self) -> None:
        for prompt in ("a wolf", None, "continue the image"):
            with self.subTest(prompt=prompt):
                self.passes = 0
                client.inpaint("klein", self.PICTURE, b"MASK", prompt, url=URL)
                self.assertEqual(self.passes, 2)


if __name__ == "__main__":
    unittest.main()
