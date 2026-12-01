"""每日战力分享：打开QQ入口即返回，不选择好友、不发送消息。

默认只读。--run 才点击；直接分享一次，不进入奖励页检查。
"""
import argparse
from pathlib import Path
import re
import subprocess
import time

from clear_stamina import (Adb, Vision, StopRun, UserStop, MumuElevationRequired,
                           DEFAULT_ADB, check_stop, resolve_adb)
from clear_stamina import mumu_manager, mumu_instances, mumu_serial, emulator_command
from recruit_daily import Recruit


GAME_PACKAGE = 'com.tencent.KiHan'
QQ_PACKAGE = 'com.tencent.mobileqq'


class ShareHandoffError(StopRun):
    """The QQ entry may already have been tapped, so do not repeat the share."""


def resumed_component(output):
    for line in output.splitlines():
        if 'topResumedActivity=' in line or 'mResumedActivity:' in line:
            match = re.search(r'\bu\d+\s+([\w.]+/[\w.$]+)', line)
            if match:
                return match.group(1)
    return None


class Share(Recruit):
    def console(self, *args):
        check_stop()
        executable = Path(self.adb.executable).with_name('ldconsole.exe')
        if not executable.is_file():
            raise StopRun('未找到雷电ldconsole.exe，无法关闭QQ标签；请手动关闭QQ。')
        result = subprocess.run([str(executable), *args], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=10,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode:
            raise StopRun('雷电关闭QQ操作失败；请检查并手动关闭QQ标签。')
        return result.stdout.decode('utf-8', errors='replace')

    def close_qq(self, source):
        if not self.adb.run:
            raise StopRun('只读模式禁止关闭应用。')
        manager = mumu_manager(self.adb.executable)
        if manager is not None:
            matches = []
            identity = self.adb.call('shell', 'cat', '/proc/sys/kernel/random/boot_id').strip()
            for row in mumu_instances(self.adb.executable):
                address = mumu_serial(row)
                if address == self.adb.serial:
                    matches.append(str(row['index']))
                elif identity:
                    self.adb.call('connect', address, scoped=False)
                    other = self.adb.call('-s', address, 'shell', 'cat',
                                          '/proc/sys/kernel/random/boot_id', scoped=False).strip()
                    if other == identity:
                        matches.append(str(row['index']))
            if len(matches) != 1:
                raise StopRun('无法唯一匹配MuMu实例；请手动关闭QQ标签。')
            index = matches[0]
            check_stop()
            print('关闭本次MuMu实例中的QQ。', flush=True)
            emulator_command(manager, 'control', '-v', index, 'app', 'close', '-pkg', QQ_PACKAGE)
        else:
            self.close_qq_ldplayer()
        self.verify_qq_closed()
        # QQ may cover the game even after the activity is brought forward.
        # Wait for it to close before restoring the game or touching its UI.
        if self.wait_for_game(4):
            return
        check_stop()
        self.adb.call('shell', 'am', 'start', '--activity-reorder-to-front', '-n', source)
        if self.wait_for_game(16):
            return
        if manager is not None:
            check_stop()
            emulator_command(manager, 'control', '-v', index, 'app', 'launch', '-pkg', GAME_PACKAGE)
            if self.wait_for_game(24):
                return
        raise StopRun('QQ已关闭，但尚未确认游戏恢复前台。')

    def close_qq_ldplayer(self):
        # Match the selected ADB serial; never assume instance zero or close all apps.
        matches = []
        for line in self.console('list2').splitlines():
            row = line.split(',')
            if len(row) < 5 or not row[0].isdigit() or row[4] != '1':
                continue
            serial = self.console('adb', '--index', row[0], '--command', 'get-serialno').strip()
            if serial == self.adb.serial:
                matches.append(row[0])
        if len(matches) != 1:
            raise StopRun('无法唯一匹配本次模拟器；未关闭其他实例，请手动关闭QQ标签。')
        print('关闭QQ程序及模拟器标签。', flush=True)
        self.console('killapp', '--index', matches[0], '--packagename', QQ_PACKAGE)

    def verify_qq_closed(self):
        for _ in range(16):
            check_stop()
            processes = self.adb.call('shell', 'ps', '-A').decode('utf-8', errors='replace')
            if not re.search(r'\bcom\.tencent\.mobileqq(?::[\w.]+)?\s*$', processes, re.M):
                return
            time.sleep(.25)
        raise StopRun('QQ进程仍存在；请手动关闭QQ标签。')

    def wait_for_game(self, checks):
        game_was_foreground = False
        for _ in range(checks):
            check_stop()
            game_is_foreground = self.foreground_package() == GAME_PACKAGE
            if game_is_foreground and game_was_foreground:
                return True
            game_was_foreground = game_is_foreground
            time.sleep(.25)
        return False

    def snap(self):
        check_stop()
        if time.monotonic() > self.deadline:
            raise StopRun('每日分享运行超时。')
        return self.adb.frame()

    def component(self):
        check_stop()
        data = self.adb.call('shell', 'dumpsys', 'activity', 'activities')
        return resumed_component(data.decode('utf-8', errors='replace'))

    def foreground_package(self):
        return (self.component() or '').partition('/')[0]

    def wait_for_handoff(self):
        for _ in range(24):
            package = self.foreground_package()
            if package == QQ_PACKAGE:
                return
            if package and package != GAME_PACKAGE:
                raise StopRun('分享跳转到未知应用；停止，不操作登录或其他应用。')
            time.sleep(.25)
        if self.foreground_package() not in (GAME_PACKAGE, QQ_PACKAGE):
            raise StopRun('未确认分享后前台是火影忍者或QQ。')

    def unwind(self):
        for _ in range(6):
            if self.foreground_package() != GAME_PACKAGE:
                raise StopRun('退出分享页面前，未确认火影忍者仍处于前台。')
            f = self.snap()
            if self.is_home(f):
                return
            if (self.vision.find(f, 'share_preview', (900, 15, 280, 100), .77)
                    or self.vision.find(f, 'share_profile', (40, 0, 300, 140), .77)):
                if self.foreground_package() != GAME_PACKAGE:
                    raise StopRun('点击关闭前，火影忍者已离开前台。')
                self.tap(1218, 32, '关闭分享或资料页面，返回主城')
            else:
                time.sleep(.35)
        raise StopRun('未确认返回主城；停止，不点击未知界面。')

    def profile_action(self, frame):
        find = self.vision.find
        if find(frame, 'share_weekly_title', (515, 143, 255, 54), .85):
            button = find(frame, 'share_weekly_confirm', (315, 630, 215, 88), .85)
            return ('weekly', *button[1:]) if button else None
        if find(frame, 'share_profile', (40, 0, 300, 140)):
            button = find(frame, 'share_button', (950, 90, 180, 120))
            return ('share', *button[1:]) if button else None
        return None

    def open_share_preview(self):
        action, x, y = self.wait_stable(self.profile_action, '个人信息分享按钮或本周忍道称号')
        if action == 'weekly':
            self.tap(x, y, '关闭本周忍道称号')

            def share_button(frame):
                state = self.profile_action(frame)
                return state[1:] if state and state[0] == 'share' else None

            x, y = self.wait_stable(share_button, '称号弹窗关闭后的分享按钮')
        self.tap(x, y, '打开战力分享预览')

    def run_once(self):
        f = self.snap()
        if not self.adb.run:
            print('只读检查：', self.vision.state(f)[0], '；没有点击或切换应用。')
            return
        source = self.component()
        if not source or source.partition('/')[0] != GAME_PACKAGE:
            raise StopRun('前台不是火影忍者；请切回游戏后启动。')
        self.must('home', (0, 580, 190, 140))
        self.tap(92, 45, '点击头像，进入个人信息')
        self.open_share_preview()
        self.must('share_preview', (900, 15, 280, 100))
        _, friend = self.must('share_friend', (1130, 580, 150, 140))
        try:
            self.tap(friend[1], friend[2], '仅打开QQ入口；不选择联系人、不发送')
            self.wait_for_handoff()
            self.close_qq(source)
            self.unwind()
        except (UserStop, MumuElevationRequired):
            raise
        except (StopRun, subprocess.TimeoutExpired, OSError) as error:
            raise ShareHandoffError(f'已尝试打开QQ入口，分享收尾失败：{error}') from error
        print('分享流程已执行一次，QQ已关闭并返回主城；未进入奖励页检查。', flush=True)


def run_task(adb, vision):
    Share(adb, vision, seconds=180, preview=False).run_once()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run', action='store_true')
    p.add_argument('--adb', default=DEFAULT_ADB)
    p.add_argument('--serial')
    args = p.parse_args()
    executable = resolve_adb(args.adb)
    adb = Adb(executable, args.serial, args.run)
    adb.select()
    print('从主城开始战力分享。Esc/Ctrl+C停止。', flush=True)
    run_task(adb, Vision())


if __name__ == '__main__':
    try:
        main()
    except (StopRun, subprocess.TimeoutExpired, KeyboardInterrupt) as e:
        print('已停止：', str(e) or 'Ctrl+C', flush=True)
        raise SystemExit(1)
