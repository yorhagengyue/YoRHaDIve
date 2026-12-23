"""One sentence in, one decision out: what the assistant should do about something it heard.

`decide(text, ctx)` is a pure function. It reads no clock, no screen and no settings file; everything it
needs to know about the moment is in `Ctx`, so every rule can be tested from a line in a file
(tests/listening_corpus.jsonl). The order in which things are looked at is here and nowhere else.

What the agent does for each kind (`text` is the sentence to use, already joined and repaired):

    stop               drop the task, or the answer being given, now. `route` "answer": only that, a question of its own stays open
    hold               no further command runs until `resume`. In a confirmation: leave the question open and
                       stop its countdown, if it has one. `route` "away": they turned to somebody else (Ctx.away)
    resume             carry on from where it was paused
    confirm_yes        answer(True). If there is `text` ("发吧，然后关掉微信"), add that to the task
    confirm_no         answer(False). `route` "wrong", here and for unclear: they have not said what (Ctx.wrong)
    replace            drop the task (and a pending question, unapproved, or one of its own), then do `text`
    correct            stop the commands in flight and take `text` into the same task. A pending question is
                       answered no first. With no task running, it is about the last one
    add                one more thing for the same task; the commands in flight go on. A pending question stays
                       open. With no task running, it is about the last one. `route` is "reply" for the answer
                       to a question it asked, "go" for leave to send what it was told to leave ready
    request            a request of its own. Hold it back for `wait` seconds in case the sentence goes on
    question           answer it, read-only. `route` is visual, change or chat. The task and a pending
                       question are not touched
    settings           selfset.parse(text) commands; for `route` "model" show or switch the model
    rollback           take back the last thing done (stop a running task first)
    continue_previous  `text` is the last sentence and this one together: run it in place of the last one
    backchannel        嗯, 好的, 谢谢: nothing at all, not even a line on the screen. `route` "hint": it may have been
                       meant as a yes, so say which word counts
    not_for_me         other people, a phone call, music. Do nothing, keep `text` for "照做" (Ctx.ignored)
    unclear            meant for us but not understood, or half a sentence. Show `why` and wait; keep `text`
                       as Ctx.previous, so that the other half still finds it. Never pause or cancel for it

Only `request` and `continue_previous` (with its joined text) and an open `unclear` set Ctx.previous.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from math import inf

from . import selfset
from .answers import question_kind
from .config import Config
from .dialogue import (_ASK, _COMPUTER, _ENDS_ASKING, _HOLD_WHY, _REMARK, _SEP, DO_IT, HALT, HOLD, NOD, RESUME, STOP, announces_more, bare, continues, dictation,
                       ending, is_order, join, mask, only_asks, people_talk, repair, slip, taken_back, unfill)
from .fastpath import NO, SIMPLE, YES
from .rollback import ROLLBACK
from .system import SAME_MOMENT

# A bare yes counts while the question is fresh: not before a person can have read it, not much later.
YES_FROM_S, YES_UNTIL_S = 0.3, 6.0
YES_LONGEST_S = 1.5          # "好" out of three seconds of sound is one word of somebody's conversation
REPLY_UNTIL_S = 15.0         # how long a question it asked waits for a loose reply
WAITING_S = 120.0            # and for one that was typed, or that names what the question was about
RECENT_S = 20.0              # "不对，…" this soon after a task is still about that task
MORE_S = 3.0                 # an answer goes on after a breath this long
DRAFT_S = 90.0               # "行，发吧" this soon after one is about what it left ready


@dataclass(frozen=True)
class Ctx:
    """The moment a sentence was spoken in. Times are seconds, measured to where the sentence began."""
    state: str = "listening"              # listening | working | paused | confirm
    source: str = "voice"                 # voice | typed
    question: str = ""                    # what is being asked: the confirmation text, or a question it said
    asked_s: float = inf                  # how long ago that appeared; less than nothing: these words began before it did
    settled: str = ""                     # that question: "" open | "answered" just now | "passed" over for something else
    waited: bool = False                  # they said "wait" to that question, and nothing else since
    away: bool = False                    # it is paused because they are talking to somebody else
    wrong: bool = False                   # the last thing they said was that something is wrong, and not what
    since_task: float = inf               # since the last task ended
    well: bool = False                    # and all of it was done
    late: bool = False                    # "wait" was the last thing they said, and it came when that was done already
    undone: bool = False                  # and that was to take something back
    previous: str = ""                    # the last sentence taken as a request, or left half finished
    since_heard: float = inf              # since the last sentence that was not a mere nod (the worker's gap_s)
    ignored: str = ""                     # the last sentence let pass, while "照做" may still mean it
    answering: bool = False               # a read-only answer is being given
    weighing: bool = False                # and that is only whether the last sentence was for us
    last_answer: str = ""                 # what its last answer was about, while a follow-up may refer to it
    names: tuple = ()                     # names of controls on the screen
    apps: tuple = ()                      # names of programs that are installed or open
    confidence: float | None = None       # Whisper's average log probability
    duration: float | None = None         # seconds of sound in the sentence
    settings: Config = field(default_factory=Config)

    @property
    def busy(self) -> bool:
        return self.state in ("working", "paused", "confirm")


@dataclass(frozen=True)
class Decision:
    kind: str
    text: str = ""
    why: str = ""                         # for the log, and for `unclear` the words to show
    route: str = ""
    wait: float = 0.0
    careful: bool = False                 # the dictated part sounds like a slip of the tongue: skip the exact-command
    #                                       path and let the model read the whole sentence


LATE_S = 4.0                              # "wait" so soon after the end was meant for what is done by now

# ------------------------------------------------------------------ yes and no
_ACTS = {
    "send": r"发送|发出去?|发过去|发布|发表|发(?=[吧了])|提交|send(?: it)?|post|publish|submit",
    "delete": r"删除|删掉?|回收站|移除|清空|清除|卸载|格式化|delete(?: it)?|remove|erase|uninstall|format|empty|discard",
    "pay": r"付款|支付|付(?=[吧了])|购买|买|下单|转账|确认订单|pay|buy|purchase|order|transfer",
    "overwrite": r"覆盖|替换|overwrite|replace",
}
_ACT = "|".join(_ACTS.values())
_OK = r"(?:嗯+|啊|呃+|哦|那个|好[的了吧啊]?|行[了吧啊]?|可以了?|是的?|对的?|没问题|没错|那就?|就|都|ok|okay|yes|yeah)"
_CONFIRM = re.compile(rf"^(?P<ok>(?:{_OK}{_SEP}*)*)(?:(?:我)?(?:确认|确定|同意|confirm|do it)(?P<a>{_ACT})?|(?P<b>{_ACT}|发给(?P<who>[^，,。\s]{{1,8}}?)|[发删付买]))(?P<end>(?:吧|了|啦|啊|掉|它|这个|就行)*)"
                      rf"(?:{_SEP}*(?:确认|确定))*$", re.I)
_PLAIN_YES = re.compile(rf"^(?:(?:嗯+|啊|呃+|哦){_SEP}*)*(?:好[的吧呀啊]?|可以[的了]?|行[吧]?|是的?|对的?|没问题|没错|继续吧?|ok|okay|yes|yeah|yep|sure|go ahead)(?: please)?(?:(?:好的?|对|可以|行|是的?|ok|yes))*$", re.I)
# "把它删了吧", "嗯，把报告发出去吧": the same yes, with what it is about in front
_THAT_YES = re.compile(rf"^(?P<ok>(?:{_OK}{_SEP}*)*)(?:把|将)(?P<what>[^，,。]{{1,14}}?)(?:都|全部?|也|给我?)*(?P<act>(?:{_ACT}|[发删付])(?:掉|了|出去|过去|吧|啊)*)$", re.I)
_ALL_OF_IT = re.compile(rf"^(?P<ok>(?:{_OK}{_SEP}*)*)全部?都?(?P<act>(?:{_ACT}|[发删付])(?:掉|了|出去|吧|啊)*)$", re.I)
_IT = re.compile(r"^(?:[它他她]们?|[这那](?:一?[个些条封份张]|(?P<n>[一二两三四五六七八九十\d]+)[个条封份张])?(?:文件|消息|邮件|信|短信|东西|内容)?|文件|消息|邮件|短信)$")
_YES_THEN = re.compile(rf"^(?P<yes>[^，,。]{{1,8}}){_SEP}+(?:然后|接着|再|之后)(?P<rest>.+)$")
# changes to the very thing it is asking about; approving first and changing after would be too late
_AMEND = re.compile(r"[少多]了[一个两半]|加[上一个句行]|改(?![名天日])|换[成掉个]|(?<![音声][量音])(?<!亮度)调[到成整]|[写设]成|(?<!它)(?<!它们)(?<!这[个些])删|去掉|[少多]写|抄送|推[到迟后]|[往提][前后]|[^，,。]{0,6}(?:写|填|弄)错|^(?:就|只)(?:删|发|付|买|要|留)")
# the same words about life: "航班推迟了", "换个地方坐吧", "往后站一点"
_LIFE = re.compile(r"(?:推迟|推后|提前|延期)(?:到[^，,。]{1,8})?了[啊呀呢]?$|[往提][前后](?:走|站|坐|靠|下班|回)|换个?(?:地方|座?位子?)[坐吃喝聊待住玩站]|改过")
# "发吧，然后把桌面上的草稿删了": what is to be changed is something else, and no part of what is asked about
_THERE = re.compile(r"桌面|单元格|第.{1,3}列|文件夹|窗口|浏览器|标签页|音量|亮度|声音|回收站|电脑|屏幕")
_OTHER = re.compile(r"^(?:你|请|帮我|再|也)*(?:把|将)(?P<what>[^，,。]{2,}?)(?:也|都|全|给我)*(?:改|换|删|加|写|设|调|去掉)|(?:加|设|定|换)[一个首]{0,2}(?:闹钟|提醒|日程|待办|倒计时|歌|音乐|壁纸)")
_PART = re.compile(r"标题|主题|正文|内容|收件人|抄送|附件|时间|地点|日期|称呼|落款|署名|语气|结尾|开头|金额|数量|地址|电话|备注|[字句段行]|[它这那]")
_ABOUT_IT = re.compile(r"^(?:这|那|它|里面|发送?给谁|给谁|哪[个些条]|什么内容|写的什么|多少钱|删(?:哪|什么)|发(?:哪|什么))")


ABOUT_IT = "about what is being asked"


def _family(text: str) -> set[str]:
    return {k for k, p in _ACTS.items() if re.search(p, text, re.I)}


def _amends(t: str) -> bool:
    return bool(_AMEND.search(t)) and not _LIFE.search(t)


def _something_else(t: str, question: str) -> bool:
    """Is this order about a thing that has nothing to do with what is being asked?"""
    m = _OTHER.match(t)
    what = m and m.group("what")
    return bool(m) and not (what and (touches(what, question) or _PART.search(what) or not _THERE.search(what)))


def _without_it(t: str, question: str) -> str:
    """"把它删了吧" -> "删了吧", when that names what is being asked about and nothing else."""
    m = _ALL_OF_IT.match(t)
    if m and re.search(r"\d|[一二两三四五六七八九十]个|些|和|、|等", re.sub(r"「[^」]*」", "", question)):
        return m.group("ok") + m.group("act")
    m = _THAT_YES.match(t)
    it = m and _IT.match(m.group("what"))
    n = it and it.group("n")
    if n:
        n = str("一二三四五六七八九十".find(n.replace("两", "二")) + 1 or n)
        it = re.search(rf"(?<!\d){n}(?!\d)", question)
    return m.group("ok") + m.group("act") if m and (it or m.group("what").casefold() in question.casefold()) else t


def _confirm(t: str, ctx: Ctx) -> Decision | None:
    """While it asks before something that cannot be undone. Saying yes takes a word that names the
    action, or a plain yes that comes by itself right after the question. Anything that is not an answer
    leaves the question open."""
    typed = ctx.source == "typed"
    halt = HALT.match(t)
    if re.match(r"^(?:哎呀?|啊)?[\s,，]*(?:不对|错了|不是)(?:不对|不是|错了|[啊呀了吧\s,，])*$", t):
        return Decision("confirm_no", route="wrong")
    if STOP.match(t) or NO.match(t) or halt and not is_order(halt.group("rest")):
        return Decision("confirm_no")
    if HOLD.match(t) or re.match(r"^(?:让?我)?再(?:看|想|等)", t):
        return Decision("hold", why="asked")
    both = _YES_THEN.match(t)
    if both and is_order(both.group("rest")) and (not _amends(mask(both.group("rest"))) or _something_else(both.group("rest"), ctx.question)):
        yes = _confirm(both.group("yes"), ctx)
        return replace(yes, text=bare(both.group("rest"))) if yes and yes.kind == "confirm_yes" else None
    if typed and (YES.match(t) or re.match(r"^(?:嗯+|行|y)$", t, re.I)):
        return Decision("confirm_yes", why="typed")
    named = _CONFIRM.match(_without_it(t, ctx.question))
    plain = _PLAIN_YES.match(t)
    again = ctx.waited and RESUME.match(t)         # "等一下", and then "好了，继续"
    if not named and not plain and not again:
        return Decision("backchannel", why="not a clear yes", route="hint") if RESUME.match(t) else None
    if not typed:
        if ctx.asked_s < YES_FROM_S:
            return Decision("backchannel", why="said before the question was there")
        if ctx.confidence is not None and ctx.confidence < -0.7:
            return Decision("unclear", t, "没听清，是要确认吗？")
    if named:
        act, who = named.group("a") or named.group("b"), named.group("who")
        if who == "谁":
            return None
        if who and not (who in "他她它" or who in ctx.question):
            return Decision("correct", t)          # "发给李四" to "发给张三？"
        if act and len(act) == 1 and not (named.group("ok") or named.group("end")):
            return Decision("unclear", t, "要继续就说“确认”")            # one bare syllable is too little to go on
        act = "发送" if who else act
        about = _family(re.split("[:：]", ctx.question)[0]) or _family(ctx.question)      # "发送：旧文件都删了" is about sending
        if act and not _family(act + "吧") & about and (about or not named.group("a")):
            return Decision("unclear", t, "现在问的是：" + ctx.question)     # "发送" is no answer to "删除 3 个文件？"
        return Decision("confirm_yes", why="named")
    if again:
        return Decision("confirm_yes", why="they had asked it to wait")
    if ctx.asked_s > YES_UNTIL_S:
        return Decision("backchannel", why="a loose yes, too late", route="hint")
    if ctx.since_heard < ctx.asked_s:
        return Decision("backchannel", why="a loose yes in the middle of other talk", route="hint")
    if ctx.duration is not None and ctx.duration > YES_LONGEST_S:
        return Decision("backchannel", why="a loose yes out of a longer stretch of sound", route="hint")
    return Decision("confirm_yes", why="plain, right after the question")


# ------------------------------------------------------------------ changes to a running task
_LET_GO = re.compile(rf"^(?:(?:等一?下|等一等|等等|稍等|慢着|停一下|停下?|先停|先?别[弄动点做打搞](?:这个|那个)?了?|算了|不用了?|不要了|够了|hold on|wait|stop|never ?mind)(?:吧|啊)?"
                     rf"(?:{_SEP}+|(?=打开|切[到换回]|改成|换成)))+", re.I)
_LET_GO_THIS = re.compile(rf"^(?:算了)?{_SEP}*(?:别|不)(?:弄|做|搞|要)(?:这个|那个)了?{_SEP}+", re.I)
_BRIDGE = re.compile(r"^(?:还是|改成|换成|直接|先)\s*(?=\S)")
_WRONG = (r"(?:不对[啊呀]?|不是(?=[\s,，。、]|这个|那个|我说的)|(?:你|我)?[^，,。你我他她]{0,5}?(?:(?:写|打|点|选|弄|搞|说|听|填|放|开|按)?错(?:地方|位置|东西|人|字)?了)|(?:这样?|好像|感觉|有点)?不(?:太对|对|行)(?=[\s,，。]|$)|我是说|我说的是|我要的是|要的是|我指的是|我的意思是|no(?=[\s,，]+\S)|i mean|actually|sorry(?=[\s,，]+(?:i mean|the|it|not|make)\b))")
CORRECT = re.compile(rf"^(?:(?:哎呀?|啊|嗯+){_SEP}*)*(?:{_WRONG}{_SEP}*)+(?P<rest>.*)$", re.I)
_POINTS = re.compile(r"^(?:[这那](?:[个里儿样边些])?)?[的啊呀吧]*$")          # "不是这个" says no more than "不对"
_NOT_BUT = re.compile(r"^不是(?!我|吧|吗|说好)[^，,。]{1,12}[，,。\s]+(?:而?是|要|用|选)(?=\S)")
_DONT = re.compile(r"^(?:哎呀?|啊)?(?:先)?(?:别|不要|不许|只)(?:再)?(?:点|按|操作|发|提交|保存|删|支付|付款|改|动|关|选|写)\S")
ADD = re.compile(rf"^(?:(?:然后|接着|之后|随后|(?:做|弄|搞|写|存)?(?:完成?了?|好了?)(?:之后|以后|后)?(?={_SEP}|把|再|帮|顺便|发|保存|关|打开)|顺便|还有|另外|对了|最后(?!一?[行列段页格句个张条])|再(?=[^见说])|and then|then|also|after that){_SEP}*)+(?P<rest>.+)$", re.I)
# what somebody says about the thing they are changing, when it is no order: "是左边那个", "名字叫发票二"
_DETAIL = re.compile(r"^(?:应该)?(?:就?是|叫|名字|用|要|选|改|换|点|写|去|再|第[一二三四五六七八九十\d]|左|右|上面|下面|中间|最|这个|那个|不要|只|字|[^，,。]{1,8}不是|the |it |make |use |not |that |this |other )", re.I)
# "不对，叫菜谱": whatever the word is, it is a name. Not "叫他过来", "叫外卖"
_NAME = re.compile(r"^(?:应该|要|就)*叫(?:做|作)?(?![他她它我你]|(?:个|一|两)?(?:外卖|车|快递|[杯份辆]|(?:救护|出租|网约|专|顺风|拖)车|警察|保安))(?![^，,。]*(?:[吃来去回]|起床))[^，,。]{1,12}$")
# What says nothing without the request before it: do it over ("重来", "再试一次"), or make it something else ("改成66", "改回来")
_OF_LAST = re.compile(r"^(?:那|你|请|帮我|给我|就|还是)*(?:再(?:来|试|做|弄|写|填)一?[次遍下]|重新?(?:来|试|做|弄)(?:一?[次遍下])?|改回[来去]|[改换]成[^，,。]{1,8})(?:吧|啊)?$")
# and that it came to nothing: "没加上啊", "没变", "还是原来的"
# (and not "还没写好呢", "还是原来的价格吗", which people say to each other)
_NO_USE = re.compile(r"^(?:可是?|但是?|好像|根本|怎么|它|都|也|还是|还(?!.*[写选改]好|.*呢$))*没有?(?:能)?(?:(?:加|写|填|存|保存|改|删|贴|打|输入?|选|换|调)(?:上|到|掉|成|好|进去|出来)|变|反应|成功|生效)(?:啊|呀|呢|嘛|哦)?$|"
                     r"(?:^|[，,。])[^，,。]{0,8}还是(?:跟|和)?(?:原来|之前|以前)(?:的|一样|那样)(?:样子|大小|颜色|内容|数字?|名字|字体|格式|位置)?(?:啊|呀|嘛|哦)?$")
# more of the same, or a property of the thing being made
_MORE = re.compile(r"^(?:还要|再来|再做|再加|再写|还差|还少)(?:[一两二三几]|\d+)?[个份张条段页](?!人|月|小时)|^(?:名字|文件名|标题|主题|内容|正文|收件人|时间|地点|颜色|格式)就?(?:叫|是|用|写|改成|要)\S")
# reasons for "wait" that take the person away from this: what is said next is not for us
_ELSEWHERE = re.compile(r"电话|快递|门|有人|来人|客人|[他她]|聊|说(?:句|个|两句)?话|回[个一]?(?:消息|微信|信息)|喝|倒|厕所|走开|出去|离开|去一?[下趟]|phone|call|door|some(?:one|body)", re.I)
_WONDER = re.compile(r"吧$|[啊呢吗嘛]$|[?？]$|什么|怎么|为什么|明天再|下次|再说")
# spoken to the assistant about itself or its work
_TO_ME = re.compile(r"^(?:现在到哪|到哪一?步|为什么(?:停|不动|没反应|这么慢)|你(?:现在)?(?:在(?:干|做|弄|忙|搞)?(?:什么|嘛|吗|啥)?|(?:做|弄|搞|干)到哪|好了吗|听(?:得|不)?(?:见|到)|能(?:看|听)|会(?:什么|做什么)|是谁)|"
                    r"怎么(?:还没好|这么慢|停了|不动了)|(?:弄|做|搞|写)?(?:好|完)了?没有?啊?$|(?:做|弄|搞|写|干|进行|现在(?:做|弄))[到成](?:哪|第几|什么)|(?:好|完成|做完|弄完|搞定)了(?:吗|没有?)$|还(?:要|得)多久|还没好吗|听得[见到]吗|能听[见到]吗|进度怎么样)")
def to_us(text: str) -> bool:
    """A question that nobody else in the room could be asked ("到哪一步了", "听得见吗")."""
    return bool(_TO_ME.match(text))


# Looking inside something that is named ("在命令行里看一下 code.txt", "在设置里帮我看看") takes hands: what is
# there is not on the screen yet. "看看屏幕上的数字" is about what is.
_LOOK_IN = re.compile(r"^(?:请你?|麻烦你?|帮我|给我|替我|你|再|先|能不能)*(?:在|去|到|用|打开)(?P<place>[^，,。]{0,16}?)(?:里面?|中|上面?)?(?:再|帮我|给我|替我|你)*(?:看|查|找|搜|读|念)(?![见到来])", re.I)
_SEEN = re.compile(r"屏幕|画面|桌面|图|[这那][里儿页]")
# "刚才那些都不要了，帮我撤销掉": what is not wanted, then the word for taking it back
_TAKE_BACK = re.compile(rf"^(?!.*(?:让|叫|请)[他她你])[^，,。]*(?:不要|不对|不行|错|不用|不算)[^，,。]{{0,2}}{_SEP}+(?:你|请|帮我|都|给我)*(?:回退|退回去?|撤销|撤回|恢复原样)(?:掉|了|吧|一下)?$")
# "把第一次改的那个撤掉": one of the things that were done is named. Not "老师改的作业退回去了", which tells what somebody did
_DID = r"(?:改|写|加|填|输入|做|弄|删)的[^，,。]{0,6}(?:撤[掉销回]?|回退|退回去?)"
_THAT_ONE_BACK = re.compile(rf"^(?!.*被)(?:(?:把|将)[^，,。发]{{1,8}}{_DID}了?|(?:[我你]|刚才?|刚刚|之前|前面|后面|上一?次|最[先早初后]|一?开始|后来|第[一二三四五六七八九十\d]+[次个步]|的|时候?)+{_DID})(?:吧|一下)?$")
# after something was taken back: that was wrong, or too much
_BACK_WRONG = re.compile(rf"^(?:(?:哎呀?|啊|不对){_SEP}*)*(?:你|刚才|好像|怎么)*(?:(?:撤销?|退)(?:错|多|过头)了?|(?:不该|不用|别|不要|没让你|没叫你)(?:撤销?|撤回|退|回退)的?了?)(?:啊|呀|吧)?$")
# reading something out or explaining it changes nothing on the screen
_LOOK = re.compile(r"^(?:请你?|麻烦你?|帮我|给我|替我|你|再|先|能不能)*(?:看|读|念|讲|解释|告诉我|说说|总结|概括|分析|描述|介绍|比较|(?:把|将).{0,24}(?:总结|概括|分析|读|解释|比较|描述|念|讲))")


# Typed, and nothing to do on the computer
_CHAT = re.compile(r"^(?:你好|您好|hi|hello|hey|早|早上好|晚安|晚上好|下午好|在吗|在不在|你是谁|(?:你)?辛苦了|(?:给我)?(?:讲|说)个?(?:笑话|故事).*|陪我聊.*|聊聊.*)[啊呀呢吗]*$", re.I)


def only_looks(text: str) -> bool:
    """Is everything it asks for to look something up ("帮我在 Excel 里看一下合计是多少")?"""
    return all(_LOOK.match(c) or _LOOK_IN.match(c) or not is_order(c) for c in re.split(r"[，,。；;]|然后|接着|之后|再(?=把|给|帮)", text) if c.strip())


_MODEL = re.compile(r"(?:你|咱们|我们)?(?:现在|当前)?(?:你)?(?:正?在)?(?:用的?是?|使用的?是?|跑的?是?|是)?(?:什么|哪个|哪一个|啥)模型(?:啊|呀|呢)?|what model are you(?: using)?", re.I)
_SWITCH_MODEL = re.compile(r"(?:请|帮我)?(?:把)?(?:Codex\s*)?(?:模型)?(?:切换到?|切到|换成|改用|换到)\s*(?:terra|astra|gpt-[\w. -]+)", re.I)
# Not asking any more is the one setting a stray "别问我" must not change.
_ASK_LESS = re.compile(r"以后|每次|再?做?.{0,2}(?:之前|前)|直接做|确认")


def _relevant(rest: str, ctx: Ctx, correcting: bool = False) -> bool:
    """Is what follows "不对" or "然后" about the task, or is somebody telling a story? After "不对" a
    detail is enough ("左边那个", "张三"); after "然后" it takes an order."""
    r = bare(rest)
    if correcting and _NAME.match(r):
        return True
    if not r or people_talk(r):
        return False
    if is_order(r) or any(len(n) > 1 and n in r for n in ctx.names):
        return True
    if not correcting or _WONDER.search(r) or NOD.match(r):
        return False
    return bool(_DETAIL.match(r) and len(r) <= 24) or len(r) <= 8 and r[0] not in "你我" and not r.endswith("了")


def _known(t: str) -> bool:
    return any(p.match(t) for p, _ in SIMPLE)


def _own(t: str, ctx: Ctx) -> Decision | None:
    if _MODEL.fullmatch(t) or _SWITCH_MODEL.fullmatch(t):
        return Decision("settings", t, route="model")
    cmds = selfset.parse(t, ctx.settings)
    if cmds is None:
        return None
    if ctx.source == "voice" and any(c.text == "review=timed" for c in cmds) and not _ASK_LESS.search(t):
        return Decision("not_for_me", t, "别问我 is something people say to each other")
    return Decision("settings", t)


def _give(kind: str, text: str, **kw) -> Decision:
    text = bare(text)
    return Decision(kind, text, careful=slip(text), **kw)


def _takes_back(rest: str) -> bool:
    """After "算了" a bare "撤回" is enough."""
    return _back(rest) or bool(re.match(r"^(?:撤销|撤回|退回去?)$", rest))


def _back(t: str) -> bool:
    return bool(ROLLBACK.match(t) or _TAKE_BACK.match(t) or _THAT_ONE_BACK.match(t) or re.match(r"^撤回(?:上一步|刚才.{0,3})$", t) or re.search(rf"{_SEP}(?:回退|退回去)$", t) and len(t) <= 14)


def touches(t: str, what: str, small: str = "的是个那这哪") -> bool:
    """Do these words name something that `what` speaks of?"""
    return any(t[i:i + 2] in what for i in range(len(t) - 1) if not re.search(rf"[{small}\W]", t[i:i + 2]))


def _picks(t: str, question: str) -> bool:
    """A few words that choose among what the question named: "第二个", "左边那个", "终稿"."""
    return len(t) <= 14 and not people_talk(t) and (
        bool(re.match(r"^(?:就?是|要|用|选)?(?:第[一二三四五六七八九十\d]|[左右上下前后]面?边?的?那?个?$|都|全部|哪.{0,2}都|随便)", t))
        or touches(t, question))


# "终稿的那份", "不，第二个", "还是用终稿吧": a choice, and nothing said about it. "终稿写得真好" is a remark
_KIND = "个份张条篇封位本版种项行列页段句"
_CHOICE = re.compile(rf"^(?:不|就|是|要|用|选|还是|应该|按照?|换成?|改成?|[那这]一?[{_KIND}]?|{_SEP})*(?P<what>.*?)的?[那这]?一?[{_KIND}]?(?:就?(?:行|好|可以|对)|[都全]?[要选用])?(?:吧|啊|呀|嘛|来|弄|做)*$")
_ALL = re.compile(rf"^(?:那|就)*(?=.*[两三全都])(?:[两三][{_KIND}]|全部?)?都?要(?:吧|啊)?$")


def _chooses(t: str, question: str) -> bool:
    t = re.split(_SEP + "+", t)[-1]
    if people_talk(t) or NOD.match(t):
        return False
    what = _CHOICE.match(t).group("what")
    asked = re.sub(r"\s", "", question).casefold()
    return bool(_ALL.match(t) or re.fullmatch(r"第[一二两三四五六七八九十\d]+|[左右上下前后]面?边?", what)) or bool(what) and all(
        (len(w) > 1 or w.isascii()) and w.casefold() in asked for w in re.split(r"[和跟与、]|\s+", what) if w)


# What a question wants to hear decides what an answer to it sounds like. Who: any few words that could be somebody.
# What to write: whatever they say, it is no order to the computer. Which one: a word for one of them.
_ASKS_WHO = re.compile(r"谁|叫什么|什么名字?|名字是")
_ASKS_WORDS = re.compile(r"[写说回发填](?:些|点)?什么|什么内容|内容.{0,3}什么|怎么[写说回]")
_ASKS_WHICH = re.compile(r"还是|哪")
_SOMEBODY = re.compile(r"^(?:就?是|应该是|(?:[发转交]?给|找)|[他她它]?叫)?(?!.*(?:[来去走说在有没不]|了$))[^\s，,。]{1,8}$")
# "打开设置" to "初稿还是终稿？": whole by itself, about something else, and no answer to anything. (It hears of the question all the same.)
_ELSE_FIRST = re.compile(r"^(?!.*(?:那个|别的|其[他它余]|第[一二三四五六七八九十\d]+个?$|看看|[里中上]的?$|就行|就好|也行|都行|吧$))(?:请|你|麻烦你?|帮我|给我|顺便|另外|还有|先|再|[，,])*(?:(?:打开|关[掉闭上]|切[到换回]|新[建开]|播放|搜索?|截|最[大小]化)[^，,。]{2,}|(?:把|将)[^，,。]{2,}(?:加粗|居中|删|改|移|换|填)|(?:声音|音量|亮度)[^，,。]{2,})")
_WINDOWS = re.compile(r"^(?:请|你|麻烦你?|帮我|给我|顺便|先|再|[，,])*(?:打开|关[掉闭上]|切[到换回]|最[大小]化)")
_TO_WRITE = re.compile(r"^(?:就|你)?(?:说|写|告诉|通知|回复?|内容|标题)")
_MAY_SEND = re.compile(rf"(?:^|{_SEP})(?!.*(?:还是|谁|哪|什么))(?:那|我|现在|要|可以|需要|直接|帮你|就)*(?:发送|发布|提交|发(?=出|给|吗|了))[^，,。?？不]{{0,10}}[?？]*$")
AS_SAID = re.compile(r"(?:按照?|照着?)(?:我|刚才|刚刚|之前|前面)+(?:说|讲|要求)的")       # "按我刚才说的做": says nothing by itself


def _answer(said: str, t: str, asks: bool, ctx: Ctx) -> Decision | None:
    """Is it about the question of its own that was asked last? None: it is not, or not only."""
    typed, q = ctx.source == "typed", ctx.question
    order, quiet = is_order(t), NOD.match(t) is not None
    if not -0.2 <= ctx.asked_s <= WAITING_S or ctx.busy and CORRECT.match(mask(t)):
        return None
    if ctx.settled == "answered":
        more = ADD.match(t)
        if order or asks or more and is_order(more.group("rest")) or quiet or min(ctx.asked_s, inf if ctx.busy else ctx.since_task) > RECENT_S:
            return None
        no = re.match(rf"^不{_SEP}+(?P<rest>.+)$", t)
        if not more and (_chooses(t, q) or no and _relevant(no.group("rest"), ctx, correcting=True)):       # "初稿" ... "不，终稿"
            return _give("correct", t)
        return None
    reply = _give("add", t, route="reply")
    if ctx.settled:                                # only what it asked about by name: "第二个" may be about something newer
        return reply if _chooses(t, q) and touches(t, q) and not order and not asks else None
    fresh = typed or ctx.asked_s <= REPLY_UNTIL_S
    what = re.match(r"^先?(?:别|不要|不用|不)(?P<what>[^\s，,。了吧]{1,3})[了吧掉]*$", t)       # "别保存" to "要保存吗？"
    no = re.match(r"^(?:不用|不要|不)(?!.*弄|.*动)", t) and len(t) <= 8 or what and what.group("what") in q and not _ASK.search(re.sub(r"吗|[?？]", "", q))
    let_go = re.match(rf"^算了(?!一?[下遍过]|[半一]天)(?:吧|啊)?{_SEP}*", t)
    leaves = _LET_GO.match(t)                      # "never mind, open notepad"
    if leaves and is_order(bare(t[leaves.end():])):
        return None
    if let_go:
        rest = bare(t[let_go.end():])
        if _picks(rest, q):
            return reply
        return None if is_order(rest) or _known(rest) or _takes_back(rest) else Decision("stop", why="lets the question go")
    if STOP.match(said) and not no:
        return Decision("stop", why="lets the question go") if ctx.state == "listening" else None
    if HOLD.match(said):
        return None
    if RESUME.match(said):
        return reply if ctx.state != "paused" else None
    ahead = _CONFIRM.match(said)
    if ahead and ahead.group("b") and (ahead.group("ok") or ahead.group("end")) or fresh and _PLAIN_YES.match(said) and _MAY_SEND.search(q):
        return _give("add", t, route="go")
    if no and (fresh or STOP.match(said)) or _picks(t, q) or AS_SAID.search(t):
        return reply
    if not fresh:
        return None
    if order and _ELSE_FIRST.match(t) and not touches(t, q) and not (_ASKS_WORDS.search(q) and not _WINDOWS.match(t)):
        return None                                # (to "内容写什么？" nearly everything is what to write: "把时间改成三点")
    nod = NOD.match(t) and not re.match(r"^(?:嗯|啊|哦|哎|哈|谢)", t)
    if nod or (typed or len(t) <= 14 and not people_talk(t)) and (order or not asks):
        return reply
    fits = (_ASKS_WHO.search(q) and _SOMEBODY.match(t) or _ASKS_WORDS.search(q) and (not order or _TO_WRITE.match(t))
            or _ASKS_WHICH.search(q) and len(t) <= 14 and touches(t, q) and not re.search(r"[你他她昨]|了$|怎么|什么|[吗呢?？]$", t))
    return reply if fits and not (asks and not touches(t, q)) else None


def _new(text: str, ctx: Ctx, why: str = "") -> Decision:
    """An order: a request of its own, or one more thing for the task under way."""
    if ctx.busy:
        return _give("add", text, why=why)
    return _give("request", text, why=why, wait=0.8 if ctx.source == "voice" and announces_more(text) else 0.0)


def decide(text: str, ctx: Ctx = Ctx()) -> Decision:
    said = bare(text)
    typed = ctx.source == "typed"
    if not said:
        return Decision("backchannel")
    t = unfill(said)
    quiet = NOD.match(said) is not None

    # --- a question of its own is waiting for an answer
    if ctx.state == "confirm":
        got = _confirm(said, ctx) or _confirm(t, ctx)
        if got:
            return got
    elif _back(t):
        pass                                       # it takes back what was done, whatever was asked since
    elif ctx.question and not (ctx.answering and STOP.match(said)):       # (that is about the answer they are being given)
        asks = re.search(r"[?？]$", text.strip()) or _ENDS_ASKING.search(t) if typed else question_kind(t, conversational=False)
        got = _answer(said, t, bool(asks), ctx)
        if got:
            return got

    # --- words that act at once
    if STOP.match(said) and not re.match(r"^(?:不要|不用)$", said):
        if ctx.state == "working" or ctx.state == "paused" or ctx.answering:
            return Decision("stop", why="said", route="" if ctx.busy else "answer")
        if t in ctx.names:
            return Decision("request", t, "the name of a button")
        return _new(t, ctx) if typed else Decision("backchannel", why="nothing to stop")
    if HOLD.match(said) and (typed or not selfset.parse(t, ctx.settings)):
        if ctx.busy:
            return Decision("hold", why="asked")
        if not _known(t):
            return (Decision("stop", why="said", route="answer") if ctx.answering else
                    Decision("backchannel", why="nothing to pause", route="done" if ctx.well and ctx.since_task < LATE_S else ""))
    if RESUME.match(said) and not quiet:
        if ctx.state == "paused":
            return Decision("resume")
        if ctx.busy:
            return Decision("backchannel", why="it is going on already")
        if ctx.late and ctx.well and ctx.since_task < 60:
            return Decision("backchannel", why="it was done before they said wait", route="done")
        return _give("add", t, why="about the last task") if ctx.since_task < 60 or typed else Decision("backchannel")
    if _OF_LAST.match(t) and not ctx.busy and (ctx.since_task < 60 or typed and ctx.since_task < inf):
        return _own(t, ctx) or _give("correct" if re.search(r"[改换]", t) else "add", t, why="about the last task")      # (换成terra)

    # --- something wrong, or something else instead
    let_go = _LET_GO_THIS.match(t) or _LET_GO.match(t)
    after = bare(t[let_go.end():]) if let_go else t
    if _back(after) or let_go and _takes_back(after):
        return Decision("rollback", t)
    if let_go:
        rest = _BRIDGE.sub("", after)
        if is_order(rest) or _known(rest):         # (with a question open: that is let go)
            return _give("replace", rest) if ctx.busy else replace(_new(rest, ctx), kind="replace" if ctx.question else "request")
    own = _own(t, ctx)
    if own:
        return own
    halt = HALT.match(said)
    if halt and (ctx.busy or ctx.answering):
        rest = halt.group("rest")
        if is_order(rest):
            return _give("replace", rest) if ctx.busy else _new(rest, ctx)
        m = CORRECT.match(mask(rest))
        if m and ctx.busy and not _POINTS.match(bare(m.group("rest"))) and _relevant(rest[m.start("rest"):], ctx, correcting=True):
            return _give("correct", rest)
        return Decision("hold", why="asked") if ctx.busy else Decision("stop", why="said")
    why = _HOLD_WHY.match(t)
    if why and ctx.busy and len(t) <= 20 and not is_order(bare(why.group("why"))) and (
            not people_talk(t) or STOP.match(t[:why.start("why")]) or re.match(r"^我(?!们)", why.group("why")) and "你" not in t):
        return Decision("hold", why="asked", route="away" if _ELSEWHERE.search(why.group("why")) else "")       # "等一下，我接个电话"
    if DO_IT.match(t) and ctx.ignored:
        return _new(ctx.ignored, ctx, why="照做")
    if ctx.state == "paused" and ctx.away and not typed and (people_talk(t) or not is_order(t)) and question_kind(t) not in ("visual", "change"):
        return Decision("not_for_me", t, "they are talking to somebody else")
    ahead = _CONFIRM.match(said)
    if ahead and ahead.group("b") and (ahead.group("ok") or ahead.group("end")) and (ctx.state in ("working", "paused") or ctx.since_task < DRAFT_S) and (
            ctx.since_heard > 6 or ending(ctx.previous) != "open"):
        return _give("add", t, route="go")     # "先别发，我看一眼" and then "行，发吧"; not the end of "写好这封信，然后" "发吧"
    if ctx.previous and not typed and not quiet and not (ctx.question and ctx.asked_s + SAME_MOMENT < ctx.since_heard) and continues(ctx.previous, said, ctx.since_heard):
        if ctx.settled == "answered":              # what they answered would be missing from the two of them
            return _give("add", t, why="more of the answer")
        return _give("continue_previous", join(ctx.previous, said), wait=0.8 if announces_more(join(ctx.previous, said)) else 0.0)
    if quiet:
        if typed and not ctx.busy:
            return Decision("question", said, route="chat")
        return Decision("backchannel")

    if ctx.state == "confirm" and _ABOUT_IT.match(t) and _ASK.search(t):
        return Decision("question", t, ABOUT_IT, route=question_kind(t) or "chat")
    whole = repair(t)
    if not whole:                                  # "打开计算器，算了" while something else is being done is about the calculator
        first = taken_back(t)
        if ctx.busy and not typed and ctx.state != "confirm" and not (is_order(first) or ADD.match(first)):
            return Decision("stop", why="taken back")
        return Decision("unclear", t, "好，不加了") if ctx.busy else Decision("backchannel", why="taken back")
    recent = ctx.since_task < RECENT_S
    wrong = False
    if ctx.busy or recent:
        shown = mask(t)
        m = CORRECT.match(shown)
        wrong = bool(m) and ctx.busy
        if ctx.wrong and _relevant(t, ctx, correcting=True):
            return _give("correct", t)             # "不对" ... "发给李四"
        if ctx.undone and not ctx.busy and _BACK_WRONG.match(t):
            return _give("correct", t, why="it should not have been taken back")
        if m and _POINTS.match(bare(m.group("rest"))):
            # They saw something go wrong, and will say what. Stop moving, but do not throw the task away.
            return Decision("hold", why="asked") if ctx.busy else Decision("unclear", t, "哪里不对？", route="wrong")
        if not ctx.busy and _NO_USE.search(t) and len(t) <= 14 and not people_talk(t):
            return _give("correct", t, why="it came to nothing")
        if m and _relevant(t[m.start("rest"):], ctx, correcting=True) or not people_talk(t) and any(
                p.match(s) for p in (_NOT_BUT, _DONT) for s in (shown, *([bare(m.group("rest"))] if m else ()))):
            return _give("correct", t)
        if ctx.state == "confirm" and _amends(shown) and not people_talk(t) and not _something_else(re.sub(rf"^(?:还有|顺便|另外|然后){_SEP}*", "", t), ctx.question):
            return _give("correct", t)
        if _MORE.match(shown) and not people_talk(t):
            return _give("add", t)
        m = ADD.match(mask(whole))
        if m and ending(whole) != "open":
            rest = bare(whole[m.start("rest"):])
            if _relevant(rest, ctx) and not question_kind(rest):
                return _give("add", rest)

    # --- a sentence of its own
    t = whole
    if not typed and ctx.confidence is not None and ctx.confidence < -0.9:
        return Decision("not_for_me", t, "hardly understood") if ctx.busy else Decision("unclear", t, "没听清，再说一遍？")
    if t in ctx.names or _known(t):
        return _give("correct", t) if wrong else _new(t, ctx)
    follow = bool(ctx.last_answer) and ctx.last_answer != "chat"
    route = question_kind(t, previous_visual=follow)
    if not route and _ASK.search(t) and not is_order(t):
        route = "chat"                             # "停车场在哪里", "今天星期几"
    if route == "chat" and re.search(r"^(?:[请帮给我你麻烦再先]*)看(?!来|不)|第.{1,3}[段页章]|[这那]一?[段页篇]", t):
        route = "visual"                           # "帮我看看哪里错了": looking takes the screen
    m = _LOOK_IN.match(mask(t))
    place = m and (m.group("place") or t)          # "去看看有没有新邮件" names it later
    inside = place and not _SEEN.search(place) and not people_talk(t) and (
        _COMPUTER.search(place) or any(len(n) > 1 and n in place for n in ctx.names + ctx.apps))
    order = bool(inside) or is_order(t) and not (route and (_LOOK.match(t) or _TO_ME.match(t)))
    order = order or any(is_order(c) for c in re.split(r"[,，;；]", mask(t))[1:])     # "看看有没有发票，有的话打开"
    if order:
        if not typed and ending(t) == "open":
            return Decision("unclear", t, t + "……")
        return _give("correct", t) if wrong else _new(t, ctx)
    if typed and not only_asks(text) and not _TO_ME.match(t) and not (route and _LOOK.match(t)) and not _CHAT.match(t):
        return _give("correct", t) if wrong else _new(t, ctx)
    if typed and not route:
        route = question_kind(t, conversational=True) or "chat"
    if route and (typed or not people_talk(t, things=ctx.busy)):
        if route != "chat" or _TO_ME.match(t) or typed or ctx.state == "confirm" and _ABOUT_IT.match(t):
            return Decision("question", t, ABOUT_IT if ctx.state == "confirm" and _ABOUT_IT.match(t) else "", route=route)
        if not ctx.busy and (not ctx.settings.ignore_chatter or follow):
            return Decision("question", t, route=route)
        return Decision("not_for_me", t, "a question to nobody in particular")
    if _TO_ME.match(t):
        return Decision("question", t, route="chat")
    if ctx.state == "paused" and _DETAIL.match(t) and not people_talk(t) and not _WONDER.search(t):
        return _give("correct", t, why="they paused it to say this")
    if dictation(t) and ctx.busy and not people_talk(t):
        return _give("add", t)
    if people_talk(t):
        return Decision("not_for_me", t)
    if (ctx.settled == "answered" and _ASKS_WORDS.search(ctx.question) and min(ctx.since_heard, ctx.asked_s) <= MORE_S
            and len(t) > 3 and not re.match(r"[不别]", t) and not _REMARK.search(t)):
        return _give("add", t, why="more of the answer")       # "明天三点开会" ... "让他带上合同"
    if ending(t) == "open" and len(t) <= 14:
        return Decision("unclear", t, t + "……")
    if not ctx.busy and not ctx.settings.ignore_chatter and (_COMPUTER.search(t) or any(len(n) > 1 and n.casefold() in t.casefold() for n in ctx.names + ctx.apps)):
        return _new(t, ctx, why="about something on the computer")     # "屏幕太亮了", "光标移到末尾"
    if ctx.state == "listening" and not (ctx.answering and not ctx.weighing or ctx.question or ctx.settings.ignore_chatter) and len(t) > 2:
        return Decision("not_for_me", t, route="doubt")        # "投到大屏上", "汤盛出来": no list tells these apart
    return Decision("not_for_me", t)


def on_partial(text: str, stable: bool, ctx: Ctx) -> Decision | None:
    """For a sentence still being spoken: stop or hold, as soon as the words so far are nothing but that
    and the worker says they are `stable` (the voice paused, or two readings in a row agree). Everything
    else waits for the end: "停" may still turn into "停车场在哪里"."""
    if not stable:
        return None
    got = decide(text, ctx)
    if got.kind == "stop" and not ctx.busy and not ctx.answering:
        return None                                # nothing runs, and "算了" may go on: "算了，就用终稿吧"
    return got if got.kind in ("stop", "hold") and (ending(text) == "now" or HALT.match(bare(text))) else None
