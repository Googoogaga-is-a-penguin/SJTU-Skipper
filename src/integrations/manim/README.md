# 讲义到 Manim 视频

在「设置 → 模型 → 角色」中找到 **Manim 视频**。已有配置默认继承「默认」角色，也可以指定模型和思考级别。网页复用应用的模型服务和已保存凭据。Manim 角色使用带图像输入的模型时可以审阅渲染截图。只支持文本时，未完成的截图审阅会留在质量报告中。

在「调试 → Manim 视频」从 **已发布讲义** 下拉菜单选择课程并点击 **切换讲义**，再点击 **生成精简视频**。页面优先显示当前会话的已发布讲义。当前会话还没有发布讲义时，页面自动选中最近一个已有发布讲义的会话。网页先完成大纲与分镜规划，再为每个镜头启动一个并行任务。每个镜头内部依次生成、审阅和渲染。页面显示已完成的镜头数，视频和同步字幕按原分镜顺序合成，保存到所选讲义对应的会话。播放器默认显示随实际镜头切点同步的中文字幕。中间产物与续跑记录保存在应用数据目录的 manim-runs 下。网页模型单次请求最多等待 600 秒。超时可从已保存的阶段继续。

独立命令行仍从 DEEPSEEK_BASE_URL、DEEPSEEK_MODEL、DEEPSEEK_API_KEY 读取配置。Ubuntu 默认使用 Bubblewrap 和 systemd 用户服务隔离渲染。可用 LECTURE_MANIM_VENV 指定其中的 Manim CE 环境。Docker 后端通过 LECTURE_RENDER_BACKEND=docker 与固定摘要的 MANIM_IMAGE 配置。

在仓库根目录可离线检查讲义到大纲和分镜的流程。

~~~bash
export PYTHONPATH="$PWD/src" PYTHONDONTWRITEBYTECODE=1
python -m integrations.manim.lecture_video plan --mock --input /path/to/knowledge.md --out /path/to/new-run-root
~~~

真实生成使用 build --variant concise。命令行 --help 列出了验证、续跑及单镜头修复等入口。
