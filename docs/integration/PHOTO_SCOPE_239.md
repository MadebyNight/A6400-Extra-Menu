# 照片 2.39:1：离线原型与验证进度

需求与进度：[Issue #2](https://github.com/MadebyNight/A6400-Extra-Menu/issues/2)。

## 目标与当前状态

照片取景对应居中的 2.39:1 JPEG 实际裁切直出；RAW+JPEG 中的 RAW 保留完整原始采样。纯 RAW 只辅助构图。视频 2.35:1 黑幕属于另一项需求，不在本功能内。

架构沿用 Mod Loader v2、SMOD v2、Sony 原有照片裁切与 JPEG 编码，不采用后台 JPEG 解码重存。工具沿用现有 Docker Linux 环境、Zig 0.13.0、Unicorn 2.1.4 与 pyelftools。研究不要求升级镜像或安装新依赖。

**目前已在固定 QEMU 中取得单 JPEG 与 RAW+JPEG 的完整文件通过记录：主图/EXIF 为 `6000×2512`，JPEG 私有预览为 `688×288`；RAW 保留 `6048×4024` 尺寸及 `1616×1080` 全幅预览。已修复预览物理页面别名、原厂写入地址契约和重复封装处理。该结果仅为离线仿真文件验收，没有照片模块开关、可安装的 SMOD、LCD/EVF 构图显示或真机拍摄验证。**

2026-12-08 已恢复开发，查清用户态映射容量、32 KiB 写入补齐和预览 YC 格式三个契约。保留原厂 `(3,3)` 格式后，私有预览约 `15 KB`，合成图像与主图一致；新增自动图像对照，不能以“可解码”代替画面校验。原厂 `0x2fa` 独立资源的单 JPEG 与 RAW+JPEG 文件链、合成图像对照、句柄关闭释放均通过，已提交为 `dd7442a`。随后实际执行用户态 DMM 三个入口，两种拍摄模式均完成申请、关闭与释放返回信息；当前相关 46 项测试全部通过，全量 300 项中 295 通过、5 项因历史归档缺失跳过。用户态验证目前是编码后的独立探针，尚未承接编码工作区；仍未完成 SMOD 接入、真机像素视野与 LUT 验证。

## 固定输入

- 几何核心提交：`a0ff8f31ff4bc71cc56a960516a5e091fa62aa3e`；首批 JPEG/YC 适配提交：`e180b28`；完整文件封装与 RAW 隔离提交：`4b441a4`；预览格式与独立内存验证提交：`dd7442a`；源码基点为 `ffa3baef61a627cfab119dd00eb1576987ac59d5`。后续实验基于以上提交增量开发；Docker 环境改动单独维护。
- Fork 的 main：`60d53a533dbe17587f439c193ce195c56676940b`。不能把 Fork 的 Commit 当作本地构建 Commit。
- 研究文献：`ivica00/bionz-x-research@1c9711cc38467e21f31cf5de88f871f71d47e852`。仅作为阅读来源，不替换环境锁文件中的 bionz 基点。
- 固件：已解包的 ILCE-6400 FW 2.00 / 8.2.5.7。工具校验五个文件的完整 SHA-256，包括新增的 `libmpr.so`；具体身份列于 `integration/tools/photo_scope_239_probe.py`。
- `av-cam.bin`：16,674,456 字节，SHA-256 `90d515cfec8b936f1ba9a69dcac462816b880297752a652474d67c4bba39125e`，ORIL VA 基址 `0x635c6000`。
- 原厂文件保留在忽略的本地输入/既有 Docker 缓存，不提交、不上传 Issue。
- 当前源码、报告均使用 `H:\workspace\A6400-Extra-Menu`，不使用 C 盘工程副本。分析镜像为既有 `a6400-analysis:ubuntu24.04`，ID `sha256:33ee0620705cdbf7a985bd97d117df832ca37e63ca992faf44a8d60adc1c4086`；仿真上游固定 `d0c8dd149ac19056814c11117a5ceca3329d9c11`，QEMU 11.1.3、Unicorn 2.1.4、Zig 0.13.0。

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

### 24 字节 YC 属性适配

`photo_scope_239_prepare_yc_geometry` 接收十二个小端 u16 字段：`recordW/H, canvasW/H, validX/Y/W/H, targetX/Y/W/H`，生成独立的 40 字节计划。只支持 record、valid、target 尺寸一致且 target 偏移为零的无缩放输入；源 canvas、既有边距不变，只修改副本的有效矩形及对应输出尺寸。越界、缩放、无效对齐或输入/输出重叠均返回失败，不部分写入。

这用于 QEMU 已实际走到的 `ApiCcnrEncode` 私有对象，不能用 MainYC 的参数布局套用所有普通拍摄路径，也不能全局修改 RAW 共用尺寸表。

## QEMU 整机实验增量

工具：`integration/tools/photo_scope_239_qemu.py`。仅支持 Linux 离线仿真，没有相机传输入口。每次使用新报告目录，固件/源码/缓存只读，虚拟 SD 与临时编译放入 tmpfs，报告写到 H 盘。运行结果明确保留 `deployable=false`、`camera_accessed=false`、`sensor_pixels=false`。

### 主图与 EXIF 接入

- 普通拍摄命中 `ApiCcnrEncode`：`0x636b9f30` 的 request 经 `+0x10` 指向 primary 记录；记录的 `+0x10/+0x14` 是主图 u32 宽高。`0x636ba2d0` 的私有对象 `+0x90` 为 24 字节 YC 几何。
- 只对当前 JPEG 请求生成私有裁切参数，不改 RAW 全局尺寸。L 候选保留源画布，裁切为 `(0,744,6000,2512)`。
- `libmpr.so:+0x539e88` 为 `FeaCore::MakeWriteStillImage`。StillInfo 的 JPEG JpgInfo 从 `+8` 开始，RAW 信息从 `+0xc10` 开始；两者 EXIF source 不同。JPEG source 的 `+0x5c/+0x60` 为主图尺寸，`+0x64/+0x68` 为 screennail 尺寸。
- 单 JPEG 模式中的 RAW source 可以为空，不能读取空指针，也不能把“没有 RAW”误判为 JPEG/RAW 共用元数据。

### 预览为何必须单独处理

- 原厂预览源是压缩格式。驱动 `0x639f7854` 要求该格式的 offset 为零、canvas=valid=target。仅设置 `validY=200, validH=680, canvasH=1080` 会被原厂拒绝；工具没有替换错误返回或跳过检查。
- 新增五组有界回放验证这个分支：三组完整几何接受，两组带边距/偏移的压缩输入到达原厂拒绝分支。原有 43 个用例保留。
- RAW+JPEG 共用上游预览生产者，不能直接修改该生产者，否则 RAW 的全幅预览也会改变。当前实验保留共享源，使用原厂 resize/encoder 生成另一份 JPEG 私有预览，再交给原厂 writer 封装。
- 首批预览实验采用 `640×272`，只用于核对独立编码及文件契约。当前候选改为 `688×288`，宽高均为 16 的倍数，与 `6000×2512` 主图的比例相对误差约 `0.0148%`；报告 61、62 已验证其编码与封装。真实传感器视野一致性仍未验证。

### 预览封装的新证据

- 编码返回的长度不包含前面的 `0xa4`（164）字节原厂预留区。一次 H 盘实验返回 3997 字节，完整缓冲区为 4161 字节；原厂生成的 DQT/DHT/SOF/SOS 位于预留区之后。不能把返回值直接作为完整缓冲区长度，否则截掉末尾数据与 EOI。
- `libmpr.so:+0x47d4a4` 从 JpgInfo `+0xb0/+0xb4` 读取 screennail buffer，并在 `+0x47d51e/+0x47d520` 分别减去/跳过 `0xa4`。`+0x44ad58` 后续填充原厂头部；必须保留这个原厂输入契约，不将压缩流误当作独立 JPEG。
- H 盘报告 `photo-scope-239-crop-20261206-44` 完整导出编码缓冲区，EOI 在第 4161 字节。离线临时补 SOI 后可解码 `640×272`，这只是定位编码流边界的诊断，**不是最终封装成功，更没有用该补字节结果代替实际文件验收**。
- 当前工具按 `返回长度 + 原厂预留长度` 取数据，保持预留区交由原厂 writer 填充。早期只检查 JPEG/RAW buffer 的虚拟地址不重叠；后续报告 52、53 证实该检查不足，已改为独立分配并检查物理页面，详见下一节。最终仍须完整解码输出 MPO/JPEG，并与 RAW 预览对照。
- 仍有 QEMU 输入/菜单时序不稳定：部分运行未触发编码、菜单未返回取景或串口被内核日志交错。失败报告原样保留，不无限自动重试，不作为功能通过记录。工具增加虚拟时间等待、按键释放和步骤截图，继续定位。
- 报告 `photo-scope-239-crop-20261206-50` 已再次进入 RAW+JPEG 编码链，独立预览长度/预留区检查通过；在核对 RAW 预览 buffer 时，GDB 对 `0x25338000` 的大块读取失败，未执行私有预览写入。工具随后改为最多 4096 字节读取、1024 字节写入并补单测，但不能据此断定真机内存或整条链路正常。
- 报告 `photo-scope-239-crop-20261206-51` 的步骤截图显示 RAW+JPEG 选择正确，但拍摄后未命中编码观察点，也没有生成 JPEG/ARW，结果为 error。它未验证前述 GDB 适配后的完整封装。

**实验中第二次编码的缓冲空间来自仿真夹具，尚未确认真机上的分配/所有权和并发行为，不可直接移植这些借用地址到 SMOD。QEMU 的合成条纹不证明真实传感器视野、ISP 画质、RAW 样本完整性或 LUT 共存。**

### 共享物理页面与封装接入位置

- 报告 52 已越过大块读取错误，但在替换 JPEG 预览后发现 RAW 预览字节变化，结果为 error。
- 报告 53 在写入前定位到物理页面别名：JPEG VA `0x24b8c000` 与 RAW VA `0x24be7000` 同时映射到 PA `0x16e0f000`。虚拟地址分离不代表预览数据独立；工具在写入前拒绝这类输入，不跳过 RAW 字节检查。
- 新增仿真专用分配：校验原厂 `/lib/libc-2.11.2.so` 的 984,276 字节与 SHA-256 `bceb5cfb7769b54bf9c9d178b8a5f4579531c0f60e673cbcae872a8c7a3508fb`，核对 ELF 的 ARM `mmap` 符号 `+0x9de70` 及运行时指令。通过原厂函数实际执行匿名私有映射，并恢复调用者寄存器、栈参数和 Thumb 状态；没有替代分配返回值。映射只存活到仿真进程退出，不代表真机 SMOD 的资源释放与并发所有权已完成。
- 报告 54 通过独立分配与 RAW 预览字节不变检查，并生成可解码的 JPEG/MPO 和 ARW。主图及 EXIF 为 `6000×2512`，RAW 为 `6048×4024`、其预览为 `1616×1080`；但 JPEG 第二帧仍为 `1616×1080`，没有采用实验中的 `640×272` 私有预览，最终验收仍为 error。
- 因此将预览替换移到原厂 `libmpr.so:+0x4863a6` 的 JPEG 头部构建调用前，核对 `r1 = StillInfo+8`、`r3 = StillInfo+0xb8`，直接检查封装器实际接收的参数。报告 55 再次在编码前停住、没有生成照片，不能据此评价新的封装接入位置。
- 报告 56 已命中新的封装接入点并通过首次独立预览替换；原厂随后再次从另一份 `StillInfo` 构建 JPEG，第二份 EXIF source 已是 `6000×2512` 主图与 `640×272` 预览，而预览描述符仍引用旧缓冲区。工具补充重复封装处理：重定向每份描述符，但只写一次私有编码数据，保留原厂已填充的 `0xa4` 字节头部，后续核对 ECS 未改变。主图尺寸不属于已验证裁切计划时拒绝写入。
- 报告 57、58 分别覆盖 RAW+JPEG 与单 JPEG。两次都生成文件、通过私有预览内存检查，但 MPO 的预览声明长度虽已缩短，实际第二帧在声明偏移处没有有效 SOI，完整解码失败；不能将内存注入成功当作文件通过。报告 57 留存的 ARW 经独立复核，尺寸仍为 `6048×4024`，预览 `1616×1080` 可完整解码。
- 原厂写入链仍引用原 JPEG 缓冲区的虚拟地址，因此仅更换描述符中的地址不足以更新文件数据源。仿真工具改为使用原厂 `mmap` 对原 JPEG 地址执行匿名私有固定映射；映射前拒绝与 RAW 虚拟页重叠的范围，映射后核对 RAW 字节不变，并在封装前核对两者物理页不重叠。此操作只影响可丢弃的仿真进程，不能据此认为真机 SDS 所有权、释放或并发行为已解决。
- 报告 59、60 首次分别通过单 JPEG 与 RAW+JPEG 的完整文件验收，JPEG 第二帧均为 `640×272`；RAW+JPEG 的 RAW 尺寸及全幅预览保持不变。
- 工具要求显式请求的私有预览必须实际接入并出现在完整解码结果中；没有接入不能退回原厂预览而报告通过。导出的 JPEG/ARW 保存在各报告目录的 `capture/`，供文件级复核。

### 当前完整文件验收

| 报告 | 模式 | JPEG 主图 / EXIF | JPEG 私有预览 | RAW 尺寸 / 预览 | 结果 |
| --- | --- | --- | --- | --- | --- |
| `photo-scope-239-crop-20261206-61` | 单 JPEG | `6000×2512` | `688×288` | 不适用 | `captured`，两帧及 EXIF 小缩略图完整解码 |
| `photo-scope-239-crop-20261206-62` | RAW+JPEG | `6000×2512` | `688×288` | `6048×4024` / `1616×1080` | `captured`，JPEG/MPO 与 RAW 预览完整解码 |
| `photo-scope-239-stock-20261206-63` | 原厂 RAW+JPEG 对照 | `6000×4000` | `1616×1080` 原厂预览 | `6048×4024` / `1616×1080` | `captured`，未启用裁切或私有映射 |

上述报告均保留 `deployable=false`、`camera_accessed=false`、`sensor_pixels=false`。EXIF 小缩略图仍为原厂 `160×120`，尚未进行与宽幅主图的像素视野对照；合成条纹也不能证明主图裁切像素、真实 RAW 样本或 LUT 共存已经验收。拍摄早期偶发停顿仍单独记录，连续文件通过不能证明该仿真时序问题已完全消除。

原厂对照 63 与宽幅实验 62 的 RAW 压缩类型、尺寸和完整数据区长度相同；两者 `24,337,152` 字节 RAW strip 的 SHA-256 均为 `583ef2b76d36748661c58bfc4d40d17e546ff14b7b7558a20fbcaf71d06a01f4`。对照结果保存在 `artifacts/test-reports/photo-scope-239-raw-comparison-20261206.json`，其中 `synthetic_raw_strip_equal=true`，同时明确保留 `sensor_pixels=false`、`raw_samples_verified=false`，不能扩大为真实传感器 RAW 样本验收。

## 原厂内存资源核对（2026-12-07）

`--trace-resources` 在原厂 DMM 消息入口 `0x635dd770` 及返回点 `0x635dd782` 只读采集请求与响应，不改请求参数或服务返回。包长 `120` 字节，服务号 `0x55`；按调用栈配对，允许任务迁移 CPU。结束观察时由 GDB 暂停、移除断点并恢复运行，不再由主线程先通过 QMP 停机，以免与单步线程竞态。

- `photo-scope-239-resources-20261207-01` 捕获 1,824 次完整调用，但观察线程未在旧退出流程的期限内结束，没有导出文件，记录为失败。旧报告字段名为 `sds_calls`，后续已按实际服务名称改为 `dmm_calls`。
- 修复后的原厂 RAW+JPEG 对照 `photo-scope-239-resources-20261207-02` 为 `captured`：1,810 次完整调用，窗口结束时 pending 和 unmatched 都为 `0`；主图 `6000×4000`、预览 `1616×1080`，ARW `6048×4024` 且预览全幅。窗口计数不等于整个相机进程的资源生命周期验收。

已核实的原厂接口：

| 位置 | 契约与用途 |
| --- | --- |
| ORIL `0x63940284`，`AllocNew` | `r0` 为 DMM 资源类型，不是字节数；`r1` 为标志、`r2` 为等待参数、`r3` 为 112 字节返回区，第五参数为客户端号 |
| ORIL `0x63940720`，`Free` | 句柄在 `r0`，释放模式在 `r1`，客户端号在 `r2`；分配并打开的资源使用模式 `2`，先关闭本次引用再释放 |
| `libmprctrl.so:+0x20240` | 导出的 `DmmAccess::DmmAllocateAndOpen(unsigned int)`，用户态入口；已核对 ELF 符号、原厂传输函数并完成 QEMU 用户态实际调用，返回有效 `0x2fa` 资源 |
| `libmprctrl.so:+0x1fcf4` / `+0x1f718` | 导出的 `DmmCloseAndFree(unsigned short)` / `BufFree(unsigned char*)`，分别管理资源句柄与返回信息缓冲区，不能混为一次 free |
| `libmprctrl.so:+0x213f8` / `+0x21408` / `+0x21420` / `+0x21438` | 原厂读取区段数、物理地址、容量及句柄；新增 6 个有界回放用例验证其真实布局和索引步幅，不替代实际分配 |

资源配置通过原厂 `dmm.ko` 的两个配置解析函数与实际返回包交叉核对。只读输入：`dmm.ko` SHA-256 `c5cb62579f4719bed9248b8e3dabe4d95c6fa57481e07908f10b68098e54a74f`，`0800_appli/setting/DmmConfig.bin` SHA-256 `3e68b4f482ba24fceea1b572c8e2c5ee132f3fdd93ade64e634df47448bd3abd`。资源类型 `0x298` 的预览区段为 `2,820,096` 字节，原厂流程已占用两个实例，追加申请被拒绝。随后试用 `0x1b9`，实际返回 `1,175,552` 字节；但其地址段也出现在取景 AIF/VPH 记录中，不能据此宣称完成取景隔离。当前实验改用原厂已有的 `0x2fa`，实际返回 `0x3e980a00`、`1,024,000` 字节，核对内核别名和物理读回后才使用。

新增 `--native-preview-memory` 实验在该句柄内将编码输出 `[0, 0x40000)` 与 YC 工作区分开，读取完编码结果后释放句柄。新分配的资源可能带有旧数据：只将当前句柄拥有的 `0xa4` 字节保留头清零，并先后核对物理地址与内核线性别名，不能假定分配器自动清零。允许的 DRAM 范围与固定 QEMU 的 AIF/JPEG 模型一致，为 `[0x04000000, 0x40000000)`，不将高位别名或虚拟地址当物理地址。原厂小缩略图、RAW 或其他句柄不作为工作区。

失败证据保留在 `artifacts/test-reports`：`native-20261207-03` 在进入编码前超时；`-04` 为 `0x298` 追加分配失败；`-05` 分配和编码成功但因保留头旧数据被拒绝；`-06/-07` 验证了头部初始化及编码，但旧释放模式 `0` 因资源仍打开而被拒绝。它们均不作为完整通过记录。分配返回失败时恢复调用现场；编码器失败或输出不符时先请求关闭并释放，再报告原错误。

`photo-scope-239-native-20261207-08` 已完成原厂独立资源闭环：句柄 `1804`、类型 `0x1b9`、地址 `0x14e90000`、容量 `1,175,552` 字节，DMM 申请与模式 `2` 关闭释放均返回成功，`released=true`。私有预览输出 `115,017` 字节，其中保留头 `164` 字节、编码数据 `114,853` 字节。但它大于用户态原 JPEG 预览描述符给出的长度，`allocate_preview` 拒绝固定映射，整轮仍为 `error`，没有完整文件通过记录。下一步需区分描述符中的已编码长度与真实映射容量，安全建立独立文件写入缓冲区，不能直接放宽长度保护。

暂停位置：`photo-scope-239-native-20261207-09` 的 RAW+JPEG 运行被用户要求停止，没有最终 `report.json`；其已有日志和截图只算中间记录。全量日志 `photo-scope-239-regression-20261207-native-resources.log` 同样中途停止，退出码 `143`，没有全量通过结论。停止后 `docker ps -a` 为空；容器临时 SD、编译产物和缓存随 `--rm`/tmpfs 回收，没有创建新镜像。

该实验仍使用 GDB 调用现场和用户态固定私有映射，不能直接变成 SMOD。用户态接口接入、失败路径的完整释放、并发、缓存一致性和开关卸载仍需继续验证，`backing_memory_ownership_verified=false` 与 `deployable=false` 保留。

## 映射容量、写入尾部与预览格式（2026-12-08）

- 原 JPEG 预览描述符的 `76,353` 字节是已编码长度，不能当成分配容量。原厂 JPEG 数据区记录的 `+0x28/+0x2c` 给出基址与映射长度；在已观测用例中，总区为 `0x9b000`，预览位于 `+0x80000`，尾部可用 `110,592` 字节。工具在 `MakeJpgInfo` 返回时核对预览归属、区间和其他文件段，后续固定私有映射必须落在这个已登记区间内。
- 原厂 `libmpr.so:+0x45961e` 将写入长度推进到**下一个** `32 KiB` 边界，恰好对齐时仍会追加一块；`+0x45963e` 最多先补零 `4 KiB`。私有映射须覆盖完整尾部，不能只按 JPEG 数据的 4 KiB 页数分配。新增 3 个原厂回放用例验证未对齐、已对齐及临近边界的计算，连同数据区地址生成的 2 个回放，当前共 59 个有界用例。
- 原厂预览编码输入的格式字段为 `(3,3)`。旧夹具写成 `(0,1)`，使新 YC 区的内容与编码读取方式不一致，出现绿紫横线和 `115,017` 字节的异常输出。现在从原厂调用捕获并保留格式，未知格式在分配或写入前拒绝；预览总长降为 `15,513` 字节，其中编码数据 `15,349` 字节，32 KiB 私有映射即可容纳。已经移除整区 `mremap` 扩容实验，容量不足则拒绝，不移动整个原厂数据区或重写其登记表。
- 解码后将主图缩放到内嵌预览尺寸，记录各 RGB 通道的平均绝对误差；固定合成色条用例要求每通道不超过 `8/255`。正确结果约为 `[0.5843, 0.3052, 1.1410]`，旧错误格式约为 `[120.4462, 111.0050, 122.6448]`。`synthetic_preview_matches_main=true` 只证明此合成图像对照通过，`pixel_crop_verified`、`preview_pixels_verified` 与 `raw_samples_verified` 仍为 `false`。

关键运行记录：

| 报告目录尾段 | 结果与限制 |
| --- | --- |
| `native-20261208-01` | 整区扩容后未覆盖写入补齐，DCFStillWriter 访问尾部越界，失败 |
| `native-20261208-02` | 文件封装通过但 YC 格式错误，预览为绿紫横线；不是画面验收通过 |
| `native-20261208-03` | 进入任何编码观察点前拍摄超时，失败；仿真早期时序问题仍保留 |
| `native-20261208-04` | 保留原厂格式后单 JPEG 文件及合成色条通过，工作区仍为旧 `0x1b9` |
| `native-20261208-05` | 旧 `0x1b9` 的 RAW+JPEG 文件及自动图像对照通过；不作为新资源区的通过记录 |
| `native-20261208-06` | `0x2fa` 已分配，但旧物理地址上限拒绝高位 DRAM，失败；新代码保留已获句柄，在拒绝布局或别名时先关闭释放 |
| `native-20261208-07` | `0x2fa` 单 JPEG 完整文件、图像对照及关闭释放通过；未执行扩容 |
| `native-20261208-08` | 最终代码的 `0x2fa` 单 JPEG 完整文件、图像对照及关闭释放通过；不含整区扩容路径 |
| `native-20261208-09` | 最终代码的 `0x2fa` RAW+JPEG 完整文件、图像对照及关闭释放通过；RAW 保留 `6048×4024` 和 `1616×1080` 全幅预览 |

2026-12-08 首次全量为 `295` 项、`290` 通过、`5` 项缺历史归档跳过，`390.209` 秒，日志为 `photo-scope-239-regression-20261208-native-resources.log`；它早于 YC 格式与资源区的最终修正。最终代码的非 root 全量为 `296` 项、`291` 通过、`5` 项缺历史归档跳过，`385.235` 秒，日志为 `photo-scope-239-regression-20261208-final.log`，不覆盖此前证据。

原厂 RAW+JPEG 对照、旧 `0x1b9` 的运行 05、最终 `0x2fa` 的运行 09，其 `24,337,152` 字节 RAW strip 的 SHA-256 均为 `583ef2b76d36748661c58bfc4d40d17e546ff14b7b7558a20fbcaf71d06a01f4`，RAW 内嵌全幅 JPEG 的 SHA-256 均为 `94ed74d79fbadafe5eb709db50744216516c85d5357646f7e5f65a4f2b2a4db8`。`photo-scope-239-raw-comparison-20261208.json` 保存完整对照，仍明确为合成 RAW 数据。`photo-scope-239-preview-comparison-20261208.json` 则以新检查器重读旧错误格式文件，确认它会被图像对照拒绝；未改写旧运行报告。

## 用户态 DMM 接口实测（2026-12-08）

`--probe-user-resources` 在 `MakeWriteStillImage` 用户态现场，实际执行 `libmprctrl.so` 的申请、关闭及返回信息释放函数，不替代 IPC 或伪造响应。运行前校验整个库身份，调用前再次核对函数指纹及 CPSR；仅接受用户态 Thumb，实测 `CPSR=0x60000030`。GDB 设置的 PC 为偶数指令地址；C 函数指针须保留 ELF 符号的 Thumb 位，报告中分别保存 `address` 和 `callable_address`。

- `DmmAllocateAndOpen(0x2fa)` 返回 24 字节头及首个完整区段：操作码 `0x8001`、状态 `0`、区段数 `1`，地址 `0x3e980a00`、容量 `1,024,000`。用户态返回标识随调用方变化，不能套用内核服务号 `0x55` 的布局。
- `DmmCloseAndFree(handle)` 以布尔 `1` 表示成功，与内核 `Free` 的成功返回 `0` 不同。随后 `BufFree(reply)` 释放返回信息，它是 `void` 函数，不以 r0 判断成功。
- 三阶段复用最初保存的调用现场，全部结束后恢复。返回点命中但调用栈不符时拒绝把原现场恢复到另一线程；存在尚未返回的注入调用时，清理流程保持可丢弃的 guest 暂停，避免在错误寄存器上下文继续运行。该保护不等于真机并发生命周期验收。
- 运行 `photo-scope-239-user-dmm-20261208-10`（单 JPEG）和 `-11`（RAW+JPEG）均为 `captured`，`allocated`、`released`、`reply_freed` 均为 `true`，完整文件及合成图像对照通过。运行 11 的 RAW strip 与全幅预览和原厂对照哈希相同，证据为 `photo-scope-239-user-dmm-comparison-20261208.json`；仍为合成 RAW 数据。
- 相关 46 项通过；非 root 全量 `300` 项、`295` 通过、`5` 项因缺少历史归档跳过，`382.091` 秒，日志 `photo-scope-239-regression-20261208-user-dmm.log`。没有新增镜像，临时产物随容器退出回收。

当前用户态探针发生在预览编码后、文件写入前，申请的区段随即关闭，**没有把编码工作区换成用户态申请的资源，也没有形成 SMOD**。独立的静态/有界工具 `photo_scope_239_probe.py` 不执行 IPC，其 `user_dmm_interface.runtime_allocation_verified=false` 继续保留；整机实测证据位于 QEMU 报告。`backing_memory_ownership_verified=false`、`deployable=false` 和真实像素验证标志均不变。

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
  -e PYTHONDONTWRITEBYTECODE=1 `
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

QEMU 实验在同一镜像运行，报告目录必须是此前不存在的新目录；`--crop-preview` 是未完成实验，不表示模块已可用：

```powershell
docker run --rm --read-only --network none `
  --tmpfs /tmp:rw,exec,mode=1777,size=3g `
  --mount type=bind,source=H:/workspace/A6400-Extra-Menu,target=/work,readonly `
  --mount type=bind,source=H:/workspace/A6400-Extra-Menu/artifacts/test-reports,target=/reports `
  --mount type=volume,source=a6400-dev_dev-cache,target=/cache,readonly `
  -e PYTHONDONTWRITEBYTECODE=1 -e A6400_QEMU_DIR=/opt/qemu `
  -w /opt/bionz --entrypoint /opt/venv/bin/python3 a6400-analysis:ubuntu24.04 `
  /work/integration/tools/photo_scope_239_qemu.py `
  --firmware-root /cache/firmware/a6400-v200/firmware.tar_unpacked `
  --data-dir /cache/qemu-inputs/ilce6400-v200 `
  --out-dir /reports/photo-scope-239-new-run `
  --crop --crop-preview --native-preview-memory --raw-jpeg --timeout 240
```

上述命令显式启用原厂独立工作区 `--native-preview-memory`；完整只读 DMM 观察追加 `--trace-resources`。独立工作区实验会只在申请至释放期间打开 DMM 断点，报告的 `dmm_summary.scope` 标明窗口范围。`--native-preview-memory` 要求同时启用 `--crop-preview`，不提供分配失败后的借用缓冲区回退。省略此开关的借用空间路径仅为旧 QEMU 夹具对照，不是真机模块实现。

追加 `--probe-user-resources` 可复现独立用户态 DMM 三阶段探针；该参数要求 `--native-preview-memory`，不改变实际编码工作区的申请方式。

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

### H 盘恢复后的复验

- Docker Engine 28.0.1、H 盘 Bind Mount、既有固件 Volume 与分析镜像可用；没有使用 C 盘项目副本，没有重装依赖或重建镜像。
- 相关 24 项测试通过，覆盖 YC 属性计划、单 JPEG 的空 RAW 指针、预览数据/容量/共享区拒绝、RAW 预览不变、解码后主图/EXIF/预览尺寸、GDB 大缓冲区分块读写，以及异常时释放虚拟快门。
- H 盘非 root 全量回归：277 项，272 通过、5 项缺少历史归档跳过，392.849 秒。报告：`artifacts/test-reports/photo-scope-239-regression-20261206-h.log`。测试内的 USB 驱动提示来自原有 mock，不是真机诊断或驱动操作。
- 当前 probe 的 48 个有界用例与 QEMU 整机实验分开记录；前者仍为 `jpeg_encoding_executed=false`，不能与后者的实际仿真编码混淆。

### 物理别名与重复封装修复验证

- 独立分配、物理页面别名拒绝、请求私有预览但未接入的拒绝、固件 libc 身份与映射校验均已纳入测试。重复封装适配前，非 root 全量回归为 281 项，276 通过、5 项缺少历史归档跳过，405.482 秒；日志：`artifacts/test-reports/photo-scope-239-regression-20261206-shared-preview.log`。
- 随后增加重复封装、固定映射的 RAW 虚拟页重叠拒绝以及预览比例/对齐检查。最新相关 30 项全部通过，包含 ARM ABI、原厂固件回放和私有参数适配；重复封装不清空原厂头部，ECS 被修改、主图尺寸不匹配时拒绝写入。
- 最终代码的非 root 全量回归：284 项，279 通过、5 项缺少历史归档跳过，415.788 秒。日志：`artifacts/test-reports/photo-scope-239-regression-20261206-final.log`。原有 USB 驱动测试输出来自 mock，没有操作 Windows 驱动或相机。
- 超时报告补充 guest uptime、线程等待点与 CPU 寄存器，不再用后续“缺少 ARW”错误掩盖拍摄超时。失败运行仍单独保留，不作为功能通过。
- 全部验证复用原有分析镜像，源码和固件缓存只读挂载；临时编译、虚拟 SD、QMP/GDB socket 位于容器 `/tmp`，容器退出后自动回收。最终 `docker ps -a` 为空，未新增或重建镜像；H 盘报告及导出的合成照片作为验收证据保留。

## 下一段开发计划

| 任务 | 输入与最小动作 | 完成条件 |
| --- | --- | --- |
| JPEG 请求隔离 | 已修正原厂 YC 格式、真实映射容量及写入补齐，已实测用户态资源接口；下一步以其承接编码工作区，再验证失败释放、并发及缓存一致性 | 不将仿真夹具空间当作真机资源，不覆盖其他映射，不全局修改 RAW 几何 |
| 编码与元数据 | 两种模式已取得宽幅主图/EXIF、私有 screennail 与 RAW 全幅预览的完整文件记录；继续核对小缩略图和真实像素视野 | 预览与小缩略图视野一致，RAW 原始样本及 LUT 共存实测通过 |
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
