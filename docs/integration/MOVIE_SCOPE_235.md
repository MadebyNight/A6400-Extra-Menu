# 视频 2.35:1 构图辅助

需求由 Issue #3 跟踪，适配 Sony ILCE-6400 FW 2.00 的 2019 / 8.2.5.7 库构建。菜单第七页「视频宽银幕」提供「2.35:1 参考线 / 2.35:1 黑幕 / 关闭」。首次使用为关闭，后续启动读取保存的模式。照片 2.39:1 由「超宽幅」开关独立控制。[Issue #3](https://github.com/MadebyNight/A6400-Extra-Menu/issues/3)

## 实现与恢复

`MovieScope235.mod` 复用 `ACT_Marker_BI::update` 的原厂标记控件。在原厂读完设置后，仅覆写本次调用的标记显示与比例局部值，比例选项为 `7`。参考线由原厂计算和绘制。黑幕将同一控件的两个矩形向上下扩展，内边缘沿用原厂线的位置，使用不透明黑色，HUD 沿用原厂层级。

三个 Hook 使用 SMOD v2 的原始指令核对与库重定位。启用前核对 `libObj.so` 和 `viewUnified2.so` 的文件长度及前 64 KiB FNV 摘要，未知库透传并由配套 core 显示错误。模块运行于原厂 UI 线程，没有额外绘制线程。编码器、视频输入缓冲区、文件封装器和原厂 Backup 设置均没有本模块的写入入口。

选择关闭后，下次原厂标记更新恢复颜色、几何和显示设置。Hook 留在透传状态，以完成恢复并允许后续菜单再次开启。core 在重新开启前同步当前选项，避免沿用上一次关闭的配置。首次启动自动运行生命周期用于读取设置，显示模式仍为关闭。配置为既有 `/tmp` 路径中的五字节 `MS23 + 模式值`，格式异常、长度错误或索引越界均回到关闭。真实相机的 `/tmp` 是 flash 配置区，保存模式会写入该区。

卸载安装包沿用现有回滚入口，依赖服务模式和 USB 通信可达。完整安装会持久写入启动文件。模块的菜单关闭、进程重启和完整安装器回滚各有边界，详见照片验证文档中的回滚表。[回滚记录](PHOTO_SCOPE_239.md#离线安全补强与交付边界2026-12-10)

## 原厂坐标与离线证据

实际执行固定固件的比例选项分支和水平绘制指令，确认选项 `7` 根据面板类型选取不同的逻辑高度。原厂矩形高度为四个逻辑像素，黑幕覆盖原线及线外区域。

| 目标 | 原厂逻辑画布 | 比例高度 | 原厂两条线的 y | 黑幕内边界 y |
| --- | --- | --- | --- | --- |
| LCD 16:9 面板 | 640×480 | 364 | 58、418 | 62、418 |
| EVF 4:3 面板 | 640×480 | 260 | 110、366 | 114、366 |

LCD 的逻辑像素显示在 16:9 面板上，直接按 QEMU 的 640×480 截图计算宽高会误判比例。实现继续复用原厂边界。内边界包含原厂四像素线宽，不重新计算严格数学比例。

本地报告位于 `artifacts/test-reports`，报告使用合成像素，`hardware_verified=false`。

| 报告 | 已确认结果 |
| --- | --- |
| `scope-combined-build-20261210-136` | 完整 Tab 7 构建通过。PhotoScope239 为 7,148 字节，与照片 r3 包的摘要相同。MovieScope235 为 1,944 字节，三个 Hook、单项三态弹窗、默认选项关闭 |
| `movie-scope-menu-20261210-137` | 正常 Mod Loader 同时加载照片与视频模块。首次视频关闭，真实菜单完成参考线→黑幕→关闭→黑幕，配置逐次读回。LCD→EVF→LCD 截图，照片界面和菜单退出恢复，短片封装及 FFmpeg 解码通过 |
| `movie-scope-lines-20261210-140` | 重新启动 guest 并提供保存的参考线设置，生命周期成功恢复。LCD/EVF 原厂参考线显示，短片完整解码通过 |
| `scope-combined-delivery-20261210-142/movie-pixel-and-video-check.json` | 参考线白色覆盖率 LCD 为 0.935 / 0.906，EVF 为 1.0 / 0.939。黑幕边界区域黑色覆盖率分别为 0.957 / 0.966、1.0 / 0.934，HUD 占用区域仍可见，中间图像非黑覆盖率均超过 0.998 |
| `scope-combined-regression-20261210-139.log` | 非 root 全量回归 325 项，320 通过，5 项因缺历史归档跳过，384.896 秒 |
| `scope-combined-unit-20261210-141.log` | 更新后的 13 项相关测试通过，包含视频与照片的加载器拒绝状态检查 |
| `scope-combined-photo-20261210-147` | 使用组合包内原始照片和视频模块，默认关闭、照片菜单启停、两张 RAW+JPEG、LCD/EVF、关闭后的原厂照片与新 guest 默认关闭后原厂照片全部通过 |
| `scope-rebuild-20261210-148` | 重新完整构建，照片、视频、core、请求和 guard 与 136 的产物逐字节相同 |
| `scope-final-regression-20261210-149.log` | 当前工作区 326 项非 root 回归，321 通过，5 项缺历史归档跳过，381.754 秒 |
| `scope-package-rollback-20261210-151.json` | 包内所附回滚源码的命令在隔离目录连续执行两次通过，保留其他 preload 条目 |
| `scope-fork-build-20261210-155` | 已推送的 Fork 源码 `82741f2` 完整重建，照片、视频、core、请求及 guard 与最终组合包逐字节相同 |
| `scope-fork-regression-20261210-156.log` | 相同 Fork 分支非 root 全量回归 326 项，321 通过，5 项缺历史归档跳过，371.827 秒 |

黑幕和参考线短片均为 `1920×1080`、`60000/1001 fps`、60 帧，FFmpeg 解码的逐帧摘要与已有原厂短片相同。`framemd5` 输出的 SHA-256 为 `21a7fd6b2e3c03d709733009a4cc383e752cd64dbfe1bba49696e3e31ce7a75e`。此结论适用于该仿真短片，真实场景上下边缘内容仍需真机对照。

ARM 回放覆盖三态、重复启停、颜色恢复、非视频上下文、未知库、合法配置恢复、缺失/短/超长/损坏配置、Hook 指令以及 update trampoline 的寄存器和栈。原厂坐标测试实际执行比例选择分支和水平绘制函数，外部 UI 调用在明确边界替代。

## 交付与待验范围

当前交付采用照片 r4 和组合 r2，包含安装中断保护、SD 扫描失败拒绝、加载器整数溢出修复及新 Windows exe。组合 r2 的 package ID 为 `a697adc91743aa6b`，七次持久启动与回滚在同一虚拟 eMMC 中通过。照片、视频模块与此前功能验收产物逐字节相同，更新后的 core 为 `25,160` 字节、SHA-256 `f1fab74cefabae35e5d284144ac11152dee26446dd4a808ef84acb272153daf8`。当前使用范围及硬件恢复边界详见照片文档。[安全修复与最终证据](PHOTO_SCOPE_239.md#安装恢复与内核内存验证2026-12-10)

组合 r2 ZIP 为 `A6400-PhotoMovieScope-2019-20261210-r2.zip`，`17,767,477` 字节，SHA-256 `c29beadf1d39aa8515fdc89bc9a5d0c2e001ca36ab7dd350a30f6f93fd5dc802`。独立校验通过 61 个文件校验和与 26 个 bundle 成员，Windows exe 与已核验嵌入源码的版本相同。本地位于 `artifacts/test-reports/scope-safety-release-20261210-204/`。

Fork 组合源码 `b2c89fb` 的完整重建与最终包六项产物逐字节相同，身份报告为 `fork-scope-safety-build-20261210-211/identity.json`。相同源码非 root 全量回归为 343 项，338 通过、5 项缺历史真机归档跳过，407.820 秒，日志为 `fork-scope-safety-regression-20261210-212.log`。

组合包基于既有 v5.4.2 Windows NoWSL 安装包，提供照片和视频两个模块，配套更新 core、安装请求、guard、SD helper 和 Windows 安装器。照片模块默认关闭，视频首次关闭并记忆后续选择。照片 r4 包用于先完成照片首测，组合 r2 包用于之后的视频与组合测试。

### 组合 r1 历史身份

组合包的 package ID 为 `e6293a0543279799`。照片模块 SHA-256 为 `4989d842ba67d824319eaa3c7142d6a27263bdb05c9641365433a1c0cf2fb1e2`，与照片 r3 包相同。视频模块为 `1,944` 字节，SHA-256 为 `59bbfb5ff6c7c88cab5606a5c63b944395c43ad791047843d905845f534ac6ea`。包内 core 为 `25,144` 字节，SHA-256 为 `bc6263e7951cf708b27563a5b6dda2aec3848e4b3b9f6dd0f80148f6a8dbd611`。

最终 ZIP 为 `A6400-PhotoMovieScope-2019-20261210-r1.zip`，`24,760,128` 字节，SHA-256 为 `72c291a250952bc665a933f18aa7c77267973da405670ac4ab28c27d83b5df9d`。本地位于 `artifacts/test-reports/scope-combined-delivery-20261210-142/`，随包附中文操作说明、照片和视频通过报告、143/144 失败报告、逐项 ARM 故障证据、截图、回滚命令检查和全量测试日志。ZIP 完整性、包内文件校验与 26 个 bundle 产物摘要均通过。基础包其余 21 个 archive 文件和 20 个外层文件的摘要一致。

ZIP 固定后，Windows 主机再次独立复核完整性、63 个文件校验和及 26 个 bundle 产物摘要，结果为同目录下 `independent-verification-20261210-157.json`。上述 Fork 重建与回归报告作为追加本地证据保存。`scope-fork-build-20261210-154` 的首次构建尝试在读取 Git 身份时遇到 worktree 的 Windows 绝对路径，尚未执行构建，155 改为由主机传入实际 commit 后完成构建。所有测试容器退出即回收，未新建分析镜像。

视频增量通过依赖照片分支的草稿 PR #5 提交。照片 PR #4 继续独立跟踪照片功能与先行 r4 安装包。[视频 PR #5](https://github.com/MadebyNight/A6400-Extra-Menu/pull/5) · [照片 PR #4](https://github.com/MadebyNight/A6400-Extra-Menu/pull/4)

当前仅有离线仿真证据。LCD/EVF 的真实视野、视频待机模式、4K、多种 HD 规格、Fn、对焦放大、回放、LUT 编辑页、触控和 Cine422 联用等仍需逐项确认。HDMI/USB 外部输出和 S&Q 尚未列为支持。照片/视频组合包作为待真机验收的实验包，Issue 保持开放。

较长录制后空 MP4 已在完全无 Mod Loader / SMOD 的原厂仿真中复现。`movie-stock-long-20261210-129` 的约 15 guest 秒条件下编码 420 帧后导出零字节文件，短录制原厂可正常完成。此项保留为仿真限制，真实机身结果另行记录。[限制与公开资料](PHOTO_SCOPE_239.md#原厂对照结论与公开资料复核2026-12-10)

## 复现入口

使用已有分析镜像、只读工程和固件缓存、tmpfs 临时虚拟卡运行。`--build-dir` 包含模块及 `loader/{core.bin,mlv2.req,mlv2_guard_arm}`。报告目录必须为新目录，失败产物也保留。

```sh
python3 integration/tools/movie_scope_235_qemu.py \
  --firmware-root /cache/firmware/a6400-v200/firmware.tar_unpacked \
  --data-dir /cache/qemu-inputs/ilce6400-v200 \
  --build-dir /reports/package-inputs \
  --out-dir /reports/new-movie-test \
  --mode mask --menu-check --with-photo --evf-check \
  --wall-time --record-seconds 12
```

`--mode lines` 核对已保存参考线配置的启动恢复，`--stock` 完全不安装 Mod Loader 或模块。短录制使用上游可工作的 wall-clock 条件，报告记录时钟含义。仿真并行负载会影响 guest 推进速度，片长以导出文件为准。

```sh
python3 v5-tab7/tools/build_v5_packages.py \
  --photo-scope-base /inputs/A6400-Tab7-LUT-3Sound-Win-NoWSL \
  --photo-scope-build /reports/build \
  --photo-scope-out /reports/A6400-PhotoMovieScope-Win-NoWSL \
  --include-movie-scope \
  --windows-installer /inputs/rebuilt/a6400_win_deploy.exe
```

最终包内清单和 `SHA256SUMS.txt` 记录完整产物身份，包内附照片与视频的验收记录。固件和第三方研究库作为本地输入，不进入源码提交。
