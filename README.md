# Skyward Recovery for Redmi K80 (`zorn`) — HyperOS 4 / Android 17

本项目基于上游开源项目 [kirklin/skyward](https://github.com/kirklin/skyward)（`v0.5.0`，GPL-3.0 协议）进行设备与系统适配，专为 **Redmi K80 (`zorn`)** 的 **HyperOS 4 / Android 17 (`NeoHyper 2.0.4.0` / `OS4.0.0.12.XOKCNXM`)** 打包构建并实机验证通过。

## 适用机型与系统

- **机型**: Redmi K80 (`zorn`, Snapdragon 8 Gen 3 / SM8650)
- **基础版本**: Skyward Recovery `v0.5.0`
- **适配系统**:
  - HyperOS 4 / Android 17 (`OS4.0.3.0.XOKCNXM`, `NeoHyper 2.0.9.0`)
  - HyperOS 4 / Android 17 (`OS4.0.0.12.XOKCNXM`, `NeoHyper 2.0.4.0`)

## 实机已验证功能

- 屏幕显示与触控（`panel_event_notifier`、`xiaomi_touch`、`focaltech_touch`，`enable_touch_raw=0`）
- `/data` F2FS 检查、挂载与 **FBE 解密**（多用户 `[0, 999]` 全量解锁）
- **Wi-Fi / WLAN**（全部 27 个内核驱动模块、CNSS 校准、`wpa_supplicant`、`ISupplicant/default` 与热点扫描）
- **USB MTP + ADB**（ConfigFS 复合设备正常工作）
- 线性马达触觉反馈（`qcom-hv-haptics`）
- 分区备份（EFS 与 Boot 分区备份正常，设置持久化保留）

## HyperOS 4 / Android 17 核心适配说明

1. **eSE / NFC 模块与设备节点权限（解密前置）**
   - 在 `config/zorn-OS4.0.0.12.XOKCNXM-NeoHyper.toml` 中加载 `nxp-nci` 驱动，并通过 `[[owners]]` 将 `/dev/nq-nci` 权限设为 `nfc:nfc (0660)`，确保 `secure_element` / OMAPI / `weaver-service.nxp-qti` 正常与 `eSE1` 通信。
2. **Wi-Fi 预加载 `rfkill.ko`**
   - HyperOS 4 内核中 `cfg80211.ko` 与 `qca_cld3_kiwi_v2.ko` 依赖 `rfkill` 符号。启动时通过 `[[service]]` 从 `/system_dlkm` 预加载 `rfkill.ko`，使 WLAN 27 个驱动模块全部正常加载。
3. **原生 `ISystemSuspend/default` V1 VINTF AIDL 桩服务 (`skyward_suspend_stub`)**
   - Android 17 的 VINTF 清单声明了 `android.system.suspend.ISystemSuspend/default`。解密提交密码时，`weaver-service.nxp-qti` 申请唤醒锁会等待该服务，若缺失会导致 `servicemanager` 阻塞卡在「正在验证」。
   - 由于系统自带的 `android.system.suspend-service` 依赖 Recovery 环境中缺失的 Android 17 符号与 APEX，[src/skyward_suspend_stub.c](src/skyward_suspend_stub.c) 仅依赖 Recovery 自身 `/system/lib64/libbinder_ndk.so` 与 `libc.so`，实现了 `ISystemSuspend` / `IWakeLock` V1 线协议并向 `servicemanager` 注册，彻底解决验证卡死问题。

## 刷入方式

1. 从 GitHub Releases 下载并**解压**对应当前系统版本的 `.zip` 压缩包，得到 `.img` 镜像文件（例如 `OS4.0.3.0.XOKCNXM` 对应 `skyward-v0.5.0-zorn-OS4.0.3.0.XOKCNXM-NeoHyper.img`）。
2. 在设备进入 Bootloader / Fastboot 模式后执行：
   ```bash
   # NeoHyper 2.0.9.0 (OS4.0.3.0.XOKCNXM)
   fastboot flash recovery skyward-v0.5.0-zorn-OS4.0.3.0.XOKCNXM-NeoHyper.img
   fastboot reboot recovery

   # NeoHyper 2.0.4.0 (OS4.0.0.12.XOKCNXM)
   fastboot flash recovery skyward-v0.5.0-zorn-OS4.0.0.12.XOKCNXM-NeoHyper-final.img
   fastboot reboot recovery
   ```

## 校验信息 (SHA-256)

### OS4.0.3.0.XOKCNXM (`NeoHyper 2.0.9.0`)

```text
4a604d78ca92a469f99ae85a04468e19a00ba73a635f6a57b439a3dec8790fb8  skyward-v0.5.0-zorn-OS4.0.3.0.XOKCNXM-NeoHyper.img
5136aa78b15e02817f8c6faecf3e3763bcc86d9f7235a6d88f3afae320a9028d  skyward-v0.5.0-zorn-OS4.0.3.0.XOKCNXM-NeoHyper.zip
```

### OS4.0.0.12.XOKCNXM (`NeoHyper 2.0.4.0`)

```text
1be14ae84aacbd5693b5dbf8c59713c6947547e7f4a01c8d7580725f3247f460  skyward-v0.5.0-zorn-OS4.0.0.12.XOKCNXM-NeoHyper-final.img
ac2170d54341aac9f8f5b80534b31fbf0b2d29266a98b5463023e2e28286657c  skyward-v0.5.0-zorn-OS4.0.0.12.XOKCNXM-NeoHyper-final.zip
```

## 复现构建

1. 使用 NDK / Clang 链接 Recovery ramdisk 中的 `libbinder_ndk.so` 编译 `skyward_suspend_stub`（目标架构 `aarch64-linux-android`）：
   ```bash
   clang --target=aarch64-linux-android34 -O2 -Wall -Wextra -fPIE -pie \
     src/skyward_suspend_stub.c -L<ramdisk_syslib_dir> -lbinder_ndk -o skyward_suspend_stub
   ```
2. 准备原厂 HyperOS 4 `recovery.img` 与官方 Skyward `v0.5.0` `zorn` 镜像，运行构建脚本：
   ```bash
   python3 scripts/build_final.py \
     --stock /path/to/stock_recovery.img \
     --official /path/to/skyward-v0.5.0-zorn-OS3.0.309.0.WOKCNXM.img \
     --config config/zorn-OS4.0.0.12.XOKCNXM-NeoHyper.toml \
     --stub ./skyward_suspend_stub \
     --out ./out/skyward-v0.5.0-zorn-OS4.0.0.12.XOKCNXM-NeoHyper-final.img \
     --zip ./out/skyward-v0.5.0-zorn-OS4.0.0.12.XOKCNXM-NeoHyper-final.zip
   ```

## 开源协议与致谢

- 上游项目：[kirklin/skyward](https://github.com/kirklin/skyward)
- 遵循 **GPL-3.0** 开源协议。
