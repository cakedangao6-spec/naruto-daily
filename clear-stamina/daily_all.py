"""日常任务菜单；可按输入编号顺序执行多项、全部执行或从指定任务继续。"""
import argparse
from importlib import import_module
from pathlib import Path
import subprocess
import time
import traceback
from datetime import datetime

import cv2

from clear_stamina import (Adb, Vision, StopRun, UserStop, MumuElevationRequired,
                           DEFAULT_ADB, check_stop, resolve_adb)
from mumu_daily import (GAME_PACKAGE, INSTANCE_NAMES, foreground_package, ensure_exclusive, find_mumu,
                        named_instances, prepare_instance, restart_game)
from raid_daily import RaidLoadTimeout, raid_match
from recruit_daily import centered_recruit_result
from share_daily import ShareHandoffError


ROOT = Path(__file__).resolve().parent
MAX_GAME_RESTARTS = 3
NON_RETRYABLE_TASK_ERRORS = (
    '只读模式',
    '不再招募',
    '今日已有一次积分赛挑战发起记录',
    '奖励已出现，但剩余次数尚未更新',
    '招财累计次数未变化',
    '不重复扣除铜币',
    '进阶数值变化异常',
)


def is_retryable_task_error(error):
    if isinstance(error, ShareHandoffError):
        return False
    text = str(error)
    return not any(marker in text for marker in NON_RETRYABLE_TASK_ERRORS)


def save_failure(name, error, adb=None, *, task='准备游戏', action='停止流程'):
    """Record one failure and, when available, one screen before recovery."""
    try:
        directory = ROOT / '运行记录'
        directory.mkdir(exist_ok=True)
        now = datetime.now()
        stamp = now.strftime('%Y%m%d-%H%M%S-%f')
        label = ''.join(char if char.isalnum() or char in '-_' else '_' for char in name)[:48]
        frame = getattr(adb, 'last_frame', None)
        screen = '没有可用的最近画面'
        if adb is not None and frame is None:
            try:
                frame = adb.frame(fast=True)
            except UserStop:
                raise
            except (StopRun, subprocess.TimeoutExpired, OSError, cv2.error) as capture_error:
                screen = f'截图失败：{capture_error}'
        if frame is not None:
            image_path = directory / f'{stamp}-{label}.png'
            try:
                ok, encoded = cv2.imencode('.png', frame)
                if not ok:
                    raise OSError('无法编码 PNG')
                image_path.write_bytes(encoded.tobytes())
                screen = str(image_path)
            except (OSError, cv2.error) as capture_error:
                screen = f'保存截图失败：{capture_error}'
        log_path = directory / f'{stamp}-{label}.txt'
        log_path.write_text(f'时间：{now.isoformat(timespec="seconds")}\n账号：{name}\n'
                            f'设备：{getattr(adb, "serial", "未知")}\n任务：{task}\n'
                            f'后续处理：{action}\n错误：{error}\n最近画面：{screen}\n\n'
                            + ''.join(traceback.format_exception(type(error), error, error.__traceback__)),
                            encoding='utf-8')
        print(f'失败记录：{log_path}\n最近画面：{screen}', flush=True)
        return log_path
    except OSError as diagnostic_error:
        print(f'无法保存失败记录：{diagnostic_error}', flush=True)
        return None
TASKS = {
    1: ('丰饶之间', 'bounty_daily.py'),
    2: ('福利站自动签到', 'signin_daily.py'),
    3: ('清体力（先领一乐外卖）', 'clear_stamina.py'),
    4: ('每日分享', 'share_daily.py'),
    5: ('祈福和免费招财', 'pray_fortune_daily.py'),
    6: ('小队突袭', 'raid_daily.py'),
    7: ('每日招募一次', 'recruit_daily.py'),
    8: ('任务集会所', 'mission_daily.py'),
    9: ('积分赛', 'score_daily.py'),
    10: ('每日签到（游戏内）', 'monthly_signin_daily.py'),
}


def wait_home(adb, vision, timeout=10, frame=None):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        check_stop()
        if frame is None:
            frame = adb.frame()
        notice, _ = vision.announcement(frame)
        if notice == 'reconnect':
            raise StopRun('游戏出现「重连提示」，请恢复游戏连接后再运行。')
        if notice:
            recover_home(adb, vision)
            return
        if vision.find(frame, 'home', (0, 580, 190, 140)):
            return
        frame = None
        time.sleep(.3)
    raise StopRun('未确认回到主城；后续任务不会启动。')


def _recover_action(adb, vision, frame):
    notice, close = vision.announcement(frame)
    if notice == 'reconnect':
            raise StopRun('游戏出现「重连提示」，需要重开火影忍者恢复。')
    if notice:
        return ('notice', *close, '关闭已加载的游戏公告') if close else ('wait', None, None, None)
    if raid_match(frame, vision, 'leave_question'):
        confirm = raid_match(frame, vision, 'leave_confirm')
        return ('raid_leave', *confirm[1:], '确认离开小队突袭队伍') if confirm else ('wait', None, None, None)
    if (raid_match(frame, vision, 'title') and raid_match(frame, vision, 'count_label')
            and (close := raid_match(frame, vision, 'close'))):
        return ('raid_close', close[1] + 12, close[2], '关闭小队突袭页面')
    if result := centered_recruit_result(frame, vision):
        return ('recruit_result', *result[1:], '收起已出现的招募结果')

    best_close = None
    for template in ('signin_close', 'recruit_close', 'recruit_close_bright',
                     'raid_close', 'score_close', 'monthly_signin_close', 'notice_close'):
        found = vision.find(frame, template, (900, 0, 380, 160), .88)
        if found and (best_close is None or found[0] > best_close[0]):
            best_close = found
    if best_close:
        return ('close', *best_close[1:], '识别到关闭按钮，尝试返回主城')

    back = vision.find(frame, 'bounty_back', (15, 610, 240, 110), .88)
    if back:
        return ('bounty_back', *back[1:], '识别到返回按钮，尝试返回主城')

    state, found = vision.state(frame)
    if state == 'home':
        return ('home', None, None, None)
    if state == 'empty':
        return ('stamina_empty', found[1] + 238, found[2], '关闭体力不足提示')
    if state in ('start', 'result', 'sweep', 'craft', 'equip', 'owned_detail'):
        return ('stamina_layer', 1100, 350, '关闭扫荡或材料弹层')
    if state in ('equipment', 'takeaway'):
        return ('stamina_page', 1215, 40, '退出装备或一乐外卖页面')

    if vision.find(frame, 'score_rank_reward', (480, 300, 320, 135), .85) or vision.find(
            frame, 'score_reward_granted', (590, 201, 245, 89), .85):
        return ('score_reward', 1050, 575, '收起积分赛奖励弹窗')
    if vision.find(frame, 'score_upgrade_hint', (414, 130, 480, 114), .85) and vision.find(
            frame, 'score_continue', (515, 597, 257, 76), .85):
        return ('score_hint', 880, 638, '关闭强化装备提示')
    if vision.find(frame, 'score_defeat', (430, 111, 425, 251), .85) and (
            confirm := vision.find(frame, 'score_defeat_confirm', (410, 586, 227, 93), .85)):
        return ('score_defeat', *confirm[1:], '确认积分赛失败结算')
    if vision.find(frame, 'score_result', (463, 418, 170, 61), .85) and (
            confirm := vision.find(frame, 'score_confirm', (571, 585, 143, 87), .80)):
        return ('score_result', *confirm[1:], '确认积分赛结算')

    if vision.find(frame, 'mission_depart', (1060, 540, 220, 180), .78):
        return ('mission_depart', 130, 670, '退出集会所选人页')
    if vision.find(frame, 'mission_reward', (400, 100, 480, 180), .78):
        return ('mission_reward', 640, 575, '收起任务奖励展示')
    if vision.find(frame, 'mission_list', (820, 590, 330, 100), .78):
        return ('mission_list', 1218, 32, '退出任务集会所')

    if vision.find(frame, 'share_weekly_title', (515, 143, 255, 54), .85) and (
            confirm := vision.find(frame, 'share_weekly_confirm', (315, 630, 215, 88), .85)):
        return ('share_weekly', *confirm[1:], '关闭本周忍道称号')
    if (vision.find(frame, 'share_preview', (900, 15, 280, 100), .77)
            or vision.find(frame, 'share_profile', (40, 0, 300, 140), .77)):
        return ('share_page', 1218, 32, '关闭分享或资料页面')

    if (vision.find(frame, 'org_pray_title', (0, 0, 500, 180), .82)
            or vision.find(frame, 'org_lobby', (700, 100, 420, 320), .82)
            or vision.find(frame, 'org_enter', (800, 550, 330, 150), .82)):
        return ('org_page', 1218, 32, '退出组织或祈福页面')
    if vision.find(frame, 'fortune_title', (100, 20, 300, 200), .82):
        return ('fortune_page', 1170, 112, '关闭招财窗口')
    if vision.find(frame, 'task_daily', (0, 100, 200, 160)):
        return ('task_daily', 1215, 40, '关闭每日任务页面')

    if vision.find(frame, 'signin_success', (460, 80, 370, 130), .82) and (
            know := vision.find(frame, 'signin_know', (520, 500, 260, 140), .82)):
        return ('signin_know', *know[1:], '关闭签到成功弹窗')

    if vision.find(frame, 'home', (0, 580, 190, 140)):
        return ('home', None, None, None)
    return ('unknown', None, None, None)


def recover_home(adb, vision):
    """Limited recovery using recognized navigation controls and stable home frames."""
    end = time.monotonic() + 25
    previous = None
    home_since = None
    clicks = 0
    last_kind = None
    while time.monotonic() < end:
        check_stop()
        if foreground_package(adb) != GAME_PACKAGE:
            raise StopRun('当前前台不是游戏，无法自动返回主城。')
        frame = adb.frame()
        kind, x, y, message = _recover_action(adb, vision, frame)
        last_kind = kind
        if kind == 'home':
            previous = None
            if home_since is None:
                home_since = time.monotonic()
            elif time.monotonic() - home_since >= 2:
                return
        elif x is not None:
            home_since = None
            current = (kind, x, y)
            if previous and previous[0] == kind and abs(x - previous[1]) <= 3 and abs(y - previous[2]) <= 3:
                if clicks >= 8:
                    raise StopRun('返回主城时已尝试关闭多次，仍未确认主城。')
                print(message + '。', flush=True)
                adb.tap(x, y)
                clicks += 1
                previous = None
                time.sleep(1)
                continue
            previous = current
        else:
            previous = None
            home_since = None
        time.sleep(.3)
    if last_kind in ('wait', 'notice'):
        raise StopRun('游戏公告未能加载或关闭，尚未返回主城。')
    raise StopRun('未能识别返回按钮或确认主城，保留当前画面。')


def select_tasks(serial=None):
    task_numbers = tuple(TASKS)
    choices = {str(number): number for number in task_numbers}
    print('\n请选择执行方式（选择前不会连接设备或操作游戏）：', flush=True)
    if not serial:
        print('  输入 0 时优先使用唯一已运行的 MuMu 实例；没有已运行实例时按配置顺序执行。', flush=True)
        print('  自选编号和 00 默认按配置顺序执行。', flush=True)
        print('  0 实例名. 只在指定的已配置实例执行全部任务', flush=True)
    print('  0. 按下列顺序执行全部任务', flush=True)
    print('  00 起始编号. 从指定任务开始，按顺序执行到最后（例如 00 2）', flush=True)
    for index, (name, _) in TASKS.items():
        print(f'  {index}. {name}', flush=True)
    print('  Q. 退出', flush=True)
    print('\n输入一个编号执行单项；输入多个编号按输入顺序执行。', flush=True)
    print('例如：3 4 5 6（编号之间用空格分隔）', flush=True)
    while True:
        check_stop()
        choice = input('请输入任务编号（可用空格分隔）、00 起始编号、0 或 Q：').strip().lower()
        if choice == 'q':
            return (), None, False
        if choice == '0':
            return task_numbers, None, True
        if choice == '00':
            start = input('从哪个任务编号开始（Q 返回菜单）：').strip().lower()
            if start in choices:
                return task_numbers[task_numbers.index(choices[start]):], None, False
            print('已返回菜单。', flush=True)
            continue
        numbers = choice.split()
        if not serial and numbers and numbers[0] == '0':
            instance = ' '.join(numbers[1:])
            for name in INSTANCE_NAMES:
                if instance == name.lower():
                    return task_numbers, name, False
        if len(numbers) == 2 and numbers[0] == '00' and numbers[1] in choices:
            return task_numbers[task_numbers.index(choices[numbers[1]]):], None, False
        if numbers and all(number in choices for number in numbers):
            return tuple(choices[number] for number in numbers), None, False
        print('输入无效；请选择任务编号，或输入 00 起始编号、0、Q。没有启动任务。', flush=True)


def _recover_or_restart(adb, vision, account, task, restart=None):
    """Return to home, reopening the game app if in-game navigation fails."""
    try:
        recover_home(adb, vision)
        return False
    except (UserStop, MumuElevationRequired):
        raise
    except (StopRun, subprocess.TimeoutExpired, OSError) as recovery_error:
        action = '只重开火影忍者' if restart else '停止流程'
        save_failure(account, recovery_error, adb, task=task, action=action)
        if restart is None:
            raise StopRun(f'{task} 返回主城失败：{recovery_error}') from recovery_error
        restart(task)
        return True


def run_tasks(adb, vision, task_numbers=None, account='指定设备', restart=None):
    task_numbers = tuple(TASKS) if task_numbers is None else task_numbers
    selected = [(index, TASKS[index][0], import_module(Path(TASKS[index][1]).stem).run_task)
                for index in task_numbers]
    started = time.monotonic()
    skipped = []
    for index, name, run_task in selected:
        step_started = time.monotonic()
        print(f'\n[任务 {index}] 开始：{name}', flush=True)
        in_game_retried = False
        game_restarted = False
        task_skipped = False
        task = f'第{index}项「{name}」'
        while True:
            check_stop()
            retry_allowed = True
            try:
                wait_home(adb, vision)
                adb.last_frame = None
                run_task(adb, vision)
                retry_allowed = index != 4
                check_stop()
                wait_home(adb, vision, frame=adb.last_frame)
                break
            except (UserStop, MumuElevationRequired):
                raise
            except (StopRun, subprocess.TimeoutExpired, OSError) as error:
                elapsed = time.monotonic() - step_started
                detail = f'{task}（{elapsed:.1f}秒）：{error}'
                reopen_for_load = isinstance(error, RaidLoadTimeout) and restart is not None
                if retry_allowed and is_retryable_task_error(error):
                    if not in_game_retried and not game_restarted and not reopen_for_load:
                        save_failure(account, error, adb, task=task, action='恢复主城后重试此任务')
                        print(f'任务未完成：{detail}；尝试返回主城后重开此任务。', flush=True)
                        game_restarted = _recover_or_restart(adb, vision, account, task, restart)
                        in_game_retried = True
                        print(f'已确认回到主城，重试{task}。', flush=True)
                        continue
                    if restart is not None and not game_restarted:
                        save_failure(account, error, adb, task=task, action='只重开火影忍者后重试此任务')
                        restart(task)
                        game_restarted = True
                        print(f'火影忍者已回到主城，重试{task}。', flush=True)
                        continue
                print(f'任务未完成：{detail}；先保存现场并恢复到主城。', flush=True)
                action = '只重开火影忍者后跳过此任务' if reopen_for_load else '恢复主城后跳过此任务'
                log_path = save_failure(account, error, adb, task=task, action=action)
                if reopen_for_load:
                    restart(task)
                else:
                    _recover_or_restart(adb, vision, account, task, restart)
                skipped.append(f'{index} {name}')
                task_skipped = True
                if log_path is not None:
                    try:
                        with log_path.open('a', encoding='utf-8') as log:
                            log.write('\n处理结果：已确认回到主城，跳过此任务。\n')
                    except OSError as diagnostic_error:
                        print(f'无法追加跳过结果：{diagnostic_error}', flush=True)
                print('已确认回到主城，跳过此任务并继续。', flush=True)
                break
        if not task_skipped:
            elapsed = time.monotonic() - step_started
            print(f'[任务 {index}] 结束，已确认主城：{name}（{elapsed:.1f}秒）', flush=True)
    elapsed = time.monotonic() - started
    print(f'\n本次所选任务已处理，已回到主城。共耗时{elapsed:.1f}秒。', flush=True)
    if skipped:
        print('未完成并跳过：' + '、'.join(skipped), flush=True)
    return skipped


def run_accounts(requested_adb, vision, task_numbers, account=None, prefer_running=False):
    executable, manager = find_mumu(requested_adb)
    print(f'MuMu 安装位置：{manager.parent}', flush=True)
    failures = []
    completed = []
    players = named_instances(manager, account, prefer_running)
    if prefer_running and len(players) == 1:
        print(f'检测到已运行的 MuMu {players[0]["name"]}，本次只执行此实例。', flush=True)
    for player in players:
        check_stop()
        name = player['name']
        print(f'\n[{name}] 准备游戏', flush=True)
        adb = None
        restarts = 0

        def reopen():
            nonlocal restarts
            check_stop()
            if restarts >= MAX_GAME_RESTARTS:
                raise StopRun(f'火影忍者重开已达上限（{MAX_GAME_RESTARTS}次）。')
            restarts += 1
            print(f'[{name}] 只重开火影忍者（{restarts}/{MAX_GAME_RESTARTS}）。', flush=True)
            restart_game(adb, manager, player, vision)

        def restart_for_task(task):
            try:
                reopen()
            except (UserStop, MumuElevationRequired):
                raise
            except (StopRun, subprocess.TimeoutExpired, OSError) as error:
                save_failure(name, error, adb, task=task, action='重开游戏失败，停止流程')
                raise

        def prepare():
            nonlocal adb
            while True:
                try:
                    if adb is None:
                        adb = prepare_instance(executable, manager, player, vision)
                    else:
                        reopen()
                    return
                except (UserStop, MumuElevationRequired):
                    raise
                except (StopRun, subprocess.TimeoutExpired, OSError) as error:
                    adb = getattr(error, 'diagnostic_adb', None) or adb
                    can_reopen = adb is not None and restarts < MAX_GAME_RESTARTS
                    save_failure(name, error, adb, action='只重开火影忍者' if can_reopen else '停止流程')
                    if not can_reopen:
                        raise

        try:
            if not prefer_running or len(players) > 1:
                ensure_exclusive(manager, player)
            prepare()
            skipped = run_tasks(adb, vision, task_numbers, name, restart=restart_for_task)
        except (UserStop, MumuElevationRequired):
            raise
        except (StopRun, subprocess.TimeoutExpired, OSError) as error:
            print(f'[{name}] 已停止：{error}', flush=True)
            raise StopRun(f'{name} 出错，已停止整轮并保留当前实例；{error}') from error
        else:
            if skipped:
                failures.append(f'{name} 跳过：' + '、'.join(skipped))
                print(f'[{name}] 部分任务未完成。', flush=True)
            else:
                completed.append(name)
                print(f'[{name}] 所选任务已完成。', flush=True)
    if failures:
        finished = '、'.join(completed) if completed else '无'
        raise StopRun(f'已完成账号：{finished}。未完成账号：' + '；'.join(failures))
    print('、'.join(completed) + ' 已完成所选日常。', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--run', action='store_true', help='直接执行全部任务；默认仅显示顺序')
    mode.add_argument('--menu', action='store_true', help='先显示菜单，由用户选择后才执行')
    parser.add_argument('--adb', default=DEFAULT_ADB)
    parser.add_argument('--serial', help='只对指定的已连接设备执行，启动前请停在主城')
    args = parser.parse_args()
    if not args.menu:
        print('执行顺序：', flush=True)
        for index, (name, _) in TASKS.items():
            print(f'  {index}. {name}', flush=True)
    account = None
    prefer_running = False
    if args.menu:
        task_numbers, account, prefer_running = select_tasks(args.serial)
        if not task_numbers:
            print('已退出，没有连接设备或操作游戏。', flush=True)
            return
    elif args.run:
        task_numbers = tuple(TASKS)
    else:
        print('仅显示顺序，没有连接设备或操作游戏；--run 才执行。', flush=True)
        return
    print('本次执行：'+' → '.join(TASKS[i][0] for i in task_numbers), flush=True)
    for index in task_numbers:
        _, filename = TASKS[index]
        if not (ROOT / filename).is_file():
            raise StopRun('缺少任务脚本：' + filename + '；没有启动任何任务。')
    check_stop()
    vision = Vision()
    print('Esc / Ctrl+C 停止全部流程。', flush=True)
    if args.serial:
        adb = Adb(resolve_adb(args.adb), args.serial, True)
        adb.select()
        skipped = run_tasks(adb, vision, task_numbers)
        if skipped:
            raise StopRun('有任务未完成：' + '、'.join(skipped))
    else:
        run_accounts(args.adb, vision, task_numbers, account, prefer_running)


if __name__ == '__main__':
    try:
        main()
    except (StopRun, subprocess.TimeoutExpired, OSError, KeyboardInterrupt, EOFError) as error:
        print('\n流程未完成：', str(error) or 'Ctrl+C', flush=True)
        raise SystemExit(1)
