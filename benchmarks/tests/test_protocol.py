from __future__ import annotations

import math
import unittest
from pathlib import Path

from benchmarks.core.protocol import (
    InvalidActionError,
    JsonBlockProtocol,
    NoActionBlockError,
    SYSTEM_PROMPT_TEMPLATE,
)
from benchmarks.envs.libero.env import LIBERO_ACTION_SCHEMA, LIBERO_ENVIRONMENT_PROMPT
from benchmarks.envs.sim_bridge import REPO_ROOT
from benchmarks.envs.robodojo.env import (
    ROBODOJO_ACTION_SCHEMA,
    ROBODOJO_ENVIRONMENT_PROMPT,
)


class ProtocolParityTests(unittest.TestCase):
    def test_prompts_match_sim_templates(self) -> None:
        sim_dir = REPO_ROOT / "benchmarks" / "sim"
        sim_sys = (sim_dir / "system_prompt.md").read_text().strip()
        sim_lib = (sim_dir / "libero" / "environment_prompt.md").read_text().strip()
        sim_rd = (sim_dir / "robodojo" / "environment_prompt.md").read_text().strip()
        self.assertEqual(SYSTEM_PROMPT_TEMPLATE.strip(), sim_sys)
        self.assertEqual(LIBERO_ENVIRONMENT_PROMPT.strip(), sim_lib)
        self.assertEqual(ROBODOJO_ENVIRONMENT_PROMPT.strip(), sim_rd)

    def test_system_prompt_rendering(self) -> None:
        prompt = JsonBlockProtocol.system_prompt(LIBERO_ENVIRONMENT_PROMPT, "pick up the bowl")
        self.assertIn("## ENVIRONMENT\n\n- agentview:", prompt)
        self.assertTrue(prompt.endswith("## TASK\n\npick up the bowl"))

        no_env = JsonBlockProtocol.system_prompt("", "pick up the bowl")
        self.assertNotIn("## ENVIRONMENT", no_env)

    def test_extract_action_after_think_and_last_block(self) -> None:
        text = (
            "<think>Draft:\n```json\n{\"bad\": 1}\n```\nNow finalize.</think>\n"
            "```json\n"
            "{\"arm\": {\"x\": 2.0, \"y\": -1.5, \"z\": 0, \"roll\": 0, \"pitch\": 0, \"yaw\": 0.1}, "
            "\"gripper\": {\"width\": -1}}\n"
            "```"
        )
        act = JsonBlockProtocol.extract_action(text, LIBERO_ACTION_SCHEMA, think_end="</think>")
        self.assertEqual(act["arm"]["x"], 2.0)
        self.assertEqual(act["gripper"]["width"], -1)

    def test_invalid_actions_rejected(self) -> None:
        with self.assertRaises(NoActionBlockError):
            JsonBlockProtocol.extract_action("no block here", LIBERO_ACTION_SCHEMA)

        bad_bool = {
            "arm": {"x": True, "y": 0, "z": 0, "roll": 0, "pitch": 0, "yaw": 0},
            "gripper": {"width": 0},
        }
        with self.assertRaises(InvalidActionError):
            JsonBlockProtocol.check_action(bad_bool, LIBERO_ACTION_SCHEMA)

        bad_nan = {
            "arm": {"x": math.nan, "y": 0, "z": 0, "roll": 0, "pitch": 0, "yaw": 0},
            "gripper": {"width": 0},
        }
        with self.assertRaises(InvalidActionError):
            JsonBlockProtocol.check_action(bad_nan, LIBERO_ACTION_SCHEMA)

        valid_rd = {
            "left_arm": {"x": 0, "y": 0, "z": 0, "roll": 0, "pitch": 0, "yaw": 0},
            "right_arm": {"x": 0, "y": 0, "z": -5, "roll": 0, "pitch": 0, "yaw": 0},
            "left_gripper": {"width": 0},
            "right_gripper": {"width": -1},
        }
        JsonBlockProtocol.check_action(valid_rd, ROBODOJO_ACTION_SCHEMA)
        missing_part = dict(valid_rd)
        del missing_part["left_gripper"]
        with self.assertRaises(InvalidActionError):
            JsonBlockProtocol.check_action(missing_part, ROBODOJO_ACTION_SCHEMA)


if __name__ == "__main__":
    unittest.main()
