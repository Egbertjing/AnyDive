from __future__ import annotations

import unittest

from benchmarks.core.model import (
    CompactionPolicy,
    FullHistoryPolicy,
    WindowedImagesPolicy,
    build_context_policy,
    encode_frame_base64,
    get_profile,
    serialize_openai_messages,
)
from benchmarks.core.schema import CameraFrame


def _make_dialog(num_turns: int) -> list[dict]:
    msgs: list[dict] = [{"role": "system", "content": "SYSTEM"}]
    for i in range(num_turns):
        msgs.append(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": f'{{"arm": {{"x": {i}}}}}\n\nReminder'},
                    {"type": "text", "text": "[agentview]"},
                    {"type": "image", "frame": CameraFrame(name="agentview", png_base64="AAAA")},
                    {"type": "text", "text": "[wrist]"},
                    {"type": "image", "frame": CameraFrame(name="wrist", png_base64="BBBB")},
                ],
            }
        )
        msgs.append(
            {
                "role": "assistant",
                "content": f"<think>step {i} reasoning</think>\n```json\n{{\"arm\": {{\"x\": 1}}}}\n```",
                "reasoning_content": f"raw_reasoning_{i}",
            }
        )
    msgs.append(
        {
            "role": "user",
            "content": [
                {"type": "text", "text": '{"arm": {"x": 99}}\n\nReminder'},
                {"type": "text", "text": "[agentview]"},
                {"type": "image", "frame": CameraFrame(name="agentview", png_base64="CCCC")},
            ],
        }
    )
    return msgs


class ContextPolicyTests(unittest.TestCase):
    def test_full_history_and_profile_think_stripping(self) -> None:
        msgs = _make_dialog(3)
        q3_profile = get_profile("qwen3_vl")
        out_q3 = FullHistoryPolicy().prepare(msgs, profile=q3_profile)
        self.assertIn("<think>", out_q3[2]["content"])
        self.assertEqual(out_q3[2]["reasoning_content"], "raw_reasoning_0")

        q36_profile = get_profile("qwen36")
        out_q36 = FullHistoryPolicy().prepare(msgs, profile=q36_profile)
        self.assertNotIn("<think>", out_q36[2]["content"])
        self.assertNotIn("reasoning_content", out_q36[2])

        openai_profile = get_profile("openai_chat")
        out_oai = FullHistoryPolicy().prepare(msgs, profile=openai_profile)
        self.assertEqual(out_oai[2]["reasoning_content"], "raw_reasoning_0")

    def test_windowed_images_drops_old_frames_only(self) -> None:
        msgs = _make_dialog(5)
        policy = WindowedImagesPolicy(keep_image_turns=2)
        out = policy.prepare(msgs, profile=get_profile("qwen3_vl"))
        user_msgs = [m for m in out if m["role"] == "user"]
        self.assertEqual(len(user_msgs), 6)

        for old_u in user_msgs[:-2]:
            types = [b["type"] for b in old_u["content"]]
            self.assertNotIn("image", types)
            self.assertTrue(any("omitted" in b.get("text", "") for b in old_u["content"]))

        for recent_u in user_msgs[-2:]:
            types = [b["type"] for b in recent_u["content"]]
            self.assertIn("image", types)

    def test_compaction_policy(self) -> None:
        msgs = _make_dialog(6)
        policy = build_context_policy("compaction:2")
        self.assertIsInstance(policy, CompactionPolicy)
        out = policy.prepare(msgs, profile=get_profile("qwen3_vl"))
        self.assertEqual(len(out), 7)
        self.assertIn("[COMPACTED HISTORY]", out[1]["content"])

    def test_gpt6_terra_profile_and_jpeg_encoding(self) -> None:
        from PIL import Image

        prof = get_profile("gpt6_terra")
        self.assertEqual(prof.image_format, "jpeg")
        self.assertEqual(prof.default_sampling.get("max_completion_tokens"), 8192)
        self.assertEqual(prof.extra_body.get("reasoning_effort"), "low")

        frame = CameraFrame(name="agentview", image=Image.new("RGBA", (64, 64), (200, 100, 50, 255)))
        b64_first = encode_frame_base64(frame, image_format="jpeg")
        b64_second = encode_frame_base64(frame, image_format="jpeg")
        self.assertEqual(b64_first, b64_second)
        wire = serialize_openai_messages(
            [{"role": "user", "content": [{"type": "image", "frame": frame}]}],
            image_format=prof.image_format,
        )
        url = wire[0]["content"][0]["image_url"]["url"]
        self.assertTrue(url.startswith("data:image/jpeg;base64,"))


if __name__ == "__main__":
    unittest.main()
