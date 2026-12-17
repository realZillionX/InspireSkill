<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/hero-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/hero.svg">
    <img src="assets/hero.svg" width="100%" alt="InspireSkill — 让 AI Agent 在本地直接操控启智平台">
  </picture>
</p>

<p align="center">
  <a href="https://pypi.org/project/inspire-skill/"><img src="https://img.shields.io/pypi/v/inspire-skill?style=flat-square&label=PyPI&color=4F52E8&labelColor=262522&cacheSeconds=300" alt="PyPI version"></a>
  <a href="cli/"><img src="https://img.shields.io/badge/Python-3.10%2B-3D3C37?style=flat-square&labelColor=262522" alt="Python 3.10+"></a>
  <a href="#-支持的-agent-客户端"><img src="https://img.shields.io/badge/Agent%20Clients-13%20Supported-4F52E8?style=flat-square&labelColor=262522" alt="13 Supported Agent Clients"></a>
  <img src="https://img.shields.io/badge/Platform-macOS%20%C2%B7%20Linux%20%C2%B7%20Windows-3D3C37?style=flat-square&labelColor=262522" alt="macOS · Linux · Windows">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-3D3C37?style=flat-square&labelColor=262522" alt="License MIT"></a>
</p>

<p align="center">
  <a href="#-简介">简介</a> ·
  <a href="#-快速上手">快速上手</a> ·
  <a href="#-日常使用">日常使用</a> ·
  <a href="#-能力全景">能力全景</a> ·
  <a href="#-python-sdk">Python SDK</a> ·
  <a href="#-支持的-agent-客户端">支持客户端</a> ·
  <a href="#-文档索引">文档索引</a>
</p>

---

## ✨ 简介

**InspireSkill** 将启智平台的算力调度与日常科研操作搬进本地命令行，并配齐面向 AI Agent 的技能手册与类型化 Python SDK。你可以继续在熟悉的 Codex、Claude Code、Cursor 等本地工具链里写代码、管 Git，通过自然语言或命令行直接完成全流程操作：

- **覆盖实验全流程**：查配额与空闲整节点、管理 Notebook、提交单机/多机 GPU 训练、运行 CPU Slurm 批处理、拉起弹性 Ray 集群、部署在线推理、直读 TensorBoard 曲线，以及管理镜像、模型与数据广场数据集。
- **按名称操作、原生面向自动化**：工作空间、项目、计算组、镜像、模型与任务统一按平台名称和本地账号别名寻址，无需翻查底层内部 ID；所有命令均支持 `--json` 结构化输出。

| 套件组件 | 定位 |
| --- | --- |
| **`inspire`&nbsp;CLI** | 覆盖配额情报、六类计算负载、监控排障、镜像、模型注册表、数据广场与项目预算的本地命令行工具。 |
| **`SKILL.md`&nbsp;与&nbsp;`references/`** | 面向 AI Agent 编排的操作规范与领域参考手册，由安装器自动部署至本机 Agent 客户端。 |
| **Python&nbsp;SDK** | 随 `inspire-skill` 一同安装的同步（`InspireClient`）与异步（`InspireAsyncClient`）客户端，与 CLI 共享账号会话与类型化模型。 |

---

## 🚀 快速上手

支持 **macOS**、**Linux** 与原生 **Windows**（无需 WSL）。各命令准确参数请以 `inspire --help` 及子命令 `--help` 为准。

### 1. 安装

**macOS / Linux**（需 Python 3.10+、`bash`、`curl`、`tar`，以及 `uv` 或 `pipx`；未安装 `uv` 时先执行第一行）：

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
curl -fsSL https://raw.githubusercontent.com/realZillionX/InspireSkill/main/scripts/install.sh | bash
```

**Windows PowerShell**（需 Python 3.10+、`uv` 或 `pipx` 及系统 OpenSSH 客户端；在克隆后的仓库根目录执行）：

```powershell
powershell -c "irm https://astral.sh/uv/install.ps1 | iex"
Add-WindowsCapability -Online -Name OpenSSH.Client~~~~0.0.1.0
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\install.ps1
```

安装器会从 PyPI 安装 `inspire-skill`、准备 Playwright Chromium 运行时，并将 `SKILL.md` 与 `references/` 部署到本机检测到的 Agent 客户端目录（后续新装客户端可运行 `inspire update` 补装）。

<details>
<summary><b>⚙️ 可选安装参数、PyPI 镜像加速与 Windows 提示</b></summary>

- **macOS / Linux 参数**：`bash -s -- --harness codex,claude` 指定客户端；`--no-cli` 仅装 Skill 文档；`--no-schedule` 跳过 macOS 每日更新检查。
- **Windows 参数**：`-SkipPlaywright`、`-SkipSkill`、`-Version <x.y.z>`。
- **PyPI 镜像加速**：可用 `--index-url`（或 PowerShell `-IndexUrl`）为本次安装指定镜像源，例如：
  ```bash
  curl -fsSL https://raw.githubusercontent.com/realZillionX/InspireSkill/main/scripts/install.sh | bash -s -- --index-url https://mirrors.aliyun.com/pypi/simple/
  ```
- **Windows SSH 提示**：通过 `Get-Command ssh -All` 确认使用系统自带 `ssh.exe`；PowerShell 5.1 写入 `~/.ssh/config` 时请使用 `Out-File -Encoding utf8 -Append` 避免 UTF-16LE 编码问题；文件传输可直接使用 `inspire notebook scp`。

</details>

### 2. 登录与验证

```bash
# 推荐：飞书扫码一次完成 CAS 与平台 OAuth 登录（同时开通数据广场目录检索）
inspire login --account <name> --cas feishu

# 或仅完成平台 OAuth 设备授权（算力、镜像、模型及 --dataset 挂载均可正常使用）
inspire login --account <name>

inspire init                             # 校验并补全当前账号配置
inspire account check                    # 验证在线会话与令牌有效期
inspire resources availability --workspace 分布式训练空间 --include-cpu
```

- **登录方式**：除 `--cas feishu` 外，还支持 `--cas sms --phone <手机号>` 短信验证（非交互模式下先发码，10 分钟内补传 `--sms-code <验证码>` 完成，手机号与验证码均不落盘）。本地存在有效 CAS 会话时，平台 OAuth 授权与过期续期均可自动完成。
- **账号隔离与保活**：省略 `--account` 默认操作当前激活账号，CLI 从不存储明文密码。使用 `inspire account use <name>` 切换默认账号，或任意命令加 `--account <name>` 临时覆盖；长时间无人值守任务可定期运行 `inspire account check` 保活。`inspire logout --account <name> --yes` 仅清理本地目录，不影响运行中的平台任务。

### 3. 更新与卸载

```bash
inspire update                  # 升级 CLI 并同步最新 Skill 文档（--check / --cli-only / --skill-only）
inspire uninstall               # 卸载 CLI 与 Skill（默认保留 ~/.inspire 与 INSPIRE.md；--purge 可清除本地状态）
```

---

## 💡 日常使用

### Agent 自然语言驱动

安装后直接在 Claude Code、Codex、Cursor 等客户端描述目标即可：

> “帮我看看 `分布式训练空间` 哪个 GPU 计算组现在有空闲 8 卡整节点，用当前项目的基底镜像提交一个 2 机 16 卡训练任务跑 `/inspire/hdd/project/.../train.sh`，盯一下调度事件和前 50 步 TensorBoard loss 是否正常下降。”

Agent 会按 `SKILL.md` 的闭环自动查询实时余量与配额、提交任务、聚合调度事件并读取日志与 TensorBoard 曲线。

### 终端直接调用 CLI

```bash
# 1. 查看计算组保障余量、可抢占低优卡数与空闲 8 卡整节点数
inspire resources availability --workspace 分布式训练空间 --group <keyword>

# 2. 生成 OpenSSH 配置接入本地终端或 VS Code / Cursor Remote SSH
inspire notebook ssh-config dev-box >> ~/.ssh/config

# 3. 提交挂载官方只读数据集的 GPU 训练任务
inspire job create -n exp-sft --workspace 分布式训练空间 --project <project> \
  --group <compute-group> -q 8,160,1600 --image <image> --nodes 2 \
  --dataset pixabay-81k:v0 -c "bash /inspire/hdd/project/.../run.sh"

# 4. 巡检状态、聚合日志并直读 TensorBoard 指标
inspire job status exp-sft --workspace 分布式训练空间
inspire job logs exp-sft --workspace 分布式训练空间
inspire tensorboard scalars exp-sft-tb --workspace 分布式训练空间 --tag train/loss --points 20
```

---

## 🧭 能力全景

完整子命令与参数说明请执行 `inspire <group> <subcommand> --help` 或查阅下方参考手册。

| 功能&#8288;模块 | 命令&#8288;入口 | 核心能力 |
| --- | --- | --- |
| **交互&#8288;开发** | `inspire notebook` | OpenSSH 与 `JupyterTerminal` 远程执行、`scp` 传输、HTTP 端口代理、在线存镜像与单层压平（`save-image --flatten`） |
| **GPU&nbsp;训练** | `inspire job` | 单卡至多机 8 卡整节点分布式任务、`batch` 批量提交、节点排除/指定、失败保留容器排查与 `wait` 阻塞等待 |
| **CPU&nbsp;批&#8288;处&#8288;理** | `inspire hpc` | 自动封装 `#SBATCH` 头部、提交前预检物理配额与 Slurm 步进冲突、`Steps` 核验 `srun` 执行 |
| **弹性&#8288;集群** | `inspire ray` | 单 Head + 多弹性 Worker Group 伸缩、停机保留拓扑重启、`scaling` 扩缩容审计 |
| **在线&#8288;推理** | `inspire serving` | 支持注册表模型与广场模型（`--model-source plaza`）部署、扩缩容与回滚、QPS/吞吐监控、API Key 安全注入 |
| **训练&#8288;曲线** | `inspire tensorboard` | 独立轻量实例（1 CPU / 2 GiB），`tags` 与 `scalars` 免浏览器直读起止值、极值与最新采样点 |
| **监控&#8288;排&#8288;障** | `events`&nbsp;·&nbsp;`logs`&nbsp;·&nbsp;`shell` | 控制器与 Pod 聚合事件、多实例日志标注、`metrics` 监控图与字符趋势线、容器交互式 PTY 终端 |
| **资源&#8288;情报** | `inspire resources` | 保障余量、可抢占低优 GPU、8 卡整节点容量、按项目/成员用量归因、宿主机内核级节点事件 |
| **镜像&#8288;与&#8288;数据** | `image`&nbsp;·&nbsp;`model`&nbsp;·&nbsp;`dataset` | 四级镜像目录检索与同步、模型 vLLM 兼容性与部署规格评估、数据广场检索与 `--dataset` 只读挂载 |
| **项目&#8288;预算** | `inspire project` | 全局项目列表、个人/项目点券预算、支出明细与负责人查询 |

---

## 🐍 Python SDK

`inspire-skill` 内置同步（`InspireClient`）与异步（`InspireAsyncClient`）客户端，支持并发查询、日志/事件异步迭代、远程命令流式执行与文件传输：

```python
import asyncio
from inspire import InspireAsyncClient, InspireClient

# 同步调用
with InspireClient(account="research") as client:
    client.login()
    for job in client.jobs.list("分布式训练空间", limit=10).items:
        print(job.name, job.status)

# 异步并发调用
async def inspect_workspace(workspace: str) -> None:
    async with InspireAsyncClient() as client:
        await client.login()
        jobs, notebooks = await asyncio.gather(
            client.jobs.list(workspace, limit=5),
            client.notebooks.list(workspace, limit=5),
        )
        print("Jobs:", [j.name for j in jobs.items])
        print("Notebooks:", [n.name for n in notebooks.items])

asyncio.run(inspect_workspace("分布式训练空间"))
```

完整接口与异常处理说明请参阅 [`references/sdk.md`](references/sdk.md)。

---

## 🔌 支持的 Agent 客户端

安装器与 `inspire update` 自动探测并部署至用户级全局 Skills 目录，也可通过 `--harness <标识>` 指定：

| 客&#8288;户&#8288;端 | `--harness` | 默认安装路径 |
| --- | --- | --- |
| [Codex&nbsp;CLI](https://github.com/openai/codex) | `codex` | `~/.codex/skills/inspire/`（附带 `agents/openai.yaml`） |
| [Claude&nbsp;Code](https://claude.com/claude-code) | `claude` | `~/.claude/skills/inspire/` |
| [Cursor](https://cursor.com/docs/skills) | `cursor` | `~/.cursor/skills/inspire/` |
| [OpenCode](https://github.com/anomalyco/opencode) | `opencode` | `~/.config/opencode/skills/inspire/`（支持 `OPENCODE_CONFIG_DIR`） |
| [ZCode](https://zcode.z.ai/) | `zcode` | `~/.zcode/skills/inspire/` |
| [Kimi&nbsp;Code](https://github.com/MoonshotAI/kimi-code) | `kimi-code` | `~/.kimi-code/skills/inspire/`（支持 `KIMI_CODE_HOME`） |
| [Kimi&nbsp;Work](https://www.kimi.com/) | `kimi-work` | `~/Library/Application Support/kimi-desktop/daimon-share/daimon/skills/inspire/` |
| [Qoder](https://qoder.com/) | `qoder` | `~/.qoder/skills/inspire/` |
| [Qoder&nbsp;Work](https://qoder.com/product/qoderwork) | `qoder-work` | `~/.qoderwork/skills/inspire/` |
| [Antigravity](https://antigravity.google/docs/skills) | `antigravity` | `~/.gemini/config/skills/inspire/` |
| [OpenClaw](https://github.com/openclaw/openclaw) | `openclaw` | `~/.openclaw/skills/inspire/` |
| [DeepSeek&nbsp;Harness](https://github.com/deepseek-ai/deepseek-harness) | `deepseek` | `~/.dsh/skills/inspire/`（支持 `DSH_HOME`） |
| [Pi](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/skills.md) | `pi` | `~/.pi/agent/skills/inspire/`（支持 `PI_CODING_AGENT_DIR`） |

---

## 📌 项目资产约定（`INSPIRE.md`）

CLI 不依赖隐藏的仓库级默认配置，创建负载时显式传入 `workspace`、`project`、`group`、`quota` 与 `image`。若某个代码仓库需要跨会话复用固定的共享盘路径、基底镜像、已登记模型或数据集版本，可在仓库根目录维护可选的 `INSPIRE.md`（规范见 [`references/assets.md`](references/assets.md)）。若手工修改了本机 Skill 文档，升级时使用 `inspire update --cli-only` 即可保留本地改动。

---

## 📚 文档索引

| 文档 / 路径 | 说明 |
| --- | --- |
| [`SKILL.md`](SKILL.md) | Agent 主入口：四维操作平面、标准闭环、认证与参考路由 |
| [`references/resources.md`](references/resources.md) | 工作空间、计算组、配额规格、实时余量、用量归因与缓存 |
| [`references/notebook.md`](references/notebook.md) | Notebook 管理、SSH / `JupyterTerminal`、代理与存镜像 |
| [`references/compute-workloads.md`](references/compute-workloads.md) | Job、HPC、Ray、Serving、密钥、TensorBoard 与任务监控 |
| [`references/workflows.md`](references/workflows.md) | 多阶段科研工作流编排与清理闭环 |
| [`references/paths.md`](references/paths.md) | 共享盘存储池、目录作用域与远端路径规范 |
| [`references/internal-sources.md`](references/internal-sources.md) | 平台内部软件源配置与环境镜像构建策略 |
| [`references/dataset.md`](references/dataset.md) | 数据广场目录检索、权限申请核验与 `--dataset` 只读挂载 |
| [`references/image.md`](references/image.md) / [`model.md`](references/model.md) | 镜像四级目录同步与模型注册表入库、部署规格评估 |
| [`references/assets.md`](references/assets.md) / [`agent-ops.md`](references/agent-ops.md) | `INSPIRE.md` 资产清单约定、跨会话交接与共享配额规范 |
| [`references/sdk.md`](references/sdk.md) | Python SDK 同步与异步客户端完整手册 |
| [`cli/`](cli/) · [`references/dev/browser-api.md`](references/dev/browser-api.md) | CLI / SDK 源码与 `/api/v2` 维护者协议参考 |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) · [`CHANGELOG.md`](CHANGELOG.md) | 开发环境、契约准则与版本变更记录 |

---

## 🔧 维护、贡献与开源协议

由 [@realZillionX](https://github.com/realZillionX)、[@JingYiJun](https://github.com/JingYiJun) 等开发者持续维护，紧跟平台更新。

- **问题反馈**：在 [GitHub Issues](https://github.com/realZillionX/InspireSkill/issues) 提交并附上 `inspire --debug <cmd>` 输出（敏感凭据会自动脱敏）。
- **参与贡献**：欢迎提 PR；涉及跨模块或命令契约变更请先开 Issue 对齐，详见 [`CONTRIBUTING.md`](CONTRIBUTING.md)。
- **协议与致谢**：基于 [MIT License](LICENSE) 开源；感谢启智平台团队的公开资料与协助，以及 [EmbodiedForge/Inspire-cli](https://github.com/EmbodiedForge/Inspire-cli) 提供的早期框架参考。

<p align="center"><sub>Made for researchers who'd rather think than click.</sub></p>
