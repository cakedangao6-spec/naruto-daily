"""任务集会所：领取完成奖励、派遣任务、正常结束返回主城。

默认只读；--run 才允许点击。Esc/Ctrl+C立即停止。不花金币刷新或加速。
"""
import argparse
import subprocess
import time

import cv2
import numpy as np

from clear_stamina import Adb, Vision, Runner, StopRun, DEFAULT_ADB, check_stop, resolve_adb


class Mission(Runner):
    def snap(self):
        check_stop()
        if time.monotonic() > self.deadline:
            raise StopRun('任务集会所达到运行时间上限。')
        return self.adb.frame()

    def locate(self, f, name, roi=(0, 0, 1280, 720), threshold=.78):
        return self.vision.find(f, 'mission_'+name, roi, threshold)

    def page(self, f):
        # Exact known dialogs take precedence over dimmed controls behind them.
        checks = (
            ('full', (260, 315, 760, 100)),
            ('claim_all', (330, 240, 620, 160)),
            ('reward', (400, 100, 480, 180)),
            ('list', (820, 590, 330, 100)),
            ('depart', (1060, 540, 220, 180)),
        )
        for name, roi in checks:
            if self.locate(f, name, roi):
                return 'selector' if name == 'depart' else name
        if self.vision.find(f, 'home', (0, 580, 190, 140)):
            return 'home'
        return 'unknown'

    def wait(self, *pages, seconds=8):
        end = time.monotonic()+seconds
        stable_list = None
        stable_since = None
        while time.monotonic() < end:
            f = self.snap()
            page = self.page(f)
            if page in pages:
                if page != 'list':
                    return f, page
                # During entry/dispatch animations the list can briefly contain
                # no buttons. Do not mistake that frame for an exhausted list.
                signature = (len(self.accepts(f)), bool(self.ready(f)), bool(self.top_empty(f)))
                if signature != stable_list:
                    stable_list, stable_since = signature, time.monotonic()
                elif time.monotonic()-stable_since >= .45:
                    return f, page
            else:
                stable_list = stable_since = None
            time.sleep(.2)
        raise StopRun('未能确认页面：'+', '.join(pages)+'；停止，不尝试未知按钮。')

    def accepts(self, f):
        return [m for y in (250, 360, 470)
                if (m := self.locate(f, 'accept', (1100, y, 155, 85), .80))]

    def ready(self, f):
        # Only the green characters: no cursor, icon glow or blinking arrows.
        return self.locate(f, 'ready', (520, 125, 650, 100), .82)

    def top_empty(self, f):
        # Positive evidence that all previous completed tasks have been removed.
        return self.locate(f, 'top_empty', (520, 120, 550, 90), .84)

    def first_available(self, f):
        # Inspect the face inside each card, excluding the colored rank badge.
        # Unavailable ninjas are gray; never assume a particular named ninja exists.
        for y in (155, 255, 355, 455):
            for x in (875, 975, 1075, 1175):
                face = cv2.cvtColor(f[y-25:y+23, x-18:x+30], cv2.COLOR_BGR2HSV)
                colored = (face[:, :, 1] > 55) & (face[:, :, 2] > 65)
                if colored.mean() > .30:
                    return x, y
        raise StopRun('未识别到可用的单人任务忍者；停止，不随意点击灰色卡片。')

    def finish(self, reason, selector=False):
        print(reason, flush=True)
        if selector:
            self.wait('selector')
            self.tap(130, 670, '退出选人页')
            self.wait('list')
        self.tap(1218, 32, '任务集会所结束，返回主城')
        self.wait('home')
        print('已确认返回主界面。', flush=True)

    def claim(self, frame=None):
        uncertain_since = None
        for _ in range(12):
            f, page = (self.wait('list', 'claim_all', 'reward') if frame is None
                       else (frame, 'list'))
            frame = None
            if page == 'claim_all':
                # This template contains the exact one-click reward claim question.
                self.tap(520, 453, '确认一键领取已完成任务奖励')
                uncertain_since = None
            elif page == 'reward':
                self.tap(640, 575, '收起任务奖励展示')
                uncertain_since = None
            else:
                ready = self.ready(f)
                if ready:
                    self.tap(ready[1], ready[2], '先领取上方已完成任务；不点击计时任务加速')
                    uncertain_since = None
                elif self.top_empty(f):
                    print('已确认上方旧任务清空，开始接取新任务。', flush=True)
                    return f
                else:
                    # A missed/flashing label is not proof that rewards are gone.
                    if uncertain_since is None:
                        uncertain_since = time.monotonic()
                    if time.monotonic()-uncertain_since >= 4:
                        raise StopRun('上方任务既未确认可领取，也未确认已清空；停止，不直接接新任务。')
                    time.sleep(.2)
        raise StopRun('领取奖励未能取得进展，停止。')

    def dispatch(self, before, button):
        if self.ready(before):
            raise StopRun('上方仍有待领取奖励；停止接取，先运行领取流程。')
        before_count = len(self.accepts(before))
        self.tap(button[1], button[2], '接取当前任务')
        f, page = self.wait('selector', 'list', 'full')
        if page == 'selector':
            empty_team = f[180:550, 70:750].copy()
            recommendation = self.locate(f, 'recommend', (760, 535, 300, 100), .77)
            if recommendation:
                self.tap(recommendation[1], recommendation[2], '多人任务使用推荐小队')
            else:
                self.tap(*self.first_available(f), '单人任务选择一个可用忍者')
            time.sleep(.4)
            f, _ = self.wait('selector')
            difference = float(cv2.absdiff(empty_team, f[180:550, 70:750]).mean())
            if difference < 7:
                raise StopRun('未确认忍者已上场；停止，不点击出发。')
            depart = self.locate(f, 'depart', (1060, 540, 220, 180))
            self.tap(depart[1], depart[2], '确认队伍后出发')
            # Poll immediately: the full-task notification is a transient toast.
            f, page = self.wait('list', 'full', seconds=5)
        if page == 'full':
            # Toast overlays the selector but disappears by itself; never confirm acceleration.
            print('当前账号任务栏已满。', flush=True)
            self.finish('已接满可同时进行的任务。', selector=True)
            return None
        after_count = len(self.accepts(f))
        changed = float(cv2.absdiff(before[125:205, 530:1070], f[125:205, 530:1070]).mean())
        if after_count >= before_count and changed < 6:
            raise StopRun('接取后未确认任务进入计时状态；停止，避免反复接取。')
        print('已确认任务已接取；计时结束后才能领取。', flush=True)
        return f

    def run_once(self):
        f = self.snap()
        page = self.page(f)
        if not self.adb.run:
            print('只读检查：'+page+'；没有点击。', flush=True)
            return
        if page == 'home':
            entry = self.home_entry(f)
            self.tap(entry[1], entry[2], '从主城进入任务集会所')
        elif page not in ('list', 'claim_all', 'reward'):
            raise StopRun('请从主城、任务列表或领奖弹窗启动；未知页面不点击。')
        f = self.claim()
        for _ in range(9):
            if self.ready(f):
                f = self.claim(f)
            buttons = self.accepts(f)
            if not buttons:
                self.finish('当前列表无可接取任务；不花金币换一组。')
                return
            f = self.dispatch(f, buttons[0])
            if f is None:
                return
        self.finish('达到本轮九次派遣上限。')

    def home_entry(self, f):
        for attempt in range(3):
            entry = self.locate(f, 'entry', (100, 250, 1000, 430), .73)
            if entry:
                return entry
            if attempt == 2:
                break
            print('从左往右滑动主城，寻找任务集会所。', flush=True)
            self.pan_home_right(f)
            f, _ = self.wait('home')
        raise StopRun('主城已向右滑动两次，仍未识别到集会所入口；停止。')


def run_task(adb, vision):
    Mission(adb, vision, seconds=180, preview=False).run_once()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run', action='store_true')
    p.add_argument('--adb', default=DEFAULT_ADB)
    p.add_argument('--serial')
    args = p.parse_args()
    executable = resolve_adb(args.adb)
    adb = Adb(executable, args.serial, args.run)
    adb.select()
    print('先领取旧任务奖励，再接取新任务。Esc或Ctrl+C停止。', flush=True)
    run_task(adb, Vision())


if __name__ == '__main__':
    try:
        main()
    except (StopRun, subprocess.TimeoutExpired, KeyboardInterrupt) as e:
        print('已停止：', str(e) or 'Ctrl+C', flush=True)
        raise SystemExit(1)
