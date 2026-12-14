# Fredgif

[English](README.md)

把视频、GIF 或图片做成**透明背景**的 GIF / WebP / APNG / PNG 序列。本地网页工具：点一下要保留的主体，整段视频跟着它抠图；处理完先看动画预览，再导出。

## 快速开始（Windows）

| 操作 | 方法 |
| --- | --- |
| 启动 | 双击 `start-server.bat`，服务在后台隐藏运行，就绪后自动打开 <http://127.0.0.1:5057/> |
| 停止 | 双击 `stop-server.bat`（只结束本项目记录并校验过的进程） |
| 日志 | `logs/app.log`（应用日志）、`.local-server/`（启动器状态与标准输出） |

重复双击启动会复用已在运行的服务；端口被其他程序占用时会提示原因，不会误杀进程。

首次使用需要虚拟环境（Python 3.10+，已用 3.12 验证）。**第一次双击 `start-server.bat` 时，如果项目里没有 `.venv`，会自动创建并安装依赖**：检测到 NVIDIA 显卡装 GPU 版，否则装 CPU 版；安装中途失败会删掉未完成的 `.venv`，重新双击即可重试。分发项目时请不要带上 `.venv`（里面写死了本机路径，换电脑不能用）。想手动安装也可以：

```bash
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-gpu.txt   # 有 NVIDIA 显卡（推荐）
.venv\Scripts\python.exe -m pip install -r requirements.txt       # 没有显卡，只用 CPU
```

两个文件二选一，不要都装。GPU 版通过 pip 自带 CUDA 13 运行库，并装上 PyTorch（CUDA 13 版）和 SAM 2，合计约 6 GB，只需要较新的 NVIDIA 驱动（RTX 50 系也支持）。SAM 2 从 GitHub 源码安装，没有 CUDA 编译器时会提示一条“扩展编译失败”的警告，可以忽略；想跳过这一步可先设 `SAM2_BUILD_CUDA=0`。启动时会实际试跑一次显卡，跑不通就自动退回 CPU；也可以用 `GIFWEB_DEVICE=cpu|cuda|auto` 强制指定。

不需要单独安装 ffmpeg：依赖里的 `imageio-ffmpeg` 自带一份；如果系统 `PATH` 里已有 ffmpeg 或设置了 `GIFWEB_FFMPEG`，会优先使用它们。

首次使用某个抠图模型时会联网下载，之后缓存在本机：视频抠图的 SAM 2.1 Base+（约 320 MB）和 MatAnyone 2 在 `~/.cache/huggingface`；BiRefNet（约 220 MB）在 `~/.rembg/models`；ISNet 在 `~/.u2net`。

## 功能

- **输入**：mp4 / mov / mkv / avi / webm / gif 等视频，以及 png / jpg / webp 图片。
- **视频抠图（默认，需要 NVIDIA 显卡）**：SAM 2.1 负责锁定并追踪主体，MatAnyone 2 负责画出头发丝、运动模糊这类细边缘。两个模型都带帧间记忆，所以主体不会某一帧突然认错、缺腿缺手，边缘也不闪。SAM 2 的遮罩同时给 MatAnyone 的结果兜底：离主体很远的残留被清掉，主体内部的空洞被补上。
- **点选主体**：在上传页预览图上点一下要保留的主体，Shift+点击 或 右键 排除区域；预览立即按点选结果刷新第一帧。不点就由 BiRefNet 自动识别第一帧的主体。“保留主体”按钮选中的框也会作为提示交给 SAM 2。
- **抠图模型**：菜单里只有 4 个，选中后下方会显示一句白话说明：

  | 菜单名 | 实际模型 | 什么时候用 |
  | --- | --- | --- |
  | 视频抠图（推荐） | SAM 2.1 + MatAnyone 2 | 视频，尤其是人。需要 NVIDIA 显卡 |
  | 精细单帧抠图 | BiRefNet 轻量 | 单张图片、商品和物体照片 |
  | 快速单帧抠图 | ISNet 通用 | 没有显卡时；背景简单的画面 |
  | 动漫 / 插画 | ISNet 二次元 | 动漫、卡通、插画角色 |

  没有显卡或没装 PyTorch 时，“视频抠图”自动隐藏，默认改用精细单帧（显卡）或快速单帧（CPU）。旧预设里存的已删除模型（U2Net 系列、BiRefNet 通用）会自动换成默认模型。
- **不做去水印**：带水印的素材先用同目录下的 `video-watermark-cleaner`（SAM 2.1 定位 + ProPainter 修复）去掉，再拿来抠图。
- **裁剪 / 主体选择 / 羽化 / 扩张收缩 / 透明阈值**，上传页实时预览。
- **时序平滑**：只用于逐帧模型，减少逐帧抠图造成的边缘闪烁（视频抠图本身就是连贯的，不再做平滑）。
- **动画预览**：处理完在棋盘格（或深色 / 浅色背景）上循环播放成品，可暂停、拖动进度、逐帧查看；帧率和“倒序往返”改了立即生效。不对就回首页点一下主体重做，不再提供逐帧修补。
- **输出格式**：GIF（兼容性最好；背景透明，但每个像素只能全透明或不透明，边缘有锯齿）、**WebP**、**APNG**（背景透明，边缘保留 0–255 级透明度，发丝和羽毛过渡平滑）、PNG 序列 ZIP。
- **参数预设**：上传页顶部可保存、载入、删除常用参数组合（存于 `data/presets.json`）。
- **任务持久化**：任务状态写入 `data/jobs/`，服务重启后仍可继续预览和导出；中断的任务会标记为失败。

## 界面

界面按 Freddy 工具风格（Freddeazy 那一套：墨绿 + 暖纸白，一个大标题、一张主卡片、渐进披露）来做，令牌在 `static/css/tokens.css`，共用样式在 `static/css/base.css`。

- **上传页**：主卡片里只有拖放区、输出类型（GIF / WebP / APNG / PNG 序列）、“去除背景”与抠图模型、一个通栏“开始转换”按钮。其余参数（帧率、阈值、羽化、裁剪、预设等）都收在右上角“偏好设置”面板里。选好文件后下方出现**预览卡**（棋盘格显示透明，可点选主体、拖动裁剪框），再往下是**最近任务**列表（进度、取消、打开预览、下载、删除、清除已结束）。排队中或处理中的任务可在进度页或列表里点“取消”，后台在下一帧停下，删除已处理的帧并释放显存和内存。
- **预览页**：一张主卡片，上面是动画播放器（播放 / 暂停、进度条、背景切换，空格和左右方向键可用），下面是输出格式、FPS 和“生成最终文件”；透明阈值、颜色数、倒序帧、GIF 优化在“偏好设置”里。
- **状态页**：大标题 + 进度条 + 当前步骤，失败时给出简短原因（原始日志只写入 `logs/app.log`）。
- 浅色 / 深色跟随系统，顶栏 ◐ 按钮可手动切换并记住（也可用 `?theme=dark` 临时预览）；手机宽度下单栏显示，没有横向滚动。

### 界面语言（English / 简体中文）

- 顶栏的语言下拉框切换，默认英语。切换即时生效，不刷新页面：已选的文件、预览、点选的主体、正在跑的任务都保留。选择记在浏览器里（`localStorage` 的 `gifweb-lang`），三个页面共用。
- 前端文案在 `static/js/locales/en.js`、`zh-CN.js`，由 `static/js/i18n.js` 填进带 `data-i18n` / `data-i18n-title` / `data-i18n-aria` / `data-i18n-placeholder` / `data-i18n-alt` 的元素；动态文字在 JS 里用 `I18n.t('键', {参数})`，并在 `I18n.onLanguageChange` 里重新渲染。
- 后端的进度和错误（`gifweb/i18n.py`）在任务里存成“键 + 参数”，接口返回时按 `gifweb-lang` cookie 翻译，所以切换语言后进度条下面那行字也会跟着变。日志一律英文。
- 加一种语言：复制 `en.js` 翻译，在 `base.html` 里引入、在 `i18n.js` 的 `LANGUAGES` 里登记；后端在 `gifweb/i18n.py` 的 `MESSAGES` 里加同样的键。两份表的键必须一致（`en.js` 为准，缺的键回退英语并在控制台警告）。

## 配置（环境变量，均可选）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `GIFWEB_PORT` / `GIFWEB_HOST` | `5057` / `127.0.0.1` | 监听地址（默认只允许本机访问） |
| `GIFWEB_MAX_UPLOAD_MB` | `500` | 单个上传文件大小上限 |
| `GIFWEB_MAX_FRAMES` | `600` | 视频最多解出的帧数 |
| `GIFWEB_MAX_WIDTH` | `4096` | 输出宽度上限 |
| `GIFWEB_MAX_JOBS` | `2` | 同时处理的任务数 |
| `GIFWEB_JOB_TTL_HOURS` | `24` | 任务和输出文件的保留时间，过期自动清理 |
| `GIFWEB_FFMPEG` | 自动查找 | 指定 ffmpeg 可执行文件 |

| `GIFWEB_DEVICE` | `auto` | 抠图用的设备：`auto` / `cuda` / `cpu` |

### 默认参数是怎么定的

用两段 1080p 真实视频（人像口播、机器人实验室）实测后定的：

| 参数 | 默认 | 依据 |
|---|---|---|
| 抠图模型 | 显卡：视频抠图（SAM 2 + MatAnyone 2）；CPU：ISNet | 跳舞视频（62 帧）上 BiRefNet 逐帧抠会有多帧缺腿、缺手臂、腿部半透明，视频抠图没有这些问题；逐帧模型里 BiRefNet 明显好于 ISNet，但 CPU 上 BiRefNet 每帧 4–6 秒，ISNet 0.5 秒 |
| 输出宽度 | 留空（原始宽度） | 保持原画质；想要更小的文件可填 480 等，480 宽 3 秒 GIF 约 0.9 MB，WebP 约 0.4 MB。只缩小不放大 |
| 时序平滑 | 0.5 | 明显减少边缘闪烁，只作用于静止区域 |
| WebP | 有损 q90，透明通道无损 | 看不出差别，体积约为无损的 1/4 |

在 RTX 5070 Ti 笔记本（12 GB）上，480 宽、62 帧的视频抠图约 20 秒（模型已加载时），显存峰值不到 2 GB；首次加载两个模型约 1 分钟。BiRefNet 逐帧抠图 36 帧约 11–15 秒。所有显卡推理共用一把锁排队进行：两路同时跑会撑满显存，反而慢 16 倍。每次 BiRefNet 推理后会收回 onnxruntime 的显存池（否则会一直占着约 6 GB，下一个视频任务溢出到内存、慢约 6 倍），每个任务结束后再清一次 PyTorch 缓存；空闲时常驻约 1 GB（已加载的模型）。超过 1920×1080 的画面在视频抠图的边缘细化（MatAnyone 2）这一步缩小处理、再放大回原尺寸，7360 宽的照片峰值约 3.9 GB。

## 目录结构

```
app.py                 入口（waitress 启动，缺省回退 Flask 内置服务器）
gifweb/
  __init__.py          应用工厂 create_app()
  config.py            配置、模型/输出格式清单、ffmpeg 定位
  options.py           表单参数解析与校验（JobOptions）
  store.py             任务注册表 + JSON 持久化
  presets.py           参数预设
  maintenance.py       过期任务与临时文件清理
  i18n.py              后端提示的英文 / 中文文案（按 gifweb-lang cookie 翻译）
  routes/              pages（页面/预览/下载）、frames（预览帧列表与合成）、presets、jobs（最近任务）
  services/
    imaging.py         抠图后处理、裁剪、时序平滑、主体连通区域（纯图像函数）
    media.py           ffmpeg 抽帧
    background.py      rembg 模型会话（最多缓存两个模型）和全局显卡锁
    video_matting.py   视频抠图：SAM 2 追踪主体 + MatAnyone 2 细化边缘
    device.py          检测显卡是否真能用，决定设备和默认模型
    outputs.py         GIF / WebP / APNG / ZIP 写出
    frame_ops.py       合成最终文件
    pipeline.py        后台任务主流程
templates/ static/     页面模板、CSS、JS
third_party/matanyone2 MatAnyone 2 源码（上游安装包打包有缺陷，直接随项目附带；NTU S-Lab License 1.0，仅限非商业使用）
tests/                 pytest 测试
```

## 开发与测试

```bash
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q
```

测试不下载模型，涵盖图像函数、视频抠图的遮罩兜底、点选坐标换算、输出格式、参数解析、预设、任务持久化、清理、路径穿越防护，以及用 GIF 当输入的完整“上传 → 预览 → 合成 → 下载”流程。

## 安全说明

- 服务默认只监听 `127.0.0.1`，不要直接暴露到公网（没有登录机制）。
- 抠图模型名走白名单，下载文件名限制在任务自己的输出目录内，上传扩展名走白名单。

## 许可

本项目自己的代码使用 [MIT](LICENSE)。随项目附带的 `third_party/matanyone2`（MatAnyone 2）使用 NTU S-Lab License 1.0，仅限非商业使用，见 `third_party/matanyone2/LICENSE.txt`；SAM 2.1（Apache-2.0）、BiRefNet、ISNet 等模型各有许可。商用前请逐一确认。
