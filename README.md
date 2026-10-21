# Video GIF Web V2

把视频、GIF 或图片做成**透明背景**的 GIF / WebP / APNG / PNG 序列。本地网页工具，支持逐帧抠图、去水印、裁剪、逐帧检查与手动修补。

## 快速开始（Windows）

| 操作 | 方法 |
| --- | --- |
| 启动 | 双击 `start-server.bat`，服务在后台隐藏运行，就绪后自动打开 <http://127.0.0.1:5057/> |
| 停止 | 双击 `stop-server.bat`（只结束本项目记录并校验过的进程） |
| 日志 | `logs/app.log`（应用日志）、`.local-server/`（启动器状态与标准输出） |

重复双击启动会复用已在运行的服务；端口被其他程序占用时会提示原因，不会误杀进程。

首次使用需要创建虚拟环境（Python 3.10+，已用 3.12 验证）：

```bash
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

不需要单独安装 ffmpeg：依赖里的 `imageio-ffmpeg` 自带一份；如果系统 `PATH` 里已有 ffmpeg 或设置了 `GIFWEB_FFMPEG`，会优先使用它们。

首次选择某个抠图模型时会联网下载（BiRefNet 轻量版约 200 MB），之后缓存在 `~/.u2net`。

## 功能

- **输入**：mp4 / mov / mkv / avi / webm / gif 等视频，以及 png / jpg / webp 图片。
- **抠图模型**：BiRefNet（轻量 / 通用 / 人像）、BRIA RMBG、ISNet、U2Net 系列，默认 BiRefNet 轻量版，发丝和半透明边缘比旧版 U2Net 更好。
- **去水印**：自动识别或手动框选，OpenCV 修补；逐帧检查页还能对单帧或全部帧再次框选修补。
- **裁剪 / 主体选择 / 羽化 / 扩张收缩 / 透明阈值**，上传页实时预览。
- **时序平滑**：减少逐帧抠图造成的边缘闪烁，只平滑静止区域，不会让运动边缘拖影。上传时可设强度，检查页也能对全部保留帧再平滑一次。
- **逐帧检查**：删除、恢复、确认、单帧重新抠图、橡皮擦手动修补，随后合成。
- **输出格式**：GIF（兼容性最好，只有 1 位透明）、**WebP**、**APNG**（均支持半透明边缘）、PNG 序列 ZIP。
- **参数预设**：上传页顶部可保存、载入、删除常用参数组合（存于 `data/presets.json`）。
- **任务持久化**：任务状态写入 `data/jobs/`，服务重启后仍可继续检查和导出；中断的任务会标记为失败。

## 界面

界面按 Freddy 工具风格（Freddeazy 那一套：墨绿 + 暖纸白，一个大标题、一张主卡片、渐进披露）来做，令牌在 `static/css/tokens.css`，共用样式在 `static/css/base.css`。

- **上传页**：主卡片里只有拖放区、输出类型（GIF / WebP / APNG / PNG 序列）、“去除背景”与抠图模型、一个通栏“开始转换”按钮。其余参数（帧率、阈值、羽化、裁剪、去水印、预设等）都收在右上角“偏好设置”面板里。选好文件后下方出现**预览卡**（棋盘格显示透明，可拖动裁剪框、点选主体、识别 / 框选水印），再往下是**最近任务**列表（进度、继续检查、下载、删除、清除已结束）。
- **检查页**：顶部合成卡（输出格式、FPS、“生成最终文件”），下面是帧列表，已删除 / 已确认状态会显示并保持；重新抠图、时序平滑等批量操作和合成的次要参数在“偏好设置”面板里。
- **状态页**：大标题 + 进度条 + 当前步骤，失败时给出简短的中文原因（原始日志只写入 `logs/app.log`）。
- 浅色 / 深色跟随系统，顶栏 ◐ 按钮可手动切换并记住（也可用 `?theme=dark` 临时预览）；手机宽度下单栏显示，没有横向滚动。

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

要启用 GPU 抠图，可将 `onnxruntime` 换成 `onnxruntime-gpu`（需要匹配的 CUDA 环境，新显卡请先确认兼容性）。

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
  routes/              pages（页面/预览/下载）、frames（逐帧 API）、presets、jobs（最近任务）
  services/
    imaging.py         抠图后处理、蒙版、去水印、裁剪、时序平滑（纯图像函数）
    media.py           ffmpeg 抽帧
    background.py      rembg 模型会话（每个模型只加载一次）
    outputs.py         GIF / WebP / APNG / ZIP 写出
    frame_ops.py       逐帧重处理、蒙版、修补、合成
    pipeline.py        后台任务主流程
templates/ static/     页面模板、CSS、JS
tests/                 pytest 测试
```

## 开发与测试

```bash
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q
```

测试不下载模型，涵盖图像函数、输出格式、参数解析、预设、任务持久化、清理、路径穿越防护，以及用 GIF 当输入的完整“上传 → 检查 → 合成 → 下载”流程。

## 安全说明

- 服务默认只监听 `127.0.0.1`，不要直接暴露到公网（没有登录机制）。
- 抠图模型名走白名单，下载文件名限制在任务自己的输出目录内，上传扩展名走白名单。
