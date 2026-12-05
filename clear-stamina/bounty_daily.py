"""丰饶之间：主城进入、使用已配阵容挑战、按提示收招、领奖回主城。

默认只读；--run才操作。使用预先配好的百战佩恩阵容。Esc/Ctrl+C停止并松开技能。
"""
import argparse
import subprocess
import time

from clear_stamina import Adb, Vision, StopRun, DEFAULT_ADB, check_stop, resolve_adb
from recruit_daily import Recruit

SKILL2 = (1014, 499)
SKILL1 = (998, 640)
OPENING_WAIT_SECONDS = .5


class Bounty(Recruit):
    def __init__(self, adb, vision, skill2_seconds=4., **kwargs):
        super().__init__(adb, vision, **kwargs)
        self.skill2_seconds = skill2_seconds
        self.held = None

    def snap(self):
        check_stop()
        if time.monotonic() > self.deadline:
            raise StopRun('丰饶脚本达到运行时间上限。')
        return self.adb.frame()

    def find(self, f, name, roi=(0, 0, 1280, 720), threshold=.80):
        return self.vision.find(f, 'bounty_'+name, roi, threshold)

    def page(self, f):
        for name, roi in (
            ('reward', (450, 150, 390, 140)),
            ('done', (460, 480, 370, 110)),
            ('menu', (380, 330, 520, 200)),
        ):
            if self.find(f, name, roi):
                return name
        if self.find(f, 'pain_hud', (190, 0, 300, 80), .82):
            return 'battle'
        if self.vision.find(f, 'home', (0, 580, 190, 140)):
            return 'home'
        return 'unknown'

    def wait_page(self, *pages, seconds=15, allow_announcement=False):
        end = time.monotonic()+seconds
        saw_notice = False
        previous_close = None
        closed_notice = False
        while time.monotonic() < end:
            f = self.snap()
            if allow_announcement:
                notice, close = self.vision.announcement(f)
                if notice == 'reconnect':
                    raise StopRun('进入丰饶前游戏出现「重连提示」，请恢复游戏连接后再运行。')
                if notice:
                    if not saw_notice:
                        end = max(end, time.monotonic()+30)
                        saw_notice = True
                    if close and close == previous_close and not closed_notice:
                        self.tap(*close, '关闭已加载的游戏公告')
                        closed_notice = True
                    previous_close = close
                    time.sleep(.2)
                    continue
                previous_close = None
            page = self.page(f)
            if page in pages:
                return f, page
            time.sleep(.2)
        if saw_notice:
            raise StopRun('游戏公告未能加载或关闭，尚未进入丰饶。')
        raise StopRun('未确认页面：'+', '.join(pages)+'；停止，不点击未知按钮。')

    def completed(self, f):
        if self.find(f, 'reward', (450, 150, 390, 140)):
            return True
        hint = self.find(f, 'kills20', (410, 105, 470, 145), .85)
        # Require the exact yellow "20个" as well; 10/12 kills are not completion.
        return bool(hint and self.find(f, 'twenty',
                    (hint[1]+28, hint[2]-28, 110, 56), .94))

    def press(self, point):
        if not self.adb.run:
            raise StopRun('只读模式禁止长按技能。')
        check_stop()
        if self.held is not None or self.adb.raw_shape is None:
            raise StopRun('触控状态未就绪，不发送重复按下。')
        w, h = self.adb.raw_shape
        self.held = (str(round(point[0]*w/1280)), str(round(point[1]*h/720)))
        self.adb.call('shell', 'input', 'touchscreen', 'motionevent', 'DOWN', *self.held)

    def release(self):
        # Release even during Esc/exception cleanup; no navigation follows an abort.
        if self.held is not None:
            point = self.held
            self.adb.call('shell', 'input', 'touchscreen', 'motionevent', 'UP', *point)
            self.held = None

    def hold_until(self, point, seconds):
        self.press(point)
        end = time.monotonic()+seconds
        try:
            while time.monotonic() < end:
                if self.completed(self.snap()):
                    return True
                time.sleep(.08)
            return False
        finally:
            self.release()

    def wait_challenge(self, seconds=8):
        end = time.monotonic()+seconds
        previous = None
        previous_overlay = None
        handled = set()
        extended = set()
        while time.monotonic() < end:
            f = self.snap()
            notice, close = self.vision.announcement(f)
            if notice == 'reconnect':
                raise StopRun('丰饶挑战前出现重连提示，停止。')
            if notice:
                if 'notice' not in extended:
                    end = max(end, time.monotonic()+30)
                    extended.add('notice')
                if close and close == previous_overlay and 'notice' not in handled:
                    self.tap(*close, '关闭丰饶挑战前的游戏公告')
                    handled.add('notice')
                previous_overlay = close
                previous = None
                time.sleep(.25)
                continue
            claim = (self.vision.find(f, 'boot_login_reward_claim', (520, 550, 240, 110), .88)
                     if self.vision.find(f, 'boot_login_reward_title', (45, 0, 430, 145), .88)
                     else None)
            if claim:
                if 'login' not in extended:
                    end = max(end, time.monotonic()+20)
                    extended.add('login')
                point = claim[1:]
                if point == previous_overlay and 'login' not in handled:
                    self.tap(*point, '领取丰饶挑战前的登录奖励')
                    handled.add('login')
                previous_overlay = point
                previous = None
                time.sleep(.25)
                continue
            previous_overlay = None
            button = None
            if (self.page(f) == 'menu'
                    and self.find(f, 'remaining', (500, 525, 300, 80))):
                button = self.find(f, 'challenge', (430, 590, 220, 110), .85)
            # Entry animation temporarily shrinks the button. Require two
            # agreeing full-size observations before clicking its text center.
            if button and previous and abs(button[1]-previous[1]) < 4 and abs(button[2]-previous[2]) < 4:
                return f, button
            previous = button
            time.sleep(.25)
        raise StopRun('未识别到稳定的丰饶挑战按钮（或公告/登录奖励未关闭），停止。')

    def fight(self):
        f, _ = self.wait_page('battle', 'reward', seconds=45)
        if self.completed(f):
            return
        # The HUD must explicitly name 百战; the roster portrait alone cannot prove the skin.
        if not self.find(f, 'objective', (450, 100, 370, 160), .78):
            self.must('bounty_objective', (450, 100, 370, 160))
        print(f'已确认百战佩恩和丰饶目标；等待{OPENING_WAIT_SECONDS:g}秒让小兵靠近。', flush=True)
        end = time.monotonic()+OPENING_WAIT_SECONDS
        while time.monotonic() < end:
            check_stop()
            time.sleep(min(.03, max(0, end-time.monotonic())))
        print(f'持续按住二技能，最长{self.skill2_seconds:g}秒；本地监测完成提示。', flush=True)
        if self.hold_until(SKILL2, self.skill2_seconds):
            print('二技能已打完，跳过一技能，等待结算。', flush=True)
            return
        # No model call, screenshot wait, or Runner.tap delay between these two holds.
        print('尚未出现完成提示，立即持续按住一技能接组合技。', flush=True)
        if not self.hold_until(SKILL1, 25):
            raise StopRun('一技能已长按25秒仍无完成提示；已松开，不盲目连点或重打。')
        print('已识别击败20名敌人/奖励提示，松开技能等待结算。', flush=True)

    def enter(self):
        f, page = self.wait_page('home', 'menu', 'done', seconds=5, allow_announcement=True)
        if page == 'home':
            entry = self.find(f, 'entry', (100, 250, 1050, 400), .74)
            if not entry:
                raise StopRun('主城丰饶之间入口未显示；请将入口移到可见位置。')
            self.tap(entry[1], entry[2], '从主城进入丰饶之间')
        return self.wait_status()

    def wait_status(self, seconds=15):
        # The logo appears before the completion/free-count text during entry.
        end = time.monotonic()+seconds
        while time.monotonic() < end:
            f = self.snap()
            page = self.page(f)
            if page == 'done':
                return f, page
            if page == 'menu' and self.find(f, 'remaining', (500, 525, 300, 80)):
                return f, page
            time.sleep(.2)
        raise StopRun('丰饶次数/完成状态未显示，停止，不重复挑战。')

    def exit_home(self):
        for attempt in range(2):
            f, page = self.wait_page('home', 'menu', 'done', seconds=10)
            if page == 'home':
                print('已确认返回主城。', flush=True)
                return
            back = self.find(f, 'back', (15, 610, 240, 110), .78)
            if attempt == 0 and back:
                self.tap(back[1], back[2], '点击左下返回，退出丰饶之间')
            else:
                self.tap(1218, 32, '关闭丰饶页面，返回主城')
            end = time.monotonic()+8
            home_frames = 0
            while time.monotonic() < end:
                state = self.page(self.snap())
                home_frames = home_frames+1 if state == 'home' else 0
                if home_frames >= 2:
                    print('已确认返回主城。', flush=True)
                    return
                time.sleep(.25)
        raise StopRun('丰饶已完成，但两次退出后仍未确认主城；停止，不点击未知界面。')

    def run_once(self):
        try:
            if not self.adb.run:
                print('只读检查：'+self.page(self.snap())+'；没有点击或长按。', flush=True)
                return
            _, page = self.enter()
            if page == 'done':
                self.exit_home()
                print('今日丰饶已完成，跳过战斗。', flush=True)
                return
            print('沿用当前阵容；等待免费挑战按钮稳定。', flush=True)
            _, button = self.wait_challenge()
            self.tap(button[1], button[2], '开始本次免费丰饶挑战')
            self.fight()
            self.wait_page('reward', seconds=25)
            self.must('bounty_reward_ready', (440, 610, 420, 110), timeout=20)
            self.tap(640, 675, '奖励结算完成，点击收起')
            # Reward dismissal can return either to the city or directly to
            # the bounty page. Both are normal; the latter still needs closing.
            _, page = self.wait_page('home', 'menu', 'done', seconds=45)
            if page == 'home':
                _, page = self.enter()
            else:
                _, page = self.wait_status()
            if page != 'done':
                self.exit_home()
                raise StopRun('已领取奖励并返回主城，但未确认今日已完成；不重复挑战。')
            self.exit_home()
            print('丰饶奖励已领取，已确认今日完成。', flush=True)
        finally:
            self.release()


def run_task(adb, vision, skill2_seconds=4.):
    Bounty(adb, vision, skill2_seconds=skill2_seconds, seconds=240, preview=False).run_once()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run', action='store_true')
    p.add_argument('--adb', default=DEFAULT_ADB)
    p.add_argument('--serial')
    p.add_argument('--skill2-seconds', type=float, default=4., help='二技能最长按住秒数，默认4；完成提示提前出现就收招')
    args = p.parse_args()
    if not 3 <= args.skill2_seconds <= 6:
        p.error('--skill2-seconds 必须在3到6秒之间')
    executable = resolve_adb(args.adb)
    adb = Adb(executable, args.serial, args.run)
    adb.select()
    print('使用已配好的百战佩恩阵容。Esc/Ctrl+C停止。', flush=True)
    run_task(adb, Vision(), args.skill2_seconds)


if __name__ == '__main__':
    try:
        main()
    except (StopRun, subprocess.TimeoutExpired, KeyboardInterrupt) as e:
        print('已停止：', str(e) or 'Ctrl+C', flush=True)
        raise SystemExit(1)
