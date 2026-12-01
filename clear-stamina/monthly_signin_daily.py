"""游戏内每日签到：从活动进入每月签到，领取签到和一次免费补签。"""
import time

import cv2

from clear_stamina import Runner, StopRun, check_stop


TARGETS = {
    'entry': ((1175, 10, 100, 100), .81),
    'activity': ((4, 0, 161, 128), .84),
    'tab': ((10, 123, 151, 570), .86),
    'count': ((858, 531, 151, 65), .86),
    'sign': ((1144, 549, 89, 58), .84),
    'makeup': ((1144, 549, 89, 58), .84),
    'done': ((1138, 548, 109, 64), .88),
    'card': ((1114, 545, 75, 64), .86),
    'close': ((1168, 7, 106, 80), .84),
}
MAX_SCROLLS = 2


class MonthlySignin(Runner):
    def match(self, frame, name):
        roi, threshold = TARGETS[name]
        return self.vision.find(frame, 'monthly_signin_' + name, roi, threshold)

    def home_entry(self, frame):
        button = self.match(frame, 'entry') if self.is_home(frame) else None
        return button[1:] if button else None

    def activity_action(self, frame):
        if not self.match(frame, 'activity'):
            return None
        if self.match(frame, 'count'):
            return ('monthly',)
        tab = self.match(frame, 'tab')
        return ('tab', *tab[1:]) if tab else ('scroll',)

    def open_monthly(self):
        for scrolls in range(MAX_SCROLLS + 1):
            action, *point = self.wait_stable(self.activity_action, '活动页面', fast=True)
            if action == 'monthly':
                return
            if action == 'tab':
                self.tap(*point, '打开活动中的每月签到')
                return
            if scrolls == MAX_SCROLLS:
                break
            check_stop()
            w, h = self.adb.raw_shape
            x = str(round(83*w/1280))
            print('向下翻动左侧活动列表，寻找每月签到。', flush=True)
            self.adb.call('shell', 'input', 'swipe', x, str(round(638*h/720)),
                          x, str(round(133*h/720)), '450')
            time.sleep(.5)
        raise StopRun('活动列表滑动两次后仍未找到每月签到。')

    def page(self, frame):
        return self.match(frame, 'activity') and self.match(frame, 'count')

    def claim_action(self, frame):
        if not self.page(frame):
            return None
        if self.match(frame, 'card'):
            return ('card',)
        if self.match(frame, 'done'):
            return ('done',)
        # A free button has clear yellow space to the left of its centered label.
        # A cost icon or another decoration in this area makes the button unknown.
        area = cv2.cvtColor(frame[562:592, 1139:1157], cv2.COLOR_BGR2HSV)
        yellow = cv2.inRange(area, (13, 120, 130), (46, 255, 255))
        if cv2.countNonZero(yellow) < .95 * yellow.size:
            return None
        for name in ('sign', 'makeup'):
            button = self.match(frame, name)
            if button:
                return (name, *button[1:])
        return None

    @staticmethod
    def progress_stamp(frame):
        # Compare the dark outlines of the counter while excluding the animated bar.
        return cv2.inRange(frame[547:578, 991:1083], (0, 0, 0), (100, 100, 100))

    def claim(self, x, y, label):
        before = self.progress_stamp(self.adb.last_frame)
        self.tap(x, y, label)

        def confirmed(frame):
            action = self.claim_action(frame)
            if action == ('done',):
                return action
            if action and action[0] in ('makeup', 'card'):
                difference = cv2.absdiff(before, self.progress_stamp(frame))
                if cv2.countNonZero(difference) >= 65:
                    return action
            return None

        return self.wait_stable(confirmed, '签到进度增加及后续按钮', seconds=12, fast=True)

    def run_once(self):
        if not self.adb.run:
            raise StopRun('只读模式禁止每日签到。')
        point = self.wait_stable(self.home_entry, '主城的活动入口', fast=True)
        self.tap(*point, '从主城打开活动')
        self.open_monthly()

        action, *point = self.wait_stable(self.claim_action, '每月签到按钮及费用状态', fast=True)
        if action == 'sign':
            action, *point = self.claim(*point, '领取今日签到')
            print('今日签到已确认。', flush=True)
        if action == 'makeup':
            action, *_ = self.claim(*point, '领取一次免费补签')
            print('免费补签已确认。', flush=True)
        if action == 'card':
            print('剩余补签需使用时光逆转卡，跳过。', flush=True)
        if action == 'done':
            print('每月签到页显示「已签到」。', flush=True)

        def close(frame):
            button = self.match(frame, 'close') if self.page(frame) else None
            return button[1:] if button else None

        point = self.wait_stable(close, '活动关闭按钮', fast=True)
        self.tap(*point, '关闭活动，返回主城')
        self.wait_stable(lambda f: True if self.is_home(f) else None, '返回主城', fast=True)


def run_task(adb, vision):
    MonthlySignin(adb, vision, seconds=100, preview=False).run_once()
