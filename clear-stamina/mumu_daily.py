"""启动指定的 MuMu 实例，将已保存登录的火影忍者带到主城。"""
import os
from pathlib import Path
import subprocess
import time

import cv2

from clear_stamina import (Adb, MumuElevationRequired, StopRun, UserStop, check_stop, emulator_command,
                           mumu_info, mumu_manager, mumu_serial, resolve_adb)
from raid_daily import raid_match
from share_daily import resumed_component


INSTANCE_NAMES = tuple(
    name.strip() for name in os.environ.get('NARUTO_MUMU_INSTANCES', 'Daily').split(',')
    if name.strip()
)
GAME_PACKAGE = 'com.tencent.KiHan'


def find_mumu(requested_adb):
    if not requested_adb and os.name == 'nt':
        locations = emulator_command(
            'powershell.exe', '-NoProfile', '-Command',
            "Get-ItemProperty 'HKLM:/SOFTWARE/Microsoft/Windows/CurrentVersion/Uninstall/*',"
            "'HKLM:/SOFTWARE/WOW6432Node/Microsoft/Windows/CurrentVersion/Uninstall/*',"
            "'HKCU:/SOFTWARE/Microsoft/Windows/CurrentVersion/Uninstall/*' -ErrorAction SilentlyContinue "
            "| Where-Object { $_.DisplayName -like 'MuMu*' } "
            "| Select-Object -ExpandProperty InstallLocation -ErrorAction SilentlyContinue",
        )
        for directory in locations.splitlines():
            if directory.strip():
                folder = Path(directory.strip()) / 'nx_main'
                adb, manager = folder / 'adb.exe', folder / 'MuMuManager.exe'
                if adb.is_file() and manager.is_file():
                    return str(adb), manager
    adb = resolve_adb(requested_adb)
    manager = mumu_manager(adb)
    if manager is None:
        raise StopRun('找不到 MuMuManager.exe。请用 --adb 指定 MuMu 安装目录里的 adb.exe。')
    return adb, manager


def named_instances(manager, account=None, prefer_running=False):
    rows = mumu_info(manager)
    if prefer_running and account is None:
        running = [row for row in rows if is_running(row)]
        if len(running) > 1:
            raise StopRun('有多个 MuMu 实例正在运行。请只保留要执行的实例，再输入 0。')
        if running:
            return running
    if not account and not INSTANCE_NAMES:
        raise StopRun('请在 NARUTO_MUMU_INSTANCES 中填写至少一个 MuMu 实例名。')
    players = []
    for name in ((account,) if account else INSTANCE_NAMES):
        matches = [row for row in rows if row.get('name') == name]
        if len(matches) != 1:
            raise StopRun(f'MuMu 中需要有一个名称为 {name} 的实例，当前找到 {len(matches)} 个。')
        players.append(matches[0])
    if len({row['index'] for row in players}) != len(players):
        raise StopRun('配置中的 MuMu 实例编号重复。')
    return players


def mumu_control(manager, index, *action):
    check_stop()
    try:
        return emulator_command(manager, 'control', '-v', index, *action)
    except OSError as error:
        if getattr(error, 'winerror', None) == 740:
            raise MumuElevationRequired('MuMu 启动被 Windows 拒绝（740，要求管理员权限）。') from error
        raise


def is_running(player):
    return player.get('is_process_started') or player.get('is_android_started')


def instance_process_exited(pid):
    if not pid or os.name != 'nt':
        return True
    result = emulator_command(
        'powershell.exe', '-NoProfile', '-Command',
        f'$null -eq (Get-Process -Id {int(pid)} -ErrorAction SilentlyContinue)',
    )
    return result.strip() == 'True'


def shutdown_instance(manager, player):
    index, name = str(player['index']), player['name']
    last_pid = player.get('pid')
    current = next((row for row in mumu_info(manager) if str(row['index']) == index), None)
    if current and current.get('pid'):
        last_pid = current['pid']
    if current is not None and not is_running(current) and instance_process_exited(last_pid):
        return
    print(f'关闭 MuMu {name}，等待实例完全退出。', flush=True)
    mumu_control(manager, index, 'shutdown')
    end = time.monotonic() + 60
    closed_once = False
    while time.monotonic() < end:
        check_stop()
        current = next((row for row in mumu_info(manager) if str(row['index']) == index), None)
        if current and current.get('pid'):
            last_pid = current['pid']
        # MuMu can report Android stopped while the Windows shell is still exiting.
        closed = current is not None and not is_running(current) and instance_process_exited(last_pid)
        if closed and closed_once:
            print(f'MuMu {name} 已关闭。', flush=True)
            return
        closed_once = closed
        time.sleep(1)
    raise StopRun(f'MuMu {name} 尚未完全关闭。已停止切换账号，请检查模拟器。')


def ensure_exclusive(manager, target):
    others = [row for row in mumu_info(manager)
              if str(row['index']) != str(target['index']) and is_running(row)]
    for row in others:
        if row.get('name') not in INSTANCE_NAMES:
            raise StopRun(f'还有其他 MuMu 实例在运行（{row.get("name", row["index"])}）。请关闭后再继续。')
    for row in others:
        shutdown_instance(manager, row)


def launch_instance(manager, player):
    index = str(player['index'])
    try:
        mumu_control(manager, index, 'launch')
        return
    except MumuElevationRequired as error:
        print(f'{error} 请手动打开 MuMu 主窗口。脚本最多等待 90 秒，检测到后自动继续。', flush=True)
    end = time.monotonic() + 90
    while time.monotonic() < end:
        check_stop()
        rows = mumu_info(manager)
        if any(str(row['index']) != index and is_running(row) for row in rows):
            raise StopRun('检测到另一个 MuMu 实例正在运行，停止启动当前实例。')
        current = next((row for row in rows
                        if str(row['index']) == index and row.get('name') == player['name']), None)
        if current and current.get('info_source') == 'rpc':
            if not is_running(current):
                print('已检测到 MuMu 主窗口，继续启动实例。', flush=True)
                mumu_control(manager, index, 'launch')
            return
        time.sleep(1)
    raise MumuElevationRequired('等待 MuMu 主窗口超时。请先打开 MuMu，再运行一键日常。')


def foreground_package(adb):
    output = adb.call('shell', 'dumpsys', 'activity', 'activities').decode(errors='replace')
    component = resumed_component(output)
    return component.split('/', 1)[0] if component else None


def launcher_package(adb):
    rows = adb.call('shell', 'cmd', 'package', 'resolve-activity', '--brief',
                    '-a', 'android.intent.action.MAIN', '-c', 'android.intent.category.HOME',
                    timeout=5).decode(errors='replace').splitlines()
    if rows and '/' in rows[-1]:
        return rows[-1].strip().split('/', 1)[0]
    return None


def connect_instance(executable, manager, player):
    index, name = str(player['index']), player['name']
    # Re-read before launch, since the preceding account can take several minutes.
    rows = mumu_info(manager)
    other = next((row for row in rows if str(row['index']) != index and is_running(row)), None)
    if other is not None:
        raise StopRun(f'检测到 MuMu {other.get("name", other["index"])} 仍在运行或退出中，未启动 {name}。')
    current = next((row for row in rows
                    if str(row['index']) == index and row.get('name') == name), None)
    if current is None:
        raise StopRun(f'MuMu 实例 {name} 已变更。')
    wait_for_desktop = not current.get('is_android_started')
    if current.get('is_android_started'):
        print(f'MuMu {name} 已运行，检查当前游戏状态。', flush=True)
    if not current.get('is_process_started') and wait_for_desktop:
        print(f'启动 MuMu {name}，等待启动广告结束和 Android 桌面。', flush=True)
        launch_instance(manager, player)

    end = time.monotonic() + 180
    last_issue = '等待 Android 启动'
    adb = None
    while time.monotonic() < end:
        check_stop()
        state = next((row for row in mumu_info(manager) if str(row['index']) == index), {})
        if state.get('name') == name and (state.get('launch_err_code') or state.get('error_code')):
            detail = state.get('launch_err_msg') or state.get('launch_err_code') or state['error_code']
            raise StopRun(f'MuMu {name} 启动失败：{detail}')
        if state.get('name') == name and state.get('is_android_started') and state.get('adb_port'):
            address = mumu_serial(state)
            try:
                if adb is None or adb.serial != address:
                    device = Adb(executable, address, True)
                    device.select()
                    adb = device
                if adb.call('shell', 'getprop', 'sys.boot_completed', timeout=5).strip() == b'1':
                    package = foreground_package(adb)
                    if wait_for_desktop and package != GAME_PACKAGE and (
                            not package or package != launcher_package(adb)):
                        last_issue = 'Android 已启动，尚未进入桌面'
                        time.sleep(1)
                        continue
                    if package:
                        return adb, package
            except UserStop:
                raise
            except (StopRun, subprocess.TimeoutExpired) as error:
                last_issue = str(error) or 'ADB 暂未就绪'
                adb = None
        time.sleep(1)
    raise StopRun(f'MuMu {name} 启动超时：{last_issue}。')


def orange_mask(frame):
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    return cv2.inRange(hsv, (0, 176, 172), (24, 255, 255))


class GameStartup:
    def __init__(self, adb, vision, manager, player):
        self.adb = adb
        self.vision = vision
        self.manager = manager
        self.player = player
        self.close_mask = orange_mask(vision.templates['boot_close'])
        self.home_gray = cv2.cvtColor(vision.templates['home'], cv2.COLOR_BGR2GRAY)

    def reconnect(self):
        check_stop()
        row = next((row for row in mumu_info(self.manager)
                    if str(row['index']) == str(self.player['index'])
                    and row.get('name') == self.player['name']), None)
        if not row or not row.get('is_android_started') or not row.get('adb_port'):
            return
        if mumu_serial(row) != self.adb.serial:
            raise StopRun('MuMu 实例的 ADB 地址已变更，请重新启动流程。')
        try:
            devices = self.adb.call('devices', scoped=False, timeout=5).decode().splitlines()[1:]
            states = [line.split() for line in devices]
            status = next((row[1] for row in states if len(row) >= 2 and row[0] == self.adb.serial), None)
            if status == 'offline':
                self.adb.call('disconnect', self.adb.serial, scoped=False, timeout=5)
            if status in (None, 'offline'):
                self.adb.call('connect', self.adb.serial, scoped=False, timeout=5)
        except UserStop:
            raise
        except (StopRun, subprocess.TimeoutExpired):
            # The next read determines whether the transport has recovered.
            return

    def open_from_desktop(self, launcher):
        end = time.monotonic() + 20
        previous_ad = None
        closed_ads = 0
        while time.monotonic() < end:
            check_stop()
            package = foreground_package(self.adb)
            if package == GAME_PACKAGE:
                return
            if package == launcher:
                frame = self.adb.frame(fast=True)
                ad = self.vision.find(frame, 'boot_desktop_ad_close', (990, 75, 150, 70), .90)
                if ad:
                    point = (ad[1] + 38, ad[2])
                    if previous_ad and abs(point[0] - previous_ad[0]) <= 3 and abs(point[1] - previous_ad[1]) <= 3:
                        if closed_ads >= 3:
                            raise StopRun('桌面广告关闭多次仍未消失。')
                        print('关闭安卓桌面弹窗广告。', flush=True)
                        if foreground_package(self.adb) == launcher:
                            self.adb.tap(*point)
                            closed_ads += 1
                        previous_ad = None
                        time.sleep(1)
                        continue
                    previous_ad = point
                    time.sleep(.5)
                    continue
                previous_ad = None
                icon = self.vision.find(frame, 'boot_game_icon', (700, 55, 425, 204), .87)
                if icon and foreground_package(self.adb) == launcher:
                    print('点击安卓桌面上的火影忍者图标。', flush=True)
                    self.adb.tap(*icon[1:])
                    return
            time.sleep(.5)
        print('安卓桌面未确认火影忍者图标，尝试直接启动游戏。', flush=True)
        mumu_control(self.manager, str(self.player['index']), 'app', 'launch', '-pkg', GAME_PACKAGE)
        launch_end = time.monotonic() + 15
        while time.monotonic() < launch_end:
            check_stop()
            try:
                if foreground_package(self.adb) == GAME_PACKAGE:
                    return
            except UserStop:
                raise
            except (StopRun, subprocess.TimeoutExpired):
                pass
            time.sleep(.5)
        raise StopRun('未能在安卓桌面确认火影忍者图标，直接启动游戏也未进入前台。')

    def close_button(self, frame):
        region = orange_mask(frame[:160, 900:])
        best = None
        for scale in (.90, .95, 1., 1.05, 1.10):
            template = cv2.resize(self.close_mask, None, fx=scale, fy=scale,
                                  interpolation=cv2.INTER_NEAREST)
            _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED))
            if score >= .72 and (best is None or score > best[0]):
                h, w = template.shape
                best = score, 900 + x + w // 2, y + h // 2
        return best[1:] if best else None

    def state(self, frame, started):
        find = self.vision.find
        notice, point = self.vision.announcement(frame)
        if notice:
            return notice, point
        if raid_match(frame, self.vision, 'leave_question'):
            confirm = raid_match(frame, self.vision, 'leave_confirm')
            return ('raid_leave', confirm[1:]) if confirm else (None, None)
        if (raid_match(frame, self.vision, 'title') and raid_match(frame, self.vision, 'count_label')
                and (close := raid_match(frame, self.vision, 'close'))):
            return 'raid_close', (close[1] + 12, close[2])
        if (find(frame, 'boot_login_reward_title', (45, 0, 430, 145), .88)
                and (claim := find(frame, 'boot_login_reward_claim', (520, 550, 240, 110), .88))):
            return 'login_reward', claim[1:]
        button = find(frame, 'boot_start', (510, 569, 254, 85), .84)
        if button and find(frame, 'boot_logo', (52, 0, 259, 165), .84):
            return 'start', button[1:]

        home = find(frame, 'home', (0, 580, 190, 140))
        # Correlation on the city icon also recognizes it through a dark overlay.
        corner = cv2.cvtColor(frame[580:720, :190], cv2.COLOR_BGR2GRAY)
        city_underlay = home or cv2.matchTemplate(corner, self.home_gray, cv2.TM_CCOEFF_NORMED).max() >= .79
        if started or city_underlay:
            close = self.close_button(frame)
            if close:
                return 'close', close
            if not home and (find(frame, 'raid_dismiss', (470, 595, 365, 116), .85)
                             or find(frame, 'score_continue', (515, 597, 257, 76), .85)):
                return 'dismiss', (880, 638)
        return ('home', None) if home else (None, None)

    def wait_home(self):
        end = time.monotonic() + 150
        # Allow a late transition to settle after the last startup action.
        confirm_until = end + 8
        started = False
        previous = None
        home_since = None
        closed = 0
        login_reward_claimed = False
        read_failure = None
        action = None
        while time.monotonic() < confirm_until:
            check_stop()
            try:
                frame = self.adb.frame(fast=True) if foreground_package(self.adb) == GAME_PACKAGE else None
                if read_failure is not None:
                    print(f'ADB 连接已恢复，断开约 {time.monotonic() - read_failure:.1f} 秒。', flush=True)
                read_failure = None
            except UserStop:
                raise
            except (StopRun, subprocess.TimeoutExpired) as error:
                message = str(error).lower()
                if not isinstance(error, subprocess.TimeoutExpired) and not any(
                        fragment in message for fragment in ('offline', 'not found', 'error: closed')):
                    raise
                if read_failure is None:
                    read_failure = time.monotonic()
                    print(f'启动期间 ADB 暂时断开（{error}），正在重新连接当前 MuMu 实例。', flush=True)
                elif time.monotonic() - read_failure >= 20:
                    raise StopRun(f'启动期间无法读取游戏画面：{error}') from error
                try:
                    self.reconnect()
                except subprocess.TimeoutExpired:
                    pass
                frame = None
            if frame is None:
                previous = home_since = None
                action = None
                time.sleep(.7)
                continue
            state = self.state(frame, started)
            action, point = state
            if action == 'reconnect':
                raise StopRun('启动时游戏出现「重连提示」，请恢复游戏连接后再运行。')
            now = time.monotonic()
            if action == 'home':
                if home_since is None:
                    home_since = now
                elif now - home_since >= 2.5:
                    return
            else:
                home_since = None
            if now < end and state == previous and point:
                if action == 'login_reward':
                    if not login_reward_claimed:
                        print('领取登录奖励。', flush=True)
                        self.adb.tap(*point)
                        login_reward_claimed = True
                        previous = None
                        time.sleep(1)
                        continue
                elif action == 'start':
                    if not started:
                        print('点击「开始游戏」，使用当前保存的账号和区服。', flush=True)
                        self.adb.tap(*point)
                        started = True
                        previous = None
                        time.sleep(1)
                        continue
                else:
                    if closed >= 10:
                        raise StopRun('启动弹窗连续关闭 10 次仍未进入主城。')
                    message = {
                        'raid_leave': '确认离开小队突袭队伍。',
                        'raid_close': '关闭上次停留的小队突袭页面。',
                        'notice': '关闭已加载的游戏公告。',
                    }.get(action, '关闭游戏启动弹窗。')
                    print(message, flush=True)
                    self.adb.tap(*point)
                    closed += 1
                    previous = None
                    time.sleep(1)
                    continue
            previous = state
            time.sleep(.3)
        if action in ('notice_loading', 'notice'):
            raise StopRun('启动时游戏公告未能加载或关闭，尚未进入主城。')
        raise StopRun('启动后未确认进入主城，请检查是否需要重新登录或有未识别的弹窗。')


def prepare_instance(executable, manager, player, vision):
    adb, package = connect_instance(executable, manager, player)
    try:
        startup = GameStartup(adb, vision, manager, player)
        if package == GAME_PACKAGE:
            print('游戏已打开，继续当前进度。', flush=True)
        if package != GAME_PACKAGE:
            launcher = launcher_package(adb)
            if package == launcher:
                startup.open_from_desktop(launcher)
            else:
                print('Android 已就绪，打开火影忍者。', flush=True)
                mumu_control(manager, str(player['index']), 'app', 'launch', '-pkg', GAME_PACKAGE)
        startup.wait_home()
    except (StopRun, subprocess.TimeoutExpired, OSError) as error:
        error.diagnostic_adb = adb
        raise
    return adb


def restart_game(adb, manager, player, vision):
    index = str(player['index'])
    current = next((row for row in mumu_info(manager)
                    if str(row['index']) == index and row.get('name') == player['name']), {})
    if (not current.get('is_android_started') or not current.get('adb_port')
            or mumu_serial(current) != adb.serial):
        raise StopRun('当前 MuMu 实例或 ADB 地址已变化，无法安全重开火影忍者。')
    mumu_control(manager, index, 'app', 'close', '-pkg', GAME_PACKAGE)
    startup = GameStartup(adb, vision, manager, player)
    startup.reconnect()
    end = time.monotonic() + 10
    while foreground_package(adb) == GAME_PACKAGE:
        check_stop()
        if time.monotonic() >= end:
            raise StopRun('未确认火影忍者已退出前台，停止重开。')
        time.sleep(.4)
    mumu_control(manager, index, 'app', 'launch', '-pkg', GAME_PACKAGE)
    startup.wait_home()
