"""小队突袭：邀请第一位组织助战，用游戏内自动战斗打完剩余收益次数。"""
import time

import cv2

from clear_stamina import Runner, StopRun, check_stop


class RaidLoadTimeout(StopRun):
    """The battle or its result did not appear after departure."""


TARGETS = {
    'entry': ((90, 230, 1110, 410), .77),
    'title': ((100, 0, 355, 130), .83),
    'organization': ((935, 660, 145, 49), .86),
    'invite': ((330, 146, 108, 89), .83),
    'joined': ((347, 165, 91, 56), .86),
    'invite_limit': ((355, 164, 90, 70), .88),
    'leave_question': ((480, 280, 314, 78), .90),
    'leave_confirm': ((520, 404, 234, 94), .90),
    'depart': ((1090, 511, 185, 200), .85),
    'close': ((1170, 0, 80, 65), .83),
    'count_label': ((515, 610, 235, 49), .87),
    'free': ((474, 649, 70, 56), .83),
    'free_mumu': ((474, 649, 70, 56), .87),
    'attack': ((1085, 535, 108, 104), .77),
    'victory': ((420, 63, 440, 220), .88),
    'dismiss': ((494, 651, 322, 57), .82),
}
ASSIST_ROW_HEIGHT = 95
VISIBLE_ASSIST_ROWS = 5


def raid_match(frame, vision, name):
    roi, threshold = TARGETS[name]
    return vision.find(frame, 'raid_' + name, roi, threshold)


class Raid(Runner):
    def match(self, frame, name):
        return raid_match(frame, self.vision, name)

    def remaining(self, frame):
        if not self.match(frame, 'title') or not self.match(frame, 'count_label'):
            return None
        scores = []
        for count in range(3):
            match = self.vision.find(frame, f'raid_count_{count}', (714, 613, 47, 44), .64)
            if match:
                scores.append((match[0], count))
        scores.sort(reverse=True)
        if scores and scores[0][0] >= .85 and (len(scores) == 1 or scores[0][0] - scores[1][0] >= .10):
            return scores[0][1]
        return None

    def lobby(self, frame, expected=None):
        button = self.match(frame, 'organization')
        count = self.remaining(frame) if button else None
        if count is None or (expected is not None and count != expected):
            return None
        if count > 0 and not self.free_rewards(frame):
            return None
        return count, button[1], button[2]

    def assist_row(self, frame, name, row):
        (x, y, w, h), threshold = TARGETS[name]
        return self.vision.find(frame, 'raid_' + name, (x, y + row * ASSIST_ROW_HEIGHT, w, h), threshold)

    def team_button(self, frame, remaining, *, invited_row=None):
        if self.remaining(frame) != remaining or not self.free_rewards(frame):
            return None
        depart = self.match(frame, 'depart')
        if not depart:
            return None
        if invited_row is not None:
            return depart[1:] if self.assist_row(frame, 'joined', invited_row) else None
        for row in range(VISIBLE_ASSIST_ROWS):
            invite = self.assist_row(frame, 'invite', row)
            if invite:
                return row, *invite[1:]
            if not self.assist_row(frame, 'invite_limit', row):
                break
        return None

    def free_rewards(self, frame):
        if not (self.match(frame, 'free') or self.match(frame, 'free_mumu')):
            return False
        checkbox = frame[662:693, 486:515]
        return (checkbox.max(axis=2) > 145).sum() < 6

    def battle_ready(self, frame):
        # The two white pause bars remain visible through most skill effects.
        region = cv2.inRange(frame[25:49, 1224:1261], (145, 145, 145), (255, 255, 255))
        pause = self.vision.templates['raid_pause'][:, :, 0]
        score = cv2.matchTemplate(region, pause, cv2.TM_CCOEFF_NORMED).max()
        return score >= .80 and self.match(frame, 'attack') is not None

    def reward_ready(self, frame):
        return self.match(frame, 'dismiss') and self.match(frame, 'victory')

    def auto_match(self, frame, name, roi, threshold):
        x, y, w, h = roi
        # Match the text independently of the scenery and the rotating shuriken icon.
        region = cv2.inRange(frame[y:y+h, x:x+w], (155, 155, 155), (255, 255, 255))
        template = self.vision.templates['raid_auto_' + name][:, :, 0]
        _, score, _, (left, top) = cv2.minMaxLoc(
            cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED))
        if score >= threshold:
            return x + left + template.shape[1] // 2, y + top + template.shape[0] // 2

    def auto_battle_state(self, frame, *, allow_toggle=False):
        if self.reward_ready(frame):
            return 'reward', None
        if self.auto_match(frame, 'active', (577, 74, 135, 37), .76):
            return 'auto', None
        if allow_toggle and self.battle_ready(frame):
            button = self.auto_match(frame, 'button', (21, 243, 55, 48), .75)
            if button:
                return 'toggle', (button[0], button[1] - 20)

    def fight(self):
        state, point = self.wait_stable(
            lambda frame: self.auto_battle_state(frame, allow_toggle=True),
            '小队突袭战斗加载及自动战斗状态', seconds=50,
            fast=True, timeout_error=RaidLoadTimeout)
        if state == 'toggle':
            self.tap(*point, '开启游戏内自动战斗')
            state, _ = self.wait_stable(self.auto_battle_state, '「自动战斗中」或胜利结算',
                                         seconds=12, fast=True)
        if state == 'auto':
            print('已确认自动战斗，等待胜利结算。', flush=True)
            self.wait_stable(lambda f: True if self.reward_ready(f) else None,
                             '小队突袭胜利结算', seconds=180, fast=True)
        self.tap(1040, 438, '胜利结算已显示关闭提示，点击空白收起')

    def run_once(self):
        def home_entry(frame):
            button = self.match(frame, 'entry') if self.is_home(frame) else None
            return button[1:] if button else None

        x, y = self.wait_stable(home_entry, '主城的小队突袭入口', seconds=6)
        self.tap(x, y, '从主城进入小队突袭')
        count, x, y = self.wait_stable(self.lobby, '小队突袭大厅及今日可收益次数')
        while count > 0:
            self.tap(x, y - 31, f'小队突袭剩余 {count}/2 次，进入组织助战')
            row, invite_x, invite_y = self.wait_stable(
                lambda frame: self.team_button(frame, count), '首位可邀请的组织助战')
            self.tap(invite_x, invite_y, f'邀请列表第 {row + 1} 位组织助战')
            point = self.wait_stable(lambda frame: self.team_button(frame, count, invited_row=row),
                                     '所邀助战加入及出战按钮')
            self.tap(*point, '确认普通收益，开始出战')
            self.fight()
            count, x, y = self.wait_stable(lambda frame: self.lobby(frame, count - 1),
                                           f'结算后剩余次数降为 {count - 1}/2', seconds=40)

        def lobby_close(frame):
            button = self.match(frame, 'close') if self.lobby(frame, 0) else None
            return (button[1] + 12, button[2]) if button else None

        point = self.wait_stable(lobby_close, '小队突袭大厅的关闭按钮')
        self.tap(*point, '今日可收益次数已用完，退出小队突袭')
        self.wait_stable(lambda frame: True if self.is_home(frame) else None, '返回主城')
        print('小队突袭今日剩余 0/2 次，已返回主城。', flush=True)


def run_task(adb, vision):
    if not adb.run:
        raise StopRun('只读模式禁止运行小队突袭。')
    Raid(adb, vision, seconds=600, preview=False).run_once()
