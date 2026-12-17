# ROSWorld for AnyDive

[English](#english) · [简体中文](#简体中文) · [Project Page / 项目主页](https://miles629.github.io/ROSWORLD/) · [Demo / 演示视频 · 43.7 s](https://drive.google.com/file/d/1ss8_llo8nzX8eKXD6pDH1stv-4O5nuXp/view)

## English

Control simulated robots from a browser using text or speech. You and the vision model see the same four synchronized camera views. The robots operate a real Ubuntu guest through contact with a simulated keyboard and mouse. Physics keeps running while the model thinks and while you change instructions.

In the demo, two ARX-X5 arms open a text editor. A Franka probe starts typing **LOL**. After **LO**, the operator changes the instruction to **LOVE** and the probe types **VE**.

### Start a session

[Install the runtime](#installation) first. Run the following from the `benchmarks/sim/rosworld/` directory. Set `ANYDIVE_KEY_FILE` to a file containing your API key, or set `OPENAI_API_KEY` in the server environment.

```bash
export OMNI_KIT_ACCEPT_EULA=YES
export ANYDIVE_KEY_FILE="$HOME/.config/anydive/openai.key"
./run.sh --demo --config rosworld.yaml --port 8772
```

Open **[http://localhost:8772](http://localhost:8772)** in Chrome or Edge. For a remote host, forward port `8772` in VS Code's **Ports** panel or run `ssh -N -L 8772:127.0.0.1:8772 user@host` on your computer. The page defaults to English. Select **中文** in the header to switch languages. Your browser remembers the selection.

1. Wait for the first camera grid. Type “Open the text editor” and select **Send**, or select **Start voice** and allow microphone access.
2. To change course, type or say “Open the calculator instead.” A new instruction replaces the previous task. Voice commands take effect when the transcript arrives.
3. **Stop motion** cancels the task and turns off voice input. **Clear context** also clears the session history and model context. **Reset devices** returns the robot, keyboard and mouse to their initial poses and centers the pointer while keeping desktop windows open.

### Choose a robot

In [rosworld.yaml](rosworld.yaml), enable one `execution.embodiment` line and restart the simulation. The comments describe units, camera placement, timing and request budgets.

| Value | Robot and control | Camera grid, left to right by row |
| --- | --- | --- |
| `franka_probe` (default) | Franka probe. Relative XYZ translation in centimetres, up to 8 cm per action. | Workspace, top, probe, side |
| `dual_x5` | Two RoboDojo ARX-X5 arms. Each has translation, rotation and gripper opening. [Install X5 resources](#x5-setup). | Workspace, head, left wrist, right wrist |
| `dual_franka_inspire` | Two Franka arms with Inspire hands. ROSWorld `robot_step` controls either wrist or both together, with six active finger joints per hand. | Workspace, top, right index finger, side |

For Inspire, `arm_delta` gives wrist translation in metres and a rotation vector in radians, both in world axes. Each `hand_targets` array gives absolute radians for thumb yaw, thumb pitch, index, middle, ring and pinky. The other finger joints follow their mechanical couplings.

[dual.yaml](dual.yaml) supplies X5 camera and streaming settings and can also be passed directly to `--config`. X5 uses the [RoboDojo controller](../robodojo/controller.py) with 250 Hz physics and 25 Hz control. All three robots publish synchronized grids at a target of **2.5 Hz** (400 ms per grid). During coarse motion, a qualifying frame can trigger the next model request after 0.5 s. A ready decision can interrupt the current motion at a control boundary. The controller uses measured displacement or wrist pose to adjust the remaining motion. Fine alignment and finger or gripper changes finish before replanning. `/state` reports `motion_requests` for the current instruction and `thinking_during_motion` for live overlap.

### Installation

Run commands from `benchmarks/sim/rosworld/` in the same shell. The reference host is Ubuntu 24.04 x86-64 with Python 3.11 and `venv`, an RTX-capable NVIDIA GPU, Vulkan and a CUDA 12.8-compatible driver. Containers need graphics access and shared memory at `/dev/shm`. See [Isaac Sim 5.1 requirements](https://docs.isaacsim.omniverse.nvidia.com/5.1.0/installation/requirements.html) and [NVIDIA's Python installation and license instructions](https://docs.isaacsim.omniverse.nvidia.com/5.1.0/installation/install_python.html).

Obtain ROSWorld from its maintainers. Set `ROSWORLD_REPO_URL` to the authorized Git URL or a local clone path before running the commands below. Use Git credentials outside the URL. [resources.sh](resources.sh) checks out the pinned revision in `.runtime/ROSWorld`. An existing checkout at that revision also works without the variable.

```bash
sudo apt-get update
sudo apt-get install -y git curl unzip build-essential qemu-system-x86 qemu-utils ovmf \
  libglu1-mesa libvulkan1 vulkan-tools libgl1 libegl1 libxrender1 libxrandr2 libxi6 \
  libxtst6 libxkbcommon0 libsm6 libgomp1 fonts-dejavu-core ffmpeg
bash resources.sh ros
python3.11 -m venv .runtime/venv
source .runtime/venv/bin/activate
python -m pip install -U pip
python -m pip install torch==2.7.0 torchvision==0.22.0 --index-url https://download.pytorch.org/whl/cu128
python -m pip install 'isaacsim[all,extscache]==5.1.0' --extra-index-url https://pypi.nvidia.com
python -m pip install -r requirements.txt
bash resources.sh vm
bash resources.sh desktop
```

The VM step verifies the SHA-256 of [OSWorld's Ubuntu.qcow2.zip](https://huggingface.co/datasets/xlangai/ubuntu_osworld/tree/a5d9c3eaae98eebf6e3a0beb84e7e47cf72ae133) before extraction. Each session writes to its own disk overlay. The desktop step fetches six [Ubuntu packages](https://archive.ubuntu.com/ubuntu/pool/universe/) listed in [desktop.sha256](desktop.sha256) for Openbox. For the guest's original desktop, set `runtime.desktop: gnome` and skip the desktop step.

### X5 setup

With the virtual environment active, install the additional dependencies for `dual_x5`:

```bash
python -m pip install -r requirements-x5.txt
bash resources.sh x5
```

This fetches [RoboDojo](https://github.com/RoboDojo-Benchmark/RoboDojo/tree/1c1755931445fa74c4ccf3a6dcd240fc9bf2f85e), its [cuRobo submodule](https://github.com/yuechen0614/curobo/tree/d17b54ce32cba095c0b000c4c58777075d11de0e) and the [X5 assets](https://huggingface.co/datasets/RoboDojo-Benchmark/RoboDojo/tree/7289160159f99f9a65d3dc56921b053e14676326/Assets/Robots/x5). After moving the checkout, run `python3 utils/update_embodiment_config_path.py` from the RoboDojo root to regenerate the asset paths.

### Models and existing installations

- **OpenAI-compatible service:** Set `openai.decision_model`, `voice_model` and `transcription_model` to IDs available on your account. For a gateway, set `OPENAI_BASE_URL` to its HTTPS base URL including `/v1`, or a loopback tunnel. The service uses streaming `/v1/responses` and WebSocket `/v1/realtime`. Credentials stay on the server.
- **Local model:** Set `provider: local`, `ROSWORLD_MODEL_BASE_URL` (default `http://127.0.0.1:8000/v1`) and `ROSWORLD_MODEL_ID` (default `local`). Set `ROSWORLD_MODEL_API_KEY` if required. The model server handles multimodal Chat Completions with streaming. The browser handles speech recognition.
- **Existing resources:** Override the interpreter, disk, source trees, desktop packages and output directory with `ROSWORLD_PYTHON`, `ROSWORLD_IMAGE`, `ROSWORLD_ROOT`, `ROBODOJO_ROOT`, `ROSWORLD_PACKAGES` and `ROSWORLD_RUNS_DIR`. Use absolute paths. YAML paths resolve relative to the configuration file unless indicated otherwise.
- **Diagnostics:** `./run.sh --check --config rosworld.yaml` checks modules and resources. `./run.sh --seconds 10` measures camera publication with the local VM. The first launch may download extensions and compile shaders. `/state` reports frame counts, simulation time and action latency.

## 简体中文

在浏览器里输入文字或说出指令，控制仿真机械臂操作 Ubuntu 桌面。你和视觉模型看到同一张同步四宫格画面。机械臂通过物理接触操作仿真键盘和鼠标，模型思考和用户改口期间，仿真持续运行。

[演示视频](https://drive.google.com/file/d/1ss8_llo8nzX8eKXD6pDH1stv-4O5nuXp/view)中，双臂 ARX-X5 打开文本编辑器，Franka 探针开始输入 **LOL**。输入 **LO** 后，用户将指令改为 **LOVE**，探针接着输入 **VE**。

### 启动与交互

首次运行请先[安装环境](#安装环境)。在 `benchmarks/sim/rosworld/` 目录执行以下命令。将 `ANYDIVE_KEY_FILE` 指向存有 API 密钥的文件，也可以在服务器上设置 `OPENAI_API_KEY`。

```bash
export OMNI_KIT_ACCEPT_EULA=YES
export ANYDIVE_KEY_FILE="$HOME/.config/anydive/openai.key"
./run.sh --demo --config rosworld.yaml --port 8772
```

用 Chrome 或 Edge 打开 **[http://localhost:8772](http://localhost:8772)**。远程运行时，在 VS Code 的「端口」面板转发 `8772`，或在本机执行 `ssh -N -L 8772:127.0.0.1:8772 user@host`。界面默认英文，在页首选择「中文」即可切换，浏览器会记住选择。

1. 看到四宫格后，输入「打开文本编辑器」并点击「发送」，或点击「开始语音」并授权麦克风。
2. 想改口时，直接输入或说「改为打开计算器」。新指令会替换旧任务，语音在收到转写原文时生效。
3. 「停止动作」取消任务并关闭语音。「清空上下文」还会清除会话记录和模型上下文。「键鼠归位」让机械臂、键盘和鼠标回到初始位置，光标居中，保留已打开的桌面窗口。

### 选择机械臂

在 [rosworld.yaml](rosworld.yaml) 的 `execution` 下保留一行生效的 `embodiment`，保存后重启仿真。各字段的英文注释说明了单位、相机位置、时间参数和请求预算。

| 配置值 | 机械臂与控制方式 | 四宫格顺序（从左到右、从上到下） |
| --- | --- | --- |
| `franka_probe`（默认） | Franka 单臂探针，沿 XYZ 三轴相对平移，单位厘米，每步最长 8 厘米。 | 全景、俯视、探针、侧视 |
| `dual_x5` | RoboDojo 双臂 ARX-X5，左右臂分别控制平移、旋转和夹爪开合。需[安装 X5 资源](#安装-x5-资源)。 | 工作台、头部、左腕、右腕 |
| `dual_franka_inspire` | ROSWorld 双 Franka 灵巧手，每只 Inspire 手有 6 个主动关节。原生 `robot_step` 可分别或同时控制两侧手腕和手指。 | 全景、俯视、右手食指、侧视 |

灵巧手的 `arm_delta` 表示世界坐标系下手腕的平移（米）和旋转向量（弧度）。每只手的 `hand_targets` 依次给出拇指偏航、拇指俯仰、食指、中指、无名指、小指的绝对关节角（弧度），其余关节按机械结构联动。

[dual.yaml](dual.yaml) 提供 X5 的相机和流式决策预设，也可以通过 `--config dual.yaml` 直接启动。X5 使用仓库内的 [RoboDojo 控制器](../robodojo/controller.py)，物理频率为 250 Hz，控制频率为 25 Hz。三种机械臂的同步四宫格目标发布频率均为 **2.5 Hz**（每 400 毫秒一帧）。大幅动作下发 0.5 秒后，符合画面变化或定时刷新条件的帧可以触发下一次推理。新决策就绪后可在控制边界打断旧动作，并根据实测位移或手腕姿态修正剩余动作。精细对位、手指或夹爪开合会先执行完再规划。`/state` 中的 `motion_requests` 统计当前指令在运动中发起的请求数，`thinking_during_motion` 表示此刻是否正在边运动边推理。

### 安装环境

在同一终端的 `benchmarks/sim/rosworld/` 目录执行[安装命令](#installation)。参考主机为 Ubuntu 24.04 x86-64，配备 Python 3.11 和 `venv`、支持 RTX 与 Vulkan 的 NVIDIA GPU，以及兼容 CUDA 12.8 的驱动。容器需能访问 GPU 图形接口和 `/dev/shm`。请阅读 [Isaac Sim 5.1 系统要求](https://docs.isaacsim.omniverse.nvidia.com/5.1.0/installation/requirements.html)和 [NVIDIA 安装与许可说明](https://docs.isaacsim.omniverse.nvidia.com/5.1.0/installation/install_python.html)，接受许可后设置 `OMNI_KIT_ACCEPT_EULA=YES`。

1. 向维护者获取 ROSWorld 资源，将 `ROSWORLD_REPO_URL` 设为已获授权的 Git 地址或本地克隆路径。凭据交给 Git 管理。运行 `bash resources.sh ros` 检出固定版本到 `.runtime/ROSWorld`。如果已有对应版本，可省略该变量。
2. 按[安装命令](#installation)安装主机依赖、创建虚拟环境，安装 PyTorch、Isaac Sim 和 `requirements.txt` 中的依赖。
3. `bash resources.sh vm` 下载 [OSWorld Ubuntu 镜像](https://huggingface.co/datasets/xlangai/ubuntu_osworld/tree/a5d9c3eaae98eebf6e3a0beb84e7e47cf72ae133)，校验 SHA-256 后解压。每次启动使用独立差分盘。
4. `bash resources.sh desktop` 为 Openbox 下载 [desktop.sha256](desktop.sha256) 中指定的六个 Ubuntu 软件包。选择 `runtime.desktop: gnome` 使用镜像原桌面时可跳过此步。

### 安装 X5 资源

选择 `dual_x5` 时，在已激活的虚拟环境中执行：

```bash
python -m pip install -r requirements-x5.txt
bash resources.sh x5
```

脚本下载[固定版本的 RoboDojo、cuRobo 和 X5 资产](#x5-setup)。移动目录后，在 RoboDojo 根目录执行 `python3 utils/update_embodiment_config_path.py`，重新生成资产路径。

### 模型与已有环境

- **OpenAI 兼容服务**：根据账户权限填写 `openai.decision_model`、`voice_model` 和 `transcription_model`。使用网关时，将 `OPENAI_BASE_URL` 设为含 `/v1` 的 HTTPS 地址或本机回环转发地址。网关需支持 `/v1/responses` 流式响应和 `/v1/realtime` WebSocket，密钥保存在服务端。
- **本地模型**：选择 `provider: local`，设置 `ROSWORLD_MODEL_BASE_URL`（默认 `http://127.0.0.1:8000/v1`）和 `ROSWORLD_MODEL_ID`（默认 `local`），按需设置 `ROSWORLD_MODEL_API_KEY`。本地模型使用支持图像和流式输出的 Chat Completions 接口，语音由浏览器识别。
- **复用已有资源**：通过 `ROSWORLD_PYTHON`、`ROSWORLD_IMAGE`、`ROSWORLD_ROOT`、`ROBODOJO_ROOT`、`ROSWORLD_PACKAGES`、`ROSWORLD_RUNS_DIR` 分别指定解释器、虚拟机镜像、两个源码目录、桌面软件包目录和输出目录的绝对路径。环境变量优先，YAML 中的相对路径默认以配置文件所在目录为准。
- **运行信息**：`./run.sh --check --config rosworld.yaml` 检查模块和资源文件；`./run.sh --seconds 10` 在本地虚拟机上测量画面发布频率。首次启动可能需要下载扩展并编译着色器。`/state` 提供帧数、仿真时间和动作延迟。
