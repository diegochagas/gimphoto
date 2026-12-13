"""Qwen-Image 2.1 in the shared ComfyUI client (plugins/comfyui-service/comfyui_client.py):
which Qwen model "qwen" picks and the graphs built for it. No network: the
loader lists a server would offer are faked."""

import pathlib
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins" / "comfyui-service"))
import comfyui_client as client  # noqa: E402

URL = "http://comfy.test"

QWEN21_FILES = {
    ("UNETLoader", "unet_name"): ["qwen_image_2.1_turbo_int8_convrot.safetensors"],
    ("CLIPLoader", "clip_name"): ["qwen3vl_8b_int8_convrot.safetensors"],
    ("VAELoader", "vae_name"): ["qwen_image_2.1_vae_bf16.safetensors"],
}
EDIT_FILES = {
    ("UnetLoaderGGUF", "unet_name"): ["qwen-image-edit-2511-Q4_K_M.gguf"],
    ("CLIPLoader", "clip_name"): ["qwen_2.5_vl_7b_fp8_scaled.safetensors"],
    ("VAELoader", "vae_name"): ["qwen_image_vae.safetensors"],
    ("LoraLoaderModelOnly", "lora_name"): ["Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors"],
}


def fake_server(*file_sets):
    """A _loader_choices stand-in offering the union of `file_sets`."""
    offered = {}
    for files in file_sets:
        for key, names in files.items():
            offered.setdefault(key, []).extend(names)

    def choices(url, node, input_name):
        return offered.get((node, input_name), [])

    return mock.patch.object(client, "_loader_choices", side_effect=choices)


def classes(graph):
    return {node["class_type"] for node in graph.values()}


class ResolveModelTest(unittest.TestCase):
    def test_qwen_picks_2_1_when_installed(self):
        with fake_server(QWEN21_FILES, EDIT_FILES):
            self.assertEqual(client._resolve_model(URL, "qwen"), "qwen21")

    def test_qwen_falls_back_to_edit_without_2_1(self):
        with fake_server(EDIT_FILES):
            self.assertEqual(client._resolve_model(URL, "qwen"), "qwen")

    def test_other_models_are_unchanged(self):
        with fake_server(QWEN21_FILES):
            self.assertEqual(client._resolve_model(URL, "klein"), "klein")

    def test_unreachable_server_is_reported(self):
        error = client.ComfyUIError("ComfyUI is not reachable at %s" % URL)
        with mock.patch.object(client, "_loader_choices", side_effect=error):
            with self.assertRaisesRegex(client.ComfyUIError, "not reachable"):
                client._resolve_model(URL, "qwen")


class Qwen21GraphTest(unittest.TestCase):
    def test_inpaint_graph_uses_2_1_conditioning_and_turbo_schedule(self):
        with fake_server(QWEN21_FILES):
            graph = client._inpaint_graph(URL, "qwen21", "i.png", "m.png", "a dog", 1024, 768, 1024, 768)
        self.assertIn("TextEncodeQwenImage21", classes(graph))
        self.assertIn("QwenImage21Cache", classes(graph))
        self.assertNotIn("TextEncodeQwenImageEditPlus", classes(graph))
        self.assertEqual(graph["guider"]["inputs"]["positive"], ["cond", 0])
        self.assertEqual(graph["guider"]["inputs"]["negative"], ["cond", 1])
        self.assertEqual(graph["sigmas"]["inputs"]["sigmas"], client.QWEN21_SIGMAS)
        self.assertEqual(graph["sampled"]["inputs"]["latent_image"], ["start", 0])

    def test_edit_graph_starts_from_reference_latent(self):
        with fake_server(QWEN21_FILES):
            graph = client._edit_graph(URL, "qwen21", "i.png", "repair", 1024, 768, 2048, 1536)
        self.assertEqual(graph["cond"]["inputs"]["images.image_1"], ["img", 0])
        self.assertEqual(graph["sampled"]["inputs"]["latent_image"], ["ref_latent", 0])

    def test_missing_2_1_vae_names_the_file_pattern(self):
        files = {key: names for key, names in QWEN21_FILES.items() if key[0] != "VAELoader"}
        with fake_server(files):
            with self.assertRaisesRegex(client.ComfyUIError, "Qwen-Image 2.1 VAE"):
                client._model_nodes(URL, "qwen21")


class WorkSizeTest(unittest.TestCase):
    def test_qwen21_sides_are_multiples_of_32(self):
        # 1104x944 at 16 px steps: the reference would be resized to other sides
        for size in ((1104, 944), (3000, 2000), (333, 777)):
            width, height = client.work_size(*size, model="qwen21")
            self.assertEqual((width % 32, height % 32), (0, 0), size)

    def test_other_models_keep_16_px_steps(self):
        self.assertEqual(client.work_size(1104, 944), (1104, 944))


if __name__ == "__main__":
    unittest.main()
