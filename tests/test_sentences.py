"""What single sentences mean: what they rule out, what they put at stake, and what is done about them at a given
moment. Each list is one rule with the sentences it was got wrong with.  python tests/test_sentences.py"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from spacedive.config import Config  # noqa: E402
from spacedive import dialogue as D  # noqa: E402
from spacedive.dialogue import continues, repair  # noqa: E402
from spacedive.limits import at_stake, draft_only, show_only  # noqa: E402
from spacedive import routing  # noqa: E402
from spacedive.routing import ABOUT_IT, decide, on_partial  # noqa: E402

ROOM = Config(ignore_chatter=True)            # the filter for what people say to each other is on; without it: test_asking.py


def Ctx(**moment):  # noqa: N802
    return routing.Ctx(**{"settings": ROOM, **moment})


WORKING = Ctx(state="working")
IDLE = Ctx()
ASKED = Ctx(state="confirm", question="发送给张三：明天开会", asked_s=2.0)


class Limits(unittest.TestCase):
    def check(self, rule, yes: str, no: str) -> None:
        for want, texts in ((True, yes), (False, no)):
            for t in texts.split("|"):
                with self.subTest(rule=rule.__name__, text=t):
                    self.assertEqual(bool(rule(t)), want)

    def test_not_to_be_sent_yet(self):
        self.check(draft_only,
                   "给小李写一句，明天开会，先别发，我看一眼|给小李写一句明天见，先别发|先别发，给小李写一句明天见|写封邮件给老师，不要发送|"
                   "帮我起草一封邮件，只保存草稿|给小李发消息说明天见，先别发|回复他说好的，先不发|给妈妈写条微信说我到了，别发出去|"
                   "别发给他，我再看看|把附件加上，先别发|type hello to Bob but don't send it yet|write a mail, do not send",
                   "给小李发消息说不用回复了|给小李发消息说我不要发票了|跟小李说先别发快递|给小李发消息说别发了，我看不懂|"
                   "别发给张三，发给李四|输入先别发|把正文写成先别发|不要发票|行，发吧|给小李说明天见")

    def test_show_and_do_not_touch(self):
        self.check(show_only, "只圈出来给我看|不要点，告诉我保存在哪|别动手，指给我看|别点，标出来就行",
                   "输入不要点击|别点取消，点保存|不要点左边那个，点右边那个|给小李说别点那个链接|点保存")

    def test_a_thing_in_the_room_in_the_name_of_a_file(self):
        """Seen live: "打开画图，用红色画一个圆，然后另存为 …\\菜谱.png" was taken for talk about a dish."""
        self.check(D.is_order, "把菜谱这个文件重命名成草稿|打开画图，用红色画一个圆，然后另存为 D:\\w\\rrawi\\菜谱.png|把菜谱改名成草稿|删掉菜谱|把菜谱删了|把租车合同移到归档|打开菜谱|"
                               "把灯具报价单复制到桌面上的归档文件夹|新建一个文件夹叫菜谱|把购车合同和快递单放到旅行里|把停车费那张发票另存一份|打开 Excel，第一行写车型、价格|搜一下空调多少钱|"
                               "把行李清单重命名为清单二|把孩子的照片移到照片文件夹|保存菜谱|把门票发给张敏|重命名垃圾分类那个文件|把地铁图截下来|复制钥匙清单那个文件|在表格最下面加一行，咖啡，20|"
                               "打开记事本写一句今天的菜很好吃|关掉菜谱那个窗口|把沙发报价表打开|打开快递记录.xlsx|把空调安装说明发给王师傅|打开椅子那张图|新建一个叫行李的文件夹|把名叫外卖的文件夹删掉|"
                               "把标题改成咖啡店开业方案|在第三行写上买菜|把做饭视频拖到素材里|打开咖啡店计划|把文件夹名字改成地铁|在搜索框里输入空调|把 B3 改成咖啡|选中快递那一行|"
                               "把孩子照片都选上，移到相册|把第二行的外卖改成午饭",
                   "把灯关了|帮我把门关一下|打开空调|把菜端上来|菜好了|你把车停哪了|把那个文件拿过来|把电脑搬到楼上|把桌子搬到窗户那边|去买点菜|把垃圾倒了|把咖啡递给我|打开窗户|"
                   "把车钥匙给我|关灯|把椅子移过来|把行李放到车上|做饭了|把外卖拿上来|把孩子送到学校|给我倒杯水|把窗户关上，太吵了|把快递放门口|把菜放冰箱里|把伞收起来|把车开过来|"
                   "把水杯放到桌子上|把菜单拿过来|把车票给我|把灯具搬下来|我把菜谱删了|他把租车合同弄丢了|把快递单撕了|菜谱在桌上呢|那个菜谱你看了吗|把合同拿上来|把表摘下来放桌子上|"
                   "打开冰箱看看|把孩子接回来|把杯子洗了|把空调开到二十六度|车票买了吗|帮妈妈把菜切了")

    def test_what_cannot_be_taken_back(self):
        self.check(at_stake,
                   "把这个文件删掉|把选中的都删了|把这个文件扔进回收站|删除这个文件|删除人员名单|帮我付款|提交表单|清空回收站|卸载微信|把旧的清掉|"
                   "删掉已付款的那几行|格式化U盘|delete this file|format the D: drive|please pay the bill|and then send it",
                   "新建一个文件夹叫已付款|打开付款日期那张表|打开发送记录|把提交日期那一列加宽|在表里填上已发送、未发送|把文件改名成删除记录|"
                   "输入请尽快付款|把「删除」两个字加粗|format the first row|sort by order date|find the order number")


class AtThatMoment(unittest.TestCase):
    def all(self, ctx, kind: str, texts: str, **more) -> None:
        for t in texts.split("|"):
            got = decide(t, ctx)
            with self.subTest(text=t, state=ctx.state, got=got):
                self.assertIn(got.kind, kind.split("|"))
                for k, v in more.items():
                    self.assertEqual(getattr(got, k), v)

    def test_a_stop_with_its_reason_stops(self):
        said = ("停停停，不是这个|停停，不是这个|停停停，你在干嘛|停停停，删错了|停停，点错了|快停快停，不是这个|停下停下，错了|停停停不是这个|住手，不是这个|"
                "停止，不是这个|先停停，不是这个|停，太快了|stop, that is the wrong one|别动，他还没看完")
        self.all(WORKING, "hold", said)
        self.all(ASKED, "confirm_no", said)
        self.all(Ctx(answering=True), "stop", "停停停，不是这个|停停，不用念了")
        self.all(WORKING, "stop", "停停停停|停停停，先别删|快停快停")
        self.all(WORKING, "correct", "停停停，我说的是左边那个|停，不对，是第二张表")
        self.all(WORKING, "replace", "停停停，打开计算器|住手，打开计算器")
        self.all(WORKING, "question|not_for_me|add", "停车场在哪里|停电了吗|停止共享屏幕")
        self.assertEqual(on_partial("停停停，不是", True, WORKING).kind, "hold")       # and not when the sentence is over
        self.assertIsNone(on_partial("停车场", True, WORKING))

    def test_what_is_to_be_written_may_be_any_word(self):
        for t in ("在最下面再加一行，菜谱，张敏，10", "再加一行菜谱张敏10", "最后插入一列，外卖", "在第二行写上，垃圾分类", "备注里填上不要香菜", "输入咖啡两杯",
                  "再添两行，咖啡，奶茶", "在下面写，窗户没关", "后面插入一列叫价格", "上面插一行", "末尾补一行外卖", "最下面加个合计", "再来一行，合同，李强，30",
                  "还有一行，菜谱，张敏，10", "把第三行后面空一行", "把菜谱那行删掉", "在B2填咖啡", "再写一行，明天去搬家具", "给它起个名，叫咖啡"):
            self.assertTrue(D.is_order(t) and not D.people_talk(t), t)
        for t in ("给菜里加一点盐", "帮我加个菜", "锅里再加点水", "多加一个菜", "再加两行李就超重了", "咖啡再加一份", "还有一行没填", "每天写一页日记", "他又加了一行", "后面加个座位", "再来一段时间就好了",
                  "等了一列车", "把B2的灯打开", "给宝宝起个名字", "给公司起个名吧，愁死了", "给狗取个名"):
            self.assertFalse(D.is_order(t) and not D.people_talk(t), t)

    def test_a_name_may_be_any_word(self):
        """Seen live: "不对不对，我说错了，应该叫菜谱" was answered and not done, because dishes are not the computer's."""
        after = Ctx(since_task=2.0, previous="把照片这个文件重命名成图纸", since_heard=6.0)
        self.all(after, "correct", "不对不对，我说错了，应该叫菜谱|不对，叫咖啡|不对，应该叫旅行|错了，要叫行李清单")
        self.all(after, "request|correct", "改成菜谱吧|把它改名叫咖啡|给它改个名，叫图纸|把标题改成停车场")
        self.all(IDLE, "not_for_me", "叫外卖吧|晚上叫个车|叫孩子吃饭了|今天的菜不错|我把灯换成黄色的了")

    def test_not_this_but_that_is_a_correction(self):
        self.all(WORKING, "correct", "不对，别删第一个，删第二个|错了，别改这一行，改下面那行|不对，别写在这里，写在下面|不对，别发给张三，发给李四|"
                                     "不对，先别保存，把标题改了|别删第一个，删第二个|不对，把标题改成发票二|不对，不是左边，是右边")
        self.all(WORKING, "not_for_me", "不对，他昨天就来了")
        self.all(WORKING, "add", "把标题改成发票二")

    def test_on_the_phone_nothing_is_meant_for_us(self):
        for why in ("我接个电话", "有人敲门", "我跟他说句话"):
            self.all(WORKING, "hold", "等一下，" + why, route="away")
        self.all(WORKING, "hold", "等一下，我看一眼", route="")
        away = Ctx(state="paused", away=True)
        self.all(away, "not_for_me|backchannel", "喂，你好|要两份|不是，是明天|是的，三点|要大一点的|是李明|行，发吧|对，发给他|地址是人民路八号|不对，改成下午")
        self.all(away, "resume", "继续|好了，继续|接完了，继续吧")
        self.all(away, "stop", "停|算了")
        self.all(away, "question", "屏幕上有几个按钮")
        self.all(away, "add|correct", "把标题改成发票二|打开计算器")
        self.all(Ctx(state="paused"), "correct", "是左边那个|不是，是明天")

    def test_an_order_taken_back_leaves_the_task_alone(self):
        self.all(WORKING, "unclear", "打开计算器，算了|帮我把音量调大，算了不用了|然后打开计算器，算了", why="好，不加了")
        self.all(WORKING, "stop", "太慢了，算了|打不开，算了吧")
        self.all(WORKING, "add", "然后打开计算器，不对，打开记事本", text="打开记事本")
        self.all(IDLE, "backchannel", "打开计算器，算了")
        self.assertEqual(repair("帮我把音量调大，算了不用了"), "")

    def test_an_open_question_is_no_dead_end(self):
        waited = Ctx(state="confirm", question=ASKED.question, asked_s=9.0, since_heard=3.0, waited=True)
        self.all(waited, "confirm_yes", "好了，继续|继续|继续吧")
        late = Ctx(state="confirm", question=ASKED.question, asked_s=9.0, since_heard=3.0)
        self.all(late, "backchannel", "好|可以了|继续|好了，继续", route="hint")
        self.all(waited, "backchannel", "好|可以了", route="hint")           # may be for somebody else
        self.all(ASKED, "question", "发给谁|给谁", why=ABOUT_IT)
        self.all(Ctx(since_task=2.0, wrong=True), "correct", "发给李四|是李四|左边那个")
        self.all(Ctx(since_task=2.0, wrong=True), "not_for_me", "他昨天就来了")
        self.all(Ctx(since_task=2.0), "request", "发给李四")

    def test_a_remark_is_no_item_of_a_list(self):
        for prev in ("新建四个文件夹，分别叫一月、二月", "输入明天下午三点开会"):
            for t in "下雨了|挺快|太多了|名字错了|写错了|字体太小|小王来了|不对啊".split("|"):
                with self.subTest(prev=prev, text=t):
                    self.assertFalse(continues(prev, t, 1.5))
        for t in "三月、四月|太空|错题本|真题|好人好事".split("|"):
            with self.subTest(text=t):
                self.assertTrue(continues("新建四个文件夹，分别叫一月、二月", t, 1.5))
        self.assertTrue(continues("在记事本里写上", "下雨了", 1.5))       # what is to be written may be anything

    def test_everyday_orders(self):
        self.all(IDLE, "request", "把蓝牙打开|把声音打开|把字幕打开|把飞行模式打开|把夜间模式打开|帮我把蓝牙打开|把第一条复制下来|帮我把第一条复制下来|"
                                  "把链接复制下来|帮我把这段话复制下来|把这张图保存下来|把前五个商品都加进购物车|把地址记下来|把这几张图片拼成一张|把这个视频点赞再收藏|"
                                  "把声音关掉|把蓝牙关了|把标题居中|把第一行加粗|把这个窗口最大化|把亮度调低一点|把这一列删掉|把这个文件重命名为合同|把这页打印出来|把电影暂停|"
                                  "把浏览器打开|把微信打开|把刚下载的压缩包解压|把页面往下翻|把这篇文章翻译成英文|把桌面上的截图都放进一个文件夹|把计算器打开|"
                                  "打开记事本，然后把那个没有的按钮点一下|把歌播放一下")
        self.all(IDLE, "not_for_me", "把门打开|把窗户打开|把灯打开|你下来|把车开过来|把孩子接回来|把椅子搬过来")
        self.all(IDLE, "unclear", "把桌面上的截图|帮我把|打开|帮我打开")


if __name__ == "__main__":
    unittest.main(verbosity=1)
