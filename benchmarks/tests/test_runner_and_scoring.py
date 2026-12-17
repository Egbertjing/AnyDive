from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from benchmarks.core.agent import AgentConfig, JsonPoseAgent
from benchmarks.core.model import MockPolicyTransport
from benchmarks.core.schema import ClockMode, EpisodeSpec
from benchmarks.core.scoring import (
    load_jsonl_records,
    summarize_records,
    to_compact_summary,
    wilson_ci,
)
from benchmarks.envs.libero.env import LiberoBenchmarkEnv
from benchmarks.runners.cli import main as cli_main
from benchmarks.runners.local import AsyncEvalRunner
from benchmarks.runners.cluster import (
    build_libero_cluster_plan,
    build_robodojo_cluster_plan,
)
from benchmarks.tests.test_envs_and_clock import _FakeLiberoBackend


class RunnerAndScoringTests(unittest.IsolatedAsyncioTestCase):
    async def test_async_runner_and_resume(self) -> None:
        episodes = [
            EpisodeSpec(
                benchmark="libero",
                data_source="libero_spatial" if i < 2 else "libero_goal",
                env_class="benchmarks.sim.libero.sim_env.LiberoSimEnv",
                env_args={"suite": "libero_spatial" if i < 2 else "libero_goal", "task_id": i, "trial_id": 0},
                index=i,
            )
            for i in range(4)
        ]
        agent = JsonPoseAgent(MockPolicyTransport(), config=AgentConfig(clock_mode=ClockMode.PAUSED))

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            runner = AsyncEvalRunner(
                env_factory=lambda: LiberoBenchmarkEnv(backend=_FakeLiberoBackend(succeed_on_step=1)),
                agent=agent,
                output_dir=out_dir,
                concurrency=2,
                split="smoke",
            )
            summary = await runner.run(episodes[:2])
            self.assertEqual(summary["episodes"], 2)
            self.assertAlmostEqual(summary["score"], 1.0)

            resumed_runner = AsyncEvalRunner(
                env_factory=lambda: LiberoBenchmarkEnv(backend=_FakeLiberoBackend(succeed_on_step=1)),
                agent=agent,
                output_dir=out_dir,
                concurrency=2,
                split="smoke",
                resume=True,
            )
            full_summary = await resumed_runner.run(episodes)
            self.assertEqual(full_summary["episodes"], 4)
            self.assertAlmostEqual(full_summary["score"], 1.0)
            self.assertEqual(set(full_summary["by_data_source"].keys()), {"libero_spatial", "libero_goal"})

            eval_sum = json.loads((out_dir / "eval_0_summary.json").read_text())
            self.assertEqual(eval_sum["episodes"], 4)
            self.assertEqual(len(load_jsonl_records(out_dir / "eval_0.jsonl")), 4)

    async def test_resume_after_interrupted_write(self) -> None:
        episodes = [
            EpisodeSpec(
                benchmark="libero",
                data_source="libero_goal",
                env_class="benchmarks.sim.libero.sim_env.LiberoSimEnv",
                env_args={"suite": "libero_goal", "task_id": i, "trial_id": 0},
                index=i,
            )
            for i in range(3)
        ]
        agent = JsonPoseAgent(MockPolicyTransport(), config=AgentConfig(clock_mode=ClockMode.PAUSED))

        def runner(out_dir: Path, *, resume: bool) -> AsyncEvalRunner:
            return AsyncEvalRunner(
                env_factory=lambda: LiberoBenchmarkEnv(backend=_FakeLiberoBackend(succeed_on_step=1)),
                agent=agent,
                output_dir=out_dir,
                resume=resume,
            )

        # The last record is cut off, or complete except for its newline.
        for name, cut, reruns in (("partial record", 40, 2), ("missing newline", 1, 1)):
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                out_dir = Path(tmp)
                await runner(out_dir, resume=False).run(episodes[:2])
                traj_path = out_dir / "trajectories.jsonl"
                traj_path.write_bytes(traj_path.read_bytes()[:-cut])

                rerun: list[int] = []
                resumed = runner(out_dir, resume=True)
                resumed.progress_callback = lambda _done, _total, rec: rerun.append(rec.env_args["task_id"])
                summary = await resumed.run(episodes)

                self.assertEqual(len(rerun), reruns)
                self.assertEqual(summary["episodes"], 3)
                task_ids = [r["env_args"]["task_id"] for r in load_jsonl_records(traj_path)]
                self.assertEqual(sorted(task_ids), [0, 1, 2])

    async def test_resume_rejects_corruption_before_the_last_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            traj_path = Path(tmp) / "trajectories.jsonl"
            broken = b'{"score": 1.0\n{"score": 0.0}\n'
            traj_path.write_bytes(broken)
            runner = AsyncEvalRunner(
                env_factory=lambda: LiberoBenchmarkEnv(backend=_FakeLiberoBackend()),
                agent=JsonPoseAgent(MockPolicyTransport()),
                output_dir=tmp,
                resume=True,
            )
            with self.assertRaises(json.JSONDecodeError):
                await runner.run([])
            self.assertEqual(traj_path.read_bytes(), broken)

    def test_wilson_ci_and_cluster_plans(self) -> None:
        ci = wilson_ci(1482, 2000)
        self.assertAlmostEqual(ci["mean"], 0.741, places=4)
        self.assertAlmostEqual(ci["half_width"], 0.0192, places=3)

        lib_plan = build_libero_cluster_plan(eval_job_id="job-test-lib")
        lib_txt = lib_plan.render()
        self.assertIn("start_32g_ray_cluster.sh", lib_txt)
        self.assertIn("job-test-lib", lib_txt)

        rd_plan = build_robodojo_cluster_plan(eval_job_id="job-eval", sim_job_id="job-sim")
        rd_txt = rd_plan.render()
        self.assertIn("setup_robodojo_sim_pod.sh", rd_txt)
        self.assertIn("start_robodojo_dual_ray.sh", rd_txt)
        self.assertIn("job-sim", rd_txt)

    def test_cli_list_and_cluster(self) -> None:
        self.assertEqual(cli_main(["list"]), 0)
        self.assertEqual(cli_main(["cluster", "--benchmark", "libero"]), 0)
        self.assertEqual(cli_main(["cluster", "--benchmark", "robodojo"]), 0)


if __name__ == "__main__":
    unittest.main()
