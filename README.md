<div align="center">

<img src="docs/assets/logo.svg" width="88" alt="SJTU-Skipper" />

<h1>SJTU-Skipper</h1>

<p><strong>两小时的课，只需十八分钟．</strong></p>

<p>接入上海交大 Canvas 与视频门户，自动完成语音转写、板书识别、<br />结构化笔记与划词问答．</p>

<p>
  <a href="https://www.python.org/"><img alt="Python ≥ 3.13" src="https://img.shields.io/badge/Python-%E2%89%A53.13-3776AB?logo=python&logoColor=white" /></a>
  <a href="https://bun.sh/"><img alt="Bun ≥ 1.4.4" src="https://img.shields.io/badge/Bun-%E2%89%A51.4.4-000000?logo=bun&logoColor=white" /></a>
  <a href="https://fastapi.tiangolo.com/"><img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white" /></a>
  <a href="#许可"><img alt="License MIT" src="https://img.shields.io/badge/License-MIT-yellow.svg" /></a>
</p>

</div>

[![SJTU-Skipper 演示视频](docs/assets/video-poster.jpg)](docs/assets/SJTU-Skipper_promo.mp4)

<div align="center">
  <a href="docs/assets/SJTU-Skipper_promo.mp4">▶ 观看 1 分 53 秒演示视频</a>
</div>

> 从 Canvas 选课，到一份可读、可问、可复习的笔记，全部在一个本地 Web 界面里完成．

## 实现方式

课堂处理使用统一任务调度，写作与审阅使用独立角色．

### 按依赖并行处理课堂

录播按时间区间拆分下载、语音转写、板书识别与分段笔记任务．任务通过 DAG 声明依赖，通过 Pool 限制资源占用．直播中需要同时运行的输入与识别任务属于同一个 StepGroup，通过有界通道传递数据．

每个课次使用 `prepare`、`note` 与 `ask` Phase．Phase 产出永久保存；Step 使用独立临时工作区，完成后只提交声明的输出．服务重启后，未完成任务按依赖重新调度．

### 分离写作与审阅

- **笔记**：先生成分段笔记，再汇总成完整笔记，由只读审阅角色核对来源与正确性．
- **问答**：按选中文字发起提问，问答保存在独立的 `ask` 工作区，不修改笔记原文．
- **偏好**：按问答或笔记设置适用范围．Agent 提出的建议由用户确认．

## 实现了什么

| 能力             | 说明                                                                                                     |
| ---------------- | -------------------------------------------------------------------------------------------------------- |
| **课程接入**     | 从 Canvas 选择课次，处理 SJTU 录播与直播，也支持手动媒体来源．                                           |
| **语音转写**     | 支持兼容 HTTP/WebSocket 服务与 Google Cloud STT v2．                                                     |
| **板书识别**     | 按时间窗口采样并融合视频帧，保存识别文本与截图．                                                         |
| **结构化笔记**   | 分段生成、汇总写作与独立审阅；支持查看运行中草稿．                                                       |
| **划词问答**     | 按文本锚点保存问答，支持折叠、删除与递归追问．                                                           |
| **学情**         | 记录用户确认的掌握程度和依据．配置 OpenAI 兼容向量端点后，可按语义查询知识点．                           |
| **模型与计费**   | 多提供方接入、按角色分配模型、OpenCode Go 设备授权；按课次与任务部分累计 token 与费用．                  |
| **Agent 工作台** | 多会话并行、流式事件、原生 `read`/`grep`/`glob`/`edit`/`write`、消息中断后继续、按会话授权的文件工作区． |

### 界面

|                                        课次处理                                         |                                     完整笔记                                      |
| :-------------------------------------------------------------------------------------: | :-------------------------------------------------------------------------------: |
| [![课次处理](docs/assets/screenshot-progress.jpg)](docs/assets/screenshot-progress.jpg) | [![完整笔记](docs/assets/screenshot-notes.jpg)](docs/assets/screenshot-notes.jpg) |
|                          下载、转写、板书与分段笔记并行推进．                           |                          公式、脚注与来源编号完整保留．                           |

|                                   划词问答                                    |                                     Agent 日志                                      |
| :---------------------------------------------------------------------------: | :---------------------------------------------------------------------------------: |
| [![划词问答](docs/assets/screenshot-ask.jpg)](docs/assets/screenshot-ask.jpg) | [![Agent 日志](docs/assets/screenshot-agent.jpg)](docs/assets/screenshot-agent.jpg) |
|                       选中文字即可提问，问答独立保存．                        |                           写作、审阅与工具调用全程可见．                            |

本项目支持深色主题：

[![深色主题](docs/assets/screenshot-dark.jpg)](docs/assets/screenshot-dark.jpg)

## 部署

### 依赖

| 依赖   | 要求    |
| ------ | ------- |
| Python | ≥ 3.13  |
| Bun    | ≥ 1.4.4 |
| uv     | -       |
| ffmpeg | -       |

```bash
git clone https://github.com/itheamyvalgulious/SJTU-Skipper.git
cd SJTU-Skipper
nix develop
uv sync --locked --extra dev
bun install --frozen-lockfile
```

### 启动

```bash
./start.sh check   # 只检查插件拓扑，打印加载顺序与服务，然后退出
./start.sh         # 构建前端并启动 Web UI，默认 http://127.0.0.1:8765
./start.sh --port 9000
```

> `start.sh` 需要前台运行才能接收 Ctrl+C．不要在命令后加 `&`、`nohup` 或 `setsid`．首次 Ctrl+C 会在 5 秒内优雅退出，再按一次可强制退出．

Web 服务默认监听 `127.0.0.1`，可用 `--host` 指定监听地址．

可选配置文件：

```bash
cp .env.example .env                 # STT 地址、Google 凭据等环境变量
cp agent.toml.example agent.toml     # 数据目录、监听地址、插件开关
```

## 第一次使用

1. **配置 Canvas**．在 Canvas 的「账户 → 设置」新建访问令牌，再填入「设置 → Canvas」；Canvas 地址默认 `https://oc.sjtu.edu.cn`．
2. **配置 STT**．选择「兼容服务」并填写地址（默认 `http://127.0.0.1:8766`）与语言，或选择 Google Cloud Speech-to-Text v2 并填写凭据、项目与模型．兼容 STT 服务需要自行部署，项目不自带识别服务．
3. **配置 LLM**．在「设置 → LLM」添加提供方（OpenAI 兼容端点、OpenCode Go 或手动配置）、填写 API Key 或完成设备授权、检查端点模型，再把模型分配给各个角色．
4. **开始上课**．刷新课程列表，展开课程，选择课次，点击「开始处理」．

## 日常使用

1. **处理课次**：从课程树选择课次，开始处理后，在「任务队列」查看 Phase、StepGroup 与 Step 状态，调整 Phase 顺序或取消整个 Phase．
2. **阅读笔记**：在「笔记」面板打开完整笔记、分段笔记或运行中草稿．两侧面板可收起和调宽，窄屏使用抽屉．
3. **划词提问**：在笔记或已有问答中选中文字，选择提问方式．答案独立保存，刷新或重启后仍在．
4. **继续修订**：携带修改意见重新生成笔记，不清空已有产出；运行期间可从 Agent 日志发送消息．

`Ctrl+P` 打开命令面板，`Esc` 关闭抽屉或命令面板．

## 开发

```bash
.venv/bin/python -m pytest -q   # Python 测试
bun run build:ui                # 构建 Vue 前端
bun run check                   # TypeScript / Vue 类型检查 + Biome lint
nix fmt                         # 可选：ruff / biome / nixfmt / shfmt / taplo
```

确定性测试使用脚本化运行时与本地请求记录，覆盖配置、IPC、授权和应用行为；真实模型验收单独执行并保存请求与文稿记录．

## 架构

```mermaid
flowchart TB
  subgraph SRC["输入"]
    A["Canvas 课程目录"]
    B["SJTU 录播 / 直播"]
    C["本地文件 / HLS / RTMP"]
  end

  A --> IN["input · ffmpeg"]
  B --> IN
  C --> IN
  IN -->|StepWorkspace / GroupChannel| STT["stt"]
  IN -->|StepWorkspace / GroupChannel| VLM["vlm"]
  STT -->|transcript| NOTES["notes"]
  VLM -->|visual| NOTES
  NOTES --> READ["reader / ask"]
  READ --> AGENT["agent"]
  NOTES --> AGENT
  AGENT <-->|"JSON Lines IPC"| BUN["Bun · OMP SDK"]
  BUN --> MODELS["模型提供方"]
  READ --> API["JSON API / WebSocket"]
  AGENT --> API
  API --> UI["Vue / TypeScript"]
```

为简洁，图中省略 `settings`、`llm` 等基础插件；所有模型调用最终都经过 `llm` 插件管理的 OMP SDK 运行时，`agent` 负责其中的会话与工具执行．

- **Python 负责编排**：输入、识别、笔记、调度、持久化和 Web 服务在 Python 侧；常驻 Bun 子进程通过 JSON Lines IPC 调用 OMP SDK．
- **前后端均为插件**：后端插件通过服务交互，前端按已启用插件挂载 Vue 组件，通过 JSON API 与 WebSocket 交换数据．
- **数据留在本地**：课次产出位于 `data/agent/classes/<class_id>/phases/<phase>/`；Step 临时工作区位于 `data/agent/tmp/`，结束后删除．识别与模型请求发送至配置的提供方．
- **取消是真实的**：中断消息会终止对应的模型流和工具执行，而不只是关闭界面上的输出．

详细设计见 [`docs/architecture.md`](docs/architecture.md)，插件接口见 [`docs/plugin-api.md`](docs/plugin-api.md)，统一术语见 [`docs/terminology.md`](docs/terminology.md)．

## 许可

MIT，见 [`pyproject.toml`](pyproject.toml)．

本项目不是上海交通大学官方产品．演示视频与截图中的课程内容仅用于展示，版权归原课程作者所有．

<div align="center">
  <sub>Built for SJTU classrooms · 把课堂还给自己</sub>
</div>
