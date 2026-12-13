# PhotoScope239 当前交接

## 466 离线诊断：已找到两类漏报条件，实机根因未定（2026-12-13）

**机身仍按 465 记录：461 `70f26e335c67d07f`，保留 A `7817c2f5c288c090`。** 用户实拍的裁切副本存在且中心像素正确，Mods 误报“无副本”，原厂回放只有原片。本轮未改产品、未打新包。无新授权不接触机身、USB、原卡、驱动或数据库，不安装、推送、发布、关 Issue。#3 组合版仍未放行。

先读 [照片 466](PHOTO_SCOPE_239.md) 和 `D:\A6400-Issue2-Recovery-20261212-352\project\artifacts\test-reports\scope-native-466\REVIEW.md`。从项目根运行 `python -B D:\A6400-Issue2-Recovery-20261212-352\project\artifacts\test-reports\scope-native-466\verify.py`，需同级 460 合成件。`SHA256SUMS` 自身摘要 `d1bb655711b117c16fda5de8e956e96e893d3925eeeefb39b93aca59f621b93a`。Windows 和 Linux 均复核 200 项清单、12 轮、11 份串口日志、75 帧；本地 461 TAR 另在 Windows 核对。`stock-2`、`dated-1` 首帧过暗，`exfat-1` 监视器超时，`exfat-2` 内存保护提前停止。看 `stock-4` 短表，不把 `stock-1` 无输出、`stock-3` 长表溢出、pins 溢出或 `rc=1` 当成对象缺失或导入结果。

- 独立回放：先对比 `wide-1` 的 `stock-play.png`、`viewer.png`、`closed.log` 和 `dated-2`。合成 exFAT 上能拍后播放，也能读预置数字日期目录。`paths.json` 是主机测试，不是实卡盘符证据。B 保存只查 A，或 A 已找到候选但后续枚举失败，都会报未找到。优先离线验证同代已提交路径、长度与 CRC 的只读入口，以及换卡、关闭、下一拍失效和错误区分。不要放宽内存保护或跨卡找旧片。
- 原厂回放：`contracts.json` 核对 771 个 accessor 实例、1023 条资源关系和 218 条 DMM 尺寸。监视命令绕过正常导入前置步骤，不能靠补参数、手改数据库或占用下一编号解决。继续找上层创建、等待和归还资源的正常方式，验证取消、重名、低内存与续拍后再考虑接入。`thumb-1` 仅大图可见，黑格不是通过。

## 465 原厂回放研究，461 已实拍另存但回放未通过（2026-12-13）

**本节覆盖下文的机身状态。** 464 已完成 A → 461 `70f26e335c67d07f` 单次安装及回读，不要重复安装。保留 A `7817c2f5c288c090`。安装回执 `D:\A6400-Issue2-Recovery-20261212-352\photo-hardware-439\install-464\summary.json`，SHA-256 `8781f8bff9657032e26f7f4cee28eda5725626d4f3fdcaa0b3defa36cd1ca082`，记录的是安装结束、冷启之前。随后用户确认默认关、单张 JPEG 关开各一拍正常，开时约两秒、黑幕恢复；原厂回看原片，Mods “已另存”但回放报“无副本”。先前只读核对副本 6000×2512、CRC32 `fc5f38b3`、逐像素匹配。没有新一轮真机授权，不操作相机、USB、驱动、原卡或数据库，不安装、推送、发布、关 Issue。#3 组合包仍未放行。

先读 [照片 465](PHOTO_SCOPE_239.md) 和 `D:\A6400-Issue2-Recovery-20261212-352\project\artifacts\test-reports\scope-native-465\REVIEW.md`。从项目根运行 `python -B D:\A6400-Issue2-Recovery-20261212-352\project\artifacts\test-reports\scope-native-465\verify.py`。旧 `indexed-*1` 是跨卷复制索引的失败对照，不用来判定副本兼容性；`cold-control` / `cold-sibling` 才是同卷冷启动。`stock-menu` 证明虚拟卡经原厂主动恢复索引后能回放两项，不是自动入库方案。不要指导用户在实卡重建。

优先研究原厂单张导入的状态与资源前提；取景、回放两组 `BeginImport` 均失败，未证明可无损处理重名、续拍号、取消、掉电及低内存。先只在合成卡复现正常导入及退出，再考虑接入，禁止直接写 `AVF_INFO`、抢占下一编号或在原厂写入回调内做 I/O。独立回放先保留；`scope_album_select` 的枚举异常与空相册被合并，真机误报的具体分支未知。记录时分开原片提交、副本落盘、原厂日期索引、缩略图和独立回放。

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
