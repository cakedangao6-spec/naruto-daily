"""每日招募一次。先检查游戏任务，再按免费/现有券的优先级选择。

默认只读。使用 --run 才执行。Esc/Ctrl+C停止，不购买招募券。
"""
import argparse
import subprocess
import time

import cv2
import numpy as np

from clear_stamina import Adb, Vision, Runner, StopRun, DEFAULT_ADB, check_stop, resolve_adb


RECRUIT_MENU = (0, 90, 180, 625)

def high_tab(vision, frame):
    return (vision.find(frame, 'recruit_high_menu', RECRUIT_MENU, .77)
            or vision.find(frame, 'recruit_high_menu_unselected', RECRUIT_MENU, .86))

def high_selected(vision, frame):
    tab = high_tab(vision, frame)
    return bool(tab and vision.find(frame, 'recruit_high_selected',
                                    (135, tab[2] - 20, 53, 61), .88))

def choose_draw(done, high_free, normal_free, normal_stock, high_stock):
    if done:
        return None
    for name, allowed in [('high_free', high_free), ('normal_free', normal_free),
                          ('normal_ticket', normal_stock), ('high_ticket', high_stock)]:
        if allowed:
            return name
    return None


def centered_recruit_result(frame, vision):
    # Only the character-to-shards explanation identifies this centered result.
    if vision.find(frame, 'recruit_duplicate_result', (437, 502, 400, 88), .87):
        return vision.find(frame, 'recruit_confirm', (533, 607, 212, 91), .84)


class Recruit(Runner):
    def snap(self):
        check_stop()
        return self.adb.frame()

    def must(self, name, roi=(0, 0, 1280, 720), timeout=8):
        end = time.monotonic()+timeout
        while time.monotonic()<end:
            f=self.snap();m=self.vision.find(f,name,roi)
            if m:return f,m
            time.sleep(.3)
        raise StopRun('页面未能确认：'+name+'；未尝试其他按钮。')

    def swipe(self, x1,y1,x2,y2):
        if not self.adb.run:raise StopRun('只读模式禁止滑动。')
        check_stop();w,h=self.adb.raw_shape
        self.adb.call('shell','input','swipe',str(round(x1*w/1280)),str(round(y1*h/720)),
                      str(round(x2*w/1280)),str(round(y2*h/720)),'400')
        time.sleep(.6)

    def task_status(self, f):
        title=self.vision.find(f,'task_recruit',(180,280,1100,115))
        if not title:return None
        x=title[1]
        if x<300 or x>1150:return None  # A partly occluded card cannot prove completion.
        roi=(max(180,x-105),385,210,115)
        if self.vision.find(f,'task_complete',roi,.75):return True
        if self.vision.find(f,'task_zero_one',(x-75,330,140,65),.77):return False
        raise StopRun('发现招募任务，但无法确认完成次数；停止，避免重复招募。')

    def open_task(self):
        f=self.snap()
        if not self.vision.find(f,'task_daily',(0,100,200,160)):
            if not self.vision.find(f,'home',(0,580,190,140)):
                raise StopRun('请先停在主界面；不会从未知页面开始抽取。')
            self.tap(1220,354,'打开每日任务，先检查今日是否已招募')
            self.must('task_daily',(0,100,200,160))
        for direction in (1,1,1,-1,-1,-1,-1):
            status=self.task_status(self.snap())
            if status is not None:return status
            self.swipe(500 if direction>0 else 1080,280,1080 if direction>0 else 500,280)
        raise StopRun('未找到完整的忍者招募任务卡；停止，不抽取。')

    def open_pool(self, pool):
        for _ in range(4):
            frame = self.snap()
            if not self.vision.find(frame, 'recruit_title', (0, 0, 200, 135)):
                raise StopRun('招募页未确认，停止。')
            if pool == 'normal':
                tab = self.vision.find(frame, 'recruit_normal_menu', RECRUIT_MENU, .77)
                if tab:
                    self.tap(tab[1], tab[2], '选择普通招募')
                    time.sleep(.5)
                    return self.snap()
                self.swipe(80, 610, 80, 240)
                continue
            if high_selected(self.vision, frame):
                return frame
            tab = high_tab(self.vision, frame)
            if not tab:
                self.swipe(80, 240, 80, 610)
                continue
            self.tap(tab[1], tab[2], '选择高级招募')
            end = time.monotonic() + 3
            while time.monotonic() < end:
                time.sleep(.5)
                frame = self.snap()
                if (self.vision.find(frame, 'recruit_title', (0, 0, 200, 135))
                        and high_selected(self.vision, frame)):
                    return frame
        raise StopRun('无法找到目标招募页，停止。')

    def free(self,f,pool='normal'):
        # Search only the action itself, excluding the "free after ..." countdown.
        if pool == 'high':
            return (self.vision.find(f, 'recruit_high_free', (635, 535, 365, 68), .80)
                    if high_selected(self.vision, f) else None)
        return self.vision.find(f, 'recruit_free', (760, 535, 240, 68), .80)

    def cost(self, f, pool):
        if pool == 'high':
            # Require both the selected pool and the one-ticket icon.
            if not high_selected(self.vision, f):
                return None
            return (self.vision.find(f, 'recruit_high_cost_today', (645, 535, 100, 80), .85)
                    or self.vision.find(f, 'recruit_high_cost', (630, 530, 140, 95), .81))
        return self.vision.find(f, 'recruit_normal_cost', (750, 520, 180, 95), .81)

    def pool_offer(self,pool,timeout=4):
        # A missed free label in one transition frame never proves it unavailable.
        end=time.monotonic()+timeout;previous_free=False
        while time.monotonic()<end:
            f=self.snap()
            if not self.vision.find(f,'recruit_title',(0,0,200,135)):
                previous_free=False
                time.sleep(.2)
                continue
            free=self.free(f,pool)
            if free and previous_free:return f,free,self.stock(f)
            previous_free=bool(free)
            time.sleep(.2)
        # Require a positive paid-button identification before leaving this pool.
        f=self.snap()
        if not self.vision.find(f,'recruit_title',(0,0,200,135)):
            raise StopRun('招募页未确认，停止。')
        free=self.free(f,pool)
        if free:
            raise StopRun('免费按钮尚未稳定确认；不改用其他招募。')
        cost=self.cost(f,pool)
        if not cost:
            raise StopRun('无法确认'+('高级' if pool=='high' else '普通')+'招募免费/用券状态；不改用其他招募。')
        return f,None,self.stock(f)

    def wait_recruit_close(self):
        # Confirm title and cross together; a single missed frame only resets
        # stability, rather than aborting the result-to-pool transition.
        previous=None
        for observation in range(2):
            if observation:
                print('招募关闭按钮暂未稳定，继续重新识别一次（最多4秒）。',flush=True)
            end=time.monotonic()+4
            while time.monotonic()<end:
                f=self.snap()
                if self.vision.find(f,'home',(0,580,190,140)):return None
                close=None
                if self.vision.find(f,'recruit_title',(0,0,200,135)):
                    for name in ('recruit_close','recruit_close_bright'):
                        close=self.vision.find(f,name,(1180,0,100,90))
                        if close:break
                if (close and previous
                        and abs(close[1]-previous[1])<=3
                        and abs(close[2]-previous[2])<=3):
                    return close
                previous=close
                time.sleep(.2)
        raise StopRun('招募关闭按钮重新识别后仍未稳定确认；停止，不盲点，不再招募。')

    def leave_recruit(self):
        # Only closing is retried. Never repeat the draw after its result.
        for attempt in range(2):
            close=self.wait_recruit_close()
            if close is None:return
            self.tap(close[1],close[2],'退出招募回到主界面')
            end=time.monotonic()+4
            while time.monotonic()<end:
                f=self.snap()
                if self.vision.find(f,'home',(0,580,190,140)):return
                time.sleep(.2)
            if attempt==0:
                print('尚未回主城，重新识别招募页和叉号后仅重试关闭一次。',flush=True)
        raise StopRun('招募结果已领取，但未确认回主城；不再招募。')

    def stock(self,f):
        crop=f[18:57,995:1085]
        mask=cv2.inRange(cv2.cvtColor(crop,cv2.COLOR_BGR2HSV),(0,0,170),(180,85,255))
        count,labels,stats,_=cv2.connectedComponentsWithStats(mask)
        boxes=[(x,y,w,h) for x,y,w,h,area in stats[1:] if 7<=h<=30 and area>=12]
        if not boxes:return None
        x=min(b[0] for b in boxes);y=min(b[1] for b in boxes)
        x2=max(b[0]+b[2] for b in boxes);y2=max(b[1]+b[3] for b in boxes)
        if x2-x>70:return None
        value=cv2.resize(mask[y:y2,x:x2],(32,48),interpolation=cv2.INTER_NEAREST)>0
        zero=cv2.cvtColor(self.vision.templates['recruit_zero'],cv2.COLOR_BGR2GRAY)>0
        score=np.count_nonzero(value & zero)/max(1,np.count_nonzero(value|zero))
        return not (len(boxes)==1 and score>.65)

    def finish_draw(self, ticket=False):
        end=time.monotonic()+35;confirmed=False
        while time.monotonic()<end:
            f=self.snap()
            result=self.vision.find(f,'recruit_confirm',(290,510,250,105),.80)
            if not result:
                result=centered_recruit_result(f,self.vision)
            if result:
                self.tap(result[1],result[2],'确认唯一一次招募结果，不追加招募')
                self.leave_recruit()
                print('招募结果已领取，只执行一次；直接返回主城，不去奖励页复核。',flush=True)
                return
            anim=self.vision.find(f,'recruit_anim',(380,610,530,95),.74)
            if anim:self.tap(anim[1],anim[2],'跳过招募动画')
            elif ticket and not confirmed:
                prompt=self.vision.find(f,'recruit_coupon_prompt',(350,250,600,160),.83)
                if prompt:
                    # This exact template names the normal coupon; unknown buy dialogs are never confirmed.
                    self.tap(548,413,'确认使用现有普通招募券')
                    confirmed=True
                else:time.sleep(.3)
            else:time.sleep(.3)
        raise StopRun('招募结果或券确认界面未适配，停止；不确认未知购买弹窗，不再招募。')

    def run_once(self):
        f=self.snap()
        if not self.adb.run:
            status=self.task_status(f) if self.vision.find(f,'task_daily',(0,100,200,160)) else None
            print('只读检查：',self.vision.state(f)[0],'，任务完成状态：',status,'；没有点击。')
            return
        if self.open_task():
            self.tap(1215,40,'今日招募已完成，跳过整个招募流程')
            return
        f=self.snap();title=self.vision.find(f,'task_recruit',(180,280,1100,115))
        self.tap(title[1],title[2]+114,'从未完成的招募任务进入')
        self.must('recruit_title',(0,0,200,135))
        self.open_pool('high')
        high,high_free,high_stock=self.pool_offer('high')
        if high_free:
            self.tap(high_free[1],high_free[2],'高级招募免费一次')
            return self.finish_draw()
        self.open_pool('normal')
        normal,normal_free,normal_stock=self.pool_offer('normal')
        choice=choose_draw(False,False,bool(normal_free),normal_stock is True,high_stock is True)
        if choice=='normal_free':
            self.tap(normal_free[1],normal_free[2],'普通招募免费入口一次')
            return self.finish_draw()
        if choice in ('normal_ticket','high_ticket'):
            pool='normal' if choice=='normal_ticket' else 'high'
            f=self.open_pool(pool)
            if self.stock(f) is not True:raise StopRun('券库存不明确或为空；不抽取，不购买。')
            cost=self.cost(f,pool)
            if not cost:raise StopRun('未识别到消耗一张现有券的按钮，停止。')
            self.tap(cost[1],cost[2],'使用一张现有'+('普通券' if pool=='normal' else '高招券'))
            return self.finish_draw(ticket=True)
        self.leave_recruit()
        print('跳过：无可用免费次数/已确认的券库存；不会花金币买券。')


def run_task(adb, vision):
    Recruit(adb, vision, preview=False).run_once()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run',action='store_true');p.add_argument('--adb',default=DEFAULT_ADB)
    p.add_argument('--serial');p.add_argument('--self-test',action='store_true');args=p.parse_args()
    if args.self_test:
        assert choose_draw(True,True,True,True,True) is None
        assert choose_draw(False,True,True,True,True)=='high_free'
        assert choose_draw(False,False,True,True,True)=='normal_free'
        assert choose_draw(False,False,False,True,True)=='normal_ticket'
        assert choose_draw(False,False,False,False,True)=='high_ticket'
        assert choose_draw(False,False,False,False,False) is None
        print('每日一次和四级优先顺序检查通过。');return
    executable=resolve_adb(args.adb)
    adb=Adb(executable,args.serial,args.run);adb.select()
    run_task(adb, Vision())


if __name__=='__main__':
    try:main()
    except (StopRun,subprocess.TimeoutExpired,KeyboardInterrupt) as e:
        print('已停止：',str(e) or 'Ctrl+C',flush=True)
        raise SystemExit(1)
