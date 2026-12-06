# 照片 2.39:1：前置调研与首轮开发

需求与进度：[Issue #2](https://github.com/MadebyNight/A6400-Extra-Menu/issues/2)。

## 目标与当前状态

照片取景对应居中的 2.39:1 JPEG 实际裁切直出；RAW+JPEG 中的 RAW 保留完整原始采样。纯 RAW 只辅助构图。视频 2.35:1 黑幕属于另一项需求，不在本功能内。

架构沿用 Mod Loader v2、SMOD v2、Sony 原有照片裁切与 JPEG 编码，不采用后台 JPEG 解码重存。工具沿用现有 Docker Linux 环境、Zig 0.13.0、Unicorn 2.1.4 与 pyelftools。研究不要求升级镜像或安装新依赖。

**目前实现裁切几何、JPEG/YC 私有参数构建，以及只读固件探测/原厂函数回放。没有照片模块开关，没有可安装的 SMOD，也没有执行相机 JPEG 编码、预览或真机拍摄验证。**

## 固定输入

- 几何核心初次提交：`a0ff8f31ff4bc71cc56a960516a5e091fa62aa3e`，其源码基点为 `ffa3baef61a627cfab119dd00eb1576987ac59d5`。JPEG/YC 适配为后续工作区增量；此前 Docker 环境改动不属于本功能的新改动。
- Fork 的 main：`60d53a533dbe17587f439c193ce195c56676940b`。不能把 Fork 的 Commit 当作本地构建 Commit。
- 研究文献：`ivica00/bionz-x-research@1c9711cc38467e21f31cf5de88f871f71d47e852`。仅作为阅读来源，不替换环境锁文件中的 bionz 基点。
- 固件：已解包的 ILCE-6400 FW 2.00 / 8.2.5.7。工具校验四个文件的完整 SHA-256；具体身份列于 `integration/tools/photo_scope_239_probe.py`。
- `av-cam.bin`：16,674,456 字节，SHA-256 `90d515cfec8b936f1ba9a69dcac462816b880297752a652474d67c4bba39125e`，ORIL VA 基址 `0x635c6000`。
- 原厂文件保留在忽略的本地输入/既有 Docker 缓存，不提交、不上传 Issue。

## 已核对的原厂链

| 位置 | 已确认行为 | 不能据此宣称的能力 |
| --- | --- | --- |
| `av-cam:0x638df484` | 初始化五组、每组三列的照片尺寸参数 | 可以任意添加尺寸枚举 |
| `av-cam:0x638df3e0` | 从 `0x6453f5b4` 选择运行时照片尺寸 | 请求一定只属于 JPEG |
| `av-cam:0x638df704` | 写六个 u16 的源尺寸、目标尺寸、偏移描述符；支持居中及源 stride 64 对齐 | 描述符返回成功就代表 JPEG 能编码 |
| `av-cam:0x638dfbb4` | 按参考比例计算高度与偏移，包含八像素取整 | 最终 JPEG 必须八像素对齐 |
| `libmprctrl.so:+0x23884` | `UtilStillSize::GetContentAspect` 按有限比例/尺寸分类 | 返回 -1 就表示整个相机拒绝该尺寸 |
| `libmprctrl.so:+0x129fc` | `CreateStillSizeList` 调用分类函数并转换比例 | 该调用就是 JPEG 编码接入点 |
| `libmpr.so:+0x8a45e0` | `MprIf::SetStillSize` 经 `+0x542b48` 转发 | 这是直接接收任意宽高的接口 |
| `av-cam:0x638c9688` | JPEG 专用参数构建；MainYC、另一编码调用点共用 | 任意尺寸可以在真实编码器被接受 |

`SetStillSize` 后续在 `+0x542b48` 经对象 vtable `+0xa0` 间接派发，具体实例与后续消费者仍需解析。`SetRecAspect` 的 `FeaCore` 路径有有限枚举检查，不能直接塞入 `239/100` 当作新比例。

原厂预设尺寸：

| 尺寸 | 3:2 | 16:9 |
| --- | --- | --- |
| L | 6000×4000 | 6000×3376 |
| M | 4240×2832 | 4240×2400 |
| S | 3008×2000 | 3008×1688 |

### RAW 隔离是当前主要接入边界

当前原厂输入中的以下调用已经核对：

- `0x638d4c4a → 0x638df704`
- `0x638d6c0a → 0x638dfbb4`
- `0x638d6e8c → 0x638dfbb4`

这些属于上游已定位的 RAW 开发路径。因此不全局改写共享函数或比例表，不以 RAW 原始画幅可能变化为代价先做出 JPEG 裁切。

### 有界 Unicorn 结果

- 原厂裁切描述符：L/M/S 三个候选、四种原厂模式，共 12 例；检查原始指令的返回、栈、保存寄存器、输出及相邻字节，源输入只读。
- 原厂比例分类：7 例。`6000×4000 → 2`、`1920×1080 → 1`；`6000×2512`、`4240×1776`、`3008×1256` 均为 `0xffffffff`。
- `6000×3376` 与 `4000×4000` 在这个独立分类函数也返回 `0xffffffff`。必须继续追踪外层尺寸映射，不能把返回值扩大解释为整条链路结论。
- 分类回放仅替代经 ARM PLT 指令和 ELF 重定位核对的 `__aeabi_uidiv` / `__aeabi_uidivmod`。没有替代 JPEG 编码、I/O 或相机状态来制造成功。
- JPEG 参数窗口：从 `0x638c9716` 执行到 `0x638c9786`，四组输入均将输入记录的 `+0x18/+0x1a`、`+0x1c/+0x1e` 尺寸对分别复制到请求 `SP+0x4c/+0x4e`、`SP+0x50/+0x52`。完整执行这个窗口内的原厂指令，没有调用外部服务。后续由原厂诊断标签确认它们分别为 JPEG 图像尺寸和主图尺寸，并非源尺寸和裁切目标尺寸。

`Stage_EncodeJpeg.cpp` 字符串的 PIC 引用位于 `0x638c98a4`、`0x638c98b6`，MainYC 错误字符串引用位于 `0x638c9950`。主阶段入口为 `0x638c981c`，经 `0x638c9948` 调用参数构建；另一调用点为 `0x638c9a82`。这比全局比例表更接近 JPEG 专用链，下一步应追踪其输入 YC 缓冲区、尺寸语义和元数据消费者，不直接写入参数作为成品。

参数经 `0x638c95b4` 以消息 `0x560013`、84 字节请求块送入原厂异步派发链。已核对消息常量和原厂传递长度；尚未把此消息完整追到硬件编码描述符。QEMU 中软件实现的 JPEG 编码不构成相机硬件支持任意尺寸或裁切的证明。

### JPEG 尺寸与 YC 裁切不是同一结构

`av-cam:0x636a3768` 为编码请求诊断函数。探测工具解析原始 PIC 字符串引用和 `ldrh` 指令，逐项核对以下名称与字段，而非仅搜索字符串：

| 原厂标签 | JPEG 参数输入偏移 | SDF payload 偏移 |
| --- | --- | --- |
| `jpegImageSizeX/Y` | `+0x18/+0x1a` | `+0x28/+0x2a` |
| `primaryImageSizeX/Y` | `+0x1c/+0x1e` | `+0x2c/+0x2e` |

主阶段在 `0x638c98ea` 调用 `0x638e67a4`，随后经 `0x638e6816 → 0x638e66ec`、`0x638e6792 → 0x638e645c` 构建 YC 注册参数。`0x638e66ec` 接受的六个 u16 描述符，通过原厂参数搬运形成以下属性：

| 描述符 | 注册属性（由 `0x6364d3a8` 起的原厂日志字段读取核对） |
| --- | --- |
| `+0x00/+0x02` | `canvasSizeX/Y`，属性 `+0x18/+0x1a` |
| `+0x04/+0x06` | `recordSizeX/Y`、`validSizeX/Y`、默认 `targetSizeX/Y` |
| `+0x08/+0x0a` | `validOffsetX/Y`，属性 `+0x1c/+0x1e` |
| 可选目标参数为空 | `targetOffsetX/Y = 0`，目标尺寸采用描述符有效尺寸 |

上述两个有界窗口均执行原厂指令；桥接中的小型内存复制也执行原厂 ARM 实现 `0x63ab8098`，不替代该调用。窗口在注册/异步服务前停止，不假设注册或编码成功。回放五个原厂格式分支 `0/1/2/3/5` 只核对分支映射，**不代表五种格式均已在 JPEG 硬件上验证**。

结论：仅修改 JPEG 高度不能证明居中裁切；必须同时控制 JPEG 专用 YC 有效区域。现已核对几何字段的传递关系，但 YC 所有权/生命周期、后续真实编码语义和元数据仍未完成验证。

## 已实现的几何核心

文件：`v5-tab7/mods/photo_scope_239_geometry.h`、`v5-tab7/mods/photo_scope_239_geometry.c`。

`photo_scope_239_crop` 接收有效源图像尺寸以及宽、高、X、Y 的对齐步长，输出居中裁切矩形：

1. 仅接受正 u16 范围的源尺寸；对齐步长必须为可表示的 2 的幂。
2. 优先保留最大可用宽度；源图像过宽时才裁左右，以避免越出源边界。
3. 在目标高度相邻的合法对齐值中，选择与 `239:100` 实际比例误差最小者，不拉伸。
4. 偏移取最接近中心的合法对齐值；无法完全居中时，左右/上下差异由偏移步长决定。
5. 无法表达合法矩形时返回失败并将输出清零，不残留上次矩形。

**对齐参数由将来被证实的调用链提供，函数没有预设 JPEG 或 ISP 的真实对齐要求。**

例如在假设的高度步长 8 下：`6000×4000 → (x=0,y=744,w=6000,h=2512)`；实际比例为 `2.388535…:1`。步长 1 时得到 `6000×2510`。这些只是几何候选，不是承诺相机支持的输出规格。

实现不访问文件、相机或硬件寄存器。ARM 交叉构建使用 Cortex-A5 / VFPv3-D16、不依赖 NEON，检查未定义符号与重定位，并通过 Unicorn 和主机实现逐项对照。

## JPEG/YC 私有参数适配

文件：`v5-tab7/mods/photo_scope_239_jpeg.h`、`v5-tab7/mods/photo_scope_239_jpeg.c`。

`photo_scope_239_prepare_jpeg` 接收 12 字节的小端 YC 描述符、36 字节的原厂编码参数输入及显式对齐参数，输出 `PhotoScope239JpegPlan`。它是纯参数构建函数，不注册 SDS、不计算像素地址、不访问 ISP、不选择硬件格式、不挂 Hook。

- 输入中的 JPEG、主图尺寸必须都等于原始 YC 有效尺寸；缩放/不同主图尺寸组合目前不适配，返回 `0`。
- 源画布尺寸、原始句柄、数据偏移、流长度及编码标志原样保留；只在输出副本中修改 YC 有效尺寸/偏移和两组 JPEG 尺寸。
- 在有效区域内部居中裁切，保留原有有效区域偏移。`plan.crop` 相对输入有效区域；`plan.yc_descriptor` 偏移相对源画布。已有边距不能被误当作有效照片。
- 源画布越界、尺寸不一致、对齐无效或绝对偏移不满足对齐时返回 `0`，不部分写入输出。
- 输出与任一输入重叠时拒绝，防止把 RAW/其他路径可能共享的描述符原地覆盖；失败后原有 `plan` 保持不变，调用方必须检查返回值，不能继续使用旧计划。
- 不假设像素 stride 等于有效宽度，不压缩缓冲区，也不把源画布高度改成 JPEG 高度。

测试将实际适配输出送回同一固件的 JPEG 搬运和 YC 几何窗口，核对三组尺寸一致、源画布不变、偏移居中、默认目标无缩放。该结果只证明参数契约一致，**不证明真实拍摄中的 RAW 隔离、JPEG 像素裁切或 LUT 共存已完成**。

## 复现

在已有 `a6400-analysis:ubuntu24.04` 镜像中，以只读方式挂载工作区和已有固件缓存。以下 PowerShell 从仓库根目录执行，不构建镜像、不注入相机，临时编译文件置于退出即回收的 `/tmp`：

```powershell
docker run --rm --read-only --network none `
  --tmpfs /tmp:rw,exec,mode=1777 `
  --entrypoint /usr/sbin/runuser `
  --mount "type=bind,source=$($PWD.Path),target=/work,readonly" `
  --mount type=volume,source=a6400-dev_dev-cache,target=/cache,readonly `
  -e ZIG_GLOBAL_CACHE_DIR=/tmp/zig-global `
  -e ZIG_LOCAL_CACHE_DIR=/tmp/zig-local `
  -e XDG_CACHE_HOME=/tmp `
  -e A6400_SCOPE_FIRMWARE_ROOT=/cache/firmware/a6400-v200/firmware.tar_unpacked `
  -w /work a6400-analysis:ubuntu24.04 `
  -u ubuntu -- /opt/venv/bin/python3 -m unittest -v test_photo_scope_239
```

已有容器内可直接运行：

```sh
python3 integration/tools/photo_scope_239_probe.py \
  --firmware-root /cache/firmware/a6400-v200/firmware.tar_unpacked --replay
```

探测工具只向标准输出打印报告，不修改输入。没有固件输入时，几何测试仍可运行，原厂回放明确跳过；没有 C 编译器或 ARM 工具时也明确跳过相应测试，不报告为已验证。

### 首轮验证记录

- 新增 7 项测试通过，其中有 1,595 组与独立有理数模型的几何对照。
- Cortex-A5 / 禁用 NEON 的 Zig 交叉构建通过；ARM ELF 无未定义符号，7 组 Unicorn 调用与主机结果一致，保存寄存器和栈不变。
- 原厂固件回放包含 12 个裁切描述符用例、4 个 JPEG 参数搬运窗口及 7 个比例分类用例，共 23 个有界用例。
- 与现有 Tab 7、设置门控相关的 14 项测试通过。
- 用工程已有的 `ubuntu` 非 root 用户运行全量：261 项，256 通过，5 项因缺少历史归档跳过。
- 首次以 root 运行全量时，旧的只读目录假挂载测试失败；按工程原有非 root 测试入口复验该测试及全量均通过，未修改或跳过该测试。
- 测试仅复用现有镜像，临时 ELF、对象、动态库与缓存都在容器 `/tmp` 中，容器使用 `--rm`；未创建新镜像，未删除已有镜像或既有工程缓存。

### JPEG/YC 增量验证

- 当前相关 12 项测试通过：增加私有参数构建、边距/步幅保留、缩放与无效输入拒绝、输入/输出重叠和非对齐字节输入，以及适配输出与原厂几何窗口的交叉验证。
- ARM 交叉构建包含几何与 JPEG 适配两个源文件，无未定义符号/未处理重定位；新增 8 组适配调用与主机逐字节一致，检查栈、保存寄存器、输入和输出前后相邻字节。
- 默认原厂回放增加 20 个 YC 几何用例（4 组描述符 × 5 个格式分支），合计 43 个有界用例；另外用适配函数生成的四组输入交叉核对 4 个 JPEG 窗口与 20 个 YC 几何窗口。
- 两个 YC 窗口不调用外部服务，不替代原厂内存复制；分类回放仍仅替代已核实的两项整数除法依赖。`jpeg_encoding_executed=false`、`deployable=false`、`camera_accessed=false` 不变。
- 相关测试连同 Tab 7/设置门控共 19 项通过；非 root 全量 266 项，261 通过、5 项缺历史归档跳过。语法抽查与 `git diff --check` 通过。
- 本轮继续复用既有 Docker 镜像；容器均使用 `--rm`，临时编译产物和测试缓存在 `/tmp` 的 tmpfs 中随容器退出回收，没有新增镜像或写入工作区构建产物。

## 下一段开发计划

| 任务 | 输入与最小动作 | 完成条件 |
| --- | --- | --- |
| JPEG 请求隔离 | 已有私有参数构建与 MainYC 调用证据；继续核对注册所得 YC 句柄、异步所有权及原厂共享状态 | 明确独立句柄生命周期，不能只因输入副本未改就宣称真机 RAW 已隔离 |
| 编码与元数据 | 已确认 JPEG/主图尺寸标签和 YC 有效区域；继续追踪真实像素格式/stride、EXIF、缩略图消费者 | 裁切/编码对齐有原始指令依据，文件与缩略图尺寸一致 |
| 照片取景 | 在实际照片图像矩形上实现 2.39:1 显示，追踪 LCD/EVF 和对焦坐标 | 取景范围与 JPEG 保留范围一致，不进入视频或菜单 |
| SMOD 接入 | 证实上述链后，新增 `photo_scope_239.c` 以及对应打包项，复用现有配置与卸载机制 | 关闭恢复原厂状态，RAW 路径不受扩展裁切影响 |
| 文件对照 | 获得单独真机测试授权后采集 JPEG/RAW+JPEG | 解码尺寸、画幅、缩略图、LUT 和 RAW 完整性实测通过 |

暂不把未打通的环节填写成已完成，不创建可自动开启的占位模块，不改造录像、传感器时序或后处理编码器。

## 上游证据

以下路径均相对于固定的 `bionz-x-research@1c9711cc38467e21f31cf5de88f871f71d47e852`：

- `docs/evidence/1814-avcam-still-crop-descriptors.md`
- `docs/evidence/0602-av-cam-stage-encode-jpeg-main-yc.md`
- `docs/evidence/1790-avcam-main-yc-jpeg-request.md`
- `docs/evidence/1817-avcam-dual-cell-crop-and-aspect-height.md`
- `docs/evidence/2594-avcam-still-image-size-parameter-requests-and-three-consumers.md`
- `docs/evidence/2597-avcam-five-still-crop-descriptors-and-eight-margin-fields.md`
- `docs/evidence/2602-avcam-packaged-still-image-size-pairs-and-lookup-records.md`

这里只引用技术事实，新增几何及检查工具独立实现。主工程的非商业许可与既有第三方声明不变。
