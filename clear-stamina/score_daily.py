"""积分赛：按小队战力选对手，每天挑战一次，结算后回主城。"""
from base64 import b64decode, b64encode
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

import cv2
import numpy as np

from clear_stamina import Runner, StopRun, check_stop, counter_glyph, digit_similarity


MAX_REFRESHES = 5
REWARD_DISMISS_POINT = (1050, 575)
DEFEAT_DISMISS_POINT = (880, 638)
ROW_TOPS = (238, 356, 474, 592)
TARGETS = {
    'entry': ((90, 329, 1110, 133), .83),
    'rank_reward': ((480, 300, 320, 135), .85),
    'reward_granted': ((590, 201, 245, 89), .85),
    'title': ((85, 0, 240, 150), .85),
    'count_label': ((313, 624, 142, 43), .85),
    'challenge': ((1083, 476, 197, 244), .86),
    'close': ((1170, 0, 91, 76), .85),
    'opponents': ((440, 86, 176, 65), .85),
    'local': ((91, 176, 65, 132), .85),
    'refresh': ((208, 523, 95, 62), .81),
    'copper': ((173, 520, 50, 39), .86),
    'skip': ((0, 533, 88, 87), .82),
    'result': ((463, 418, 170, 61), .85),
    'confirm': ((571, 585, 143, 87), .80),
    'defeat': ((430, 111, 425, 251), .85),
    'defeat_confirm': ((410, 586, 227, 93), .85),
    'upgrade_hint': ((414, 130, 480, 114), .85),
    'continue': ((515, 597, 257, 76), .85),
}


def read_glyphs(mask):
    columns = np.flatnonzero(mask.any(axis=0))
    groups = np.split(columns, np.flatnonzero(np.diff(columns) > 1) + 1)
    return [mask[:, group[0]:group[-1] + 1] for group in groups if len(group)]


def account_mask(frame):
    # The player name precedes the resource counters and stays fixed while panning.
    name = frame[6:36, 192:340]
    return cv2.inRange(name, (185, 185, 185), (255, 255, 255))


class DailyChallenge:
    def __init__(self, adb, home):
        app_data = Path(os.environ.get('LOCALAPPDATA') or Path.home() / '.local' / 'state')
        device_id = adb.call('shell', 'settings', 'get', 'secure', 'android_id').decode().strip()
        if not re.fullmatch(r'[0-9a-fA-F]{16}', device_id):
            raise StopRun('积分赛无法确认模拟器标识。')
        self.path = app_data / 'NarutoDaily' / f'score-{device_id.lower()}.json'
        self.day = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
        self.name = account_mask(home)
        if np.count_nonzero(self.name) < 40:
            raise StopRun('积分赛无法确认主城昵称。')
        try:
            data = json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else {}
            self.entries = data.get('players', []) if data.get('date') == self.day else []
            self.entry = None
            padded = cv2.copyMakeBorder(self.name, 2, 2, 3, 3, cv2.BORDER_CONSTANT)
            for entry in self.entries:
                saved = np.frombuffer(b64decode(entry['name'], validate=True), np.uint8)
                saved = saved.reshape(self.name.shape)
                correlation = cv2.matchTemplate(padded, saved, cv2.TM_CCOEFF_NORMED).max()
                if correlation >= .85:
                    self.entry = entry
                    break
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            raise StopRun(f'积分赛无法读取今日挑战记录：{error}') from error

    def save(self):
        pending = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.path.parent,
                                    prefix='score-', suffix='.tmp', delete=False) as handle:
                pending = Path(handle.name)
                json.dump({'date': self.day, 'players': self.entries}, handle)
            pending.replace(self.path)
        except OSError as error:
            raise StopRun(f'积分赛无法保存今日挑战记录：{error}') from error
        finally:
            if pending is not None:
                pending.unlink(missing_ok=True)

    def begin(self):
        check_stop()
        self.entry = {'name': b64encode(self.name.tobytes()).decode('ascii'), 'status': 'started'}
        self.entries.append(self.entry)
        self.save()

    def finish(self):
        self.entry['status'] = 'complete'
        self.save()


class ScoreMatch(Runner):
    def __init__(self, adb, vision):
        super().__init__(adb, vision, seconds=310, preview=False)
        atlas = vision.templates['score_glyphs'][:, :, 0]
        self.glyph_samples = [
            [sample > 0 for sample in np.hsplit(row, row.shape[1] // 24) if sample.any()]
            for row in np.vsplit(atlas, 12)
        ]

    def match(self, frame, name):
        roi, threshold = TARGETS[name]
        return self.vision.find(frame, 'score_' + name, roi, threshold)

    def score_glyph(self, glyph, candidates):
        sample = counter_glyph(glyph)
        return sorted((max(digit_similarity(sample, ref) for ref in self.glyph_samples[value]), value)
                      for value in candidates)

    def digit(self, glyph):
        _, _, w, h = cv2.boundingRect(glyph)
        if not (3 <= w <= 16 and 9 <= h <= 23):
            return None
        scores = self.score_glyph(glyph, range(10))
        score, digit = scores[-1]
        return digit if score >= .66 and score - scores[-2][0] >= .055 else None

    def power(self, patch):
        hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
        # Prefer bright gold; retry dimmer strokes only if OCR stays uncertain.
        for lower in ((20, 115, 170), (18, 120, 209), (20, 115, 150)):
            glyphs = read_glyphs(cv2.inRange(hsv, lower, (43, 255, 255)))
            if not 2 <= len(glyphs) <= 6:
                continue
            if self.score_glyph(glyphs[-1], (10,))[0][0] < .65:  # 万
                continue
            digits = [self.digit(glyph) for glyph in glyphs[:-1]]
            if all(digit is not None for digit in digits) and digits[0] != 0:
                return int(''.join(map(str, digits)))
        return None

    def attempt_count(self, frame):
        hsv = cv2.cvtColor(frame[627:659, 450:503], cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, (0, 110, 150), (44, 255, 255))
        mask |= cv2.inRange(hsv, (168, 110, 150), (179, 255, 255))
        gray = cv2.inRange(hsv, (0, 0, 155), (179, 90, 255))
        for candidate in (mask, mask | gray):
            glyphs = read_glyphs(candidate)
            if len(glyphs) != 3 or self.score_glyph(glyphs[1], (11,))[0][0] < .65:
                continue
            current, capacity = self.digit(glyphs[0]), self.digit(glyphs[2])
            if current is not None and capacity and current <= capacity:
                return current
        return None

    def lobby(self, frame):
        if self.match(frame, 'title') and self.match(frame, 'count_label'):
            return self.match(frame, 'challenge'), self.match(frame, 'close')
        return None

    def options(self, frame):
        if not self.match(frame, 'opponents') or not self.match(frame, 'local'):
            return None
        own_power = self.power(frame[337:365, 274:385])
        if own_power is None:
            return None
        rows = []
        for top in ROW_TOPS:
            power = self.power(frame[top:top + 22, 842:947])
            fight = self.vision.find(frame, 'score_fight', (958, top - 58, 150, 61), .85)
            if power is None or not fight:
                return None
            rows.append((power, *fight[1:]))
        refresh = self.match(frame, 'refresh') if self.match(frame, 'copper') else None
        return own_power, tuple(rows), refresh[1:] if refresh else None

    def choose_opponent(self):
        options = self.wait_stable(self.options, '积分赛本服列表及五个战力数值', seconds=14, fast=True)
        for refreshed in range(MAX_REFRESHES + 1):
            own_power, rows, refresh = options
            power, x, y = min(rows, key=lambda row: row[0])
            if power < own_power or refreshed == MAX_REFRESHES:
                return own_power, power, x, y
            if not refresh:
                raise StopRun('积分赛未确认铜币刷新按钮。')
            previous_count = self.adb.last_frame[594:619, 255:314].copy()
            self.tap(*refresh, f'目前最低 {power} 万，刷新对手（{refreshed + 1}/{MAX_REFRESHES}）')

            def updated(frame):
                next_options = self.options(frame)
                count = frame[594:619, 255:314]
                count_changed = np.count_nonzero(cv2.absdiff(count, previous_count).max(axis=2) > 35) >= 20
                if next_options and (next_options[1] != rows or count_changed):
                    return next_options
                return None

            options = self.wait_stable(updated, '刷新后的对手列表', seconds=14, fast=True)

    def battle_action(self, frame):
        if self.match(frame, 'defeat'):
            button = self.match(frame, 'defeat_confirm')
            return ('defeat', *button[1:]) if button else None
        if self.match(frame, 'result'):
            button = self.match(frame, 'confirm')
            return ('confirm', *button[1:]) if button else None
        button = self.match(frame, 'skip')
        return ('skip', *button[1:]) if button else None

    def settle(self):
        action, x, y = self.wait_stable(self.battle_action, '积分赛战斗或结算', seconds=110, fast=True)
        if action == 'skip':
            self.tap(x, y, '跳过积分赛战斗')

            def result(frame):
                button = self.battle_action(frame)
                return button if button and button[0] != 'skip' else None

            action, x, y = self.wait_stable(result, '积分赛结算的确定按钮', seconds=110, fast=True)
        defeated = action == 'defeat'
        self.tap(x, y, '确认积分赛失败结算' if defeated else '确认积分赛结算')
        return defeated

    def leave(self, defeated=False):
        def exit_state(frame, *, allow_hint=True):
            if self.match(frame, 'upgrade_hint'):
                return ('hint',) if allow_hint and self.match(frame, 'continue') else None
            lobby = self.lobby(frame)
            if lobby and lobby[1]:
                return ('close', *lobby[1][1:])
            return ('home',) if not defeated and self.is_home(frame) else None

        state = self.wait_stable(exit_state, '积分赛大厅、强化提示或主城', seconds=25, fast=True)
        if state[0] == 'hint':
            self.tap(*DEFEAT_DISMISS_POINT, '点击空白处关闭强化装备提示')
            state = self.wait_stable(lambda frame: exit_state(frame, allow_hint=False),
                                     '强化提示关闭后的积分赛大厅', seconds=25, fast=True)
        if state[0] == 'close':
            self.tap(*state[1:], '关闭积分赛大厅')
            self.wait_stable(lambda frame: True if self.is_home(frame) else None, '返回主城', fast=True)

    def home_entry(self, frame):
        def entry(frame):
            button = self.match(frame, 'entry') if self.is_home(frame) else None
            return button[1:] if button else None

        for attempt in range(3):
            if entry(frame):
                return self.wait_stable(entry, '主城的积分赛入口', seconds=4, fast=True)
            if attempt == 2:
                break
            print('从左往右滑动主城，寻找积分赛。', flush=True)
            self.pan_home_right(frame)
            self.wait_stable(lambda f: True if self.is_home(f) else None, '滑动后的主城', fast=True)
            frame = self.adb.last_frame
        raise StopRun('主城已向右滑动两次，仍未识别到积分赛入口。')

    def wait_for_challenge(self):
        def challenge(frame):
            lobby = self.lobby(frame)
            if lobby:
                count = self.attempt_count(frame)
                if count == 0 or (count is not None and lobby[0]):
                    point = lobby[0][1:] if lobby[0] else None
                    return count, point
            return None

        def entry_state(frame):
            if self.match(frame, 'rank_reward'):
                return 'rank_reward'
            if self.match(frame, 'reward_granted'):
                return 'reward_granted'
            return challenge(frame)

        state = self.wait_stable(entry_state, '积分赛挑战次数或奖励弹窗', seconds=14, fast=True)
        if state == 'rank_reward':
            self.tap(*REWARD_DISMISS_POINT, '收起积分赛段位奖励')
            state = self.wait_stable(
                lambda frame: 'reward_granted' if self.match(frame, 'reward_granted') else None,
                '积分赛奖励发放弹窗', seconds=14, fast=True,
            )
        if state == 'reward_granted':
            self.tap(*REWARD_DISMISS_POINT, '收起积分赛奖励发放弹窗')
            return self.wait_stable(challenge, '奖励关闭后的积分赛挑战次数', seconds=14, fast=True)
        return state

    def run_once(self):
        self.wait_stable(lambda f: True if self.is_home(f) else None, '积分赛开始前的主城', fast=True)
        daily = DailyChallenge(self.adb, self.adb.last_frame)
        if daily.entry:
            if daily.entry['status'] == 'complete':
                print('这个角色今天已由脚本打过积分赛，跳过。', flush=True)
                return
            raise StopRun('今日已有一次积分赛挑战发起记录，结算未确认。请在游戏里查看战报。')

        # Reading the device ID clears ADB's screenshot cache.
        point = self.home_entry(self.adb.frame(fast=True))
        self.tap(*point, '进入积分赛')
        count, point = self.wait_for_challenge()
        if count == 0:
            print('积分赛当前挑战次数为 0，直接返回主城。', flush=True)
            self.leave()
            return
        self.tap(*point, '打开本服对手列表')
        own_power, power, x, y = self.choose_opponent()
        daily.begin()
        self.tap(x, y, f'本队 {own_power} 万，挑战 {power} 万的对手')
        defeated = self.settle()
        daily.finish()
        self.leave(defeated)
        print('积分赛已结算一场，已回到主城。', flush=True)


def run_task(adb, vision):
    if not adb.run:
        raise StopRun('只读模式禁止运行积分赛。')
    ScoreMatch(adb, vision).run_once()
