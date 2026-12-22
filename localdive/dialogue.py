"""What to make of something that was just said: while the agent is idle, and while it is in the
middle of a task.

People do not talk to a computer in clean, separate commands. They stop it ("停"), ask it to hold
on ("等一下"), change their mind ("算了，打开画图"), correct it ("不对，名字叫发票二"), pile on more
("做完把窗口最大化"), restart a sentence half way ("打开计算器，不对，打开画图"), and around them
other people talk about lunch. Each of those needs a different reaction, and none of them should
need a model to tell apart.

`classify` returns one of:
    stop      drop the task now
    hold      pause where it is; "继续" carries on
    replace   drop the task and do this instead           (payload: the new request)
    correct   stop the commands in flight and take this correction into the same task
    add       one more thing for the same task, after what is in flight
    request   a request of its own
    chatter   not addressed to the computer: ignore
"""
from __future__ import annotations

import re

_TRIM = " \t\r\n,，。.!！?？;；、~～"

STOP = re.compile(r"^(?:快|先)?(?:停|停下|停止|停下来|停停+|停止操作|别动|别动了|别弄了|别点了?|别打了|不要了|不要点|算了|不用了|"
                  r"(?:别|不要|别再|不用)(?:操作|继续|动手|按|点[击开]?|发[送布]?|付款|提交|删除|保存|执行)|"
                  r"取消|住手|够了|stop|cancel|abort|halt|never ?mind|forget it)(?:吧|啊|了)?$", re.I)
HOLD = re.compile(r"^(?:先)?(?:等一下|等下|等一等|等等|等会儿?|等一会儿?|稍等|慢着|慢点|暂停(?:一下)?|先停一下|停一下|hold on|wait|one sec(?:ond)?|pause)(?:吧|啊)?$", re.I)
_LEAD = (r"(?:等一下|等一等|等等|等会儿?|稍等|慢着|停一下|停|先别(?:弄|动|点|做|打)?了?|别弄了|别点了?|算了|不用了|不要了|"
         r"先停|够了|hold on|wait|stop|never ?mind)")
REPLACE = re.compile(rf"^{_LEAD}[\s,，。;；！!]*(?:先|还是|改成|换成|直接)?\s*(.+)$", re.I)
_FIX = r"(?:不对|不是|不是这个|错了|说错了|弄错了|搞错了|点错了|我是说|我的意思是|应该是|no|i mean|actually|sorry)"
CORRECT = re.compile(rf"^{_FIX}[\s,，。;；！!]*(.*)$", re.I)
ADD = re.compile(r"^(?:然后|接着|之后|做完(?:之后|以后|了)?|完成(?:之后|以后|后)|弄完(?:之后|以后)?|好了之后|顺便|还有|另外|对了|"
                 r"and then|then|also|after that)[\s,，]*(.+)$", re.I)
_REPAIR = re.compile(r"[,，。;；！!\s]+(?:哦)?(?:不对|不是|错了|说错了|我是说|我的意思是|算了|no wait|i mean|actually)[\s,，。;；！!]*", re.I)

# words that mark a sentence as a request to operate the computer, or a question about what is on it
_CUE = re.compile(
    r"打开|启动|运行|关闭|关掉|关了|退出|切到|切换|切回|点击|点一下|点开|单击|双击|右键|按一?下|按下|输入|键入|打字|写上|写下|写一|"
    r"搜索|搜一下|搜一搜|查一下|查查|滚动|往下|往上|向下|向上|翻页|下一页|上一页|保存|另存|复制|拷贝|粘贴|剪切|撤销|全选|"
    r"删除|删掉|新建|创建|重命名|改名|最大化|最小化|全屏|靠左|靠右|还原|截图|截屏|播放|暂停|音量|静音|放大|缩小|刷新|返回|后退|前进|"
    r"下载|上传|发送|发给|回复|转发|帮我|请你?|麻烦|^把.{3,}|"
    r"再?加一?[行列个条页段张]|再写|添加|插入|加上|补上|填上|去掉|删去|加粗|斜体|下划线|居中|对齐|合并|拆分|排序|筛选|求和|"
    r"(?:改|换|设|调|变|标|涂)(?:成|为|到)|"
    r"把.{1,30}?(?:改|换|调|移|拖|放|设|填|选|勾|关|开|删|发|存|复制|打开|加|去掉|合并|排|整理|翻译|压缩|解压|导出|打印|标|裁|转|对齐|居中|隐藏|显示|取消|清空|替换|插入)|"
    r"算一?下|计算|等于多少|告诉我|看看|看一下|找一下|找到|在哪|是什么|是多少|有多少|有几个|几点|几号|星期几|怎么(?:打开|关|设置|调)|"
    r"\b(?:open|close|click|tap|type|write|search|scroll|press|go to|switch|save|copy|paste|delete|create|rename|show|find|"
    r"where|what|how many|maximi[sz]e|minimi[sz]e|play|pause|mute|calculate)\b", re.I)
# sounds people make that are never a request
_FILLER = re.compile(r"^(?:嗯+|啊+|哦+|噢+|呃+|额+|唉+|哎+|哈+|呵+|嘿+|好+的?|好吧|好嘞|行+|行吧|对+|对对对|是+的?|是吧|是啊|没错|可以|"
                     r"知道了|明白了?|谢谢|谢了|不客气|拜拜|再见|ok|okay|yeah|yes|yep|no|uh+|um+|hmm+|thanks?|thank you|bye)+$", re.I)


# a question, and words that point at what is on the screen: together they make a question for us
_ASK = re.compile(r"什么|哪|谁|几|多少|怎么|怎样|为什么|为啥|是否|是不是|有没有|吗|呢|[?？]|\b(?:what|which|who|when|where|why|how)\b", re.I)
_HERE = re.compile(r"这|那(?:个|篇|页|张|段)|页面|网页|网站|屏幕|窗口|文件|文档|表格|图片|视频|上面|里面|显示|标题|网址|链接|按钮|"
                   r"选中|当前|刚才|电脑|系统|磁盘|硬盘|[A-Za-z]\s*盘|\b(?:this|that|page|screen|window|file|here)\b", re.I)



# "that was meant for you": run the sentence that was just ignored as small talk
DO_IT = re.compile(r"^(?:照做|就是这句|就这句|执行|执行刚才那句|刚才那句照做|是对你说的|对你说的|就是对你说的|是指令|"
                   r"我是在跟你说|我在跟你说话?|do it|that was for you|i meant you)$", re.I)

# A speech recogniser cuts wherever the speaker pauses, and people pause in the middle of a sentence,
# above all while listing things: "新建八个文件夹 / 分别叫苹果、香蕉 / 橙子 / 西瓜". The pieces belong together.
_CONT_HEAD = re.compile(r"^(?:分别|依次|各自|名字|名称|叫做?|命名|其中|还有|以及|和|跟|并且|而且|另外|还要|外加|再加|"
                        r"第[一二三四五六七八九十\d]+个?)")
_OPEN_LIST = re.compile(r"(?:(?:分别|依次|各自)(?:叫做?|是|为|命名为)|叫做?|名为|命名为|包括)\s*[^。！？!?]*[、,，][^。！？!?]*$"
                        r"|(?:分别|依次|各自)(?:叫做?|是|为|命名为)\s*[^。！？!?、,，]+$")
_ANNOUNCE = re.compile(r"(?:新建|创建|建立|建|添加|加上?|打开|写|列出?|做)[^，,。]*?[\d一二两三四五六七八九十]+个[^，,。]{1,8}$"
                       r"|(?:分别|依次|如下|以下)$|[:：]$")
# "停" is one syllable, and one syllable is easily heard as another
STOP_SOUNDALIKE = re.compile(r"^(?:听|挺|亭|庭|廷|停吧?|定|顶)$")


def _bare(s: str) -> str:
    return re.sub(r"[。.!！?？]+$", "", s.strip(_TRIM)).strip(_TRIM)


def listy(s: str) -> bool:
    """A short piece with no verb of its own: names, items of a list."""
    n = _bare(s)
    return bool(n) and len(n) <= 16 and not _CUE.search(n) and not _ASK.search(n) and not _FILLER.match(n)


def announces_more(text: str) -> bool:
    """"新建8个文件夹" promises names that have not been said yet."""
    return bool(_ANNOUNCE.search(_bare(text)))


def continues(prev: str, new: str) -> bool:
    """Is `new` the rest of the sentence that `prev` began?"""
    p, n = _bare(prev), _bare(new)
    if not p or not n or STOP.match(n) or HOLD.match(n) or CORRECT.match(n) or REPLACE.match(n) or ADD.match(n):
        return False
    if _CONT_HEAD.match(n):
        return True
    return bool((announces_more(p) or _OPEN_LIST.search(p)) and listy(n))


def join(prev: str, new: str) -> str:
    p, n = _bare(prev), _bare(new)
    n = re.sub(r"\s*[,，]\s*", "、", n) if listy(n) else n
    return p + ("、" if _OPEN_LIST.search(p) and listy(n) and not _CONT_HEAD.match(n) else "，") + n


def repair(text: str) -> str:
    """A sentence restarted half way: keep what was said after the last "no, I mean". Returns ""
    when the restart cancels everything ("打开计算器，算了")."""
    parts = _REPAIR.split(text.strip(_TRIM))
    if len(parts) < 2:
        return text
    tail = parts[-1].strip(_TRIM)
    # "不对，说错了，是把……": the markers can come in a row, and the new start often opens with 是
    tail = re.sub(r"^(?:(?:不对|不是|错了|说错了|弄错了|我是说|我的意思是|应该是|应该|是)[\s,，。]*)+(?=\S)", "", tail).strip(_TRIM)
    if not tail:
        return ""
    if looks_like_request(tail):
        return tail
    # Only the thing was said again, not the verb: "再写一行 A，不对，是 B" means "再写一行 B".
    head = next((p.strip(_TRIM) for p in reversed(parts[:-1]) if p.strip(_TRIM)), "")
    m = re.match(r"^(.*(?:打开|启动|切到|切换到|搜索|搜一下|输入|写上|写一[行句段条]|写|叫|改成|改为|换成|设成|设为|调到|填上?|保存为|另存为)\s*)(\S.*)$", head)
    if m:
        return m.group(1) + tail
    if " " in head:
        return head.rsplit(" ", 1)[0] + " " + tail
    return text                                    # no telling which part was meant: let the model read all of it


def looks_like_request(text: str) -> bool:
    t = text.strip(_TRIM)
    if not t or _FILLER.match(t):
        return False
    if _CUE.search(t) or re.search(r"[A-Za-z]:\\|https?://|www\.|\.(?:com|cn|org|net)\b", t):
        return True
    return bool(_ASK.search(text) and _HERE.search(t))


def classify(text: str, busy: bool, recent: bool = False) -> tuple[str, str]:
    """(kind, payload). `busy`: a task is running or paused. `recent`: one finished moments ago, so
    a correction or an "and also" still refers to it."""
    t = text.strip(_TRIM)
    if not t:
        return "chatter", ""
    if STOP.match(t) or (busy and STOP_SOUNDALIKE.match(t)):
        return ("stop", "") if busy else ("chatter", "")
    if HOLD.match(t):
        return ("hold", "") if busy else ("chatter", "")
    if busy or recent:
        if re.match(r"^(?:先)?(?:别|不要)(?:点|按|操作|发|提交|保存|删|支付|付款)",t):
            # Keep the negative constraint intact. For example, never turn
            # "别点保存，点取消" into a new request that starts with "保存".
            return "correct",t
        m = CORRECT.match(t)
        if m:
            return ("correct", t) if m.group(1).strip(_TRIM) else (("stop", "") if busy else ("chatter", ""))
    if busy:
        m = REPLACE.match(t)
        if m and m.group(1).strip(_TRIM):
            rest = m.group(1).strip(_TRIM)
            return ("replace", rest) if looks_like_request(rest) else ("hold", "")
    m = ADD.match(t)
    if m and (busy or recent):
        return "add", m.group(1).strip(_TRIM)
    fixed = repair(t)
    if fixed != t:
        if not fixed:
            return ("stop", "") if busy else ("chatter", "")
        t = fixed
    if not looks_like_request(t):
        return "chatter", t
    return ("add", t) if busy else ("request", t)
