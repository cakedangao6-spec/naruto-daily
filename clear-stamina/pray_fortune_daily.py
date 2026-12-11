"""组织焚香祈福和免费招财。默认只读；--run操作，不消费金币。

主城启动。可用--task pray/fortune/both；Esc/Ctrl+C停止。截图只保留内存。
"""
import argparse
import subprocess
import time

import cv2

from clear_stamina import Adb, Vision, StopRun, DEFAULT_ADB, check_stop, resolve_adb
from recruit_daily import Recruit


class Daily(Recruit):
    def snap(self):
        check_stop()
        if time.monotonic() > self.deadline:
            raise StopRun('祈福招财运行超时。')
        return self.adb.frame()

    def find(self, f, name, roi=(0, 0, 1280, 720), threshold=.82):
        return self.vision.find(f, name, roi, threshold)

    def home(self):
        self.must('home', (0, 580, 190, 140))

    def pray_home(self):
        for _ in range(4):
            f = self.snap()
            if self.find(f, 'home', (0, 580, 190, 140)):
                print('已确认返回主城。', flush=True)
                return
            if (self.find(f, 'org_pray_title', (0, 0, 500, 180))
                    or self.find(f, 'org_lobby', (700, 100, 420, 320))):
                self.tap(1218, 32, '退出祈福/组织驻地')
                time.sleep(.7)
            else:
                time.sleep(.5)
        self.home()

    def pray(self):
        self.home()
        f = self.snap()
        entry = self.find(f, 'org_map_entry', (100, 150, 1050, 440), .76)
        if not entry:
            raise StopRun('主城组织文字入口未显示；停止。')
        self.tap(entry[1], entry[2], '打开组织菜单')
        self.must('org_enter', (800, 550, 330, 150))
        self.tap(124, 444, '选择组织玩法；不进入祈愿绘马')
        f, tile = self.must('org_pray_tile', (190, 285, 850, 130))
        self.tap(tile[1], tile[2]+260, '前往组织祈福')
        self.must('org_pray_title', (0, 0, 500, 180))
        time.sleep(.6)
        f = self.snap()
        if not self.find(f, 'org_one', (840, 105, 220, 90)):
            time.sleep(.5)
            f = self.snap()
            if not self.find(f, 'org_one', (840, 105, 220, 90)):
                print('没有已确认的剩余祈福次数，跳过；不点付费选项。', flush=True)
                self.pray_home()
                return
        if not self.find(f, 'org_pray_title', (0, 0, 500, 180)):
            raise StopRun('未确认组织祈福页面，停止。')
        offer = self.find(f, 'org_pray_super_free', (715, 525, 205, 85), .88)
        label = '超影免费焚香祈福一次'
        if not offer:
            offer = self.find(f, 'org_copper6000', (440, 525, 260, 110), .86)
            label = '用6000铜币焚香祈福一次'
        if not offer:
            raise StopRun('未确认超影免费或6000铜币焚香祈福按钮；停止，不选择金币祈福。')
        self.tap(offer[1], offer[2], label)
        self.must('org_reward', (400, 100, 480, 160), timeout=12)
        self.tap(640, 525, '领取焚香祈福奖励')
        self.must('org_pray_title', (0, 0, 500, 180))
        f = self.snap()
        if self.find(f, 'org_one', (840, 105, 220, 90)):
            raise StopRun('奖励已出现，但剩余次数尚未更新；停止，不重复祈福。')
        print('已确认祈福奖励，今日次数已消耗。', flush=True)
        self.pray_home()

    def fortune(self):
        self.home()
        self.tap(765, 42, '从铜币加号进入招财')
        self.must('fortune_title', (100, 20, 300, 200))
        used = 0
        for _ in range(5):
            f, _ = self.must('fortune_title', (100, 20, 300, 200))
            paid = self.find(f, 'fortune_paid', (730, 505, 190, 110), .84)
            free = self.find(f, 'fortune_free', (710, 505, 270, 110), .86)
            if paid:
                break
            if not free:
                raise StopRun('招财按钮不是已确认的免费一次/10金币状态，停止，不点击。')
            time.sleep(.3)
            f = self.snap()
            if self.find(f, 'fortune_paid', (730, 505, 190, 110), .84):
                break
            free = self.find(f, 'fortune_free', (710, 505, 270, 110), .86)
            if not free:
                raise StopRun('免费按钮状态变化，停止，不点未知按钮。')
            counter = f[470:500, 319:380].copy()
            self.tap(free[1], free[2], '免费招财一次')
            # Wait for the accepted-draw counter before considering another draw.
            end = time.monotonic()+8
            while time.monotonic() < end:
                f = self.snap()
                if not self.find(f, 'fortune_title', (100, 20, 300, 200)):
                    raise StopRun('招财出现未知弹窗，停止，不确认购买。')
                if float(cv2.absdiff(counter, f[470:500, 319:380]).mean()) > 1.5:
                    break
                time.sleep(.25)
            else:
                raise StopRun('招财累计次数未变化，停止，避免重复点击。')
            used += 1
            time.sleep(.5)
        else:
            raise StopRun('达到单轮免费招财安全上限，停止。')
        self.tap(1170, 112, '已无免费招财，关闭招财窗口')
        self.home()
        print(f'本轮完成免费招财{used}次，已返回主城，没有使用金币招财。', flush=True)

    def run_once(self, task):
        f = self.snap()
        if not self.adb.run:
            print('只读检查：', self.vision.state(f)[0], '；没有点击。')
            return
        if task in ('pray', 'both'):
            self.pray()
        if task in ('fortune', 'both'):
            self.fortune()


def run_task(adb, vision, task='both'):
    Daily(adb, vision, seconds=240, preview=False).run_once(task)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run', action='store_true')
    p.add_argument('--task', choices=('pray', 'fortune', 'both'), default='both')
    p.add_argument('--adb', default=DEFAULT_ADB)
    p.add_argument('--serial')
    args = p.parse_args()
    executable = resolve_adb(args.adb)
    adb = Adb(executable, args.serial, args.run)
    adb.select()
    print('焚香祈福和免费招财。Esc/Ctrl+C停止。', flush=True)
    run_task(adb, Vision(), args.task)


if __name__ == '__main__':
    try:
        main()
    except (StopRun, subprocess.TimeoutExpired, KeyboardInterrupt) as e:
        print('已停止：', str(e) or 'Ctrl+C', flush=True)
        raise SystemExit(1)
