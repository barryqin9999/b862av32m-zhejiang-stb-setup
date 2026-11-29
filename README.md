# 中兴 B862AV3.2-M 浙江版机顶盒维护脚本

## 项目用途

用于解除浙江版机顶盒对官方桌面和 DNS 的限制。通过已授权的 ADB，你可以把第三方 TV Launcher 设为系统默认桌面，卸载或停用不再使用的运营商组件，再按自己的需要安装和管理 Android TV 应用。脚本提供桌面安装步骤，其他应用可通过标准 ADB 安装。

## 推荐先直接试试

如果盒子已经开启 ADB，建议下载项目后先运行 `python stb_setup.py --verify`。macOS 或 Linux 可用 `python3 stb_setup.py --verify`。这个步骤只验证连接、型号、桌面和 DNS 状态，无需下载 TV Launcher APK。盒子没有被发现时，可加 `--address` 和盒子的局域网 IP。确认能连上后，去掉 `--verify` 进入勾选菜单。

## STB3.0 静态分析

项目包含 `stb3_static.py` 和 [静态拆解说明](stb3.0-静态拆解说明.txt)。如你自己持有原始 `stb3.0工具.exe`，可在本地运行 `python stb3_static.py "stb3.0工具.exe"` 核对 SHA-256，并查看该样本已验证的流程。这个步骤只读取本地文件，不连接盒子。

STB3.0 相关文件与本地位置的说明见 [stb3.0 文件夹](stb3.0/README.md)。

公开代码没有包含 STB3.0 的 EXE、拆出的可执行业务代码或其开调试报文。现有拆解只证明客户端发送数据，尚无盒端响应证据，因此 `stb_setup.py` 仍从已经开启的 ADB 连接开始。

## 使用条件

- 适用设备为 **中兴 B862AV3.2-M 浙江版（Android 9）**，使用场景是运营商固件锁定了 DNS 和官方桌面。B862AV3.1-M2 不在适用范围内。
- 在自己管理的盒子上提前开启并授权 ADB。电脑需安装 Python 3.9+ 和 [Android SDK Platform Tools](https://developer.android.com/tools/releases/platform-tools)，并让 adb 可从 PATH 找到。旧式 TCP ADB 若没有主机认证，请在隔离维护网络中使用。
- DNS 修正和原生服务停止要求脚本识别到已核验的固件，并且当前 ADB 会话具有已授权的 root 权限。DNS 修正目前适用于有线 DHCP。
- 如勾选安装桌面，从 [TV Launcher 1.6.2 原发布页](https://github.com/wiiguy/lightweight_androidtv_launcher/releases/tag/v1.6.2) 下载 `app-release.apk`，另存为 `tvlauncher-1.6.2.apk`，放到脚本同一目录。SHA-256 应为 `baf6bb4be96862054b07a90053eca1fa8d9c40eeed4f4d8cc65e2a34ca50eb32`。

## 使用方法

Windows 运行 `python stb_setup.py`。macOS 或 Linux 运行 `python3 stb_setup.py`。
可加 `--address` 和盒子的局域网 IP 直连，也可从已连接设备或已广播的 ADB 服务中选择。

输入编号切换勾选，回车预览，再确认执行。脚本先备份设备状态，再安装并核对 TV Launcher，随后处理运营商应用、网管与升级应用、DNS 及设置入口。首次安装桌面时，可用遥控器选择主页应用。语音助手默认保留。

`--verify` 执行只读检查，`--restore` 从本机备份恢复。备份包含设备标识以及网络快照，请仅在本地保存。更多操作见 [使用与恢复说明](stb_setup_说明.txt)。

## 当前范围

卸载针对 Android 用户 0，系统分区中的预装 APK 保留。原生服务停止和 DNS 修正属于当次操作。公开脚本尚未集成盒子端开机守护、预装应用防复装和手动网络配置的重启恢复。设置步骤通过原厂界面操作。
