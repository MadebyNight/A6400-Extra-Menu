# PhotoScope239 当前交接

## 472 组合包可交付（2026-12-20）

**机主确认照片、视频及重启后的菜单和历史副本检查通过。** 结论限定于 ILCE-6400 固件 `38111_03.2019052701` 和本次安装的 `A6400-472-PhotoMovieScope-Controlled.zip`，不等于任意分支重构建的包已实测。以下 471 及更早记录为历史状态。

- 组合包 ID `224e12f599d7628e`，ZIP SHA-256 `81031ed22314aa2ef86b6fb15a45f6e39422cbc32c94e4958aa8c39478f099e7`。回退保留已实拍的 467 照片版 `464a0a39206aa5d0`。
- 离线：本地 `artifacts/test-reports/scope-acceptance-472/verify.py` 复核三个包、31 项回归、13 项拒绝和 38 次虚拟启动。封包时的未实测标记保留，不回改归档。
- 安装：从 467 升级，四份启动文件已备份和独立回读，启动归档 26 项与清单一致。读卡驱动和卡上保护标记已恢复，安装前后原卡 66 项与备份一致。这项校验发生在实拍前。
- 真机：照片开关、独立回放、RAW+JPEG、关开和重启后检索，以及视频三态、LCD/EVF、两段短录回放、返回照片后再拍均正常。原厂仿真也能复现的第二段编码异常未在真机复现。

保留原厂看原片、Mods 看副本的分工。原片、固件、设备身份、原始日志和安装回执不入库。

## 471 历史状态（2026-12-14）

**机身仍是仅照片 467，本地提交 `c248cb3`。保留 467、461 和 444 A。** 470 改进另存、保存等待和历史盘符；471 改离线工具，未改实机、未生成安装包。不要接触设备、USB、原卡、驱动或照片库；不推进原厂相册登记。不要把工作区当成已实拍版本。未另行授权不安装、推送、发布或关闭 Issue。

1. 先看 [照片 471](PHOTO_SCOPE_239.md) 和 [视频 471](MOVIE_SCOPE_235.md)。新证据根 `artifacts/test-reports/scope-offline-471/`。`verified-pack.json` 最终照片模块 SHA-256 `4b902e1d102c84a63fe36f3ae851adce3ece2f0f6efcbcafcd8b5bab7dc0b648`，与 470 最终构建相同；旧 `history470`、`single470b` 和 `double470` 不是此模块。
2. 初查 Windows 116 项，113 通过、3 跳过。获准后在断网容器复建，最终 `regression-menu.log` 263 项全部通过。`SHA256SUMS` 共 357 项，在容器和 Windows 分别校验通过；清单 SHA-256 `0f2e0bb59b95ba5bc7d7787ca9361bfe11b2c61f6c9ed5b89d6d1fc03a38955f`。含下述失败现场，不是 357 项功能测试。所有合成媒体、报告只保留在本地。
3. `history`、`low`、`menu`、`lines-retry` 通过，分别覆盖关开后历史翻页与原片对照、1052 KiB 模拟拒绝后恢复、视频三态和黑幕 LCD/EVF、参考线短录后 RAW+JPEG 回拍。`lines` 在取景界面误发导航键，未录像；后续增加菜单核对。复测时菜单正常出现，未触发重试分支。没有确认真机上的历史漏报原因、长时间稳定性或另存耗时。
4. `stock`、`stock-idle` 和 `double` 均第二次 REC 无新通道或编码，没到第二次停录和回拍。保留 `error`，不以单段替代。查 `before_second_key`、`recording_checks`、`movie_memory_kib`、`movie-codec.jsonl`、`movie_files` 和 `first-clip-only.json`。按键前首段摘要与导出一致不证明关闭。两段间不进入菜单也可复现；优先核实原厂通道启动前的路径，不凭未建模寄存器读写认定根因。组合包不放行。

本机快速回归（项目根目录，无设备）：

```sh
python -B -m unittest test_movie_scope_235.RecordingTests test_photo_scope_239_import_probe test_photo_scope_239_native_playback test_scope_recovery.UpgradeFixtureTests
```

下列命令仅用于已准备好原有固件缓存、配套 QEMU 和合成卡的隔离环境。`--photo-diagnostic copy` 使用独立配套核心；从普通构建仅取 `MovieScope235.mod`，不替换照片或核心。`/tmp/verified471`、`/tmp/normal471` 和报告目录均须未使用。

```bash
OUT_DIR=/tmp/verified471 bash v5-tab7/tools/build_tab7.sh --photo-diagnostic copy
OUT_DIR=/tmp/normal471 bash v5-tab7/tools/build_tab7.sh
cp /tmp/normal471/MovieScope235.mod /tmp/verified471/
cp /tmp/verified471/PhotoScope239.copy.smod-test /tmp/verified471/PhotoScope239.mod
sha256sum /tmp/verified471/{PhotoScope239.copy.smod-test,MovieScope235.mod,loader/core.bin}
python3 -B -m unittest -v test_photo_scope_239_{album,worker,import_probe,native_playback,copy,raw,picture,preview,stream,queue,lossless} test_photo_scope_239 test_movie_scope_235 test_pc_remote_timeline test_scope_recovery test_v5_tab7
runner=(python3 -B integration/tools/photo_scope_239_module_qemu.py --firmware-root "$A6400_SCOPE_FIRMWARE_ROOT" --data-dir "$DATA_DIR" --native-wide --raw-jpeg)
photo=(--build-dir /tmp/verified471 --diagnostic copy --menu-check)
movie=(--movie-check --movie-lens selp1650 --movie-seconds 2 --movie-memory)
"${runner[@]}" "${photo[@]}" --out-dir /reports/history --shots 2 --album-check --album-reenable --album-pages 3 --album-half-exit --off-check
"${runner[@]}" "${photo[@]}" --out-dir /reports/low --shots 2 --deny-copy-memory --album-check --album-half-exit
"${runner[@]}" "${photo[@]}" "${movie[@]}" --out-dir /reports/lines --shots 1 --with-movie --movie-mode lines --movie-once
"${runner[@]}" "${movie[@]}" --out-dir /reports/stock --shots 1 --stock-movie
"${runner[@]}" "${movie[@]}" --out-dir /reports/stock-idle --shots 1 --stock-movie --stock-skip-menu
"${runner[@]}" "${photo[@]}" "${movie[@]}" --out-dir /reports/double --shots 1 --with-movie --movie-mode mask
python3 -B integration/tools/movie_scope_235_qemu.py --firmware-root "$A6400_SCOPE_FIRMWARE_ROOT" --data-dir "$DATA_DIR" --build-dir /tmp/verified471 --out-dir /reports/menu --mode mask --record-seconds 2 --evf-check --menu-check --with-photo --lens selp1650 --movie-memory
```

以上是隔离复测命令，不要覆盖已存在的报告。`lines-retry` 与 `lines` 参数相同，只更换输出目录并使用修正菜单检查后的脚本。视频独立入口用 `--menu-check` 验证三态，不能用组合入口预置配置代替点击。`--movie-memory` 和按键前卡读取对时序有一定影响，分阶段采样不等于峰值。

## 469 实机基线（2026-12-14）

机身最后安装 467 `464a0a39206aa5d0`，已实拍验证单张 JPEG 和独立副本回放。不要重装。本节及照片文档 469 取代下方旧计划：原厂导入不再推进。优化后台耗时、保存提示和历史浏览，分别核对 RAW+JPEG、连续拍摄和 #3 组合切换。新的真机操作、安装、推送、发布和关闭 Issue 均须另行授权。

本机 `artifacts/test-reports/scope-acceptance-467/verify.py` 只读复核三份 ZIP、31 项回归、7 项错误输入检查和 25 次虚拟启动；主包 ZIP SHA-256 `e0695d82cba639af566f79bcffa7431e5ea43f458ec46133506915de2dbd523a`。此处 `hardware_verified=false` 是打包时的状态。私有 `photo-hardware-439/precheck-468/summary.json` 摘要 `1a7e43bdb5ebec52aa76832068a082423c7d8a578ba15aed617891d7df063b2b`；`install-469/summary.json` 摘要 `a161b606921a76e96f96f000bf1cd70340697208221e3809c6c650043ef48521`，为冷启动前回执，实拍以用户后续反馈为准。不提交媒体、备份或私有回执。

## 467 打包前：最近副本直读通过离线对照（2026-12-13）

**不要把离线构建当作安装包。** 466 已单独提交 `5e19076`。本轮修改原有工作区的 `photo_scope_239_after.h`、`photo_scope_239_viewer.h`、`photo_scope_239_album.h` 和相册、ARM 工作线程测试。五个文件此前均未跟踪，提交前先比对 `before/` 与 `after/`；仅检出 466 不足以还原 461 的开发树。不要混入无关改动或整仓重置。未接触机身、USB、驱动、原卡、数据库；无新授权不安装、推送、发布或关 Issue。保留 444 A 和原有 461。

先读 [照片 467](PHOTO_SCOPE_239.md) 和 `D:\A6400-Issue2-Recovery-20261212-352\project\artifacts\test-reports\scope-native-467\REVIEW.md`。在项目根运行 `python -B D:\A6400-Issue2-Recovery-20261212-352\project\artifacts\test-reports\scope-native-467\verify.py`。`SHA256SUMS` 摘要 `58a77e5c52db992eb3d34d6e58e5d5e45890db50cd505bf19e4429b26657922f`，116 项，Windows 与 Linux 复核一致。`regression-final.log` 214 项通过；早期失败和注入修正见报告。

`base467-order-1` 与 `copy467-order-1` 分别为基线和新版，旧预置 `CMN00005.JPG` 与新拍 `DSC00002.JPG` 的 CRC 不同；`copy467-wide-1` 为 16:9 关开、原厂播放、独立回放和半按退出。`view-recent` 只说明尝试直读；核对 `copy-saved`、`view-crc`、`view-shown`、画面及 `view-closed`。同代记录校验失败不换片；没有同代记录才按旧入口浏览 A 盘。后续分开验证整包启动/恢复、真实卡上的即时回放与重启后的历史浏览。原厂自动登记、缩略图和 #3 连续录像后转拍照仍未放行。

## 466 离线诊断：已找到两类漏报条件，实机根因未定（2026-12-13）

**机身仍按 465 记录：461 `70f26e335c67d07f`，保留 A `7817c2f5c288c090`。** 用户实拍的裁切副本存在且中心像素正确，Mods 误报“无副本”，原厂回放只有原片。本轮未改产品、未打新包。无新授权不接触机身、USB、原卡、驱动或数据库，不安装、推送、发布、关 Issue。#3 组合版仍未放行。

先读 [照片 466](PHOTO_SCOPE_239.md) 和 `D:\A6400-Issue2-Recovery-20261212-352\project\artifacts\test-reports\scope-native-466\REVIEW.md`。从项目根运行 `python -B D:\A6400-Issue2-Recovery-20261212-352\project\artifacts\test-reports\scope-native-466\verify.py`，需同级 460 合成件。`SHA256SUMS` 自身摘要 `d1bb655711b117c16fda5de8e956e96e893d3925eeeefb39b93aca59f621b93a`。Windows 和 Linux 均复核 200 项清单、12 轮、11 份串口日志、75 帧；本地 461 TAR 另在 Windows 核对。`stock-2`、`dated-1` 首帧过暗，`exfat-1` 监视器超时，`exfat-2` 内存保护提前停止。看 `stock-4` 短表，不把 `stock-1` 无输出、`stock-3` 长表溢出、pins 溢出或 `rc=1` 当成对象缺失或导入结果。

- 独立回放：先对比 `wide-1` 的 `stock-play.png`、`viewer.png`、`closed.log` 和 `dated-2`。合成 exFAT 上能拍后播放，也能读预置数字日期目录。`paths.json` 是主机测试，不是实卡盘符证据。B 保存只查 A，或 A 已找到候选但后续枚举失败，都会报未找到。优先离线验证同代已提交路径、长度与 CRC 的只读入口，以及换卡、关闭、下一拍失效和错误区分。不要放宽内存保护或跨卡找旧片。
- 原厂回放：`contracts.json` 核对 771 个 accessor 实例、1023 条资源关系和 218 条 DMM 尺寸。监视命令绕过正常导入前置步骤，不能靠补参数、手改数据库或占用下一编号解决。继续找上层创建、等待和归还资源的正常方式，验证取消、重名、低内存与续拍后再考虑接入。`thumb-1` 仅大图可见，黑格不是通过。

## 465 原厂回放研究，461 已实拍另存但回放未通过（2026-12-13）

**本节覆盖下文的机身状态。** 464 已完成 A → 461 `70f26e335c67d07f` 单次安装及回读，不要重复安装。保留 A `7817c2f5c288c090`。安装回执 `D:\A6400-Issue2-Recovery-20261212-352\photo-hardware-439\install-464\summary.json`，SHA-256 `8781f8bff9657032e26f7f4cee28eda5725626d4f3fdcaa0b3defa36cd1ca082`，记录的是安装结束、冷启之前。随后用户确认默认关、单张 JPEG 关开各一拍正常，开时约两秒、黑幕恢复；原厂回看原片，Mods “已另存”但回放报“无副本”。先前只读核对副本 6000×2512、CRC32 `fc5f38b3`、逐像素匹配。没有新一轮真机授权，不操作相机、USB、驱动、原卡或数据库，不安装、推送、发布、关 Issue。#3 组合包仍未放行。

先读 [照片 465](PHOTO_SCOPE_239.md) 和 `D:\A6400-Issue2-Recovery-20261212-352\project\artifacts\test-reports\scope-native-465\REVIEW.md`。从项目根运行 `python -B D:\A6400-Issue2-Recovery-20261212-352\project\artifacts\test-reports\scope-native-465\verify.py`。旧 `indexed-*1` 是跨卷复制索引的失败对照，不用来判定副本兼容性；`cold-control` / `cold-sibling` 才是同卷冷启动。`stock-menu` 证明虚拟卡经原厂主动恢复索引后能回放两项，不是自动入库方案。不要指导用户在实卡重建。

优先研究原厂单张导入的状态与资源前提；取景、回放两组 `BeginImport` 均失败，未证明可无损处理重名、续拍号、取消、掉电及低内存。先只在合成卡复现正常导入及退出，再考虑接入，禁止直接写 `AVF_INFO`、抢占下一编号或在原厂写入回调内做 I/O。独立回放先保留；`scope_album_select` 的枚举异常与空相册被合并，真机误报的具体分支未知。记录时分开原片提交、副本落盘、原厂日期索引、缩略图和独立回放。

## 461 历史：受控真机测试包生成时未安装（2026-12-13）

**当时授权仅为准备真机测试安装包。** 打包时未访问相机、USB 或原卡，当时实拍确认的是 444 A `7817c2f5c288c090`。不要根据“超宽幅”菜单同名推断安装成功。

主包 `artifacts/test-reports/scope-acceptance-461/A6400-461-PhotoScope239-Copy-Controlled.zip`，ID `70f26e335c67d07f`，ZIP SHA-256 `86de623be9b091609c041df1b5b162892b031d93a88e2de8a0cfce1db5893d6b`。同目录有 `真机首测说明.txt` 和 `recovery-A/` 原版。**461 是独立安装包，460 审查包仍不可安装。** 先读 [照片 461](PHOTO_SCOPE_239.md) 与首测说明。仅仿真 A→461 及反向恢复各六阶段通过，不代表实机已验证。用户未授权发布、推送或关闭 Issue。

首次反向恢复仿真的禁用阶段内核异常重启，即使原报告为 passed 也必须排除。以 `restore-461-to-A-checked` 严格复跑及 `verified.json` 为准。未定位初次异常原因，保留重启风险。

## 460 离线机内另存和回放（2026-12-13）

用户实拍通过的最后状态仍是单独 444 A `7817c2f5c288c090`。没有重新接触机身、USB 或原卡，不要求复测，不安装、不推送或关闭 Issue。A 的恢复包 SHA-256 `eba5262f5f3e2a7fd16917162f20d5c4f7116934cf39ee78a729d6e0834a8056`。不要复用会在原厂写入前处理的 B，也不要用默认开发构建替换 A。

`copy10` 仅为配套测试核心和 `PhotoScope239.copy.smod-test`，从原厂最终 flush 通知后在独立线程真实生成 `SCOPE239` 的 6000×2512 JPEG。原厂播放原图，Mods 另有副本回放。支持范围、失败降级、低内存预算和未验证边界见照片 460。副本和回放已在合成卡上联通，不要回到仅验证电脑导出或只凭 `Cb_WriteStill` 放行的路线。真机安全、长期内存、exFAT、突然断电和实际时延均待新授权验证。组合包及第二段录像不是本轮放行项。

证据根 `D:\A6400-Issue2-Recovery-20261212-352\project\artifacts\test-reports\scope-offline-460`。先核对 `SHA256SUMS`，读 `REVIEW.md` 和两端 `verified-*.json`，再看 `copy10-wide2`、`copy10-jpeg`、`copy10-collision`、`copy10-boots`、`copy10-menu3` 的报告。失败轮不得省略；`history-final.json` 是已备份的历史样片算法对比，绝不是 460 实拍。归档不是刷机包。

## 459 历史：用户确认 A 已实拍通过，继续离线研究（2026-12-13）

用户已明确 458 安装后全部检查与实拍通过。当时是单独 444 A `7817c2f5c288c090`，黑幕构图、原厂存片，不自动裁切。此次未重新读取开机日志或样本。不要再要求复拍、重装、回滚或重启；无新授权不接相机、USB 或原卡，不向机身或卡写任何文件。不启用 B，不安装视频组合，不发布。电脑成片仍使用 457 工具。

先读 [照片 459](PHOTO_SCOPE_239.md) 和 [视频 459](MOVIE_SCOPE_235.md)。原厂编码前窗口能在合成输入中表达 2.39，但预览共用视野、用户态调用位置和分条重试未解。`RecStill` 报成功和 `Cb_WriteStill` 报 ARW 路径都不能证明 JPEG+RAW 已持久化。不要直接在回调里开文件、扫描、裁切、阻塞或排队写卡。优先研究独立于写入链的提交证明、只读打开与卡所有权，无法确认就放弃副本，绝不改原件。后续若验证出可用通知，先在虚拟卡做缺对、短写、卡满、换卡、掉电、启动恢复、下一张抢占及录像切换的负对照，再评估机内实现。组合版与无模块对照都出现第二段 REC 无新编码，先排查仿真录像二次启动，仍不放行。

离线证据：`D:\A6400-Issue2-Recovery-20261212-352\project\artifacts\test-reports\scope-offline-459`。优先看 `timing-check/timing.json`：原厂返回成功和 ARW 路径时，虚拟 FAT 上同名 JPEG 已完整、ARW 仍不可见，退出前才确认两者摘要。再看 `probe-calibrated.json`、`windows-verified.json`、`linux-verified.json`、`guest-io2/report.json`、`fat-verified.json`、`movie-check.json` 和 `SHA256SUMS`。低内存副本只验证独立 ARM 内核和主机队列，不是新 SMOD，25,228 B 不是系统峰值。全量 400 项、395 通过、5 项缺可选历史归档跳过；增加迟到 RAW 测试后 150 项专项全过。原始 `scope-tests.log` 有一次 Zig 缓存属主冲突，隔离非 root 缓存后 `isolated-build.log`、`scope-timing-final.log` 和 `full-tests.log` 通过。不要叠加统计。

## 458 A 已恢复，当时等待冷启动（2026-12-12 23:57；现已验收）

**取代 457 及之前的机身状态。用户授权单次恢复 A，已经执行，不要重复安装。** 持久包已从 B `75e5ea1df524a3cf` 换为 444 A `7817c2f5c288c090`，仅显示黑幕、原厂存片。回读时 RAM 仍是本次开机的 B，不能直接拍摄。先安全弹出、断开 USB、正常关机再同卡开机，待启动完成核对取景、菜单、回放、默认关闭及实际加载。未执行重启或拍摄，没有安装视频组合版。异常停测，不格式化或重复试拍。

安装前备份 B 四项和启动日志，直接空闲 7092/7160/7080 KiB，闪存可用 6688 KiB，接口没有报告电量百分比。安装器仅执行一次，退出 0，上传 169221 B，3526 行校验通过。独立回读四项分别与 451 的 A 长度和 SHA-256 相符。两份临时驱动已卸载，USBSTOR 已恢复。核验后把空标记还原为 `A6400_OFF.disabled`，改名前后 52 项摘要均与 454 备份相符，含 22 张 JPEG、21 张 ARW。私有回执 `photo-hardware-439/install-458/summary.json` SHA-256 `b60704773d18d3e801349ac42cecf6a28a7c1ccfb4fbde5ddf09ff69ddc929e9`；`status.json` 是释放外层保护之前的记录。

## 457 先用电脑导出，机身未动（2026-12-12）

**本节覆盖后文的操作安排。机身最后确认仍是 B `75e5ea1df524a3cf`，未禁用；开启曾黑屏、丢片，疑似重启，不再实拍。** 本轮只做本地开发、断网仿真和电脑备份只读验证，没有访问相机、原卡或 USB，未安装、回滚、发布或推送。下次需用户另行明确授权后，才考虑受保护地恢复单独 A。不能根据相同菜单名判断版本；重新核验备份、供电、禁用保护、直接空闲和空间，不沿用旧读数。独立回读前不解除外层保护。普通卸载不能恢复丢失照片或自动装回 A。

- **即用**：`artifacts/test-reports/guides-combo-457/desktop/Start.cmd`，选择电脑固定盘工作副本，另存 `Scope239`。7 张实拍备份（含 452 两张）完整中心像素一致，已裁 2 张拒绝，3 张仿真文件实写通过，原片不变。详见 [照片 457](PHOTO_SCOPE_239.md)。
- **待恢复**：同级 `recovery-A` 是原始 444 A `7817c2f5c288c090`，452 仅关、开各实拍一张通过；默认关、只画 2.39:1 黑幕、原厂存片。不再尝试 B 解析或老机内裁切。真机峰值和旧故障点仍未知。
- **禁止上机**：[组合版 457](MOVIE_SCOPE_235.md) `d92a4d5ae7baf9c5`，离线 126 项专项、升级 6 阶段、恢复 7 阶段、照片及一次单段后回拍通过。参考线可显示但仍有 0 字节 MP4，连续录像第二段有 REC 无对应编码启动。无模块单段也有失败。不据此判定真机同源或修好。下一步应为无模块、有效场景的双段对照，不重复试装。
- **私有证据**：`D:\A6400-Issue2-Recovery-20261212-352\project\artifacts\test-reports\guides-combo-457` 下 `verified-final.json`、`verify_457.py`、`windows-real-exports.json`、`scope-menu-tests.log`、`SHA256SUMS`。过去的保护动作、453 的单次授权和 456 的禁止打包等均是历史条件，不是本轮或下轮的安装授权。

## 456 原厂路径的取舍（2026-12-12）

**停止机内裁切试装，优先保留 A 构图辅助、原厂文件和机外裁切。没有切换机身。** 最后已知仍是 B `75e5ea1df524a3cf`，未禁用，勿复拍。A `7817c2f5c288c090` 仅是已经单独实拍通过的显示方案，不是当前安装状态。本轮未连接相机或原卡，未改产品、打包、安装、回滚、提交或发布。B 增量诊断包和 #3 组合版仍停测。

详见 [456 离线记录与复核](PHOTO_SCOPE_239.md)。5 组 10 对文件可核对；早期 `stock32-driver` 只做文件检查。其余 8 张中 5 张单次全宽，含 `wide-mounted` 一次 6000×2512；另外 3 张超时重试后仍缺条带，包括两张无裁切的原厂 3:2。不能由此推断 454 实机重启原因。现有原厂压缩输入不接受只缩目标高；已回放的传输块也不随目标起点移动。上游主窗口改变共享预览源。`SetTargetStillSize` 的媒体表选择不是裁切入口；`SetStillSize` 未现场命中。

除非有新的照片专属、编码前用户态入口及独立的原厂预览源证据，不再沿这两个分流后候选盲改。不能用改模拟器、虚报尺寸、重用 RAW 页或整图分配换通过。若继续离线研究，先以有纵向差异的受控输入验证主图和 RAW 预览视野，再看内存、实机授权和组合版；禁止依据合成色条或单次全宽解除停测。

## 455 优先研究原厂请求，仍不允许实拍（2026-12-12）

本节取代下方的实施和试拍安排。**454 的机身状态不变，仍是 B `75e5ea1df524a3cf`，未禁用。不要用它继续拍摄；不连接、不读取、不修改真机和原卡，不安装、回滚、打包或发布。** 已转向离线核实原厂 JPEG 编码前窗口，不继续做四个 B 变体。A 是单独通过过实拍的构图辅助，不是 2.39:1 文件裁切版。#3 同样停测。

先看 [455 实验及复核方式](PHOTO_SCOPE_239.md)。关键区别：原厂 L 16:9 仍传完整 6000×4000 YC，源起点 312，目标 3376。CCNR 的源窗口高度、输出高度和 Q12 起点须同步；只改高度会缩放。以 744 为绝对起点、2512 为高度时，原厂主缩放请求保持 1:1。`av-cam` 内部请求通过 GDB 临时调整，未找到现有 SMOD 可直接使用的等价入口，未改产品。不能由此确认或排除 B 黑屏根因。

主要阻塞是上游共享预览。`wide-stages` 已证明预览从 2512 行生成，旧实验再裁上下边距会重复裁切；私有预览已改为完整重采样。RAW 数据段与裁切标签、合成预览摘要对照通过，不证明真实 RAW 预览仍有原厂视野。另有分条重试和未覆盖列，不能只看 `result=captured`。后续优先验证能否在不改共用生产者、不占用 RAW 页的前提下保留原厂预览源，并确认用户态的照片专属调用时点；如果两者做不到，保留 A 的原厂文件路径，不能把实验等同于可安装版。

455 收尾：`verified-final.json` 汇总 17 轮，14 轮有 35 对可复核文件，3 轮保留失败；最终 `stock32-full-extent`、`wide-full-extent` 共两张原厂、四张开启，四张开启的分条均未观察到全宽。无裁切的 `stock32-stages-stock` 第二张也有同样缺口，不能归因于改窗口。先查仿真分条和上游预览，勿以合成文件通过为由复拍。清单及路径见照片说明 455。

## 454 B 开启后黑屏缺片，停止实拍（2026-12-12）

**本节取代下方试拍安排。机内仍为 B `75e5ea1df524a3cf`，未禁用。不得复拍 B、438、裁切版或组合版。** 用户报告冷启动和关闭拍摄正常；开启后写入卡顿、短暂黑屏，遮幅消失，回放缺片，约 10 秒后模块菜单再次出现。相比 452 仅新增一对 JPEG+ARW，均可完整解码，原有 41 份照片摘要不变。按用户拍摄顺序和回放推定保存的是关闭张。两份相机索引的可见文件名在拍摄前已含该编号，不能单靠索引判定落盘。未扫描未分配空间，保留原卡，不修复、不格式化、不继续写入。

只读取证：19:15:41 和 19:15:48 的机内 uptime 为 641.06 和 648.69 秒，反推本次系统启动约 19:05:00，早于 USB 接入约 83 秒。结合现象支持整机系统重新启动，但缺独立故障快门时标，不能仅凭 uptime 锁定快门与重启的因果关系。机内启动日志、RAM 模块及持久包核实为 B。照片 RAM 日志不存在，上一启动内核日志不可用。当前启动的可见内核日志未见 OOM、panic、看门狗或写卡错误；取证时 MemFree 3072 KiB 不是故障时余量。不能确认进入或完成三段解析，不能归因于内存不足。

B 不执行实际裁切，排查聚焦启用后的工作区、写入前回调、数据访问和同步解析耗时。未安装、未写卡、未改机内文件；临时驱动均已卸载，USBSTOR 已恢复，取证前后原卡 52 项摘要一致。私有证据在 `photo-hardware-439/failure-454/`。任何禁用、回滚、安装或再次真机操作均需单独确认。

离线复核：同一 B 模块在 443 的仿真开启张出现两次解析。三份成功保存的真机主图按算法计数，AC 循环为仿真主图的约 12.6–16.8 倍，不是实测耗时。故障张缺失，不能套用。见 [工作量对照](PHOTO_SCOPE_239.md)；#3 组合版同样停测。

## 453 已安装 444 B 只读解析版，待冷启动（2026-12-12 18:59）

本节优先。用户授权 A→B `75e5ea1df524a3cf`，只安装了一次。安装前直接空闲 6828/5808/5696 KiB，闪存可用 6688 KiB。安装器退出 0，另起连接核对四份启动文件长度和 SHA-256 均一致。此时仍是 A 在运行，直接空闲 5448 KiB 并非 B 的拍摄余量。两份临时驱动已卸载，USBSTOR 已恢复。工作盘恢复后再次核对 D 盘完整备份及原卡，再将空标记改回 `A6400_OFF.disabled`。改名后 50 项与 452 备份路径、摘要全部一致。最终私有回执 `photo-hardware-439/install-453/summary.json`，不要重装。

下一步先确认同卡冷启动后取景、菜单、回放和默认关闭。B 只解析，不裁切，不含视频。确认正常后按关闭、开启各一张分步验 L 16:9 单张 RAW+JPEG，检查写入耗时、黑幕恢复和回放；正常时保持开机再重连，以保留本次 RAM 日志。核对 B 包启动、模块摘要、本次 `diag-parse`、`parse-ok` 和失败记录，及原卡新增两对完整原比例文件。缺日志不能判解析通过，不能按 `parse-ok` 条数代替照片数。黑屏、缺片、重启或修复提示即停，不反复拍摄、不在写入时断电、不格式化。禁止自动安装裁切版或组合包。

## 452 A 版同卡实拍与文件核验通过（2026-12-12）

用户确认冷启动后取景、菜单、回放及默认关闭正常。按关闭、开启各拍一张，关闭写入不到 3 秒，开启耗时正常，回放正常，开启后拍完恢复取景仍保持上下黑幕。新增两组 JPEG+ARW，原 37 份照片内容摘要未变。两组 JPEG 主图和 EXIF 均为 6000×3376，ARW 数据段均为 6048×4024，LibRaw 0.21.4 完整解码无数据错误。各组的 JPEG 与 ARW 内嵌预览和缩略图解码后分别逐像素相同。不同快门不作 RAW 等值证明。

453 安装前核对到 `BOOT_OK package=7817c2f5c288c090 rev=2019`、RAM 中 A 模块和 core 摘要一致，模块日志有 `diag-guides`、`enabled`、`photo-grid`。未复现旧版黑屏丢片，仅说明本次 A 两张通过，不证明解析、裁切或组合版安全。原卡 50 项与 A 四份启动文件、旧启动日志已在电脑私有目录备份。用户已批准仅安装 B 只读解析版，不能重复执行安装器。

## 451 已安装 444 A 纯显示版，待冷启动（2026-12-12 18:13）

本节取代下方的安装安排。用户确认后由 438 升级到 A `7817c2f5c288c090`，只执行一次。旧四文件及日志已备份；安装前直接空闲 6416/5616/5600 KiB、闪存可用 6688 KiB。安装器退出 0，另起连接核对机内四文件长度和 SHA-256 全部相符。两份临时驱动均已卸载，USBSTOR 恢复。同卡复核通过后将空文件 `A6400_OFF.txt` 改回 `A6400_OFF.disabled`；改名后 46 项路径和摘要与 445 备份一致。私有回执 `photo-hardware-439/install-451/summary.json`。不要重装。

回读时 RAM 日志仍是本次启动跳过 438，不是 A 已加载的证据。未拍摄，未安装 B 或视频组合版。下一步同卡冷启动，先核对取景、菜单、回放、默认关闭和实际加载；屏幕同名不能区分版本。A 只显示遮幅，不裁切。确认正常后再按 444 方案逐张验证。遇黑屏、缺片、重启或修复提示立即停，不格式化、不反复试拍、不在写入时断电。旧版丢片原因和真实保存耗时仍未确定。

## 450 急停生效，尚未安装 A（2026-12-12 17:56）

新启动约 107 秒，438 日志 `SD_GUARD_KILL` 及 `MLV2_SKIP reason=sd_guard code=10`，RAM 未加载 core 和照片模块。直接空闲 6084、6160、6216 KiB，已达到安装内存线，当前闪存未测。临时驱动已卸载，USBSTOR 恢复，原卡 46 项内容一致，保留 `A6400_OFF.txt`。无需重复冷启动对照。待用户明确确认 A 仅显示版及供电，按安装流程重新核验余量、备份与保护；独立回读前不得解除外层保护。

## 449 旧版仍在运行，内存已回升（2026-12-12 17:50）

USB 已重连，uptime 与日志仍指向 17:28 左右的启动，早于 17:38 的标记改名。旧版 438 `SD_GUARD_OK`、`BOOT_OK`，尚未验证跳过扩展。直接空闲 7104/7160/7244 KiB，不能把回升归因于急停；当前闪存未核验。已恢复 USBSTOR、卸载两份临时 INF，46 项内容摘要不变。原卡 `A6400_OFF.txt` 保留，未安装 A。下次必须确认真正冷启动和跳过日志，安装前重新核验条件；不自行解除保护。

## 448 原卡已改名，等待重新开机验证（2026-12-12 17:38）

用户批准原卡急停对照。已将零字节 `A6400_OFF.disabled` 改名为 `A6400_OFF.txt` 并回读验证，其他 45 项大小和修改时间一致；没有安装 A 或改机内文件。下一轮不能沿用要求旧文件名的预检。等正常关机再开机、用户确认重连后，先只读核验本次 438 启动日志 `SD_GUARD_KILL` 和 `MLV2_SKIP reason=sd_guard code=10`，比较 uptime、MemFree、Cached 等；勿自动解除标记。440→447 首次直接空闲减少 2668 KiB，Cached 增加 2180 KiB，AnonPages 增加 772 KiB。不同启动条件，不能据此推断泄漏或缺片根因。

## 447 已重启，仍未达到安装线（2026-12-12 17:34）

仅重读 `/proc/uptime` 和 `/proc/meminfo`，开机约 293–297 秒，直接空闲 3060、3016、3044 KiB，三次均低于 3840 KiB。并非拍摄峰值，不能证明丢片由内存引起。USBSTOR 已恢复，两临时 INF 已卸载，原卡 46 项与 445 逐项一致。未安装 A、未改卡、未拍摄。不要再重复普通重启。下一步建议用户批准后启用原卡零字节急停标记做跳过加载对照，先核验启动日志和内存；未获授权不更名。详见私有 `photo-hardware-439/memory-447/`。

## 446 机内预检完成，暂不安装（2026-12-12 17:15）

用户已批准临时切换、只读预检和驱动恢复。7 个固件摘要及 4 个当前启动文件与历史一致，新读回副本通过。已恢复 USBSTOR，两个临时 INF 已卸载，原卡 46 项与 445 摘要一致。未安装 A、未改机内启动文件或原卡，未拍摄。438 照片 `5abc870c2e2926b7` 启动成功且未禁用；不要开超宽幅试拍。

直接空闲 3040 → 2828 → 1332 KiB，首读已低于 3840 KiB 安装线，末读在大量固件校验后。不是拍摄峰值或 OOM 证据。机内 `df` 不可用，未写 RAM 辅助程序，当前闪存可用量未核实。下一步安全弹出并正常关机，同卡重新开机后尽早连接，按最新授权先轻量复查，不重复全量固件读取来测安装余量。不得沿用旧闪存读数、清缓存、放宽门槛或自动安装。见本机私有目录 `photo-hardware-439/preflight-446/`。

## 445 用户已确认连接，原卡备份完成（2026-12-12）

本节优先。已核对 ILCE-6400 USBSTOR 身份、卷与 442 一致的文件内容。除 Windows 系统目录外 46 项共 777722121 B 已重新备份到本机私有目录 `photo-hardware-439/precheck-445/`，46 项摘要相同。未进入服务模式、改驱动、安装、写卡或拍摄。下一步为获准后的机身只读检查和启动文件备份，不复拍 438。444 两包追加的受限临时盘七阶段各通过，项目报告目录的 `verify.py` 已通过。

## 444 先同卡只读预检，不复拍 438（2026-12-12）

**本节取代下方有关换卡、旧包和立即拍摄的安排。** 用户选择沿用现有卡，批准离线准备 A、B。444 未读取相机、USB 或原卡，未安装、禁用、回滚或试拍；上次机身记录仍是 438 照片 `5abc870c2e2926b7`，组合未装。不要以旧连接通知代替本次就绪确认。只在用户确认同卡已连接、电量充足、无修复提示后开始新一轮只读预检。出现异常则停，不点击修复、不格式化、不继续写卡。

1. 上轮 442 的本地备份 46 项、777722121 B 及 441 的四份启动文件等价副本已复核。不是当前卡清单或扇区镜像，不含丢失的故障张。先再次备份并比对当前文件，不把无新增当作从未写入。若需要恢复故障张，保留介质，暂停一切写入。
2. 先核对机型、固件、存储及回退条件。包内 `build_backup_steps()` 主要是清理旧文件，并不备份。安装前保全四份启动文件、旧日志、保护状态和可能被清理的配置等。切服务、驱动变更、安装、急停标记改动均不是普通只读查卡；按授权分步处理。旧 440/441 脚本绑定旧包，不能复用。旧安装保护线至少 3840 KiB 直接空闲、1024 KiB 闪存可用，不代表拍摄余量。
3. 本地 `artifacts/test-reports/scope-acceptance-444/` 内先看 `验收交接.md`，用 `python -B verify.py` 复核。仅 A `7817c2f5c288c090` 先行；与 B `75e5ea1df524a3cf` 和旧 438 同名，必须凭包 ID、四文件摘要和加载证据区分。安装器本身会在同会话校验后解除内部禁用；独立回读未通过不得解除外层保护。普通回滚是卸载，不会自动还原旧包或照片。
4. 确认完成安装回读、冷启动与默认关闭后，方可按步骤验普通单张 RAW+JPEG。A 纯显示，B 只解析，均应保留原比例。A 通过后经单独确认才能进入 B；B 必须看到本次 `diag-parse`、`parse-ok` 且无失败，日志缺失只能记未证实。异常立即停。禁止 C、438 和组合实拍。USB 电脑遥控不提供全程机内日志。

## 443 仅离线隔离，继续停测（2026-12-12）

先看 [443 证据、诊断模式与 USB 边界](PHOTO_SCOPE_239.md)。已修正大于 16 KiB 的附加分配提交前余量回落、RAW 与待写元数据虚拟重叠，但没有证明与黑屏的因果关系。A 纯显示与 B 只读解析单版、C 一次性记录组合仿真成功；B 带视频、LUT 时内存不足，保留原图，**未通过解析**。诊断产物不是安装包，机身仍装 438。先保全原卡，不再复拍旧版本；若用户另行明确授权真机计划，先独立测试卡、确认基线和回退条件，再按风险递增安排，不能直接上 C。联机拍摄只能作为对照。

357 项中 352 通过、5 历史跳过；本次 8 对合成 RAW 数据段一致。A 带 `selp1650` 模型完成一次 30 帧录像后原比例回拍；无镜头时两次未进入菜单。常规开发照片模块 OFF 同载视频时三态菜单、LCD/EVF 和 90 帧解码通过。带裁切的反复录像回拍、纯 RAW 连续性、真实保存时间和重启原因未验。见 `artifacts/test-reports/scope-diagnostics-443/离线诊断与取证.md` 及 [视频复查](MOVIE_SCOPE_235.md)。

## 442 首张超宽幅未保存，停止实拍（2026-12-12）

优先于以下所有旧记录。440 已安装照片 `5abc870c2e2926b7`，441 独立回读成功。冷启动菜单正常，关闭状态约 3 秒保存。开启首张黑屏后黑幕消失，未保存该次 JPEG 和 ARW；唯一新文件对为用户确认的关闭基线。442 已备份并只读采集，USBSTOR 恢复，原卡未改，**未卸载、未禁用机身启动**。不复拍、不清卡、不安装组合 `39bb628725c6fea9`。用户已排除黑屏至重连期间人为关机、重启或拔电池。uptime 支持发生了非人为重启，缺失快门时标和上轮内核日志，不能断言具体时点或 OOM。参见 [443 离线隔离与 442 真机结果](PHOTO_SCOPE_239.md)。USB 联机拍摄不是日志透传。未经新授权不触碰机身或原卡，之后优先独立测试卡；诊断构建不是可用安装包。

## 438 本地离线候选，等待另行通知真机验收（2026-12-12）

优先看 `artifacts/test-reports/scope-review-438/`、[照片复查](PHOTO_SCOPE_239.md) 和 [视频复查](MOVIE_SCOPE_235.md)。照片 `5abc870c2e2926b7` 先行，组合 `39bb628725c6fea9` 后测。两包都不是稳定版。用户明确通知前不得连接、探测、读取、安装或操作相机。旧 d6 仅为此前档案所记，不要用旧版复拍。本轮未向 Fork 推送，以下 430 交付、分支提交、内存预算和验证结论为历史。

先读 438 的 `离线交付与验收.md`。组合包 `combo5` 四张 JPEG 和三张 ARW 验证通过，但相同条件的 `combo4` 内存不足，保留原比例，没有裁切。纯 RAW 第二张超时，单次录像后无照片，两次录像只生成一段；这些场景不能按通过处理。原厂仿真也出现类似异常，不代表机身无风险。真实写卡、RAW 稳定性、实际保存时间仍待验。记录每一张的写入灯时间、成对文件、回放、原始日志及冷启动行为。出现修复提示、缺 ARW、黑屏、卡死或裁切未生效时停止，不反复尝试或格式化原卡。

## 低内存候选交付，真实速度及连续录像后回拍照仍需验收（2026-12-12）

用户明确恢复自主开发并要求同步视频组合包。下方02:36暂停段为历史；相机保持断开，本轮未访问或安装。主功能b1a0cfa，后续夹具至9c21587；Fork照片5fe9018／视频087ca6f已推MadebyNight，最终文档另查Git。409照片模块12456B SHA6868d5e3cbbd6a3dde1ba2790838832c8370bb4e3d86d0ceb9981b068813a67f；照片包3731838597e4e54e、组合4d92c9b8b9b15e3e在411。434最终350项345通过5历史跳过，435Fork77专项通过，五真实图+432差分通过，416Fork六项重建全部相同。413/414各七启动恢复、412最终组合完整照片、419JPEG、420RAW、423内核、426视频三态/镜头模型显示/短片解码通过。交付430两个Windows候选与说明/摘要/独立校验，报告已同步H。所有仿真/测试已结束，容器停止保留，未删镜像或历史证据。详细看PHOTO_SCOPE_239.md顶部。

最终算法172B Plan+原地commit，128KiB PFN位图保护进程可访问驻留页，包括只写映射和RAW samples不在descriptor的情况；重复PFN拒绝。小共享段<=128KiB才私有化，所有失败点在commit前。391/396原地裁后缩略图尾部残留污染Sony预留区，清零后398/401及最终412通过。ARM16行23084937对161629302约7倍，不是10倍保存。334预算动态147456B，最坏655360B加约35KiB栈，非实测RSS。433严格REC切换证明录制ON/OFF中心不变，但第二次返回照片黑幕未恢复、快门未进header，整体error；完全原厂436第二段也未退出REC，未到拍照。此仿真边界不能冒充通过，明天必须真机验连续录像返回照片。没有真机新耗时、机身仍d6/照片OFF，Issue开放PR草稿，真实速度/稳定性未关闭。

## 用户明确暂停：开发与仿真已停止，真机验收留待明天（2026-12-12 02:36）

用户最新要求“先把任务暂停一下”，要断开相机，明天在确认开发与离线验证完成后再做真机验收。已向本地388测试Python发SIGINT，夹具finally退出guest；核对没有运行中的QEMU/测试/机身诊断进程。只保存断点，不自动继续开发或尝试重连相机。用户此前要求从内存解决、保存至少快10倍仍是目标，**尚未达到或实测证明**。本轮没有新安装或照片写入，机身仍d6。此前377/378诊断均已退出服务并恢复USBSTOR；381后续只读请求在设备预检即失败，未切换驱动/服务，电脑此后未列Sony USB设备。

当前产品WIP尚未提交/推送，4个文件：`photo_scope_239_lossless.c/.h`、`photo_scope_239.c`、`test_photo_scope_239_lossless.py`。主工程HEAD仍e9126d5，Fork照片3de756e/视频881eb51；原环境无关改动保留。暂停时源码另存D:/A6400-Issue2-Recovery-20261212-352/photo-low-memory-pause-20261212-389，检查pause-receipt.json中的SHA。不要拿旧385/387二进制冒充当前源码构建，不能将WIP直接装机。

新路径：先只读完整解析三段JPEG得到172字节Plan，包含最多四段熵码span与三个首DC修正；prepare失败不写source/plan，commit只按计划原地前移并改SOF，主图不再申请整图scratch/私有映射。三段全部prepare后，以`/proc/self/pagemap`与128KiB需求清零PFN位图检查RAW/元数据/段间别名；主图物理共享则拒绝，小共享缩略图/预览最多128KiB范围才用小双缓冲+mremap保留原始备份，所有可失败步骤在commit之前。真实334发现JPEG/RAW缩略图不同VA但相同物理offset17764000，不能省略私有化。PFN检查和并发/缓存一致性、RAW实际sample覆盖、所有权仍须进一步评审，不能凭本轮测试宣称安全完成。

算法WIP用11位短AC序列查表扫描，仍校验run/类别/EOI和输入先行距离；现为两个2048项u32序列表，未重建最终二进制/测最终stack。暂拒无restart但AC table>1的输入（需明确支持边界或恢复通用回退）。12位实验只少约2%指令却增加内存，已撤回；3字节refill实验指令更差已撤回。380最早原地版本五真实JPEG与旧算法逐字节相同；最新最终源码需重跑真实差分及完整回归。最后14项相关测试通过（原地prepare/commit、格式/截断、ARM ABI、PFN模拟及RAW不变/失败无副作用）；全量尚未运行。模块级PFN只为显式边界mock，不是完整真实硬件缓存/并发证明。

离线计数：基线16真实MCU行161629302指令，早期低内存37227783，11位序列约20540098（约7.9倍、没有包含整幅commit），**不能等同保存速度10倍**。380 report.json为早期codec主机prepare约0.15秒+commit约0.025秒，最新查表版本尚未完成同样五图计时。

报告都在D:诊断副本`project/artifacts/test-reports`，暂停时同步H:同名目录：382/385初版构建，383用了不存在busybox base64，结果不作通过；384改openssl后实际固件kernel pagemap可读，present项高位0x86…已核对。386首整机因MENU未启用而error，零照片，不是出片成功。387中间构建带较早四AC表/11位序列，388使用387开启with-lut重试；用户暂停时在原厂格式菜单`wait_guest(3)`中止，模块尚未加载/启用、无照片，report维持error，另加pause-receipt，不改原报告。380目录下多次arm脚本/结果需按source_sha区分。测试容器issue2-performance-run暂停后停止保留；无新镜像/依赖，容器清理仍遵守用户二次确认规则。

用户恢复后先核对工作稿diff和风险，继续离线完成新路径、真实JPEG字节/像素差分、PFN失败/共享页与原厂内核测试、实际包内组合/回放/冷启动及峰值内存/速度报告，再决定真机验收。相机已断开期间不反复请求重连；明天开发确认完成后再安排。Issue开放、PR草稿；远端最后仍是377/378内存拒绝断点，本轮WIP未同步远端。

## 最新断点：内存预检已完成，两个计时均未执行，先降低峰值内存（2026-12-12）

用户本轮允许RAM计时，但明确要求先确认是否有27.3MB。377只读预检：MemTotal112544KiB，MemFree10444/10344/10248KiB，无swap，Inactive(file)约31460KiB，三样本稳定，无新增major fault/allocstall/回收。原364的Free+Cached+Buffers−Shmem门槛会通过，但缓存可回收估算不能保证原厂余量，故整图27271168B双缓冲区测试没有执行、未上传helper。不要再按下方“等待批准364”执行，用户已批准且内存核对结果拒绝这条路径。

378尝试更小的既有CMN00009内嵌1920×1080预览，数据441856B/双缓冲892928B；沿用8024B既有同object程序，无新产品源码改动。执行前直接MemFree须9576KiB=872+512+8192，不计缓存；实际9280KiB，明确拒绝，`benchmark_attempted=false`，未上传/执行helper。不得降低门槛、清缓存或重复连接碰碰运气；没有任何本轮真机codec时间。两个会话最终restored=true，服务退出/两临时驱动清理/USBSTOR恢复，主进程未attach、机身仍d6/照片OFF/禁用不存在/SD disabled，原片未写。

记录334的三段页面总13258752B，旧d6 scratch+最终私有页约39776256B，371候选mremap后仍约26517504B；代码推导不是故障时实测，更不能断言OOM根因。371/e96候选暂停上机，下一步先离线降低峰值工作内存并保留RAW隔离和完整失败恢复。不要把PC三倍加速/QEMU成功当成真机可以承受。用户本轮许可不等于新安装许可。

证据D:/A6400-Issue2-Recovery-20261212-352/photo-memory-preflight-20261212-377及photo-small-benchmark-20261212-378，已逐文件hash同步H工程artifacts/test-reports同名目录。377含原始smaps/zoneinfo只在忽略目录保留，外传仅摘要。最后Git/远端同步以实际记录为准。本轮无产品源码修改、不需要重跑全量，只补诊断脚本语法、hash和真实状态核对。

## 最新断点：d6真机写入失败，性能候选离线验证中（2026-12-12）

此节优先于下方历史。用户真实复拍：两个ON JPEG已6000×2512/preview1920×803/thumb160×67，但出现长时间写入、写入未正确完成/数据修复及回放黑屏。351七份新增原片完整备份；CMN00007只有JPG、没有ARW，其余现存RAW6048×4024。总体真机验收失败，停止开启复拍，不能关闭Issue或交付稳定版。当前机身d6已运行7580字节修复模块（hash74a6…），照片最后OFF；/tmp/disable_hook不存在，SD为A6400_OFF.disabled。本轮没有新安装或改保护。351服务退出/临时驱动清理/USBSTOR恢复全部完成。

352离线profile定位逐位Huffman热点：CMN00009约8900万位读取调用、3162万位输出调用；五真实原片-Os纯算法约0.55–0.59秒PC CPU。新缓存/查表/无restart原码流批量保留约0.17–0.18秒，五张结果与旧算法逐字节一致。16行实际ARM样本161629302→43079752指令；样本不含整幅末尾复制，不当作总耗时。尚未证实原厂写入超时/内存压力是否也是故障原因，不要把事后dmesg无错当成排除。

修改目标为photo_scope_239_lossless.c、photo_scope_239.c、test_photo_scope_239_lossless.py及独立benchmark.c。后者补码流边界与mremap三段失败恢复。mremap将已有输出私有页移动到原地址，减少第三份整图分配/复制，完整备份保留到全部成功；移动后只unmap备份半区，避免释放别的线程复用空洞。新增单条44字节crop-ms累计阶段计时，未改原厂超时。355全量347项342通过5历史跳过，413.405秒。中间354/357版9280B SHA daacc…、候选6c68…已由356完整拍摄/363旧LUT组合/359内核/361七次持久恢复验证通过。

最终补lookahead marker边界`reader.available < 8`，拒绝EOI/restart前整字节垃圾，13项相关测试与370的144组旧新差分通过。369最终模块9392B SHA 3b60db7575e34da3d5557e748d3e0333a88794b1b2901d74647c1d15090f0f3f；371候选e96e414d1bd0cf08未安装。373最终实际旧LUT组合已captured：ON/OFF两JPEG两RAW/回放/关闭通过，RAW采样区相同；不能将中间版冷启动/七次恢复写成最终全部重跑。新报告D:/A6400-Issue2-Recovery-20261212-352/project/artifacts/test-reports并同步H工程。旧349候选停止上机验收。

下一步已具体准备364独立RAM benchmark（未执行、待用户确认），程序8024B SHA035f09c81d8930275bf2782e3e0cae49817611d53441d57c9ca8b63a4245ccfd，使用369模块同一object，372guest验证通过。只读既有CMN00009，卷内偏移725221376/13631488字节；Windows已逐字节核对原始卷读取SHA，执行时再次SHA核对不符即停。独立进程nice10、wall90秒、CPU60/65秒、内存27.3MB，执行前至少48MiB可回收内存；不attach im.elf、不写照片/持久启动，临时helper留RAM不自行删除。脚本D:/A6400-Issue2-Recovery-20261212-352/hardware-benchmark-20261212-364/run-benchmark.ps1，副本H artifacts/photo-performance-hardware-benchmark-ready-20261212-364。新增权限仅此RAM诊断，不等于安装新包或拍照许可。不能跳过具体程序授权直接执行。

电脑约00:19发生H:/I: USB工作盘掉线/NTFS延迟写失败，最后一次lossless源码变全零；已从D:提前备份的容器源码快照重建，恢复hash与掉盘前已测源码相同，已跟踪文本扫描无其他全零。原卡13份照片再次D:备份hash一致。旧issue2-padding-dev自动回收容器重启挂载失败后被Docker移除；现使用既有镜像issue2-performance-run（D:诊断副本/work只读、/reports可写、/cache只读，无网络），另外有启动入口参数错误已退出的issue2-performance-dev。不自动删除，清理须用户规则二次确认。QEMU两个模型补丁已重新应用，binary272fff…/model330f…与此前319相同。不要把电脑掉盘归因于相机写入失败。

本轮修复已提交主工程3bcd796、Fork照片8e8e6b9、视频依赖31cee1e，并推MadebyNight。374 Fork照片完整重建模块/guard/请求/helper与369一致，core保留原Fork适配；375相关13项通过。保留原环境无关改动。远端Issue#2正文/评论7627928832和PR#4/#5已更新真机失败与修复分支状态，均开放/草稿；connector暂时网络失败可用gh。只推MadebyNight Fork，不推PCIEARIA origin；不上传原片/固件/原始PSF2/maps。最后文档提交以Git实际为准；376仅离线候选/审查归档，任务未完成，待364确认及真实计时。测试已全部停止，容器保留待用户二次确认回收。

## 当前真机断点：d6b868d313c4701f已安装，等待用户冷启动复拍（2026-12-11）

用户明确“确认”新候选升级，350实际安装与独立回读全部通过。机身持久包已是`d6b868d313c4701f`，不是40a4f7c82ce6c7f5。四个现有启动文件新备份已逐字节摘要核对，安装前6672KiB可用，上传173422字节/3613块，安装器退出0、成功marker正确，独立回读四文件长度/SHA-256全部匹配。退出服务并清理本轮两个临时驱动后恢复USBSTOR；SD临时急停保护已改回`A6400_OFF.disabled`，机身禁用不存在。卡上28份原有JPEG/ARW已记基线。证据`photo-padding-hardware-install-20261211-350/summary.json`及同目录原始日志、四文件备份、sd-photo-baseline.json。

当前RAM照片仍为7548字节上一版，须物理冷启动加载7580字节修复版。下一步由用户安全弹出/断USB，正常关机完成再取电池等10秒冷启动；普通UI正常后L/16:9/单张RAW+JPEG按OFF→ON→OFF复拍三张，再保持开机/照片OFF连接USB核对实际JPEG与PSF2。新版本真实出片和回放仍未通过，不能关闭Issue。用户先前的相邻padding根因已修且离线全通过，不重跑研究。以下“候选尚未安装/机身仍旧包”均是350之前记录，不重复安装。

## 当前断点：padding修复离线验证全部通过，待新包上机复测（2026-12-11）

用户新一轮启动/按键/正常关机正常，Mods菜单约30秒出现但普通取景/按键正常。三张OFF→ON→OFF RAW+JPEG均为6000×3376，第二张JPEG没有裁切；用户确认取景黑幕正确。334已保存六份原片、当前模块hash、日志和完整PSF2，诊断不写机身并已恢复USBSTOR。实际运行的是7548字节新模块，不是旧RAM；照片最后OFF。

已证实拒绝点：PSF2 stage4/segment0，主图payload末端2b85aa04，4KiB末端2b85b000等于预览起点，32KiB范围到2b860000多碰20480字节。旧代码在重叠检查提前拒绝，VMA回退到不了。当前修改`photo_scope_239.c`复用完整range检查，32KiB失败时对4KiB重新核对，仍拒绝真实重叠/同页冲突。测试337旧代码红、338相关12项绿，340全量346项/341通过/5历史归档跳过。339完整新模块7580字节，SHA 74a6bb9cb8e409fc7c8b8b4acd13bcb68d2d83dde1bc4fdccae0ecdf8d394238。343 PSF原地址/maps的ARM检查及真实三JPEG/三个精确payload算法回放通过，但不等于机身出片成功。

342新模块完整两ON RAW+JPEG、OFF、冷启动/显示/LUT已captured，四JPEG/三RAW通过；345新包实际37220字节旧LUT组合也captured，三JPEG/三RAW、MENU/Fn/LCD/EVF/回放/OFF全部通过。346实际包七次持久启动/保护/回滚passed。347 Fork照片完整重建模块/guard/请求/SD helper一致，348对应12项通过。测试已结束，不重跑。容器`issue2-padding-dev`仍保留待用户规则清理，沿用既有镜像、无网络、/work只读、/reports可写、/cache只读。/tmp为noexec，后续确需使用时TMPDIR=/var/tmp，Zig缓存也放/var/tmp。341的两个现有QEMU补丁已应用，模型/binary摘要与319完全相同。

344候选d6b868d313c4701f相对当前机身40a4f7c82ce6c7f5只改PhotoScope239.mod，其他24个bundle成员不变。修复已提交主工程ab2c4bd、Fork照片568d066、视频依赖8563cf4，已推用户Fork。349交付目录含候选和审查ZIP，查delivery-verification.json核对实际摘要。新候选尚未安装；机身仍原包，禁用不存在/SD标记disabled。用户“可以继续”授权修复，受控新包安装按当前会话后续确认执行。真实JPEG成功后再查RAW回放来源，当前不做回放遮罩。旧原片和PSF2只在本地334保留，不推入仓库或交付ZIP。

## 之前的真机安装断点（已完成冷启动，以上方实拍失败为准）

用户已连接机身并明确“允许”安装新候选、移除机身禁用及改名SD禁用。332只读预检通过七个固件完整指纹、四文件新备份和22份SD照片基线。333/attempt-2实际安装器成功安装`40a4f7c82ce6c7f5`，173379字节/3613分块，退出0、成功marker正确；独立回读四个持久文件长度和SHA-256一致。机身`/tmp/disable_hook`已确认移除，SD空文件已由`A6400_OFF.txt`改为`A6400_OFF.disabled`。服务退出、两个临时驱动清理、USBSTOR恢复全部通过。不要继续沿用以下离线历史中的“禁用保留/本轮未访问机身”。

`photo-manual-hardware-install-20261211-333/summary.json`为独立汇总，原始证据在`attempt-2`。第一次仅本地UTF-8校验文件名错误，未启动安装；修正并在相同PowerShell核对25个文件后重试，失败证据不改。候选对r4只改照片7548字节和新guard，其他23个bundle成员相同。

当前RAM照片仍为旧r4的7148字节，用户必须断USB后正常关机、确认关机完成再取电池等待10秒冷启动，才能加载新版。下一步先保持超宽幅默认OFF，验按键/MENU/Fn/回放与正常关机，先收第一次结果再继续多次启动与L/16:9 OFF→ON→OFF实拍。不要在旧RAM状态启用照片模块。新模块真实功能、r4 JPEG拒绝及冷启动冻结是否消失尚未验证，不能宣称完成或关闭Issue。

## 最新结果：手动原厂16:9整轮319通过（2026-12-11）

自动比例切换研究已经停止。先使用用户手动选定的原厂16:9，再开启「超宽幅」。构建309的7548字节模块已完成319整轮：两张ON JPEG6000×2512、第三张OFF6000×3376、三份RAW6048×4024/1920×1080预览及采样区相同、LUT/MENU/Fn/LCD/EVF/回放/再次开启后冷启动OFF全部通过。报告`photo-manual-wide-final-20261211-319/report.json`为`captured`。冷启动第四张6000×4000来自新guest工厂3:2 Backup，不是同guest恢复设置测试。关闭时保留手动16:9已由第三张确认。

模块SHA-256为`f43854ddb7d82698c6f5765c1e296fdae39d9962397c72092a0791792d024569`。原始模块默认OFF，319未改auto-on标志。LCD边界61/419、EVF106/374通过，正确边界的OFF独立复核见`independent-display-check.json`。相关323为12项通过；新增测试后全量326为346项、341通过、5历史归档跳过，409.310秒。327验证仿真补丁反向/正向应用后模型逐字节相同。

312第二张错位已在完全无模块的原厂313/317复现，312-OFF与313第二张主图逐像素相同。317日志证明条带retry使累计5920而原厂SOF仍6000×3376。新补丁`integration/patches/qemu_tanz_header_geometry.patch`只修正QEMU SRAM整图合成宽度，318原厂双张和319产品完整回归均通过。当前模型SHA为`330fef15c77561d910f543363611ac849ec01b180528f1706adee4ba7c2e48b4`、binary为`272fff10459049e543a1e1e14b8663b9fa21af644a37345496fd81ff58e21531`。旧失败报告不改。

本地候选321的package ID为`40a4f7c82ce6c7f5`，保留原厂基础包的37220字节LUT；322从该bundle直接抽出的照片/LUT/core/guard组合已通过两张ON RAW+JPEG、回放、OFF第三张和全部显示检查，三份RAW采样相同。319使用37628字节开发构建LUT，与包内组合分别记录。324单张纯RAW、325独立JPEG均已通过。330使用本次实际包完成同一虚拟持久eMMC七次启动/保护/回滚，`result=passed`。没有必要重跑已通过场景。

手动16:9主功能提交为8ebc24d，Fork照片0c1065e、视频依赖c8d2efd，已推送用户MadebyNight Fork；Issue #2及PR #4/#5已同步方案与通过/待验边界。Fork当前视频分支干净。328完整重建照片模块/guard/请求/SD helper与主构建相同，329照片Fork全量340项、335通过/5跳过，386.620秒。照片Fork core保留自身适配，与主构建不同，不要混写摘要。保留已有无关环境改动，不推PCIEARIA origin。

交付目录为`artifacts/test-reports/photo-manual-delivery-20261211-331`，含Offline-Review源码/模块/证据ZIP及Manual16x9-Candidate安装候选ZIP，实际校验结果见`delivery-verification.json`。候选使用已验收主构建core，未将Fork不同的core替换进去。原厂固件和真机原片不归档。临时容器的清理状态以最终交付核对记录为准。

没有Sony USB设备、没有新真机验收，现有`/tmp/disable_hook`未解除。真机r4的JPEG拒绝和冻结根因仍未有新现场证明，不能关闭Issue或发布稳定版。当前报告和候选位于本地忽略的artifacts目录；最终需给出明确产物与剩余真机条件。

## 最新方案决定：手动原厂 16:9（历史进度，已由上方319结果更新）

用户明确同意采用更直接的使用流程：先在 Sony 原厂菜单选择 16:9，再开启「超宽幅」。模块不自动修改照片比例，也不在关闭时将用户的 16:9 改回 3:2。RAW 内嵌预览允许随原厂比例改变，RAW 原始尺寸、完整采样必须保留。以下旧记录中的“RAW 必须保留全幅预览”和“自动切换/恢复比例”不再作为要求。

原厂手动16:9对照 `photo-native-aspect-20261211-273`：JPEG6000×3376、预览1920×1080；RAW6048×4024，采样区SHA-256与3:2基准相同，预览1920×1080。当前源码已去掉失败实验中的自动比例ParamList请求，仅按用户选定的原厂比例计算黑幕。`photo-manual-wide-build-20261211-304` 完整构建通过，模块7452字节，SHA-256 `4c89a89d54c058706e9fb7bfd07b02be83a32e12c8f5b4b7870f039127916e9d`。相关11项测试303/307通过，307覆盖3:2/16:9几何并禁止模块发送设置请求。

手动16:9整机305因测试菜单游标错误未开启模块；306被错误的原厂比例枚举检查拒绝。当前已经移除该getter和启用检查，按原厂实际viewport限定黑幕几何。309完整构建模块7548字节，SHA-256 `f43854ddb7d82698c6f5765c1e296fdae39d9962397c72092a0791792d024569`；308相关11项通过，311全量345项/340通过/5历史归档跳过。310因模块开启前全黑拒绝；312使用当前构建LUT进行手动16:9组合，LCD61/419和EVF106/374黑幕检查通过，首张JPEG6000×2512、preview1920×803、thumb160×67。312整轮仍error：关闭后第二张JPEG3376高但main预览错位。原厂无任何模块的313两张对照复现完全相同的第二张错误，逐像素比较312-OFF与313原厂第二张主图相同，已归为仿真路径故障而非模块恢复。312独立文件核对见independent-file-check.json，两份RAW6048×4024/1920×1080预览，采样SHA均为583ef2b76d36748661c58bfc4d40d17e546ff14b7b7558a20fbcaf71d06a01f4。Fn/回放黑幕原检查误判原厂SteadyShot HUD，已限定排除x375..425且新增其他位置破洞拒绝测试，315相关11项通过。316为带模型日志的原厂两张对照，等待定位仿真编码的跨帧状态。自动切换研究已停止，295–300为诊断实验，301失败、302经SIGINT停止，均不能算产品验收。真机r4失败和冷启动问题仍待新现场，`/tmp/disable_hook`保留。

## 恢复后的当前状态（2026-12-11）

用户已经要求继续推进，以下“暂停交接”是历史记录。当前源码已完成照片原厂网格黑幕、控件销毁恢复、JPEG 页面回退和 PSF2 失败现场、公共 guard 信号顺序修复。没有新的真机验收，也没有解除机身 `/tmp/disable_hook`。

当前完整构建 `artifacts/test-reports/photo-grid-build-20261211-262`，照片模块 7,324 字节、SHA-256 `1c81a01d58682992f136be228cb654799357c245720b58eda6f5b96c2d3d378a`。guard SHA-256 `9881c9ee0ff21f97dbf4d5e5e185615f22152766f2fe901b61a203c8755dfe63`。正常加载报告 `photo-grid-final-20261211-263/report.json` 为 `captured`：原始默认 OFF 模块通过 LUT、两张 RAW+JPEG、MENU/Fn、LCD/EVF、回放、关闭恢复和冷启动默认 OFF，四份 JPEG/三份 RAW 完整核验；串口无异常监视器。

非 root 全量 `photo-grid-regression-20261211-264.log` 为 345 项、340 通过、5 项缺历史归档跳过，390.180 秒。`photo-grid-targeted-20261211-261.log` 28 项通过。较早 255/258/260 分别验证纯 RAW 单张、LUT 和 JPEG 单独模式，使用 7,312 字节照片候选及同一新 guard；当前模块另外增加视频状态守卫，不能混写其摘要。

照片实际控件为 `ACT_IconGridLine → PAS_Grid → GEN_Lines`，前面尝试的 `ACT_Marker_BI` 不在照片显示树。3 个 Hook 为 JPEG header、照片 grid 更新、grid destructor。LCD 原厂视口540×480原点50,0；EVF OSD视口640×428原点0,26。原厂 `setLineNum(0)` 会断言，恢复零网格要用可见数量0；销毁前撤销缓存引用，避免EVF/菜单切换后用旧对象。`getMovieModeStatus()` 为已核对的无参数原厂状态读取，视频模式跳过照片黑幕。ARM测试包含实际销毁 trampoline 的栈/寄存器/VFP回放。

PSF2 现场保存在 guest `/tmp_bt/mods/photo_scope_239.failure`，含 JpgInfo、EXIF、可选RAW描述符、当时maps/meminfo及长度/读取状态尾部，最多约74KiB，无图像payload。主机用 `python integration/tools/photo_scope_239_failure.py <文件>` 解析；短写、EINTR、写失败、读失败和截断均有测试。真机r4只有旧prepare日志，尚没有PSF2，不能推断已修好真机拒绝。

`mlv2_guard.c` 等待附加真正的SIGSTOP，转发更早的其他停止信号，处理EINTR和线程退出；旧任意停止就detach会留下晚到SIGSTOP。该缺陷离线重放可复现，但还不是两次真机冻结的已确认根因。两秒总等待在252拒绝并完整恢复已附加线程，已调整为有界十秒；新guard多个guest安装成功。

仍未完成：真机JPEG拒绝根因/新片对照、冷启动故障复测、LCD尽量铺满宽度、AF/触控、高速连拍、M/S/16:9和特殊模式、完整视频切换。247/257在照片开启前的原厂录制停止后黑屏或guest时钟停止；不当作照片模式隔离通过。248第二张纯RAW超时，255单张通过。259在guard前发生原厂kernel liro-kliro_48空指针异常；夹具已全程拒绝异常监视器，即使guest后来重启。所有失败证据保留。

候选安装目录 `photo-grid-candidate-20261211-265/A6400-PhotoScope239-Candidate` 只在本地构建，package ID `a08e460e6ad366aa`。`photo-grid-recovery-20261211-267/report.json` 为 passed：同一虚拟持久eMMC七次启动和恢复全部通过，含新guard、无卡/SD急停/损坏包/持久禁用/回滚。后续提交状态以实际Git为准，不要把该目录视为已通过真机的稳定版。

追加：270/271从265实际bundle抽出保留的旧37,220字节LUT、照片/core/guard运行，均因加载前格式菜单后全黑基线被拒绝，不能写成包内组合通过。完整265安装目录不发布；仅提供源码、已验证模块/guard、解析器与报告候选归档。263使用37,628字节当前源码构建LUT，二进制不同。Fork照片分支37180a9的268全量339项、334通过/5跳过，269完整重建通过，照片/guard/LUT与262相同。合入视频分支07406f6；主功能提交849aa0e。同步状态另查远端，不要向origin主上游推送。

## 以下为恢复前的暂停记录

更新时间为 2026-12-11。用户要求今天暂停，明天由另一个 Agent 接续。开发与仿真均已停止，当前工作未完成。

## 接手时先确认

- 唯一工程位于 `H:\workspace\A6400-Extra-Menu`。面向用户使用简体中文。
- 真机照片 r4 首测失败，不能继续沿用此前“已具备真机首测条件”的结论。照片 r4 与共享同一照片模块的组合 r2 暂停后续机身验收。
- 机身此前已通过服务模式写入并同步 `/tmp/disable_hook`，追加诊断再次只读确认存在。两次诊断均退出服务模式并清理临时 USB 驱动。本次恢复工作没有操作机身，也没有解除禁用。
- 暂停时 `docker ps` 为空。最后的仿真通过 SIGINT 停止，容器使用 `--rm` 并已回收，报告与导出照片保留在 H 盘。
- 本轮源码、测试和文档修改尚未提交或推送。远端 Issue/PR 的失败状态说明已经同步。
- 没有启动子代理。用户没有要求 Ultra 多智能体。另一个 Agent 明天读取本文件即可继续，不需要自动创建会话。

## 需求与真实失败

照片菜单名称为「超宽幅」，必须有独立开关，默认关闭、冷启动关闭。JPEG 实际居中裁成约 2.39:1，RAW+JPEG 中 RAW 保持完整采样与全幅预览，纯 RAW 仅辅助构图。关闭后恢复原厂行为，兼容 FilmSimLUT。

用户最新补充要求取景尽量铺满屏幕宽度，保持物体比例，上下裁切或不透明遮挡。用户提出可以研究原生 16:9 的显示布局，方案可自行判断。16:9 目前只是候选，尚无自动切换或缩放的可交付实现。

视频另为 2.35:1，菜单「视频宽银幕」，参考线、黑幕、关闭三态，只改变显示。照片、视频比例及开关须独立。

用户按关闭、开启、关闭先后拍摄三次 RAW+JPEG。主机检查得到三个 JPEG 全部为 `6000×4000`。开启时两条白线覆盖所有菜单页，退出菜单后仍只有白线。三次冷启动中第一次和第三次出现按键、切换及关机无响应，拔电池后曾恢复。

真实证据目录为 `artifacts/test-reports/photo-hardware-failure-20261210-r4`，追加现场为 `photo-hardware-diagnostic-20261210-r4`。六份 JPEG/ARW、三张屏幕照片和摘要均已备份，原文件保留。

机身记录的是 `prepare-failed`、段序号 `0`、主图地址 `0x2b420000`、长度 `0x00cce18b`，随后 `crop-failed`。旧日志没有更细拒绝原因。RAW 描述符也有记录，但没有拍摄当时该缓冲区的完整 VMA 和 JpgInfo 快照。拍摄完成后读到的 maps 不能证明拍摄时的映射范围。

三个真实 JPEG 在主机使用同一无损算法均能裁成 `6000×2512`，上边距 `744`，内部像素与原片一致。`real-jpeg-replay.json` 是主机算法证据。机身缓冲区拒绝原因仍未确定。

可读取的启动日志来自成功那次启动，包含 `FREEZE threads=190`、`RESUME count=190 result=0`、`BOOT_GUARD_OK`。没有失败冷启动当时的线程栈或完整启动记录。不得把冻结归因于 JPEG 写入速度，也不得把启动卡死标为已修复。

## Git 状态

主工程分支为 `main`，HEAD 为 `9c4a1047028a4dfd14c68fea8ac852bedd404cc7`，相对 `origin/main` ahead 34。

本轮及中断前留下的相关改动如下，均未提交。

| 文件 | 当前改动 |
| --- | --- |
| `v5-tab7/mods/photo_scope_239.c` | JPEG payload 完整页面回退、准备失败阶段编号、首次 marker 上下文诊断 |
| `v5-tab7/mods/photo_scope_239_guides.c` | 由直接写 OSD worker 改为原厂 marker UI 黑幕候选，整机未显示黑幕 |
| `v5-tab7/mods/photo_scope_239_trampoline.S` | 新 marker 分支及原厂横线绘制 prologue 的 trampoline |
| `v5-tab7/tools/build_tab7.sh` | 新增两个照片 UI Hook，原 header Hook 保留 |
| `test_photo_scope_239_lossless.py` | payload 页边界、邻接字节、原厂 UI 指令、trampoline ABI、黑幕截图拒绝条件 |
| `integration/tools/photo_scope_239_module_qemu.py` | 黑幕覆盖与中心可见性、菜单前后变化、记录显示失败后继续出片检查，最终仍拒绝失败 |
| `docs/integration/PHOTO_SCOPE_239.md`、`CHANGELOG.md` | 真机失败、禁用状态、候选与报告边界 |
| 本交接与配套提示词 | 用户要求的暂停记录 |

此前已存在的环境改动须保留，后续功能提交应排除这些文件。

```text
.gitattributes
.gitignore
README.zh-CN.md
.dockerignore
Dockerfile
docker-compose.yml
docs/integration/PLAN.md
integration/docker.ps1
integration/requirements.lock
integration/run.sh
integration/upstream-lock.json
integration/verify_build.py
```

Fork 工作区为 `H:\workspace\A6400-Extra-Menu-issue2`，本轮未修改，分支 `feat/movie-scope-235`、HEAD `a2e8873`。其 origin 仍指向 `PCIEARIA/A6400-Extra-Menu`，推送时须显式选择用户 Fork `MadebyNight/A6400-Extra-Menu`，不要误推主上游。

## 已做的候选修复与边界

JPEG 原路径优先替换包括原厂 `32 KiB` padding 的完整映射。候选在该范围不可用时，重新核对容纳 payload 的完整 `4 KiB` 页面，只替换通过检查的页面，相邻映射不覆盖。可读写、不可执行、RAW/元数据/JPEG 段重叠检查继续保留。合法页边界及三个临时申请、三个固定映射失败的恢复回放通过。这个合法输入修复尚未被证明对应真机当天的失败原因。

新的 `prepare-failed` 日志顺序为段序号、阶段编号、地址和长度。阶段 `1..9` 依次对应输入范围、元数据重叠、RAW 重叠、JPEG 段重叠、VMA、申请失败、JPEG 码流、EXIF 尺寸、输出容量。

UI 候选尝试复用 `ACT_Marker_BI`，Hook 为参考布局 `0x15b20654` 和 `0x15b4be60`。真实原厂指令在上下文 `0` 时走第一个分支、`1` 时走另一个分支。有界测试执行了这些原厂字节并验证 trampoline 的栈、保存寄存器、VFP 和 FPSCR。

但整机照片待机没有出现黑幕，首次 marker 诊断也没有出现。该入口尚未覆盖当前照片取景，不能只凭分支值认定照片/视频调用关系，也不能把 mock 绘制成功当产品验收。当前候选有三个 Hook，尚不能作为安装包交付。

快照检查要求上下接近不透明黑色，同时中间保留有变化的合成画面。全黑图会被拒绝。菜单开启前后变化超过 8% 会拒绝，该阈值可检出大面积覆盖，无法保证每个小像素都无残留。

## 本轮验证证据

路径均相对于 `artifacts/test-reports`。

| 证据 | 实际结果 |
| --- | --- |
| `photo-native-ui-20261211-214.log` | 有界 ARM 综合测试通过，包含页面、失败恢复与 UI 原厂指令 |
| `photo-safety-targeted-20261211-220.log` | 照片与视频相关 17 项通过 |
| `photo-safety-regression-20261211-223.log` | 非 root 全量 344 项，339 通过、5 项缺历史归档跳过，412.620 秒 |
| `photo-native-mask-build-20261211-218` | 完整 Tab7 构建通过，候选照片模块 6,748 字节，SHA-256 `f709af6373ab85ccd3e5fee38598d6eed5bbd9be4b083790e9c1691085b90e6c` |
| `photo-native-mask-20261211-217` | 默认关闭、真实菜单开启通过，未显示 LCD 黑幕，整体 error |
| `photo-native-mask-20261211-219` | 增加诊断和原厂 JPEG 缩放模型补丁后仍未通过黑幕检查，整体 error |
| `photo-native-capture-20261211-222` | 用户要求暂停时通过 SIGINT 中止，原 report result 为 error，不能报整轮通过 |
| `photo-native-capture-20261211-222/jpeg-independent-check.json` | 对中止前导出文件独立解码，ON 主图/EXIF `6000×2512`、预览 `1616×676`、缩略图 `160×67`，OFF 主图/EXIF `6000×4000`、预览 `1616×1080`、缩略图 `160×120`，合成预览误差检查通过 |
| 同目录 `pause-receipt.json` | 暂停原因、SIGINT、停止位置、显示失败及未执行的冷启动边界 |

222 的两份 ARW 已导出，但最后的 RAW 样本核对尚未执行。该轮已执行菜单开启、EVF/LCD、回放、关闭后第二张及再次开启。显示检查仍失败。中止发生在新冷启动 guest 的 `PackagedSession.__enter__ -> inventory.digest(sd)`，没有开始新的 guest，当前候选的冷启动结果为空。

全量 223 在 222 结束前已完成。其后只补了交接、状态文档和中止产物核对，没有继续修改功能代码。历史测试跳过项来自缺失的真机日志归档，不能写成全部 344 项通过。

## 环境与复现入口

Docker Desktop 本轮通过 `docker desktop start --detach` 启动，Engine `28.0.1`。既有镜像为 `a6400-analysis:ubuntu24.04`，未创建新镜像。临时编译、QEMU SD 和缓存放 `/tmp`，测试容器使用 `--rm`。H 盘报告和构建目录作为证据保留。

```text
/work       H:/workspace/A6400-Extra-Menu，只读
/reports    H:/workspace/A6400-Extra-Menu/artifacts/test-reports，可写
/cache      a6400-dev_dev-cache volume，只读
固件        /cache/firmware/a6400-v200/firmware.tar_unpacked
QEMU 输入   /cache/qemu-inputs/ilce6400-v200
bionz       /opt/bionz @ d0c8dd149ac19056814c11117a5ceca3329d9c11
QEMU        /opt/qemu
Python      /opt/venv/bin/python3
```

222 使用 `integration/patches/qemu_jpeg_decode_scale.patch`，在可丢弃容器写层增量编译 QEMU，原镜像未改。先前 217 没有该模型补丁。各 report 保存实际 QEMU 和 SA 模型摘要，不要混用结果。

本地主机 `artifacts/test-reports/scope-win-build-env/Scripts/python.exe` 缺少 Pillow，暂停时对 JPEG 核对的第一次主机尝试因此失败。随后复用既有 Docker Python 完成只读解码并写核验摘要，没有安装依赖。

完整构建使用 `OUT_DIR=/reports/<新目录>` 执行 `v5-tab7/tools/build_tab7.sh`。QEMU runner 要求 `build/loader`，需要复制 `mlv2/core.bin`、`mlv2/mlv2.req`，并将 `mlv2/mlv2_guard_compact.elf` 复制为 `loader/mlv2_guard_arm`。218 已有该目录。

222 的实际命令保存在终端历史，其 Python 参数为以下内容。

```text
/work/integration/tools/photo_scope_239_module_qemu.py
--firmware-root /cache/firmware/a6400-v200/firmware.tar_unpacked
--data-dir /cache/qemu-inputs/ilce6400-v200
--build-dir /reports/photo-native-mask-build-20261211-218
--out-dir /reports/选择新的报告目录
--shots 1 --raw-jpeg --menu-check --off-check --evf-check
--playback-check --cold-boot-check --timeout 240
```

长测试优先后台会话和短轮询，避免一次等待超过 60 秒。不要通过另一个连接争用现有 QMP socket。Docker stdin Python 必须加 `-i`，否则传入脚本可能未执行却返回成功。

## 远端状态

- 照片 PR #4 开放且为草稿，head `ca805ff7abf319e31b2b0c76fd84f540de7a9eec`。本轮已将标题和正文前置为真机失败复核，历史离线说明仍保留。[PR #4](https://github.com/MadebyNight/A6400-Extra-Menu/pull/4)
- 视频 PR #5 开放且为草稿，head `a2e8873afb6a8d1188ea944247565047b15e2213`，依赖照片分支。本轮已在正文前置共享照片模块失败及暂停验收说明。[PR #5](https://github.com/MadebyNight/A6400-Extra-Menu/pull/5)
- Issue #2 和 #3 均开放，本轮追加了真实失败、禁用和剩余问题。[照片更新](https://github.com/MadebyNight/A6400-Extra-Menu/issues/2#issuecomment-7593770055) · [视频更新](https://github.com/MadebyNight/A6400-Extra-Menu/issues/3#issuecomment-7593771675)
- 远端写入证据在 `photo-hardware-status-20261211-221/remote-update.json`。GitHub connector 写 PR 返回 403，随后使用工程已有授权的 `gh` 登录完成，没有重复要求用户授权。

## 明天的优先动作

1. 读取本文件、`git status`、实际 diff 和 222 的独立核验摘要。先明确保留哪些安全修复、如何替换尚未生效的 UI 候选，再列目标文件及 3–6 条计划。
2. 查明照片取景真实更新入口及菜单可见性，优先使用已核对的原厂 UI 对象和线程。当前 ACT_Marker Hook 未命中。保持原图几何，核对 16:9 或显示专用缩放方案的 RAW、AF、关闭恢复边界。
3. 根据新增阶段日志或可复现的完整 JpgInfo/VMA 现场，查明机身第一段 JPEG 的拒绝原因。现有页面回退只是已验证的合法输入修复，不能写成机身根因已确认。
4. 单独调查冷启动冻结，优先保留失败启动日志和线程状态。照片默认关闭时不应假定照片代码已经执行，公共 shim、guard 与基础模组也需要证据。保护启动禁用状态。
5. 对最终实现完成原始默认 OFF SMOD 的正常菜单、错误输入、内存失败、RAW 对照、菜单/Fn/回放恢复和冷启动验证。222 的冷启动尚未执行，可复用命令重新运行至完整结束。
6. 通过后再构建新交付包、按授权提交相关增量、移植用户 Fork 并更新草稿 PR。当前没有新的可安装交付 ZIP。保留原 r4/r2 和失败报告，不要覆盖历史证据或提交原始机身照片、固件及环境改动。

## Orca 中断说明

用户截图显示 Orca/Electron 网络、safeStorage 与监听器告警。只读核对确认 Orca 在记录的本地时间 `2026-12-11 00:00:45` 新建主进程。中断前最后的工具命令为固件只读反汇编、保存旧源码及三处本地编辑，没有发现重启 Orca 或结束其进程的命令。现有日志没有确定退出原因。不要把这些告警当作相机冻结根因，也不要为恢复仿真而停止 Orca。

配套提示词位于同目录 `PHOTO_SCOPE_239_NEXT_AGENT_PROMPT.txt`。任务工具的旧 complete 状态属于此前离线阶段，不能据此声称真机功能完成。此次暂停后以交接记录及用户后续指令为准。
