from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from benchmarks.envs.sim_bridge import REPO_ROOT, SimRuntimePaths


@dataclass(frozen=True)
class ClusterEvalPlan:
    benchmark: str
    topology: str
    steps: list[tuple[str, str]]
    warnings: list[str] = field(default_factory=list)
    run_dir: Path | None = None

    def render(self) -> str:
        lines = [
            f"=== {self.benchmark.upper()} Multi-Node Ray Cluster Eval Plan ===",
            f"Topology: {self.topology}",
        ]
        if self.run_dir:
            lines.append(f"Run dir:  {self.run_dir}")
        for warn in self.warnings:
            lines.append(f"[WARN] {warn}")
        lines.append("")
        for idx, (desc, cmd) in enumerate(self.steps, start=1):
            lines.append(f"# Step {idx}: {desc}")
            lines.append(cmd)
            lines.append("")
        return "\n".join(lines).rstrip()


def build_libero_cluster_plan(
    *,
    eval_job_id: str = "<EVAL_JOB_ID>",
    model_path: str | None = None,
    draft_model_path: str | None = None,
    speculative_tokens: int = 3,
    episodes_path: str | None = None,
    rollout_nnodes: int = 4,
    lmcache_l1_gb: int = 300,
    eval_step: int = 0,
    run_dir: str | None = None,
    work_dir: str | Path | None = None,
) -> ClusterEvalPlan:
    _ = (draft_model_path, speculative_tokens, lmcache_l1_gb, eval_step)
    paths = SimRuntimePaths.resolve(work_dir)
    wd = paths.work_dir
    rr = paths.repo_root
    deploy_dir = rr / "benchmarks" / "deploy"
    episodes = episodes_path or str(rr / "benchmarks" / "envs" / "libero" / "configs" / "libero_all.json")
    out_dir = Path(run_dir) if run_dir else (wd / "runs" / "anydive_eval_libero")

    steps = [
        (
            "Verify 1-episode LIBERO CPU Mesa smoke on master-0 (~6s)",
            f'python3 "{wd}/bin/jbc_exec.py" "{eval_job_id}" "{eval_job_id}-master-0" '
            f'"USER=root LIBERO_PYTHON={wd}/envs/libero/bin/python '
            f'LIBERO_CONFIG_PATH={wd}/envs/libero/etc/libero '
            f'LIBERO_MESA_DIR={wd}/envs/mesa PYTHONPATH={rr} '
            f'{wd}/envs/libero/bin/python -m benchmarks.sim.checker '
            f'--tool-config {rr}/benchmarks/sim/libero/configs/tool_config.yaml '
            f'--env-args \'{{\\"suite\\": \\"libero_spatial\\", \\"task_id\\": 0, \\"trial_id\\": 0}}\' '
            f'--action \'{{\\"arm\\": {{\\"x\\": 2.0, \\"y\\": 0, \\"z\\": 0, \\"roll\\": 0, \\"pitch\\": 0, \\"yaw\\": 0}}, \\"gripper\\": {{\\"width\\": 0}}}}\' '
            f'--log-dir /tmp/libero_quick_check"',
        ),
        (
            f"Start {rollout_nnodes}x8 LIBERO Ray simulator cluster (in-repo script)",
            f'WORK_DIR="{wd}" bash "{deploy_dir}/cluster/start_32g_ray_cluster.sh" eval "{eval_job_id}"',
        ),
        (
            "Run AnyDive LIBERO evaluation against the Ray simulator pool (or --backend local)",
            f'cd "{rr}" && WORK_DIR="{wd}" python3 -m benchmarks eval '
            f'--benchmark libero --backend ray --split "{episodes}" '
            f'--model "{model_path or "Qwen3-VL-27B"}" --concurrency {rollout_nnodes * 32} '
            f'--output-dir "{out_dir}" --resume',
        ),
        (
            "Score finished trajectories with AnyDive unified scorer (Wilson 95% CI)",
            f'cd "{rr}" && python3 -m benchmarks score "{out_dir}/trajectories.jsonl"',
        ),
    ]
    warnings = [
        "Always pass an explicit idle EVAL_JOB_ID when launching or cleaning up cluster pods.",
        "Non-Qwen3 models without compatible MTP draft heads should set --speculative-tokens 0.",
    ]
    return ClusterEvalPlan(
        benchmark="libero",
        topology=f"{rollout_nnodes}x8 GPU ({rollout_nnodes * 32} CPU Mesa LIBERO slots)",
        steps=steps,
        warnings=warnings,
        run_dir=out_dir,
    )


def build_robodojo_cluster_plan(
    *,
    eval_job_id: str = "<EVAL_JOB_ID>",
    sim_job_id: str = "<SIM_JOB_ID>",
    model_path: str | None = None,
    draft_model_path: str | None = None,
    speculative_tokens: int = 3,
    episodes_path: str | None = None,
    rollout_nnodes: int = 1,
    sim_nnodes: int = 1,
    lmcache_l1_gb: int = 300,
    eval_step: int = 0,
    run_dir: str | None = None,
    work_dir: str | Path | None = None,
) -> ClusterEvalPlan:
    _ = (draft_model_path, speculative_tokens, lmcache_l1_gb, eval_step)
    paths = SimRuntimePaths.resolve(work_dir)
    wd = paths.work_dir
    rr = paths.repo_root
    deploy_dir = rr / "benchmarks" / "deploy"
    episodes = episodes_path or str(rr / "benchmarks" / "envs" / "robodojo" / "configs" / "pickup_align_all.json")
    out_dir = Path(run_dir) if run_dir else (wd / "runs" / "anydive_eval_robodojo")

    steps = [
        (
            "Initialize fresh Isaac Sim 5.1 simulation pod offline (~45s; uses in-repo setup_robodojo_sim_pod.sh)",
            f'python3 "{wd}/bin/jbc_exec.py" "{sim_job_id}" "{sim_job_id}-master-0" '
            f'"nohup setsid env WORK_DIR={wd} bash {deploy_dir}/robodojo/setup_robodojo_sim_pod.sh > {wd}/runs/setup_sim_pod.log 2>&1 < /dev/null & '
            f'sleep 3; head -n 5 {wd}/runs/setup_sim_pod.log"',
        ),
        (
            "Start dual-image Ray cluster (in-repo start_robodojo_dual_ray.sh) OR 1-GPU HTTP bridge (robodojo_http_bridge.py)",
            f'WORK_DIR="{wd}" bash "{deploy_dir}/cluster/start_robodojo_dual_ray.sh" "{eval_job_id}" "{sim_job_id}"',
        ),
        (
            "Run AnyDive 328-episode RoboDojo evaluation",
            f'cd "{rr}" && WORK_DIR="{wd}" python3 -m benchmarks eval '
            f'--benchmark robodojo --backend ray --split "{episodes}" '
            f'--model "{model_path or "Qwen3-VL-27B"}" '
            f'--concurrency {sim_nnodes * 64} --output-dir "{out_dir}" --resume',
        ),
        (
            "Score finished trajectories with AnyDive unified scorer (Wilson 95% CI)",
            f'cd "{rr}" && python3 -m benchmarks score "{out_dir}/trajectories.jsonl"',
        ),
        (
            "Cleanup Ray, MPS daemons, and /dev/shm cache on both pods",
            f'python3 "{wd}/bin/jbc_exec.py" "{eval_job_id}" "{eval_job_id}-master-0" '
            f'"ray stop --force || true"\n'
            f'python3 "{wd}/bin/jbc_exec.py" "{sim_job_id}" "{sim_job_id}-master-0" '
            f'"{wd}/envs/robodojo/bin/ray stop --force || true; '
            f'pkill -f \'[n]vidia-cuda-mps-control\' || true; rm -rf /dev/shm/anydive_robodojo_sim"',
        ),
    ]
    warnings = [
        "Keep ROBODOJO_LOCAL_DIR on /dev/shm/anydive_robodojo_sim (64 Kit caches take ~58.6 GB > 50 GB root overlay).",
        "Do not overwrite read-only bind-mounted /etc/vulkan/icd.d/nvidia_icd.json.",
    ]
    return ClusterEvalPlan(
        benchmark="robodojo",
        topology=f"{rollout_nnodes}x8 head + {sim_nnodes}x8 Isaac Sim 5.1 ({sim_nnodes * 64} Apps)",
        steps=steps,
        warnings=warnings,
        run_dir=out_dir,
    )
