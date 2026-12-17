from __future__ import annotations

import json
import unittest
from typing import Any

from benchmarks.core.agent import AgentConfig, JsonPoseAgent
from benchmarks.core.env import EpisodeLostError
from benchmarks.core.model import MockPolicyTransport, ModelTurnResult
from benchmarks.core.schema import ClockMode, EndReason, EnvEvent, EpisodeSpec
from benchmarks.envs.libero.env import LIBERO_HOLD_NATIVE_ACTION, LiberoBenchmarkEnv
from benchmarks.envs.robodojo.env import ROBODOJO_ZERO_ACTION, RoboDojoBenchmarkEnv


class _FakeLiberoBackend:
    def __init__(self, succeed_on_step: int = 2) -> None:
        self.calls: list[tuple[list[list[float]], Any]] = []
        self.succeed_on_step = succeed_on_step
        self.step_count = 0

    async def rollout(
        self,
        env_args: dict[str, Any],
        history: list[list[float]],
        action: dict[str, dict[str, float]] | None,
    ) -> dict[str, Any]:
        self.calls.append(([list(h) for h in history], action))
        state = {
            "arm": {"x": 10.0 + self.step_count, "y": 0.0, "z": 20.0, "roll": 0.0, "pitch": 0.0, "yaw": 0.0},
            "gripper": {"width": 8.0},
        }
        if action is None:
            return {
                "images": [b"fake_agentview", b"fake_wrist"],
                "state": state,
                "actions": [],
                "rewards": [],
                "done": False,
                "executed": 0,
                "outcome": None,
                "instruction": "pick up the red mug",
            }
        self.step_count += 1
        done = self.step_count >= self.succeed_on_step
        native = [[0.1, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]] * 10
        return {
            "images": None if done else [b"fake_agentview", b"fake_wrist"],
            "state": state,
            "actions": native,
            "rewards": [1.0 if done else 0.0] + [0.0] * 9,
            "done": done,
            "executed": len(native),
            "outcome": "done" if done else "reached",
            "instruction": "pick up the red mug",
        }

    async def close(self) -> None:
        return None


class _FakeRoboDojoBackend:
    def __init__(self, fail_opens: int = 0, unstable_on_step: bool = False) -> None:
        self.fail_opens = fail_opens
        self.unstable_on_step = unstable_on_step
        self.open_attempts = 0
        self.closed_uids: list[str] = []
        self.step_actions: list[dict[str, Any]] = []

    async def open(self, uid: str, env_args: dict[str, Any]) -> dict[str, Any]:
        self.open_attempts += 1
        if self.open_attempts <= self.fail_opens:
            raise EpisodeLostError("simulated PhysXBrokenError during reset")
        return {
            "images": [b"head", b"left_wrist", b"right_wrist"],
            "state": {
                "left_arm": {"x": 20.0, "y": 15.0, "z": 25.0, "roll": -1.57, "pitch": 0.0, "yaw": 1.57},
                "right_arm": {"x": 20.0, "y": -15.0, "z": 25.0, "roll": -1.57, "pitch": 0.0, "yaw": 1.57},
                "left_gripper": {"width": 8.0},
                "right_gripper": {"width": 8.0},
            },
            "actions": [],
            "rewards": [],
            "done": False,
            "executed": 0,
            "outcome": None,
            "instruction": "pick up the bottle",
            "env_end_reason": None,
        }

    async def step(self, uid: str, action: dict[str, dict[str, float]]) -> dict[str, Any]:
        self.step_actions.append(action)
        if self.unstable_on_step:
            return {
                "images": None,
                "state": None,
                "actions": [action],
                "rewards": [0.0],
                "done": True,
                "executed": 1,
                "outcome": "done",
                "instruction": "pick up the bottle",
                "env_end_reason": "unstable",
            }
        return {
            "images": None,
            "state": {
                "left_arm": {"x": 20.0, "y": 15.0, "z": 25.0, "roll": -1.57, "pitch": 0.0, "yaw": 1.57},
                "right_arm": {"x": 20.0, "y": -15.0, "z": 20.0, "roll": -1.57, "pitch": 0.0, "yaw": 1.57},
                "left_gripper": {"width": 8.0},
                "right_gripper": {"width": 0.0},
            },
            "actions": [action],
            "rewards": [1.0],
            "done": True,
            "executed": 1,
            "outcome": "done",
            "instruction": "pick up the bottle",
            "env_end_reason": "success",
        }

    async def close_episode(self, uid: str) -> None:
        self.closed_uids.append(uid)


class EnvAndClockTests(unittest.IsolatedAsyncioTestCase):
    async def test_libero_paused_track_a(self) -> None:
        backend = _FakeLiberoBackend(succeed_on_step=2)
        env = LiberoBenchmarkEnv(backend=backend)
        ep = EpisodeSpec(
            benchmark="libero",
            data_source="libero_spatial",
            env_class=env.spec.env_class,
            env_args={"suite": "libero_spatial", "task_id": 0, "trial_id": 0},
        )
        agent = JsonPoseAgent(MockPolicyTransport(), config=AgentConfig(clock_mode=ClockMode.PAUSED))
        rec = await agent.run_episode(env, ep)

        self.assertTrue(rec.success)
        self.assertEqual(rec.score, 1.0)
        self.assertEqual(rec.num_chunks, 2)
        self.assertEqual(rec.num_turns, 4)
        self.assertEqual(rec.executed_steps, 20)
        self.assertEqual(rec.end_reason, EndReason.ENV)
        self.assertEqual(len(backend.calls[0][0]), 0)
        self.assertEqual(len(backend.calls[1][0]), 0)
        self.assertEqual(len(backend.calls[2][0]), 10)

    async def test_libero_virtual_clock_and_mid_episode_event(self) -> None:
        backend = _FakeLiberoBackend(succeed_on_step=2)
        env = LiberoBenchmarkEnv(backend=backend)
        ep = EpisodeSpec(
            benchmark="libero",
            data_source="libero_spatial",
            env_class=env.spec.env_class,
            env_args={"suite": "libero_spatial", "task_id": 0, "trial_id": 0},
        )
        seen_prompts: list[str] = []

        def responder(messages: list[dict], idx: int) -> ModelTurnResult:
            last_user = messages[-1]["content"][0]["text"]
            seen_prompts.append(last_user)
            act = {"arm": {"x": 1.0, "y": 0, "z": 0, "roll": 0, "pitch": 0, "yaw": 0}, "gripper": {"width": 0}}
            return ModelTurnResult(
                text=f"<think>t{idx}</think>\n```json\n{json.dumps(act)}\n```",
                completion_tokens=120,
                wall_time_s=0.05,
                finish_reason="stop",
            )

        agent = JsonPoseAgent(
            MockPolicyTransport(responder=responder),
            config=AgentConfig(
                clock_mode=ClockMode.VIRTUAL,
                virtual_latency_mode="token_rate",
                ref_tokens_per_s=120.0,
            ),
        )
        events = [EnvEvent(t_sim=1.2, kind="instruction_update", payload={"instruction": "put mug on plate"})]
        rec = await agent.run_episode(env, ep, scheduled_events=events)

        self.assertTrue(rec.success)
        self.assertEqual(rec.executed_steps, 60)
        self.assertEqual(rec.turns[0].clock_advance_steps, 20)
        self.assertEqual(backend.calls[1][0][:20], [LIBERO_HOLD_NATIVE_ACTION] * 20)
        self.assertEqual(len(rec.events), 1)
        self.assertIn("[EVENT] Updated instruction: put mug on plate", seen_prompts[1])
        self.assertEqual(len(rec.metrics["event_reaction_latencies_s"]), 1)

    async def test_robodojo_episode_lost_retry_and_unstable(self) -> None:
        backend = _FakeRoboDojoBackend(fail_opens=1)
        env = RoboDojoBenchmarkEnv(backend=backend)
        ep = EpisodeSpec(
            benchmark="robodojo",
            data_source="general_pickup",
            env_class=env.spec.env_class,
            env_args={"task_name": "general_pickup", "layout_set": 0, "layout_id": 0, "config_name": "arx_x5", "random_seed": 0},
        )
        agent = JsonPoseAgent(MockPolicyTransport(), config=AgentConfig(max_episode_retries=2))
        rec = await agent.run_episode(env, ep)
        self.assertTrue(rec.success)
        self.assertEqual(backend.open_attempts, 2)
        self.assertEqual(rec.env_end_reason, "success")

        unstable_backend = _FakeRoboDojoBackend(unstable_on_step=True)
        env2 = RoboDojoBenchmarkEnv(backend=unstable_backend)
        rec2 = await agent.run_episode(env2, ep)
        self.assertFalse(rec2.success)
        self.assertEqual(rec2.end_reason, EndReason.UNSTABLE)
        self.assertEqual(rec2.env_end_reason, "unstable")

    async def test_robodojo_virtual_clock_physx_hold(self) -> None:
        backend = _FakeRoboDojoBackend()
        env = RoboDojoBenchmarkEnv(backend=backend, step_physx_on_virtual_clock=True)
        ep = EpisodeSpec(
            benchmark="robodojo",
            data_source="align_blocks",
            env_class=env.spec.env_class,
            env_args={"task_name": "align_blocks", "layout_set": 0, "layout_id": 0, "config_name": "arx_x5", "random_seed": 0},
        )
        await env.open(ep, clock_mode=ClockMode.VIRTUAL)
        adv = await env.advance_clock(0.5)
        self.assertIsNotNone(adv)
        self.assertEqual(backend.step_actions[0], ROBODOJO_ZERO_ACTION)
        await env.close()


if __name__ == "__main__":
    unittest.main()
