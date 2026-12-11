"""火影忍者清体力：本地识图 + Android ADB。仅在显式 --run 时点击。

开始前停在主城、一乐外卖、装备或装备材料弹层；勿停在副本地图。
截图只保留在内存。Esc（预览窗口）、Ctrl+C 或关闭窗口停止。
"""
from __future__ import annotations

import argparse
from base64 import b64encode
import ctypes
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import time

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
DEFAULT_ADB = None  # Discover the running emulator only after the user chooses a task.
TITLE = 'Naruto stamina - ESC / close = STOP'
PART_CENTERS = ((180, 240), (349, 240), (518, 240),
                (180, 407), (349, 407), (518, 407))
RANK_ORIGINS = ((170, 253), (339, 253), (508, 253),
                (170, 420), (339, 420), (508, 420))
PART_NAMES = ('巨刃', '兜', '甲胄', '之书', '项链', '戒指')
MIN_SWEEP_STAMINA = 5
OCR_ROOT = os.environ.get('NARUTO_OCR_ROOT')
RANK_OCR_TIMEOUT = 20


def choose_part(ranks, exhausted):
    candidates = [i for i in range(6) if i not in exhausted]
    return min(candidates, key=lambda i: (ranks[i], i)) if candidates else None


def rank_mask(image):
    """Only the yellow +N at the card's bottom right; never the top-left Lv."""
    yellow = cv2.inRange(cv2.cvtColor(image, cv2.COLOR_BGR2HSV),
                         (18, 140, 150), (42, 255, 255))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(yellow)
    # Anchor to the plus sign, excluding gold equipment artwork at its left.
    # Keep short disconnected pieces: the bottom of "3" may be a separate blob.
    plus = []
    for label in range(1, count):
        x, y, w, h, area = stats[label]
        if not (8 <= x <= 30 and y >= 3 and 7 <= w <= 15 and 7 <= h <= 15
                and .75 <= w/h <= 1.4 and 20 <= area <= 90):
            continue
        glyph = labels[y:y+h, x:x+w] == label
        arm = glyph[h//4:h-h//4].sum(axis=1).max()
        stem = glyph[:, w//4:w-w//4].sum(axis=0).max()
        if arm >= w-2 and stem >= h-2:
            plus.append(label)
    if len(plus) != 1:
        return None
    anchor = plus[0]
    px, py, pw, ph, _ = stats[anchor]
    mask = np.zeros_like(yellow)
    mask[labels == anchor] = 255
    for label in range(1, count):
        x, y, w, h, area = stats[label]
        if (px+pw-1 <= x < px+pw+36 and y >= py-8 and y+h <= py+ph+3
                and 3 <= h <= 22 and w <= 15 and area >= 8):
            mask[labels == label] = 255
    x, y, w, h = cv2.boundingRect(mask)
    if w < 10 or h < 9:
        return None
    return cv2.resize(mask[y:y+h, x:x+w], (64, 40), interpolation=cv2.INTER_NEAREST)


def rank_digits(mask):
    """Split by blank columns, keeping disconnected strokes of one digit together."""
    if mask is None:
        return []
    columns = np.flatnonzero(mask.any(axis=0))
    if not len(columns):
        return []
    groups = np.split(columns, np.where(np.diff(columns) > 1)[0]+1)
    result = []
    for group in groups[1:]:  # The leftmost glyph is the anchored plus sign.
        digit = mask[:, group[0]:group[-1]+1]
        x, y, w, h = cv2.boundingRect(digit)
        result.append(cv2.resize(digit[y:y+h, x:x+w], (24, 32),
                                 interpolation=cv2.INTER_NEAREST) > 0)
    return result


def digit_similarity(digit, sample):
    # Compensate for one pixel of normalized raster alignment without blurring
    # the distinct strokes of 2 and 3 into each other.
    best = 0.
    padded = np.pad(digit, 1)
    for dy in range(3):
        for dx in range(3):
            shifted = padded[dy:dy+32, dx:dx+24]
            score = np.count_nonzero(shifted & sample) / max(1, np.count_nonzero(shifted | sample))
            best = max(best, score)
    return best


def counter_glyph(mask):
    x, y, w, h = cv2.boundingRect(mask)
    return cv2.resize(mask[y:y+h, x:x+w], (24, 32),
                      interpolation=cv2.INTER_NEAREST) > 0


class StopRun(Exception):
    pass


class UserStop(StopRun):
    pass


class MumuElevationRequired(StopRun):
    pass


def emulator_command(executable, *args):
    result = subprocess.run([str(executable), *args], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=12,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        if result.returncode == 740 and Path(executable).name.lower() == 'mumumanager.exe':
            raise MumuElevationRequired('MuMu 启动被 Windows 拒绝（740，要求管理员权限）。')
        detail = (result.stderr or result.stdout).decode('utf-8', errors='replace').strip()
        raise StopRun(detail or f'模拟器管理命令失败（退出码 {result.returncode}）。')
    return result.stdout.decode('utf-8', errors='replace')


def resolve_adb(requested=None):
    if requested:
        executable = str(requested) if Path(requested).is_file() else shutil.which(str(requested))
        if not executable:
            raise StopRun('指定的ADB不存在：' + str(requested))
        return executable
    candidates = []
    if os.name == 'nt':
        # Inspect running emulator installation paths, without scanning disks.
        output = emulator_command('powershell.exe', '-NoProfile', '-Command',
            "Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^(MuMu.*|dnplayer|Ld.*Headless)\\.exe$' } | Select-Object -ExpandProperty ExecutablePath")
        for line in output.splitlines():
            if line.strip():
                folder = Path(line.strip()).parent
                candidates.extend((folder / 'adb.exe', folder / 'shell' / 'adb.exe'))
    for variable in ('ProgramFiles', 'ProgramFiles(x86)'):
        if os.environ.get(variable):
            base = Path(os.environ[variable])
            candidates.extend((base / 'Netease' / 'MuMuPlayer' / 'nx_main' / 'adb.exe',
                               base / 'Netease' / 'MuMuPlayer-12.0' / 'shell' / 'adb.exe'))
    for executable in candidates:
        if executable.is_file():
            print('ADB：', executable, flush=True)
            return str(executable)
    executable = shutil.which('adb')
    if executable:
        return executable
    raise StopRun('未找到ADB；使用 --adb 指定模拟器的 adb.exe。')


def mumu_manager(executable):
    folder = Path(executable).resolve().parent
    for candidate in (folder / 'MuMuManager.exe', folder.parent / 'nx_main' / 'MuMuManager.exe',
                      folder.parent.parent.parent / 'nx_main' / 'MuMuManager.exe'):
        if candidate.is_file():
            return candidate
    return None


def mumu_info(manager):
    try:
        info = json.loads(emulator_command(manager, 'info', '-v', 'all'))
        rows = [info] if 'index' in info else list(info.values())
        return [row for row in rows if isinstance(row, dict) and 'index' in row]
    except (ValueError, TypeError, AttributeError) as error:
        raise StopRun('无法读取MuMu实例连接信息。') from error


def mumu_instances(executable):
    manager = mumu_manager(executable)
    return [row for row in mumu_info(manager) if row.get('is_android_started') and row.get('adb_port')] if manager else []


def mumu_serial(row):
    host = row.get('adb_host_ip') or '127.0.0.1'
    if host in ('0.0.0.0', 'localhost'):
        host = '127.0.0.1'
    return f"{host}:{int(row['adb_port'])}"


class Vision:
    def __init__(self):
        self.templates = {
            p.stem: cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
            for p in (ROOT / 'assets').glob('*.png')
        }
        self.scaled = {}
        self.rank_samples = {int(name[5:]): rank_mask(im)
                             for name, im in self.templates.items() if name.startswith('rank_')}
        self.rank_digit_samples = {}
        self.rank_ocr_cache = {}
        for value, mask in self.rank_samples.items():
            digits = rank_digits(mask)
            if len(digits) == len(str(value)):
                for number, digit in zip(str(value), digits):
                    self.rank_digit_samples.setdefault(number, []).append(digit)
        counter = self.templates['sweep_zero']
        self.templates['sweep_counter_end'] = counter[:, 25:82]
        self.sweep_slash = counter_glyph(cv2.inRange(counter[:, 25:36],
                                                    (130, 130, 130), (255, 255, 255)))
        glyphs = [tile[:, :, 0] > 0
                  for tile in np.hsplit(self.templates['sweep_counter_digits'], 11)]
        self.sweep_digits = [[glyph] for glyph in glyphs[:10]]
        self.sweep_digits[8].append(glyphs[10])

    def find(self, frame, name, roi=(0, 0, 1280, 720), threshold=.79, *, brightness=(.77, 1.30)):
        x, y, w, h = roi
        region = frame[y:y+h, x:x+w]
        best = None
        scales = (.65, .70, .75, .80, .85, .90, .95, 1., 1.05, 1.10) if name == 'sweep_word' else (.90, .95, 1., 1.05, 1.10)
        for scale in scales:
            key = (name, scale)
            if key not in self.scaled:
                self.scaled[key] = cv2.resize(self.templates[name], None, fx=scale, fy=scale)
            template = self.scaled[key]
            th, tw = template.shape[:2]
            if th > h or tw > w:
                continue
            scores = cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED)
            _, score, _, pos = cv2.minMaxLoc(scores)
            patch = region[pos[1]:pos[1]+th, pos[0]:pos[0]+tw]
            # Correlation alone also matches a dimmed button behind a modal.
            ratio = float(patch.mean()) / max(float(template.mean()), 1.)
            if score >= threshold and brightness[0] < ratio < brightness[1]:
                candidate = (float(score), x+pos[0]+tw//2, y+pos[1]+th//2)
                if best is None or candidate[0] > best[0]:
                    best = candidate
        return best

    def announcement(self, frame):
        if self.find(frame, 'notice_reconnect', (310, 272, 165, 63), .94):
            return 'reconnect', None
        if self.find(frame, 'notice_loading', (489, 393, 305, 75), .89):
            return 'notice_loading', None
        if self.find(frame, 'notice_title', (200, 10, 254, 136), .91, brightness=(.27, 1.30)):
            close = self.find(frame, 'notice_close', (991, 40, 137, 107), .92)
            return 'notice', close[1:] if close else None
        return None, None

    def state(self, frame):
        checks = [
            ('empty', 'no_stamina', (370, 140, 530, 250)),
            ('start', 'start', (690, 425, 340, 170)),
            ('craft', 'craft', (365, 500, 190, 110)),
            ('equip', 'equip', (335, 500, 240, 110)),
            ('sweep', 'sweep', (300, 500, 310, 115)),
            ('result', 'result', (240, 90, 390, 230)),
            ('result', 'sweep_word', (240, 90, 390, 230)),
            ('owned_detail', 'owned_detail', (430, 150, 440, 140)),
            ('equipment', 'equipment', (655, 325, 310, 110)),
            ('takeaway', 'takeaway', (0, 80, 210, 150)),
            ('home', 'home', (0, 580, 190, 140)),
        ]
        for state, name, roi in checks:
            found = self.find(frame, name, roi)
            if found:
                if state == 'owned_detail' and not self.find(frame, 'owned_attributes', (450, 260, 280, 100), .80):
                    continue
                if state in ('craft', 'equip', 'sweep') and not self.find(frame, 'material', (640, 145, 260, 140), .77):
                    continue
                return state, found
        return 'unknown', None

    def missing_materials(self, frame):
        # Gray/black artwork can be an owned material. Only the explicit
        # yellow "可扫荡" label proves this slot is offered for sweeping.
        samples = ('material_sweepable', 'material_sweepable_mumu_book',
                   'material_sweepable_mumu_metal')
        return [x for x in (736, 827, 918, 1009, 1100, 1191)
                if any(self.find(frame, name, (x-45, 470, 90, 55), .83)
                       for name in samples)]

    def advance_ready(self, frame):
        button = self.find(frame, 'advance_button', (1080, 510, 190, 100), .84)
        if button and self.find(frame, 'advance_copper_cost', (675, 510, 240, 100), .81):
            return button  # The cost template includes the copper icon, not gold.
        return None

    def sweep_stamina(self, frame, state):
        y = 111 if state == 'result' else 198
        # The right-hand suffix takes priority: with 200/200 the numerator
        # can correlate more strongly with the /200 template than the suffix.
        for left in (820, 738):
            anchor = self.find(frame, 'sweep_counter_end', (left, y, 895-left, 50), .84)
            if anchor and (value := self._sweep_numerator(frame, anchor)) is not None:
                return value
        return None

    def _sweep_numerator(self, frame, anchor):
        # Require the slash and the complete numerator back to the colon.
        _, cx, cy = anchor
        left = cx - 107
        mask = cv2.inRange(frame[cy-12:cy+12, left:cx], (130, 130, 130), (255, 255, 255))
        columns = np.flatnonzero(mask.any(axis=0))
        groups = [group for group in np.split(columns, np.flatnonzero(np.diff(columns) > 1) + 1)
                  if np.count_nonzero(mask[:, group]) >= 3]
        slash = next((i for i, group in enumerate(groups)
                      if len(group) and abs(left + group.mean() - (cx - 23)) <= 4), None)
        if slash is None:
            return None
        group = groups[slash]
        slash_mask = mask[:, group[0]:group[-1]+1]
        if digit_similarity(counter_glyph(slash_mask), self.sweep_slash) < .70:
            return None
        digits = []
        right = int(group[0])
        for group in reversed(groups[:slash]):
            gap = right - int(group[-1]) - 1
            if not 1 <= gap <= 7:
                return None
            glyph = mask[:, group[0]:group[-1]+1]
            _, _, w, h = cv2.boundingRect(glyph)
            if 2 <= w <= 5 and 8 <= h <= 14:
                rows = np.flatnonzero(glyph.any(axis=1))
                if (not digits or (len(digits) > 1 and digits[-1] == 0)
                        or np.count_nonzero(np.diff(rows) > 1) != 1):
                    return None
                return int(''.join(str(digit) for digit in reversed(digits)))
            if len(digits) >= 4 or not (4 <= w <= 17 and 14 <= h <= 23):
                return None
            normalized = counter_glyph(glyph)
            scores = sorted((max(digit_similarity(normalized, sample) for sample in samples), digit)
                            for digit, samples in enumerate(self.sweep_digits))
            score, digit = scores[-1]
            if score < .71 or score - scores[-2][0] < .055:
                return None
            digits.append(digit)
            right = int(group[0])
        return None

    def meal(self, frame):
        found = [self.find(frame, name, (200, 80, 800, 190), .75)
                 for name in ('meal_ready', 'meal_ready_alt')]
        return max((m for m in found if m), default=None)

    def read_rank_masks(self, masks):
        """Run only the local recognition model, once per batch of unseen masks."""
        pending = {mask.tobytes(): mask for mask in masks if mask.tobytes() not in self.rank_ocr_cache}
        if pending and OCR_ROOT:
            if len(self.rank_ocr_cache) >= 128:
                self.rank_ocr_cache.clear()
                pending = {mask.tobytes(): mask for mask in masks}
            python = Path(OCR_ROOT) / '.venv' / 'Scripts' / 'python.exe'
            model = Path(OCR_ROOT) / 'models' / 'official_models' / 'PP-OCRv6_small_rec'
            if not (python.is_file() and (model / 'inference.pdiparams').is_file()):
                return [self.rank_ocr_cache.get(mask.tobytes()) for mask in masks]
            encoded = [b64encode(cv2.imencode('.png', mask)[1]).decode('ascii')
                       for mask in pending.values()]
            try:
                with subprocess.Popen([str(python), '-B', str(ROOT / 'rank_ocr.py'), str(model)],
                                      text=True, encoding='utf-8', stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
                    end = time.monotonic() + RANK_OCR_TIMEOUT
                    payload = json.dumps(encoded)
                    try:
                        while True:
                            check_stop()
                            if time.monotonic() >= end:
                                raise subprocess.TimeoutExpired(process.args, RANK_OCR_TIMEOUT)
                            try:
                                output, _ = process.communicate(payload, timeout=.25)
                                break
                            except subprocess.TimeoutExpired:
                                payload = None
                    finally:
                        if process.poll() is None:
                            process.kill()
                    check_stop()
                    results = json.loads(output) if process.returncode == 0 else []
            except (OSError, ValueError, subprocess.TimeoutExpired):
                results = []
            for index, key in enumerate(pending):
                pair = results[index*2:index*2+2]
                value = None
                if len(pair) == 2:
                    (first, confidence), (second, other_confidence) = pair
                    if first == second and min(confidence, other_confidence) >= .96:
                        value = first
                self.rank_ocr_cache[key] = value
        return [self.rank_ocr_cache[mask.tobytes()] for mask in masks]

    def ranks(self, frame):
        ranks = []
        unknown = []
        for i, (x, y) in enumerate(RANK_ORIGINS):
            # A taller crop tolerates small viewport offsets and keeps digit
            # bottoms intact. The plus anchor excludes artwork and card borders.
            mask = rank_mask(frame[y-5:y+34, x:x+55])
            digits = rank_digits(mask)
            if not 1 <= len(digits) <= 2:
                raise StopRun(f'无法读取{PART_NAMES[i]}右下角的+数值，停止，未刷默认装备。')
            value = ''
            for digit in digits:
                scored = []
                for number, samples in self.rank_digit_samples.items():
                    score = max(digit_similarity(digit, sample) for sample in samples)
                    scored.append((score, number))
                scored.sort(reverse=True)
                if not scored or scored[0][0] < .68 or (len(scored) > 1 and scored[0][0]-scored[1][0] < .12):
                    value += '?'
                else:
                    value += scored[0][1]
            if '?' in value:
                unknown.append((i, mask, value))
                ranks.append(None)
            else:
                ranks.append(int(value))
        if unknown:
            reads = self.read_rank_masks([mask for _, mask, _ in unknown])
            for (i, _, value), result in zip(unknown, reads):
                pattern = r'\+' + value.replace('?', '[0-9]')
                if not result or not re.fullmatch(pattern, result):
                    raise StopRun(f'{PART_NAMES[i]}右下角+数字识别不确定；停止，不猜测装备等级。')
                ranks[i] = int(result[1:])
                if str(ranks[i]) != result[1:]:
                    raise StopRun(f'{PART_NAMES[i]}右下角+数字格式不明确；停止，不猜测装备等级。')
        return ranks

    def selected_part(self, frame):
        # Read the six known equipment names at the top right. Selected-card
        # glow and icon scaling are deliberately excluded from this decision.
        right = cv2.inRange(cv2.cvtColor(frame[110:168, 785:1140], cv2.COLOR_BGR2HSV),
                            (8, 160, 170), (38, 255, 255))
        scores = []
        for i in range(6):
            name = f'part_name_{i}'
            best = 0.
            for scale in (1.1, 1.15, 1.2, 1.25, 1.3, 1.35, 1.4, 1.45, 1.5):
                key = (name, 'title', scale)
                if key not in self.scaled:
                    sample = cv2.cvtColor(self.templates[name], cv2.COLOR_BGR2GRAY)
                    self.scaled[key] = cv2.resize(sample, None, fx=scale, fy=scale)
                score = cv2.minMaxLoc(cv2.matchTemplate(right, self.scaled[key], cv2.TM_CCOEFF_NORMED))[1]
                best = max(best, score)
            scores.append((best, i))
        scores.sort(reverse=True)
        if scores[0][0] < .74 or scores[0][0] - scores[1][0] < .12:
            return None
        return scores[0][1]


class Adb:
    def __init__(self, executable, serial=None, run=False):
        self.executable = executable
        self.serial = serial
        self.run = run
        self.raw_shape = None
        self.last_frame = None
        self.raw_capture_supported = True

    def call(self, *args, scoped=True, timeout=12):
        # A previous screenshot cannot verify the screen after a new command.
        self.last_frame = None
        cmd = [self.executable]
        if scoped and self.serial:
            cmd += ['-s', self.serial]
        cmd += list(args)
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=timeout, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode:
            raise StopRun(result.stderr.decode('utf-8', errors='replace').strip())
        return result.stdout

    def select(self):
        for instance in mumu_instances(self.executable):
            address = mumu_serial(instance)
            if self.serial is None or self.serial == address:
                self.call('connect', address, scoped=False)
        lines = self.call('devices', scoped=False).decode().splitlines()[1:]
        ready = [line.split()[0] for line in lines if line.strip().endswith('\tdevice')]
        if not self.serial and len(ready) > 1:
            # MuMu exposes both emulator-5554 and its TCP address for one Android.
            # Collapse only proven aliases; distinct instances still require --serial.
            unique = {}
            for serial in ready:
                identity = self.call('-s', serial, 'shell', 'cat',
                                     '/proc/sys/kernel/random/boot_id', scoped=False).strip()
                unique.setdefault(identity or serial, serial)
            ready = list(unique.values())
        if self.serial:
            if self.serial not in ready:
                raise StopRun('指定的模拟器未就绪；请自行确认ADB连接/授权。')
        elif len(ready) == 1:
            self.serial = ready[0]
        else:
            raise StopRun(f'需要唯一已连接设备，当前为 {ready}；使用 --serial 指定。')
        print('设备：', self.serial, flush=True)

    def frame(self, *, fast=False):
        im = None
        if fast and self.raw_capture_supported:
            try:
                data = self.call('exec-out', 'screencap')
            except StopRun:
                data = b''
            if len(data) >= 16:
                w, h, pixel_format = struct.unpack_from('<III', data)
                offset = len(data) - w * h * 4
                if w and h and pixel_format in (1, 2) and offset in (12, 16):
                    pixels = np.frombuffer(data, np.uint8, offset=offset).reshape(h, w, 4)
                    im = cv2.cvtColor(pixels, cv2.COLOR_RGBA2BGR)
            if im is None:
                self.raw_capture_supported = False
        if im is None:
            data = self.call('exec-out', 'screencap', '-p')
            im = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if im is None:
            raise StopRun('无法解码模拟器截图。')
        h, w = im.shape[:2]
        if abs(w/h - 16/9) > .035:
            raise StopRun(f'仅支持横屏16:9，当前截图 {w}×{h}；未执行点击。')
        self.raw_shape = (w, h)
        self.last_frame = cv2.resize(im, (1280, 720))
        return self.last_frame

    def tap(self, x, y):
        if not self.run:
            raise StopRun('只读模式禁止点击；检查后通过 --run 启动。')
        if self.raw_shape is None:
            raise StopRun('尚未取得有效截图。')
        check_stop()
        w, h = self.raw_shape
        self.call('shell', 'input', 'tap', str(round(x*w/1280)), str(round(y*h/720)))


def check_stop():
    if os.name == 'nt' and ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000:
        raise UserStop('已按 Esc 停止。')


class Runner:
    def __init__(self, adb, vision, seconds=1800, preview=True):
        self.adb, self.vision = adb, vision
        self.deadline = time.monotonic() + seconds
        self.preview = preview
        self.meals_checked = False
        self.opened_menu = False
        self.exhausted_parts = set()
        self.target_part = None
        self.last_material = None
        self.owned_slots = {}
        self.add_attempted = set()
        self.last_ranks = None
        self.phase = None
        self.phase_since = time.monotonic()
        self.repeat = 0
        self.last_action = None
        self.actions = 0
        self.sweep_residual = None

    def is_home(self, frame):
        return bool(self.vision.find(frame, 'home', (0, 580, 190, 140)))

    def pan_home_right(self, frame):
        if not self.adb.run:
            raise StopRun('只读模式禁止滑动主城。')
        if not self.is_home(frame) or self.adb.raw_shape is None:
            raise StopRun('未确认主城，停止滑动。')
        check_stop()
        w, h = self.adb.raw_shape
        y = str(round(300*h/720))
        self.adb.call('shell', 'input', 'swipe', str(round(300*w/1280)), y,
                      str(round(1100*w/1280)), y, '500')
        time.sleep(.8)

    def wait_stable(self, observe, description, seconds=10, *, fast=False, timeout_error=StopRun):
        previous = None
        end = min(self.deadline, time.monotonic() + seconds)
        while time.monotonic() < end:
            check_stop()
            current = observe(self.adb.frame(fast=fast))
            if current is not None and current == previous:
                return current
            previous = current
            time.sleep(.16)
        raise timeout_error(f'未确认{description}，流程停止。')

    def show(self, frame, state):
        check_stop()
        if self.preview:
            im = cv2.resize(frame, (960, 540))
            cv2.putText(im, state, (12, 28), 0, .8, (0, 255, 0), 2)
            cv2.imshow(TITLE, im)
            if cv2.waitKey(1) & 255 == 27:
                raise UserStop('已按 Esc 停止。')
            if cv2.getWindowProperty(TITLE, cv2.WND_PROP_VISIBLE) < 1:
                raise StopRun('预览窗口已关闭。')

    def tap(self, x, y, label):
        self.repeat = self.repeat + 1 if self.last_action == label else 1
        self.last_action = label
        if self.repeat > 4:
            raise StopRun('同一动作未取得进展：' + label)
        self.actions += 1
        if self.actions > 350:
            raise StopRun('达到本轮动作上限。')
        print(label, flush=True)
        self.adb.tap(x, y)
        time.sleep(.45)

    def return_home(self, reason):
        """Only normal completion unwinds known game screens; Esc never calls this."""
        print(reason + '；正在返回主界面。', flush=True)
        for _ in range(12):
            check_stop()
            frame = self.adb.frame()
            state, found = self.vision.state(frame)
            self.show(frame, state)
            if state == 'home':
                print('已确认返回主界面。', flush=True)
                return
            if state == 'empty':
                self.tap(found[1]+238, found[2], '关闭体力不足提示')
            elif state in ('start', 'result', 'sweep', 'craft', 'equip', 'owned_detail'):
                self.tap(1100, 350, '关闭扫荡或材料弹层')
            elif state in ('equipment', 'takeaway'):
                self.tap(1215, 40, '退出到主界面')
            else:
                time.sleep(.5)
        raise StopRun('清体力已结束，但未能确认返回主界面；停止，不再点击。')

    def wait_sweep_result(self):
        # The start panel's title can briefly match the result during animation.
        # Only poll here after a confirmed start click, never submit twice.
        end = min(self.deadline, time.monotonic() + 12)
        while time.monotonic() < end:
            check_stop()
            frame = self.adb.frame()
            state, _ = self.vision.state(frame)
            self.show(frame, state)
            if state == 'empty':
                return frame
            if state == 'result':
                return self.close_sweep_result(frame)
            time.sleep(.18)
        raise StopRun('开始扫荡后未识别到结果或体力不足提示，停止，未重复点击开始。')

    def close_sweep_result(self, frame):
        previous_stamina = self.vision.sweep_stamina(frame, 'result')
        self.tap(1100, 350, '跳过扫荡奖励动画或收起结果')
        end = min(self.deadline, time.monotonic() + 10)
        previous = None
        stable_since = None
        dismiss_sent = False
        while time.monotonic() < end:
            check_stop()
            frame = self.adb.frame()
            state, _ = self.vision.state(frame)
            self.show(frame, state)
            if state in ('sweep', 'craft', 'equip', 'equipment', 'owned_detail', 'home', 'empty'):
                return frame
            stamina = self.vision.sweep_stamina(frame, state) if state == 'result' else None
            if stamina is not None and stamina < MIN_SWEEP_STAMINA and stamina == previous_stamina:
                self.sweep_residual = stamina
            previous_stamina = stamina
            if state == 'result' and not dismiss_sent:
                # Track the reward rows and summary through the skip effect.
                patch = frame[170:540, 260:865]
                if previous is None or cv2.absdiff(previous, patch).mean() > 1.5:
                    stable_since = time.monotonic()
                elif time.monotonic() - stable_since >= .45:
                    self.tap(1100, 350, '扫荡结果已稳定，收起结果')
                    dismiss_sent = True
                previous = patch
            else:
                previous = None
            time.sleep(.18)
        raise StopRun('扫荡结果未能确认关闭，停止，未开始新一轮。')

    def observe_sweep_stamina(self, frame, button):
        end = min(self.deadline, time.monotonic() + 2.5)
        previous = None
        while True:
            check_stop()
            stamina = self.vision.sweep_stamina(frame, 'start')
            if stamina is not None and (stamina >= MIN_SWEEP_STAMINA or stamina == previous):
                return stamina, frame, button
            if time.monotonic() >= end:
                raise StopRun('未能确认扫荡面板右上角的体力值，已停在扫荡面板。')
            previous = stamina
            time.sleep(.12)
            frame = self.adb.frame()
            state, button = self.vision.state(frame)
            if state != 'start':
                return None, frame, None

    def loop(self):
        if self.preview:
            try:
                cv2.namedWindow(TITLE, cv2.WINDOW_AUTOSIZE)
            except cv2.error:
                self.preview = False
                print('当前OpenCV不含窗口组件；使用控制台运行，Esc或Ctrl+C仍可停止。', flush=True)
        unknown_since = None
        next_frame = None
        while time.monotonic() < self.deadline:
            frame = self.adb.frame() if next_frame is None else next_frame
            next_frame = None
            state, found = self.vision.state(frame)
            self.show(frame, state)
            if not self.adb.run:
                print('当前识别：', state, '；只读检查，没有点击。')
                if state == 'equipment':
                    ranks, frame = self.observe_ranks(frame)
                    if ranks is None:
                        raise StopRun('等待装备数值时页面发生变化；只读检查结束。')
                    target = choose_part(ranks, set())
                    print('右下角进阶数值：', ranks, '；优先装备：', PART_NAMES[target], flush=True)
                elif state in ('start', 'result'):
                    stamina = self.vision.sweep_stamina(frame, state)
                    print('扫荡体力：', stamina if stamina is not None else '未识别', flush=True)
                return
            if state == 'unknown':
                unknown_since = unknown_since or time.monotonic()
                if time.monotonic() - unknown_since > 10:
                    raise StopRun('连续10秒无法识别页面；停止，没有尝试未知按钮。')
                time.sleep(.35)
                continue
            unknown_since = None
            if state != self.phase:
                self.phase, self.phase_since = state, time.monotonic()
            elif time.monotonic() - self.phase_since > 45:
                raise StopRun('页面45秒没有进展：' + state)

            if state == 'empty':
                self.return_home('体力不足，没有购买体力')
                return
            if self.sweep_residual is not None and state in ('sweep', 'home'):
                self.return_home(f'扫荡结算确认剩余体力 {self.sweep_residual} 点，少于 {MIN_SWEEP_STAMINA} 点')
                return
            if state == 'owned_detail':
                self.dismiss_owned_detail()
                continue
            if state == 'home':
                if not self.meals_checked:
                    self.tap(1222, 55, '进入活动，先领一乐外卖')
                else:
                    if not self.opened_menu:
                        self.tap(277, 665, '打开装备菜单')
                        self.opened_menu = True
                    else:
                        self.tap(88, 560, '进入装备')
                        self.opened_menu = False
            elif state == 'takeaway':
                ready = self.vision.meal(frame)
                if ready:
                    self.tap(ready[1], ready[2]+185, '领取一份可领取的外卖体力')
                else:
                    # Two agreeing frames prevent a reward animation from ending collection early.
                    time.sleep(.6)
                    fresh = self.adb.frame()
                    if self.vision.state(fresh)[0] != 'takeaway':
                        continue
                    if self.vision.meal(fresh):
                        continue
                    self.meals_checked = True
                    self.tap(1215, 40, '外卖无可领取项，回主城')
            elif state == 'equipment':
                if not self.meals_checked:
                    self.tap(1215, 40, '先回主城检查一乐外卖')
                    continue
                ranks, frame = self.observe_ranks(frame)
                if ranks is None:
                    continue
                if ranks != self.last_ranks:
                    print('右下角进阶数值：' + '，'.join(f'{n}+{v}' for n, v in zip(PART_NAMES, ranks)), flush=True)
                    self.last_ranks = ranks
                    self.owned_slots.clear()
                    self.add_attempted.clear()
                    self.exhausted_parts.clear()
                target = choose_part(ranks, self.exhausted_parts)
                if target is None:
                    self.return_home('六件装备均未识别出剩余可刷材料，保留剩余体力')
                    return
                self.target_part = target
                if self.vision.selected_part(frame) != target:
                    self.select_equipment(frame, target)
                    continue
                action = self.wait_material_action(frame, target, tuple(ranks))
                if action is None:
                    continue  # Page or selected equipment changed: reobserve.
                kind, found, observed = action
                if kind == 'advance':
                    self.advance_equipment(observed, target, found)
                elif kind == 'add_all':
                    self.add_attempted.add((tuple(ranks), target))
                    self.last_material = None
                    self.tap(found[1], found[2], '尝试一键添加已有材料，每件同进阶最多一次')
                else:
                    if self.sweep_residual is not None:
                        self.return_home(f'扫荡结算确认剩余体力 {self.sweep_residual} 点，少于 {MIN_SWEEP_STAMINA} 点')
                        return
                    self.last_material = (target, found)
                    self.tap(found, 458, '选择多帧观察中确认可扫荡的装备材料')
            elif state in ('sweep', 'craft', 'equip', 'start', 'result'):
                self.last_material = None
                if not self.meals_checked:
                    # Do not sweep if started in an old material popup before collecting meals.
                    self.tap(1100, 350, '关闭材料弹层，先检查外卖')
                    continue
                if state == 'start':
                    stamina, frame, found = self.observe_sweep_stamina(frame, found)
                    if stamina is None:
                        next_frame = frame
                        continue
                    if stamina < MIN_SWEEP_STAMINA:
                        self.return_home(f'当前体力 {stamina} 点，少于 {MIN_SWEEP_STAMINA} 点，结束扫荡')
                        return
                    checked = self.vision.find(frame, 'checked', (680, 475, 110, 100), .78)
                    if not checked:
                        self.tap(741, 519, '勾选材料够后停止')
                    else:
                        self.tap(found[1], found[2], '开始本项扫荡')
                        next_frame = self.wait_sweep_result()
                elif state == 'result':
                    time.sleep(.18)  # Wait for the start panel to finish opening.
                else:
                    self.tap(found[1], found[2], {'sweep':'一键扫荡所需材料', 'craft':'用铜币合成材料', 'equip':'添加已合成材料'}[state])
        raise StopRun('达到运行时间上限，停止。')

    def dismiss_owned_detail(self):
        if self.last_material is not None:
            part, x = self.last_material
            self.owned_slots.setdefault(part, set()).add(x)
            self.last_material = None
        self.tap(1100, 350, '已有材料详情：点击空白关闭，继续选择可扫荡材料')

    def observe_ranks(self, frame, seconds=5.):
        """Recover from entry animation without accepting an unconfirmed change.

        Once established, an unchanged complete vector needs no extra capture.
        Initial readings, changes and recovery require two consecutive matches;
        never assemble six ranks from different frames or fall back to defaults.
        """
        end = min(self.deadline, time.monotonic()+seconds)
        previous = None
        recovering = False
        announced = False
        extended_for_ocr = False
        reason = '尚未得到连续两帧一致的六件进阶数值'
        while True:
            check_stop()
            if self.vision.state(frame)[0] != 'equipment':
                return None, frame
            read_started = time.monotonic()
            try:
                ranks = self.vision.ranks(frame)
            except StopRun as error:
                previous = None
                recovering = True
                reason = str(error)
            else:
                if (not recovering and self.last_ranks is not None and ranks == self.last_ranks
                        or previous == ranks):
                    return ranks, frame
                previous = ranks
                recovering = True
                reason = '尚未得到连续两帧一致的六件进阶数值'
            now = time.monotonic()
            if previous is not None and not extended_for_ocr and read_started < end <= now:
                # A cold local OCR call can use up the normal animation wait.
                # Give the newly read rank one more screenshot to agree.
                end = min(self.deadline, now + 2)
                extended_for_ocr = True
            if now >= end:
                raise StopRun('装备进阶数值在等待期内未稳定：'+reason)
            if not announced:
                print('等待装备数值稳定，连续两帧一致后继续。', flush=True)
                announced = True
            time.sleep(.15)
            frame = self.adb.frame()

    def select_equipment(self, frame, target):
        # If the title is in transition, first wait briefly instead of clicking
        # an already-selected card again. After a click, wait for its new name.
        if self.vision.selected_part(frame) is None:
            end = min(self.deadline, time.monotonic()+2)
            while time.monotonic() < end:
                check_stop()
                frame = self.adb.frame()
                if self.vision.state(frame)[0] != 'equipment':
                    return
                selected = self.vision.selected_part(frame)
                if selected == target:
                    return
                if selected is not None:
                    break
                time.sleep(.2)
        if self.vision.selected_part(frame) == target:
            return
        if self.vision.state(frame)[0] != 'equipment':
            return
        self.tap(*PART_CENTERS[target], f'选择较低进阶装备：{PART_NAMES[target]}，等待右上名称确认')
        end = min(self.deadline, time.monotonic()+4)
        while time.monotonic() < end:
            check_stop()
            fresh = self.adb.frame()
            if self.vision.state(fresh)[0] == 'equipment' and self.vision.selected_part(fresh) == target:
                self.repeat = 0
                print('右上名称已确认：'+PART_NAMES[target], flush=True)
                return
            time.sleep(.2)
        raise StopRun('已点击一次装备，但右上名称未确认；停止，不连续重复点击。')

    def wait_material_action(self, frame, target, ranks, seconds=4.):
        """Classify progress from positive controls, not missing blinking text."""
        end = time.monotonic()+seconds
        announced = False
        previous_advance = None
        while True:
            check_stop()
            if (self.vision.state(frame)[0] != 'equipment'
                    or self.vision.selected_part(frame) != target):
                return None
            visible = [x for x in self.vision.missing_materials(frame)
                       if x not in self.owned_slots.get(target, set())]
            if visible:
                # The slot remains the same during text blinking. Click it
                # based on this positive observation; no cross-page cache.
                return 'sweep', visible[0], frame
            ready = self.vision.advance_ready(frame)
            if ready and previous_advance and max(abs(ready[i]-previous_advance[i])
                                                  for i in (1, 2)) <= 8:
                return 'advance', ready, frame
            previous_advance = ready
            add_all = self.vision.find(frame, 'material_add_all', (1080, 510, 190, 100), .84)
            if time.monotonic() >= end:
                # A missing label in one blinking frame never justifies adding.
                # Require a full observation window with no sweepable slot;
                # only use the button positively visible in this final frame.
                if add_all and not ready and (ranks, target) not in self.add_attempted:
                    return 'add_all', add_all, frame
                raise StopRun('连续观察未确认可扫荡材料或稳定的铜币进阶；一键添加不可用或已尝试，停止，不猜测材料已刷齐。')
            if not announced:
                print('等待明确的扫荡/添加/进阶状态，连续观察最多4秒。', flush=True)
                announced = True
            time.sleep(.2)
            frame = self.adb.frame()

    def advance_equipment(self, frame, target, button):
        before = self.vision.ranks(frame)[target]
        self.last_material = None
        self.tap(button[1], button[2], f'材料已齐，用铜币进阶{PART_NAMES[target]}+{before}')
        end = min(self.deadline, time.monotonic()+10)
        while time.monotonic() < end:
            check_stop()
            fresh = self.adb.frame()
            if self.vision.state(fresh)[0] == 'equipment':
                try:
                    after = self.vision.ranks(fresh)[target]
                except StopRun:
                    time.sleep(.2)  # Allow the advancement effect to clear.
                    continue
                if after == before+1:
                    self.owned_slots.clear()
                    self.add_attempted.clear()
                    self.exhausted_parts.clear()
                    self.phase_since = time.monotonic()
                    print(f'已确认{PART_NAMES[target]}进阶为+{after}，重新选择较低进阶装备。', flush=True)
                    return
                if after != before:
                    raise StopRun('进阶数值变化异常，停止，不重复进阶。')
            time.sleep(.2)
        raise StopRun('已点击一次进阶，但未确认+数值增加；停止，不重复扣除铜币。')


def self_test():
    v = Vision()
    assert v.state(np.zeros((720, 1280, 3), np.uint8))[0] == 'unknown'
    assert v.selected_part(np.zeros((720, 1280, 3), np.uint8)) is None
    assert all(f'part_name_{i}' in v.templates for i in range(6))
    ranks = [2, 2, 1, 1, 1, 1]
    assert choose_part(ranks, set()) == 2
    assert choose_part(ranks, {2}) == 3
    assert choose_part(ranks, {2, 3, 4, 5}) == 0
    assert choose_part(ranks, set(range(6))) is None
    for name in ('start', 'no_stamina', 'equipment', 'sweep', 'craft', 'equip', 'checked', 'takeaway', 'home', 'meal_ready', 'sweep_word', 'owned_detail', 'owned_attributes', 'material_sweepable', 'advance_button', 'advance_copper_cost', 'material_add_all'):
        assert name in v.templates and v.templates[name] is not None, name
    a = Adb('does-not-exist', run=False)
    a.raw_shape = (1920, 1080)
    try:
        a.tap(100, 100)
    except StopRun:
        pass
    else:
        raise AssertionError('只读模式发生点击')
    print('离线检查通过：优先低进阶装备、模板可读、未知页面不识别、只读模式禁止点击。')


def run_task(adb, vision, seconds=1800, preview=False):
    Runner(adb, vision, seconds, preview).loop()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run', action='store_true', help='允许真实点击；默认只截一帧检查，不点击')
    p.add_argument('--adb', default=DEFAULT_ADB)
    p.add_argument('--serial')
    p.add_argument('--minutes', type=float, default=30)
    p.add_argument('--no-preview', action='store_true')
    p.add_argument('--self-test', action='store_true')
    args = p.parse_args()
    try:
        if args.self_test:
            self_test()
            return 0
        adb_path = resolve_adb(args.adb)
        adb = Adb(adb_path, args.serial, args.run)
        adb.select()
        print('开始前请停在主城，按Esc随时停止。', flush=True)
        run_task(adb, Vision(), max(1, args.minutes)*60, not args.no_preview)
        return 0
    except (StopRun, subprocess.TimeoutExpired, KeyboardInterrupt) as e:
        print('\n已停止：', str(e) or 'Ctrl+C', flush=True)
        return 1
    finally:
        try:
            cv2.destroyAllWindows()
        except cv2.error:
            pass


if __name__ == '__main__':
    sys.exit(main())
