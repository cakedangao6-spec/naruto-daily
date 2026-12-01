"""社区福利站自动签到：房子→福利站→签到→知道了→关闭回主城。

默认只读。--run才点击。支持从主城、社区、福利站、签到/成功弹窗继续。
"""
import argparse
import subprocess
import time

import cv2

from clear_stamina import Adb, Vision, StopRun, DEFAULT_ADB, check_stop, resolve_adb
from recruit_daily import Recruit

ENTRY_SCAN_INTERVAL = .1
ENTRY_OPEN_TIMEOUT = 4


class Signin(Recruit):
    def snap(self):
        check_stop()
        if time.monotonic() > self.deadline:
            raise StopRun('自动签到运行超时。')
        return self.adb.frame()

    def find(self, f, name, roi=(0, 0, 1280, 720), threshold=.82):
        return self.vision.find(f, 'signin_'+name, roi, threshold)

    def oneclick_button(self, frame):
        roi = (540, 55, 160, 90)
        return (self.find(frame, 'oneclick', roi, .85)
                or self.find(frame, 'oneclick_mumu', roi, .88))

    def page(self, f):
        # Recognize foreground dialogs before their dimmed background page.
        for name, roi in (
            ('success', (460, 80, 370, 130)),
            ('dialog', (460, 100, 370, 140)),
            ('welfare_title', (540, 0, 210, 70)),
            ('welfare_entry', (650, 170, 240, 180)),
        ):
            if self.find(f, name, roi):
                return {'welfare_title':'welfare', 'welfare_entry':'community'}.get(name, name)
        if self.vision.find(f, 'home', (0, 580, 190, 140)):
            return 'home'
        return 'unknown'

    def today_done(self, f):
        # Use the actual bright disabled button as well as the original dimmed
        # sample. Their rendered text differs; do not lower the match threshold.
        roi = cv2.cvtColor(f[65:125, 570:690], cv2.COLOR_BGR2GRAY)
        for name in ('signin_done', 'signin_done_dim'):
            template = cv2.cvtColor(self.vision.templates[name], cv2.COLOR_BGR2GRAY)
            for scale in (.90, .95, 1., 1.05, 1.10):
                t = cv2.resize(template, None, fx=scale, fy=scale)
                if cv2.minMaxLoc(cv2.matchTemplate(roi, t, cv2.TM_CCOEFF_NORMED))[1] >= .92:
                    return True
        return False

    def wait_page(self, *pages, seconds=30):
        end = time.monotonic()+seconds
        while time.monotonic() < end:
            f = self.snap()
            p = self.page(f)
            if p in pages:
                return f, p
            time.sleep(.25)
        raise StopRun('等待页面超时：'+', '.join(pages)+'；停止，不点未知弹窗。')

    def wait_welfare_entry(self, seconds=45):
        """Wait for local layout stability and allow web click handlers to load."""
        started = time.monotonic()
        end = started+seconds
        stable_since = None
        previous = None
        previous_point = None
        while time.monotonic() < end:
            f = self.snap()
            p = self.page(f)
            if p in ('welfare', 'dialog', 'success'):
                return f, p, None
            entry = self.find(f, 'welfare_entry', (650, 170, 240, 180)) if p == 'community' else None
            if entry:
                x, y = entry[1:]
                patch = cv2.cvtColor(f[y-48:y+48, x-43:x+43], cv2.COLOR_BGR2GRAY)
                unchanged = False
                if previous is not None and previous.shape == patch.shape:
                    difference = cv2.absdiff(previous, patch)
                    unchanged = (abs(x-previous_point[0]) <= 2
                                 and abs(y-previous_point[1]) <= 2
                                 and float(difference.mean()) < 1.8
                                 and float((difference > 12).mean()) < .02)
                if unchanged:
                    stable_since = stable_since if stable_since is not None else time.monotonic()
                    if (time.monotonic()-started >= 3
                            and time.monotonic()-stable_since >= 2):
                        return f, p, entry
                else:
                    stable_since = None
                previous, previous_point = patch, (x, y)
            else:
                previous = previous_point = stable_since = None
            time.sleep(ENTRY_SCAN_INTERVAL)
        raise StopRun('社区福利站入口45秒内未稳定显示，停止，没有点击加载中的页面。')

    def enter_welfare(self):
        print('首次识别福利站入口前额外等待1.5秒。', flush=True)
        end = time.monotonic()+1.5
        while time.monotonic() < end:
            check_stop()
            time.sleep(min(.1, max(0, end-time.monotonic())))
        # The template includes both the icon and its label. Recheck the tile
        # before retrying a different point within it.
        click_offsets = (-9, 22, 0)
        for attempt, offset in enumerate(click_offsets, start=1):
            print(f'等待社区福利站入口稳定（第{attempt}次）。', flush=True)
            f, p, entry = self.wait_welfare_entry()
            if p != 'community':
                return f, p
            self.tap(entry[1], entry[2]+offset, '福利站入口已稳定，点击入口并检查是否进入')
            end = time.monotonic()+ENTRY_OPEN_TIMEOUT
            while time.monotonic() < end:
                f = self.snap()
                p = self.page(f)
                if p in ('welfare', 'dialog', 'success'):
                    return f, p
                time.sleep(ENTRY_SCAN_INTERVAL)
            if attempt < len(click_offsets):
                print('尚未确认进入福利站；重新等待入口稳定后再试。', flush=True)
        raise StopRun('福利站入口重试3次仍未打开，停止；没有提交签到。')

    def close_home(self):
        for _ in range(2):
            f, p = self.wait_page('home', 'community', 'welfare', seconds=10)
            if p == 'home':
                print('已确认返回主城。', flush=True)
                return
            close = self.find(f, 'close', (1120, 0, 140, 90))
            if not close:
                raise StopRun('未找到社区右上关闭叉，停止。')
            self.tap(close[1], close[2], '关闭社区福利站，返回游戏主城')
            end = time.monotonic()+12
            home_frames = 0
            while time.monotonic() < end:
                home_frames = home_frames+1 if self.page(self.snap()) == 'home' else 0
                if home_frames >= 2:
                    print('已确认返回主城。', flush=True)
                    return
                time.sleep(.25)
        raise StopRun('签到已确认，但未确认返回主城；停止。')

    def run_once(self):
        f = self.snap()
        p = self.page(f)
        if not self.adb.run:
            print('只读检查：'+p+'；没有点击。', flush=True)
            return
        if p == 'unknown':
            raise StopRun('请从主城/社区福利站/签到弹窗启动。')
        if p == 'home':
            house = self.find(f, 'house', (0, 210, 170, 260), .76)
            if not house:
                raise StopRun('未找到主城左侧房子图标，停止。')
            self.tap(house[1], house[2], '打开左侧房子，等待社区加载')
            f, p = self.wait_page('community', 'welfare', 'dialog', 'success', seconds=45)
        if p == 'community':
            f, p = self.enter_welfare()
        requested = False
        submitted = False
        automatic_waited = False
        for _ in range(12):
            f, p = self.wait_page('welfare', 'dialog', 'success')
            if p == 'success':
                f, button = self.must('signin_know', (520, 500, 260, 140), timeout=10)
                self.tap(button[1], button[2], '签到成功，点击我知道了')
                self.wait_page('welfare')
                f = self.snap()
                if not self.today_done(f):
                    # The acknowledgement may precede the server-updated badge.
                    end = time.monotonic()+10
                    while time.monotonic() < end and not self.today_done(f):
                        time.sleep(.3)
                        f, _ = self.wait_page('welfare')
                    if not self.today_done(f):
                        raise StopRun('签到成功弹窗已确认，但今日已签状态未更新；不重复签到。')
                self.close_home()
                print('签到成功，奖励请在游戏内邮箱查看。', flush=True)
                return
            if p == 'dialog':
                if submitted:
                    raise StopRun('签到提交后仍停留原弹窗；停止，不重复提交。')
                f, button = self.must('signin_now', (520, 490, 260, 130), timeout=10)
                self.tap(button[1], button[2], '点击立即签到一次')
                submitted = True
                self.wait_page('success', seconds=30)
                continue
            if self.today_done(f):
                self.close_home()
                print('今日已经签到，已跳过并返回主城。', flush=True)
                return
            if not automatic_waited:
                automatic_waited = True
                time.sleep(2)
                continue
            if requested:
                raise StopRun('一键签到未出现预期弹窗；停止，不重复点击。')
            button = self.oneclick_button(f)
            if not button:
                raise StopRun('未确认一键签到或今日已签状态，停止。')
            self.tap(button[1], button[2], '没有自动弹窗，点击上方一键签到')
            requested = True
            self.wait_page('dialog', 'success', seconds=30)
        raise StopRun('签到页面未取得进展，停止。')


def run_task(adb, vision):
    Signin(adb, vision, seconds=240, preview=False).run_once()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run', action='store_true')
    p.add_argument('--adb', default=DEFAULT_ADB)
    p.add_argument('--serial')
    args = p.parse_args()
    executable = resolve_adb(args.adb)
    adb = Adb(executable, args.serial, args.run)
    adb.select()
    print('签到脚本：首次入口识别延后1.5秒，稳定后点击，失败有限重试。Esc/Ctrl+C停止。', flush=True)
    run_task(adb, Vision())


if __name__ == '__main__':
    try:
        main()
    except (StopRun, subprocess.TimeoutExpired, KeyboardInterrupt) as e:
        print('已停止：', str(e) or 'Ctrl+C', flush=True)
        raise SystemExit(1)
