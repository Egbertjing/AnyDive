import argparse
import ctypes
import logging
import os
import signal
import subprocess
import sys
import time
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any



class KitRuntime:
    """Kit in a RoboDojo App (RoboDojoSimEnv.process_context): started as the official client starts it, its crash reports
    kept on the machine, its output drained, its thread pools shrunk and its OptiX denoiser created before its
    episode."""

    FAILED_EXIT_STATUS = 1
    CRASH_KIT_ARGS = " --/crashreporter/url= --/structuredLog/enable=false --/crashreporter/log=false"
    CRASH_SIGNALS = (signal.SIGSEGV, signal.SIGABRT)
    OPENEXR_LIBRARIES = ("libcarb.imaging.plugin.so", "_omni_replicator_exrwriter.so")
    OPENEXR_THREAD_N = 2
    OPENEXR_SET_THREAD_COUNT = "_ZN7Imf_3_220setGlobalThreadCountEi"
    DENOISER_CREATED_LINE = b"Creating Optix"
    DENOISER_FAILED_LINE = b"Failed to initialize OptixDenoiserContext"
    DENOISER_KIT_ARGS = (
        " --/log/level=warn --/log/outputStreamLevel=info --/log/channels/rtx.optixdenoising.plugin=info"
    )
    DENOISER_TIMEOUT_S = 300
    DENOISER_POLL_S = 0.1

    def __init__(self, context_args: list[str]) -> None:
        self.context_args = context_args

    @contextmanager
    def running(self) -> Iterator[Any]:
        sys.argv[1:] = self.context_args
        robodojo_root = self.bind_checkout()
        from isaaclab.app import AppLauncher

        parser = argparse.ArgumentParser(description=self.__doc__)
        parser.add_argument("--repo-root", required=True, help="the official RoboDojo checkout")
        AppLauncher.add_app_launcher_args(parser)
        args = parser.parse_args(self.context_args)
        os.chdir(robodojo_root)
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

        from env.camera_manager.capture.render_sync import add_zero_delay_kit_args

        add_zero_delay_kit_args(args)
        args.kit_args += " --/app/hangDetector/enabled=false"
        args.kit_args += self.DENOISER_KIT_ARGS

        stderr_fd = os.dup(2)
        self.drain_kit_output(stderr_fd)
        launcher = self.launch(AppLauncher, args)

        try:
            self.shrink_openexr_pools()
            self.wait_for_denoiser(stderr_fd)
            yield launcher.app
        except BaseException:
            os.write(stderr_fd, f"App failed\n{traceback.format_exc()}".encode())
            os._exit(self.FAILED_EXIT_STATUS)

        launcher.app.close()

    def bind_checkout(self) -> Path:
        repo_root_parser = argparse.ArgumentParser(add_help=False)
        repo_root_parser.add_argument("--repo-root", required=True)
        robodojo_root = Path(repo_root_parser.parse_known_args(self.context_args)[0].repo_root).resolve()
        sys.path[:0] = [str(robodojo_root), str(robodojo_root / "XPolicyLab")]
        import utils.load_file

        if Path(utils.load_file.__file__).resolve() != (robodojo_root / "utils/load_file.py").resolve():
            raise RuntimeError(f"RoboDojo utils package is shadowed by {utils.load_file.__file__}")

        return robodojo_root

    @staticmethod
    def drain_kit_output(log_fd: int) -> None:
        from src.eval_client.physx_warning_monitor import get_monitor

        monitor = get_monitor()
        monitor.start(enabled=True)
        read_fd, write_fd = os.pipe()
        subprocess.Popen(
            ["tee", "-a", monitor._mirror_path], stdin=read_fd, stdout=log_fd, stderr=log_fd, start_new_session=True
        )

        for fd in (1, 2):
            os.dup(fd)
            os.dup2(write_fd, fd)
        os.close(read_fd)
        os.close(write_fd)

    @classmethod
    def launch(cls, launcher_class: Any, args: argparse.Namespace) -> Any:
        args.kit_args += cls.CRASH_KIT_ARGS
        signal_function = signal.signal

        def keep(signum, handler):
            return signal.getsignal(signum) if signum in cls.CRASH_SIGNALS else signal_function(signum, handler)

        signal.signal = keep
        try:
            return launcher_class(args)
        finally:
            signal.signal = signal_function

    @classmethod
    def shrink_openexr_pools(cls) -> None:
        with open("/proc/self/maps") as maps:
            paths = sorted({line.split()[-1] for line in maps if line.rstrip().endswith(cls.OPENEXR_LIBRARIES)})
        if not any(path.endswith(cls.OPENEXR_LIBRARIES[0]) for path in paths):
            raise RuntimeError(f"OpenEXR pools: expected {cls.OPENEXR_LIBRARIES[0]} loaded, found {paths}")

        for path in paths:
            getattr(ctypes.CDLL(path, mode=os.RTLD_NOLOAD), cls.OPENEXR_SET_THREAD_COUNT)(cls.OPENEXR_THREAD_N)

    @classmethod
    def wait_for_denoiser(cls, log_fd: int) -> None:
        path, deadline = Path(os.readlink(f"/proc/self/fd/{log_fd}")), time.monotonic() + cls.DENOISER_TIMEOUT_S
        while cls.DENOISER_CREATED_LINE not in (log_bytes := path.read_bytes()):
            if cls.DENOISER_FAILED_LINE in log_bytes or time.monotonic() > deadline:
                raise RuntimeError(f"RTX's OptiX denoiser was not created; see {path}")
            time.sleep(cls.DENOISER_POLL_S)
