# 火影忍者手游日常助手

通过 ADB 截图、OpenCV 模板匹配和模拟器输入，辅助执行清体力、福利站签到、每日分享、组织祈福与免费招财、丰饶之间、小队突袭、每日招募、任务集会所、积分赛及游戏内签到。

## 安装与运行

1. 在 Windows 上准备 Python 3.10+ 和启用 ADB 的模拟器。先在游戏中登录并进入主城，使用 1920×1080 分辨率。游戏界面、分辨率或阵容变化可能影响识别。
2. 在项目根目录运行 `python -m pip install -r requirements.txt`。
3. 运行 `python -B clear-stamina/clear_stamina.py --no-preview --adb "<adb.exe 路径>" --serial "<设备序列号>"`，先检查截图识别。可用 `adb devices` 查看当前设备序列号。
4. 双击「一键日常.cmd」，或运行 `python -B clear-stamina/daily_all.py --menu --adb "<adb.exe 路径>" --serial "<设备序列号>"`。输入编号选任务，`0` 执行全部，`00 2` 从第 2 项执行到最后。按 Esc 或 Ctrl+C 停止。

使用 MuMu 自动切换实例时，可省略 `--serial`。默认实例名为 `Daily`。在 PowerShell 中可用 `$env:NARUTO_MUMU_INSTANCES = 'Daily,Daily2'` 设置本次会话的实例名及执行顺序。菜单输入 `0` 会优先使用唯一正在运行的 MuMu 实例。可用 `--adb` 指定 MuMu 安装内的 ADB。独立脚本默认进行只读检查，显式传入 `--run` 后执行任务。

丰饶之间以天道佩恩的「百战」战斗界面为识别目标。装备进阶自带数字模板，可选的 PaddleOCR 回退由 `NARUTO_OCR_ROOT` 启用，目录内需有 `.venv/Scripts/python.exe`（安装 PaddleOCR 及其运行依赖）及 `models/official_models/PP-OCRv6_small_rec`。部分流程仍待新版实机复测。

## 隐私与许可

运行失败时，一键日常可能在 `clear-stamina/运行记录` 下保存游戏画面和错误信息。该目录已加入 Git 忽略列表，分享诊断信息前请检查是否含有账号或设备信息。

原创脚本以 MIT 许可发布。识别模板是裁剪后的第三方游戏或模拟器界面，其素材权利归相应权利人，本项目的 MIT 许可仅适用于原创代码。本项目与游戏及模拟器发行方无关联。
