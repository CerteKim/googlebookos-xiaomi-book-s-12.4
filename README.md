# GooglebookOS for Xiaomi Book S 12.4 (`a51`)

将 **GooglebookOS（Android 17 `mica 286.R2` + Linux `6.18.60`）** 移植到 **Xiaomi Book S 12.4**（`TIMI TM2133` / Qualcomm SC8180X Snapdragon 8cx Gen 2 / Adreno 680 / 1600×2560 单切片 DSC DSI 面板）。

> **安全边界**：当前所有实机测试严格在外置 USB 启动盘上进行，**绝不触碰**机身内置 NVMe、Windows 分区、Windows ESP、UEFI 启动项或 Secure Boot。本仓库**不包含**任何专有厂商固件、Android 镜像或个人日志（均在 `.gitignore` 中忽略）。

## 实机硬件支持状态（外置 USB 启动 Android 17 桌面）

| 子系统 | 状态 | 说明 |
|---|---|---|
| 显示与横屏桌面 | ✅ 正常 | 1600×2560 单切片 Video-mode DSC 点亮，默认 2560×1600 横屏（`ORIENTATION_90`） |
| GPU 与图形合成 | ✅ 正常 | Adreno 680 + QTI DPU 契约（`QCOM_DPU_CAPS` / release fence / UBWC）+ QTI HWC/SDM（`libsdedrm.so` DSI 主屏补丁）+ Mesa Turnip/Vulkan |
| 背光亮度 | ✅ 正常 | `leds-qcom-lpg` 289 级平滑曲线 + 最低占空比防黑屏 |
| 触控屏 | ✅ 正常 | Himax `HIMX1234`（`0x4858:0x121a`）I2C-HID + `Vendor_4858_Product_121a.idc`（`ORIENTATION_90` 精准对齐） |
| Wi-Fi & 蓝牙 | ✅ 正常 | WCN3990 `ath10k_snoc` + `pd-mapper` + `wlanmdsp.mbn` + SC8180X `*.jsn`；**EL1 与 EL2 双模式均已打通**（EL2 通过 `a51-qebspil.efi` 原生 RPMh `cx.lvl / mss.lvl / xo.lvl` 上电 + `rmtfs_mem` 预授权） |
| 扬声器 & 麦克风 | ✅ 正常 | WCD9340 + WSA881x 双扬声器播放正常（`sq2.audio=1`）；内置 `DMIC1` 录音正常（`audio-hal` 同步 ALSA 直读补丁，绕过 `MonoPipe` 静音插帧） |
| 电池与充电 | ✅ 正常 | `qcom_pmic_glink` + `qcom_battmgr` 电量、充电状态、2S `7.7 V` 固定标称容量（`4945 mAh` / `38.08 Wh`）与实时充放电电流/功率（EL1 与 EL2 均正常） |
| 实体按键与休眠唤醒 | ✅ 正常 | `pm8941-pwrkey`（电源键短按熄屏/唤醒、长按关机菜单 + 音量减）+ `gpio_keys`（音量加 + 磁吸合盖 `SW_LID`）+ 守护程序 `a51-lid-kbd-watch`（合盖熄屏/开盖亮屏，息屏或合盖自动挂起磁吸键盘 `2717:5032` 关闭背光，已实机验证） |
| 温控与 RTC 时钟 | ✅ 正常 | `QCOM_TSENS` + `NVMEM_QCOM_QFPROM` + `vendor.thermal-hal`；`/dev/rtc0`（`pm8xxx-rtc`） |
| 重力传感器 / 自动旋转 | ✅ 正常 | `qcslpi8180.mbn` + `QCOM_FASTRPC` + Book S 传感器配置与 `socinfo` + 轴方向校准，四方向自动旋转正常 |
| Type-C DP 视频输出 | ✅ 正常 | `mdss_dp0` ↔ `usb_prim_qmpphy`、`usbprim-sbu-mux`、`aux-hpd-bridge` 开机 HPD 缓存、`pmic_glink_altmode` `mux=3` USB3+DP 并发与 `spx-qmp-lifecycle.patch` |
| 自动亮度（ALS） | ✅ 正常 | SLPI `STK3A5X` 光感（`ambient_light`）经 `a51-als-feeder` + `a51_als_bridge.ko` 桥接至 `sensors.spx.so`，系统原生自动调节亮度实机正常（已支持息屏自动退订 SLPI、亮屏 1 Hz `NoWakeup` 与 3% 变化死区节流） |
| 视频硬件解码（Venus） | ✅ 正常 | 默认 **EL2 模式**下 `venus-core` (`sq2_no_tz=1` + `full_image_video.py --ensure-venus-hooks`) + `venus-dec` 与双摄共存，预置 5 编码 XML 消除开机竞态，向 Android 稳定注册全部 5 项硬解（**H.264 / HEVC / VP8 / VP9 / MPEG-2**，`OMX.qcom.video.decoder.*`） |
| 系统原生录屏 | ✅ 正常 | `vendor.qti.hardware.display.allocator-service` 放行 `RGBA_8888 + VIDEO_ENCODER + GPU (0x10303)` 缓冲，通过 `c2.android.avc.encoder` 软编正常录制并保存 |
| EL2 & KVM 虚拟化 | ✅ 正常 | `slbounce` 切入 ARM64 EL2，内核启用 **KVM VHE**（`/dev/kvm`），GRUB 默认第 1 项启动 EL2（第 2 项保留 EL1 回退） |
| 前后摄像头 | ✅ 正常 | 前置 5MP `GC5035`（`CSIPHY2` 2-lane，色彩与黑电平校准）+ 后置 13MP `S5K3L6`（`CSIPHY0` 4-lane，`provider` 方向补丁 + `GT9769T` VCM 原厂阻尼参数与亮度归一化 CDAF 自动对焦） |
| 内置 NVMe 单盘双系统 | ✅ 正常 | Windows 11 图形化双系统安装器（`A51-DualBoot-Installer.ps1`，支持自定义大小 `A51SHARE` exFAT 双系统共享分区）+ 横屏 UEFI 图形选单（`a51-bootmenu.efi`，音量键/方向键切换 + 5 秒自动启动）+ 4-cell `pcie2` `iommu-map` + EL2 模式默认启用 NVMe APST（`25000 us`）与 PCIe ASPM L1.2（`powersupersave`），不修改原 Windows ESP，支持一键卸载扩回 C 盘 |
| TF 卡槽（microSD） | ✅ 正常 | 内核已启用 `CONFIG_MMC_SDHCI_PLTFM` + `CONFIG_MMC_SDHCI_MSM` + `CONFIG_MMC_CQHCI` 驱动设备树 `&sdhc_2`（`8804000.mmc`），在 `storage.fstab` 注册 `voldmanaged=sdcard1:auto`，并支持 `gbos.storage=mmc` 直接从 `mmcblk0` 启动 Android 17（已实机验证） |
| 触控笔（小米灵感触控笔） | 🧪 已实现（待实测） | Linux/Android 已识别 Himax 数字化仪 `/dev/input/event5`（`hid-over-i2c 4858:121A Stylus`，含压感/倾角/90° 旋转），已集成侧边磁吸无线充电与霍尔停靠驱动 `ra9530-charger.ko`（`scripts/linux/Build-A51Stylus.sh`，上游 `CerteKim/ra9530-mainline`，绑定 `pen_charger: charger@3b`），待实机验证满电笔配对与 Android 书写 |
| 3.5mm 耳机孔 | ✅ 正常 | WCD9340 MBHC（`normally-closed` 设备树配置）+ 零轮询静态守护程序 `a51-jack-watch` 监听 `/dev/input/event6`（`SW_HEADPHONE_INSERT`），插入/拔出 3.5mm 耳机时自动在双扬声器与 WCD9340 `HPHL/HPHR` 之间无爆音切换（已实机验证） |

## 已知限制与待适配项（TODO）

- **TF 卡（microSD）**：控制器与 `vold` 挂载配置已合入主线（`/sys/class/mmc_host/mmc0` 已上线），待有实体 TF 卡的用户实机反馈验证。
- **触控笔**：已集成 `renesas,ra9530` 驱动（`Build-A51Stylus.sh`）并自动随 `spx-sensors-boot` 加载，待实机验证磁吸充电唤醒及 `/dev/input/event5` 上报情况。
- **有线 USB ADB / MTP**：已将 `&usb_prim_dwc3` 切换为 `dr_mode = "otg"` + `usb-role-switch`（默认 `host`），修复 `&usb_prim_qmpphy` 的 `vdda-phy/vdda-pll` 供电对调，启用 `USB_DWC3_DUAL_ROLE` / `USB_CONFIGFS_F_FS` 并注入 `sys.usb.controller=a600000.usb`，待实机回归验证有线 ADB / MTP 与外置 USB 启动兼容性。
- **录屏硬件编码 & AV1 硬解**：系统原生录屏功能已修复可用，但 GooglebookOS 上游目前仅提供 OMX 视频硬解（`libOmxVdec.so`）、未提供 Venus 硬件编码器，因此录屏与录像目前走 `c2.android.avc.encoder` CPU 软编；SC8180X 硬件本身不支持 AV1 硬解。
- **录屏或开启悬浮窗时无法打开开始菜单**：Android 17 `mica 286.R2` 上游 `NexusLauncher`（`TaskbarOverlayController`）存在已知问题——系统录屏进行中，或存在获得「显示在其他应用上层（`SYSTEM_ALERT_WINDOW`）」权限的悬浮窗应用时，点击开始菜单无法弹出/会被立即收起；结束录屏或关闭对应应用的悬浮窗权限后可恢复（若偶发仍打不开，强行停止桌面启动器即可恢复）。
- **充电上限 80% 开关**：SC8180X 闭源 ADSP 固件不支持较新平台的 `BATTMGR_CHG_CTRL_LIMIT_EN` 停充指令，系统设置中的 80% 充电优化开关不会截断充电。
- **待机与亮屏功耗说明**：已启用内置 NVMe APST + PCIe ASPM L1.2（`powersupersave`）、空闲 USB 控制器 / xHCI 自动 Runtime PM、`a51-als-feeder` 息屏自动退订 SLPI 与 GPU/CPU 调频轮询节流；但 GooglebookOS 上游内核默认启用 `suspend.screen_only=Y`（未启用整机 `s2idle` 深度休眠）以防止 SC8180X 外设休眠睡死，息屏时仅关背光并进入 Android Doze（实测连 Wi-Fi 息屏待机约 `0.67 W` / 约 `2.1% / 小时`，长时间不用建议开飞行模式或关机）。此外，12.4 寸 2560×1600 Video-mode DSC LCD 无面板自刷新（PSR），最低亮度纯静态亮屏待机实测约 `1.7~1.85 W`，横屏（`ROT_90`）动态画面由 Adreno 680 GPU 走 `CLIENT` 合成（静态桌面时 GPU 自动 `suspended`）。
- **Surface Pro X 专属高级设置项**：「高级设置」中的触摸校准与下口 USB 模式为 Surface Pro X 专用节点，在 Book S 上提示不可用属正常现象。

## 基线来源

- Android 17 产品与用户态基线：[`lhf1a/googlebookos_surface_pro_x`](https://github.com/lhf1a/googlebookos_surface_pro_x)（固定提交 `f1f7a0c1ef6dc2737b447563132b741647c7f98b`）
- Xiaomi Book S 12.4 板级设备树与面板参考：[`CerteKim/linux-a51`](https://github.com/CerteKim/linux-a51)（固定提交 `61e80c87ac362012d0f5d0663eebe32468aa6091`）
- Linux 补丁与参考：[`CerteKim/zcc-aur`](https://github.com/CerteKim/zcc-aur)（固定提交 `7f12c4e7e3974c8fcbef0af0b71f2f40bb56cc2a`）

## 从源码构建（x86_64 Linux / WSL Ubuntu）

1. **准备依赖与内核源码**：

```bash
sudo bash scripts/linux/Prepare-A51BuildEnv.sh
bash scripts/linux/Fetch-A51KernelSources.sh
bash scripts/linux/Port-A51PanelDriver.sh
bash scripts/linux/Build-A51Kernel.sh
bash scripts/linux/Build-A51Als.sh
bash scripts/linux/Build-A51Power.sh
bash scripts/linux/Build-A51Stylus.sh
bash scripts/linux/Build-A51Camera.sh
bash scripts/linux/Build-A51VenusAndEl2.sh
bash scripts/linux/Build-A51Grub.sh
```

> `Build-A51Kernel.sh` 会自动应用全部 Book S 与 GooglebookOS 补丁：DSI PHY PLL 修复（`Port-A51DsiPhyFix.sh`）、单切片 Video-mode DSC 修复（`Port-A51DscFix.sh`）、5 项板级补丁（`Port-A51BoardPatches.sh`）、以及 QTI DPU 契约 + Adreno 680 + 静默 permissive AVC（`Port-A51QtiDisplayAndGpu.py`）。

2. **准备本地专有输入（不入库，放在 git 忽略的 `artifacts/` 下）**：
   - 将 GooglebookOS v1.0.2 官方 `generic.img` 与 `esp` 放到 `$WORK/donor-generic/`；
   - 从本机 Xiaomi Book S 12.4 Windows 恢复/驱动包提取高通固件到 `artifacts/firmware-dropin/qcom/XIAOMI/BOOK124/`（`qcdxkmsuc8180.mbn`、`qcadsp8180.mbn`、`qccdsp8180.mbn`、`qcslpi8180.mbn`、`qcmpss8180_nm.mbn`、`WLANMDSP.MBN`、`qcwdsp8180.mbn`、`ipa_fws.elf`）、上游 `a680_sqe.fw` / `a680_gmu.bin` 到 `artifacts/firmware-dropin/qcom/`、以及 SLPI 传感器配置到 `artifacts/firmware-dropin/sensors-a51/`。

3. **打包 8 GiB 外置 USB 启动镜像（或仅生成 ESP 热更新包）**：

```bash
# 生成完整 8 GiB GPT U 盘镜像（artifacts/images/a51-googlebookos-usb.img）
python3 scripts/linux/Make-A51GooglebookUsbImage.py

# 或仅快速重打 A51ESP 文件用于热更新已写好的 U 盘
python3 scripts/linux/Make-A51GooglebookUsbImage.py --esp-only
```

## 校验与测试

```powershell
# 项目结构与安全边界校验
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\validate-project.ps1

# GPT 镜像解析单元测试
python3 -m unittest discover -s tests -v

# 校验已生成的镜像 GPT 分区表
python3 scripts/verify_image.py artifacts/images/a51-googlebookos-usb.img
```

## 关键文档

- [最终生效设备树参考 (`dts/`)](dts/README.md)（`sc8180x-xiaomi-book-12.4.dts` 与 `sc8180x-xiaomi-book-12.4-el2.dts`）
- [项目状态](STATUS.md)
- [a51 内核与启动包 bring-up 记录](docs/a51-kernel-bringup.md)
- [GooglebookOS 迁移设计](docs/googlebookos-adaptation.md)
- [单盘双系统安全设计](docs/single-disk-dualboot.md)
- [项目计划](PROJECT_PLAN.md)
- [社区项目地址清单](REFERENCE_PROJECTS.md)

## 致谢

本项目站在多个优秀开源社区项目的肩膀上，衷心感谢以下项目与维护者的长期贡献：

- **[GooglebookOS on Surface Pro X](https://github.com/lhf1a/googlebookos_surface_pro_x)**（`kanoyami` 及全体贡献者）：提供 Android 17 `mica` 桌面用户态基线、QTI DPU/HWC/SDM 图形栈契约、音频与 SLPI 传感器运行时，以及 QMP Combo PHY 生命周期补丁。
- **[linux-a51](https://github.com/CerteKim/linux-a51) & [zcc-aur](https://github.com/CerteKim/zcc-aur)**（`CerteKim`）：提供 Xiaomi Book S 12.4 设备树（`sc8180x-xiaomi-book-12.4.dts`）、Himax `HX83121A` 面板驱动、单切片 Video-mode DSC / DSI PHY 修复以及 Book S 板级内核补丁。
- **[slbounce](https://github.com/TravMurav/slbounce)**（`TravMurav`）与 **[qebspil](https://github.com/stephan-gh/qebspil) / [qebspil-stdpas](https://github.com/CerteKim/qebspil-stdpas)**（`Stephan Gerhold`、`CerteKim`）：提供 SC8180X Secure-Launch EL2 引导框架与 UEFI ExitBootServices DSP 预启动驱动基线。
- **[linux-msm](https://github.com/linux-msm) 社区**（`pd-mapper`、`qrtr`、`hexagonrpc`）、**[surface-pro-x-sq2-linux](https://github.com/robertijtsma/surface-pro-x-sq2-linux)**、**[linux-mibooks12.4](https://github.com/bigsaltyfishes/linux-mibooks12.4)** 与 **[gaokun-android](https://github.com/gaokun3-dev/gaokun-android)**：在 SC8180X 主线内核、Adreno 680 驱动、高通保护域与主线 Android 适配方面提供了宝贵参考。
- **Linux Kernel、Mesa Freedreno / Turnip、GNU GRUB 与 AOSP**：构成底层内核、开源图形渲染与 ARM64 UEFI 引导基石。

更多参考项目与固定版本记录见 [REFERENCE_PROJECTS.md](REFERENCE_PROJECTS.md)。

## 许可协议

- 本仓库中的构建脚本、工具与文档采用 [MIT License](LICENSE)。
- 内核补丁脚本修改 Linux 内核源码的部分遵循上游 Linux 内核的 **GPL-2.0-only** 协议。
