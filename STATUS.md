# 项目状态

最后更新：2026-12-11（Asia/Shanghai）

## 总体状态

阶段：**G6 达成（内置 238 GB NVMe 单盘 Windows 11 + GooglebookOS Android 17 双系统实机跑通，全部核心日常硬件就绪）**

- 已基于 Linux `6.18.60` + GooglebookOS v1.0.2（Android 17 `mica 16833189 / 286.R2`）在外置 64 GB SanDisk USB 3.0 启动盘上成功点亮并进入 **Xiaomi Book S 12.4** Android 17 横屏桌面。
- 内部 NVMe、Windows 分区、Windows ESP、UEFI 启动项及 Secure Boot **全程未被修改**。

## 已完成并实机验证

- **G1 内核与显示**：
  - `6.18.60-a51-android1+` 内核（`kernel-6.18-hybrid.config` + Book S 板级覆盖）；
  - DSI 7nm PLL 修复（`DIGTOP_PWRDN_B`）、单切片 Video-mode DSC 修复、`panel-himax-hx83121a` 面板驱动；
  - 5 项 Book S 板级补丁（Himax `HIMX1234` 触控 quirk、`xiaomi,book-12.4` UBWC HBB=15、`sc8180x-slpi-pas`、`sc8180x-videocc`、`xiaomi,book-12.4-sndcard`）；
  - QTI DPU 完整契约（`QCOM_DPU_CAPS`、CRTC `release_fence`、硬件过滤 UBWC、BT.601/709 SDR 色彩属性）+ Adreno 680 上游修复 + `0001-quiet-permissive-avc.patch`。
- **G2 Android 17 启动与图形栈**：
  - `libsdedrm.so` 主屏判断从 `eDP(14)` 适配为 `DSI(16)`，`vendor.hwcomposer` 与 `surfaceflinger` 稳定运行；
  - 禁用 `DRM_SIMPLEDRM` 使 `msm` 独占 `/dev/dri/card0`；
  - 默认 2560×1600 横屏（`ro.surface_flinger.primary_display_orientation=ORIENTATION_90`）与 `Xiaomi Book S 12.4` 机型标识；
  - `CONFIG_NVMEM_QCOM_QFPROM=y` + `CONFIG_QCOM_TSENS=y` 使 `vendor.thermal-hal` 正常启动。
- **G3 日常外设**：
  - **背光**：`pwm-backlight` 289 级平滑曲线（安全起亮下限 `650/3326` 防低亮度黑屏）；
  - **触控**：`i2c-qcom-geni` + `i2c-hid-of` + `hid-multitouch` + `/vendor/usr/idc/Vendor_4858_Product_121a.idc`（`touch.orientation = ORIENTATION_90`）；
  - **Wi-Fi & 蓝牙**：WCN3990 `ath10k_snoc` + `wlanmdsp.mbn` + SC8180X `*.jsn` + `pd-mapper`；
  - **音频**：WCD9340 + WSA881x 双扬声器 + `DMIC1` 麦克风录音（`sq2.audio=1`，适配 `Xiaomi Book 12.4` 声卡名，并修补 `audio-hal` 使录音直走同步 ALSA `proxy_read_with_retries`，消除 `MonoPipe` 静音插帧卡顿）；
  - **电源与时钟**：`QCOM_PMIC_GLINK` + `BATTERY_QCOM_BATTMGR` 充电/电量显示、`RTC_DRV_PM8XXX`（`/dev/rtc0`）；
  - **实体按键与休眠唤醒**：`pm8941-pwrkey` + `gpio_keys`（电源键短按熄屏/唤醒、音量加减、磁吸合盖检测）；
  - **重力传感器 / 自动旋转**：`QCOM_FASTRPC=y` + Book S 传感器配置与真实 `socinfo`（`hw_platform=CLS`, `soc_id=340`）+ 轴方向校准，四方向自动旋转实机正常；
  - **自动亮度（ALS）**：自研零 NDK 桥接方案（`a51_als_bridge.ko` 注册虚拟 `"spx-tcs3430"` IIO 设备 + `a51-als-feeder` 订阅 SLPI SSC `ambient_light` 并反演 `spx-tcs3430-golden.bin` 校准表），系统原生自动亮度实机正常；
  - **Type-C DP 视频输出**：`mdss_dp0` ↔ `usb_prim_qmpphy`、`usbprim-sbu-mux`、`aux-hpd-bridge` 开机 HPD 缓存重放、`pmic_glink_altmode` `mux==3`（USB3+DP 并发）补丁与 `spx-qmp-lifecycle.patch`，外接显示器实机点亮正常；
  - **前后双摄与后置自动对焦**：
    - `Build-A51Camera.sh` 构建 SC8180X `qcom-camss`、`camcc-sc8180x`、`i2c-qcom-cci`、`qcom_spmi-regulator` 与 Book S 传感器驱动；
    - **前置 5MP `GC5035`**（`CCI0 bus 1 @ 0x37` → `CSIPHY2` 2-lane）：修复 180° 翻转、`BGGR` 裁剪奇偶偏紫与硬件黑电平（`16 DN`），实机预览与拍照色彩正常；
    - **后置 13MP `S5K3L6`**（`CCI0 bus 0 @ 0x10` → `CSIPHY0` 4-lane）：修补 `spx-camera/userspace/provider` 独立设置后摄 `ANDROID_SENSOR_ORIENTATION=0°`，并驱动 `GT9769T` VCM（采用原厂 Windows 阻尼/谐振寄存器 `0x06=0x61, 0x07=0x39` + 16 条带亮度归一化 Tenengrad CDAF），实现远近静音自动对焦。
  - **EL2 + KVM + EL2 Wi-Fi + Venus 4K 视频硬解（GRUB 默认第 1 项）**：
    - `a51-el2launch.efi`（`slbounce`）+ `a51-qebspil.efi`（标准 PAS SMC + 原生 SC8180X `cmd-db`/`apps_rsc` RPMh 投票开启 `cx.lvl / mss.lvl / xo.lvl` + 预授权 `rmtfs_mem`）在 EL1 阶段完整预启动 `ADSP / CDSP / SLPI / MPSS` 四个 DSP 后切入 EL2；
    - Linux 在 EL2 下启用 **KVM VHE**（`/dev/kvm`），无损 attach 全部 4 个 DSP，WCN3990 Wi-Fi（`ath10k_snoc`）与蓝牙、电量、自动旋转、自动亮度全部在线；
    - `venus-core.ko`（`sq2_no_tz=1`，使用 `0x8c400000` 独立 `no-map` 区域 + SMMU SID `0x2342` + `full_image_video.py --ensure-venus-hooks` 补齐能力导出与休眠/PM 钩子）+ `venus-dec.ko` 与前后双摄完全共存，拉起 `sq2-omx`（`running`），向 Android 注册全部 5 项硬解：`OMX.qcom.video.decoder.{avc,hevc,vp8,vp9,mpeg2}`。

  - **G6 内置 NVMe 单盘双系统（Windows 11 + Android 17）**：
    - `A51-DualBoot-Installer.ps1`（Windows 11 原生 WPF 图形安装器）自动备份 GPT 与 UEFI 启动项，使用 Windows 原生 `Resize-Partition` 压缩 C 盘并创建独立 `A51ESP` + `super/metadata/misc/userdata`，绝不触碰原 Windows ESP；
    - 自研横屏 UEFI 图形双系统选单 `a51-bootmenu.efi`（音量键/方向键切换 + 5 秒自动启动 + GRUB 备用）；
    - 为 Linux 6.18.60 恢复 `&pcie2` 4-cell `iommu-map`（`0x1d00 / 0x1d01`），内置三星 NVMe EL2 秒进 Android 17，并固化首启 `Xiaomi Book S 12.4` 设备名与 `connect.rom.miui.com/generate_204` 网络连通性探测。
- **已实现待实机验证**：
  - **有线 USB ADB / MTP**：已在 `Build-A51Kernel.sh` / `dts/` 启用 `usb_prim_dwc3` `dr_mode = "otg"` + `usb-role-switch`（默认 `host`）与 `USB_CONFIGFS_F_FS`，修复 `usb_prim_qmpphy` 供电对调，并在 `apply-device-info` 注入 `sys.usb.controller=a600000.usb`（无线 ADB 正常）。
  - **触控笔 `ra9530-charger.ko`**：已通过 `Build-A51Stylus.sh` 集成 `CerteKim/ra9530-mainline` 驱动并在 `spx-sensors-boot` 自动加载。
  - **前后摄切换 CCI I2C 重试**：已同步 `linux-a51` `5d594896` 的 `gc5035`/`s5k3l6`/`gt9769t` 瞬态 CCI I2C 错误重试修复。

## 安全状态

- 未创建、缩小、移动或删除任何内部磁盘分区。
- 未格式化任何内部卷，未写入 Windows ESP。
- 未新增或删除 UEFI 启动项，未修改 Secure Boot。
- 专有厂商固件、Android donor 镜像和主机日志全部位于 `.gitignore` 忽略的 `artifacts/` 中，不入库。
