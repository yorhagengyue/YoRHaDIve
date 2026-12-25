"""What spoken words are, taken one sentence at a time: a stop word, an unfinished sentence, dictated
text, an order to the computer, or people talking to each other.

Only `re` and `difflib` are used. The speech worker runs in another interpreter and shares `ending`
(how long to wait after these words) and `fix_names` with the app. What to do about a sentence, given
what is going on, is decided in routing.py.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

_TRIM = " \t\r\n,，。.!！?？;；、~～…"
_SEP = r"[\s,，。;；！!、]"


def bare(s: str) -> str:
    return s.strip(_TRIM)


# ------------------------------------------------------------------ words that act at once
_TAIL = r"(?:吧|啊|呀|哈|哦|啦|了|呗| please)*"
_STOP1 = (r"(?:停(?:下来?|止|手)?|停止操作|(?:先?别|先?不要|不用)(?:你|再)*(?:动|弄|搞|管|点|打字?|写|操作|继续|动手|按|点击|点开|发送?|发布|付款|提交|删除?|保存|执行)|"
          r"先?不(?:弄|做|搞|写|点|发)了|我自己(?:来|弄|做|搞)|到此为止|打住|不要|不用|算|取消|住手|够|enough|stop(?: it)?|cancel(?: (?:it|that))?|abort|halt|never ?mind|forget it)")
_LEADIN = r"(?:(?:哎呀?|唉|嗯+|啊|呃|额|喂|快|赶紧|赶快|先|你|行了|好了|可以了?|那|please|no|不)[\s,，]*)*"
STOP = re.compile(rf"^{_LEADIN}(?:快?{_STOP1}{_TAIL}(?:点错了|错了)?{_SEP}*)+$", re.I)
# these are only a stop with a 了 or 吧 behind them ("算了", "够了"); alone they are half a word
_STOP_HALF = re.compile(rf"^{_LEADIN}(?:不要|不用|算|够)$")
# "停停停，删错了": a stop with its reason in the same breath. Only words that nobody says about anything else.
HALT = re.compile(rf"^{_LEADIN}(?:快?(?:停+(?:下来?|止|手)?|停止操作|住手|打住|(?:先?别|不要)(?:再)?[动弄搞]|stop(?: it)?|halt|abort){_TAIL}{_SEP}*)+"
                  r"(?:(?<=[,，。;；！!、])|(?<=[,，。;；！!、]\s)|(?<=停\s)|(?<=停停))(?P<rest>[^\s,，。;；！!、停].*)$", re.I)
_HOLD1 = (r"(?:等一?下下?|等一等|等等我?|等我一?下|再等等|再等一下|等会儿?|等一会儿?|稍等(?:一下|片刻)?|慢着|慢点|暂停(?:一下)?|停一下|停一停|停一?会儿?|缓一下|让我(?:想|看)(?:想|看|一下)|先别急|别急|先别动|别{2,}|"
          r"hold (?:on|it)|wait|hang on|one sec(?:ond)?|just a (?:sec(?:ond)?|minute)|pause)(?: (?:a )?(?:sec(?:ond)?|minute|moment))?")
HOLD = re.compile(rf"^{_LEADIN}(?:{_HOLD1}{_TAIL}{_SEP}*)+$", re.I)
# "等一下，我接个电话": the reason somebody gives for asking to wait is not a request
_HOLD_WHY = re.compile(rf"^{_LEADIN}(?:(?:等一?下|等等|稍等|停一下|hold on|wait){_TAIL}{_SEP}*|(?:{_HOLD1}|停|停下|别动|算了|{_STOP1}了|先?不(?:弄|做|搞|写|点|发)了){_TAIL}{_SEP}+|"
                       r"等我(?=看|说|弄|想|写|找|确认|接|回))(?P<why>(?!.*(?:随便|受够))(?!(?!我(?:先|去|要|得)*[跟和给找回]).*[他她]).+)$", re.I)
# its own ears, and not the loudspeakers: "静音" said to somebody who listens. (What makes a noise is named: "电脑静音", "mute the video".)
_EARS = r"(?:你的?|自己的?|那个)*(?:麦克风|话筒|麦|耳朵|语音|录音|mic(?:rophone)?)"
MUTE = re.compile(rf"^{_LEADIN}(?:(?:你|自己|先|给我|把)*(?:静音|闭麦|禁麦|闭嘴|安静|休眠|睡(?:觉|吧)|[缪谬妙]特|mute)(?:一下|一会儿?|模式|点儿?|掉)?|(?:把|将)?{_EARS}(?:给我|先)*(?:静音|关掉?|关上|关闭|闭上|停掉?)|(?:静音|关掉?|关上|关闭|闭上){_EARS}|"
                  r"(?:你|先|从现在)*(?:别|不要|不用|不许|停止|停下来?别?)(?:再|继续|一直|偷)*(?:听|收听|监听|聆听)(?:我们?)?(?:说话?|讲话?|的?声音|这边)?|"
                  rf"(?:please\s+)?(?:mute|be quiet|shut up|go to sleep|(?:stop|quit) listening|(?:do not|don'?t) listen|(?:mute|turn off)(?: (?:yourself|the|your|my|mic(?:rophone)?))+)(?: (?:to me|please|now))*){_TAIL}$", re.I)
UNMUTE = re.compile(rf"^{_LEADIN}(?:(?:取消|解除|关掉?|关闭|不要|别)静音了?|(?:开|打开)(?:一下)?{_EARS}|(?:把|将)?{_EARS}打?开|(?:继续|接着|重新|可以|开始)听(?:我(?:说话?)?)?|醒醒?来?|(?:please\s+)?(?:un-?mute|start listening|wake up|listen(?: to me)?)(?: yourself)?){_TAIL}$", re.I)
RESUME = re.compile(
    r"^(?:(?:好了?的?|行了?|可以了?|嗯+|没事|ok|okay|没问题|我?(?:看|弄|说|接|搞)?(?:完|好)了|那|那就|现在|你|请|都)[\s,，]*)*"
    r"(?:可以)?(?:(?:从[^，,]{1,8})?继续(?:做|弄|操作|执行|干|走|来)?|接着(?:来|做|弄|干|刚才的)|(?:弄|做|开始|你来)(?=吧|$)|来(?=吧)|go ahead|恢复(?:执行)?|别停|往下做|resume|continue|go on|keep going|carry on)(?:啊|吧|了|呀|哈|就行)*(?:继续(?:弄|做)?)?$", re.I)

# sounds and words that only say "I am here", never a request
_NOD1 = (r"(?:嗯+|啊+|哦+|噢+|呃+|额+|唉+|哎+呀?|哈+|呵+|嘿+|哇+|咦|呀|好+的?|好[吧嘞呀啊滴]|行+[吧啊]?|对+[的啊呀]?|是+[的啊吧]?|没错|可以[的啊]?|知道了?|明白了?|懂了?|"
         r"收到|了解|谢谢[你您啊]?|谢了|多谢|不客气|拜拜|再见|没事[的儿]?|没关系|没问题|不错|挺好的?|真好|太好了|厉害|牛|辛苦[了啦]?|原来如此|(?:原来)?是?这样(?:子)?|搞定|"
         r"ok|okay|yeah|yes|yep|no problem|no|uh+|um+|hmm+|mhm|thanks?|thank you|bye|great|nice|cool|sure)")
NOD = re.compile(rf"^(?:我|你|都|那|好|真|就)?(?:{_NOD1}(?:了|啊|呀|哈|啦|吧|的|你)*{_SEP}*(?:我|那|就)?)+$", re.I)
_LEAD_FILL = re.compile(r"^(?:(?:嗯+|呃+|额+)[\s,，。、]*(?=.)|(?:啊|哎|um+|uh+|ok|okay)[\s,，。、]+|"
                        r"(?:那个|这个|就是说?|然后呢|好了?|好的|行|来|对了)(?:\s*[,，。、]\s*|(?=(?:那个|就是)?(?:帮我|请|打开|把|给我)))|[哎欸诶](?=帮我|给我|把|请))+", re.I)
_HANGING = re.compile(r"[\s,，、]*(?:呃+|额+|嗯+|(?<![的边面头色])那个|就是说?|然后|um+|uh+)$", re.I)
_SOUNDS = re.compile(r"[\s,，、]*(?:呃+|额+|嗯+|就是说?|um+|uh+)$", re.I)

# "呃，停，我说的是把你自己静音，就是不要听我说话": said once more in more words, because "静音" was taken for the loudspeakers
_I_MEAN = re.compile(r"^(?:(?:不是|不对|对|ok(?:ay)?|呃+|嗯+|啊|那个|我(?:说的|指的|的?意思)是|我是(?:说|让|叫)|就是(?:说)?|是(?:说|让|叫)|意思(?:就)?是|i mean(?:t)?|no)[\s,，]*)+", re.I)


def to_its_ears(text: str) -> bool:
    """Is all of this about not being heard any longer?"""
    if MUTE.match(bare(text)):
        return True
    found = False
    for part in filter(None, map(bare, re.split(r"[，,。；;！!]+", text))):
        rest = bare(_I_MEAN.sub("", part))
        if rest and MUTE.match(rest):
            found = True
        elif rest and not STOP.match(rest) and not NOD.match(rest):
            return False
    return found


def unfill(s: str) -> str:
    """Without the sounds somebody makes before they start: "呃，那个，帮我打开微信"."""
    t = bare(s)
    m = _LEAD_FILL.match(t)
    return bare(t[m.end():]) or t if m else t


def _unhang(s: str) -> str:
    """Without the sound somebody makes while they look for the next word: "打开那个，呃"."""
    while (cut := _SOUNDS.sub("", s)) != s and cut:
        s = cut
    return s


# ------------------------------------------------------------------ words meant for the page, not for us
_WHO = r"[^，,。:：\s]{0,10}?"
_DICTATE = re.compile(
    r"(?:写[上下着道]|输入|键入|打上|打字(?!了)|记下来?|记一下|备注(?:写|是|[:：])|"
    r"(?:内容|正文|标题|主题|文案|留言|名字|message)\s*(?:就)?(?:写成?|是|为|[:：])|"
    r"(?<![大小填手书缩抄])写(?!完|好|错|得|作|手|字|个|信|封|一?[两二三四五六七八九十\d]*[个封篇份段行句条首张下些])|"
    rf"(?:告诉|通知|提醒)(?={_WHO}(?:[^，,。:：\s]))|回复(?:他们?|她们?|对方|邮件|消息)?\s*(?:说|[:：])|"
    rf"(?:给|跟|向|对){_WHO}(?:发(?:了?一?[条个封])?(?:短信|消息|微信|邮件|信息)?\s*[,，]?\s*说|说|回复?说|写|留言)|"
    r"(?:邮件|消息|微信|短信|信息|信|发给)[^，,。]{0,12}?[\s,，]*(?:就)?说(?!明|法)|"
    r"\b(?:type|dictate|saying)\b)\s*[:：,，]?\s*", re.I)
_QUOTED = re.compile(r"“[^”]*”?|「[^」]*」?|『[^』]*』?|\"[^\"]*\"?|《[^》]*》?")
_MASK = "\ufffc"


def dictation(text: str) -> int | None:
    """Where the words to be written down begin, or None. "打开记事本写上今天很好" -> 7."""
    m = _DICTATE.search(text)
    return m.end() if m else None


def mixed(words: str) -> bool:
    """Are there English words among Chinese? The recogniser gets one in five of those wrong, and only who reads the sentence can
    put them right."""
    return bool(re.search(r"[A-Za-z]{2}", words) and re.search(r"[\u4e00-\u9fff]", words))


def mask(text: str) -> str:
    """The same sentence with everything that is content blanked out, letter for letter. Whatever looks
    for commands, corrections or stop words looks here, so "写上算了不要了" holds none."""
    text = _QUOTED.sub(lambda m: m.group(0)[0] + _MASK * (len(m.group(0)) - 1), text)
    at = dictation(text)
    return text if at is None else text[:at] + _MASK * (len(text) - at)


# ------------------------------------------------------------------ orders, questions, people
_NOT = r"(?![的了过着得])"
_V = (r"(?:打开|关机|锁屏|睡眠|重启|重新|重[来试做连]|再[来试做]一?[遍次]|跳过|开一下|开个|开启|启动|启用|禁用|停用|运行|关闭|关掉|关了|关上|退出|切[到回换]|换[到成个一]|用(?=第|这个|那个|另|(?![你我他她])[^，,]{1,6}[色边面]的)|都选|点击|点一?下|点开|点(?![心头菜餐名评半子])|单击|双击|右键|右击|"
      r"按一?下|按住|按(?=回车|空格|[a-z])|输入|键入|打[字上]|写(?!作业)|搜|查(?!岗)|找(?!我|你|死)|滚动?|翻(?!车|脸)|下滑|上滑|[往向][上下左右]|[上下]一[步页个张首条行]|保存|另存|存[到成为]|"
      r"复制|拷贝|粘贴|剪切|撤销|重做|全选|选[中择]?(?![项手举])|勾|取消(?=勾|选|订|关|静|全|最|这|那|置)|删|新[建增]|创建|建[一个立两三]|重命名|改名|改(?!天|日|革|变主意)|设[成为置]|设个|定位|定个|"
      r"调(?=[大小高低亮暗到成整]|一下)|最[大小]化|全屏|靠[左右]|还原|截|录屏|播放|暂停|停止(?=[^，,]{2})|静音|放大|缩小|刷新|返回|后退|前进|回到|下载|上传|"
      r"发(?=送|布|给|到|出|[一个条消邮微])|回复|转发|分享|添加|加(?!班|油|入)|插入|补|填|去掉|去(?=\s*[a-z]\s*盘|.{0,8}(?:找|搜|查|下载|打开))|居中|对齐|合并|拆分|排序|筛选|求和|算(?![了是你啦命])|计算(?![器机])|统计|"
      r"翻译|整理|导[出入]|打印(?!机)|压缩|解压|移[到动]|挪|拖|放(?=[到在大点首个一歌音视])|听(?=歌|音乐|首|点)|贴|安装|卸载|更新|连接|断开|登录|提醒|记(?![得者忆住])|告诉|通知|问一下|问问|谷歌一下|百度一下|等(?=它|加载|页面|网页|下载|安装)|回(?=[^，,]{1,6}(?:一句|消息|邮件))|大声|小声|声音|音量|亮度|订(?!单)|预[订约]|安排|帮忙|"
      r"open|close|click|tap|type|write|search|scroll|press|go to|switch|save|copy|paste|delete|create|rename|show me|find|launch|turn (?:on|off|up|down)|"
      r"(?:check|reply|send|book|schedule|remind|share|add)(?= )|play|mute|maximi[sz]e|minimi[sz]e|commit|make it)")
_ASKING = r"(?:请|麻烦[你您]?|劳驾|帮我|帮忙|给我|替我|你(?=帮|把|给|去|再|先|直接|能|可以|打开|点)|能不能|可不可以|能|可以|再|先|就|直接|现在|顺便|还是|我要|我想要?|记得|别忘了|(?:如果|要是)?(?:没?有|可以|找到)的话|please|can you|could you)"
_PLACE = r"(?:(?:在|去|到|用|从)[^，,。]{1,16}?|(?:微信|QQ|邮件|钉钉|飞书|telegram|whatsapp)\s*(?=发|回|告诉))"
_FOR_ME = re.compile(r"^(?:麻烦[你您]?|请|你|能不能|可以)*(?:帮我|替我|帮忙)|^[^，,。我你他她]{1,8}提醒", re.I)
_DO = re.compile(rf"^(?:{_ASKING}\s*)*(?:{_V}{_NOT}|{_PLACE}{_V}{_NOT})", re.I)
_BA = re.compile(rf"^(?:{_ASKING}\s*)*(?:把|将)\s*(.+)$", re.I)
# what 把… can end in; "把桌面上的截图" ends in none of these and is half a sentence
_BA_V = re.compile(r"暂停|播放|启动|点赞|收藏|点一?下|点开|滚|翻(?![车脸])|改|换|调|移|拖|放|设|填|选|勾|关|开|删|发|存|复制|加|去掉|合并|排|整理|压缩|导|打印|标(?!题|签)|裁|转|对齐|居中|隐藏|显示|取消|清空|替换|插|做|弄|写|拿|搬|最[大小]化|求和|"
                   r"重命名|撤|退|还原|记(?![得者录])|拼|挪|丢|扔|粘|拉|推|传|涂|拆|叠|[\u4e00-\u9fff](?:成|掉|一下|出来|起来|进去)|缩|(?<!的)截(?!止)|贴|剪|切|连|断|装|卸|上传|下载|分享|总结|概括|分析|读|念|解释|比较|描述|讲|回复|置顶|锁|静音|归|统计|算|圈")
_GIVE = re.compile(rf"^(?:{_ASKING}\s*)*(?:给|跟)[^，,。\s]{{1,10}}?(?:发|说|写|打|回)", re.I)
# "文件名后面加上日期": the thing first, then what is to happen to it
_TOPIC = re.compile(r"^(?:这|那|第.{1,3}|里面|后面|前面)?[^，,。]{0,6}?(?:文件名?|标题|字[体号]|颜色|背景|表[格头]|[行列页段]|窗口|图片?|格式|名字|内容|附件|抄送|收件人|主题|时间|日期|备注|签名|单位)"
                    r"[^，,。]{0,8}?(?:改[成为]|加上?|换成|删[掉除]|去掉|删了?$|设[成为]|用|写(?!得)|(?<!没)填(?![的了])|居中|加粗|放到|调到|移到|要(?=[\d一二两三四五六七八九十大小用加居]))"
                    r"|^[^，,。]{0,8}?(?:文件名?|标题|背景|表[格头]|[行列页段]|图片?|格式|名字|内容|附件|抄送|收件人|主题|日期|备注|签名)"      # and only that: 那个单位的合同不要了 is about paper
                    r"(?:里面?的?[^，,。]{0,4}?|的?(?:内容|数据|东西|字)?)[都也就全]{0,2}不要了?$", re.I)
# things found only on a computer. A sentence about one, with nobody else in it, is meant for the computer
_COMPUTER = re.compile(r"光标|鼠标|键盘|屏幕|桌面|窗口|浏览器|网页|标签页|文件|文档|压缩包|表格?(?!示|现|达|面|情|哥|弟|姐|妹)|单元格|pdf|word|excel|ppt|wi-?fi|蓝牙|音量|亮度|声音|程序|软件|终端|terminal|git|npm|代码|邮件|电脑|"
                       r"系统|设置|命令行|控制台|管理器|主题|字[体号]|^字|图片|截图|链接|网址|快捷方式|回收站|第.{1,3}[行列页段]", re.I)
_LINK = re.compile(r"[a-z]:\\|https?://|www\.|[\w-]\.(?:com|cn|org|net|io|dev)\b", re.I)
# "Word 也保存一下": one more thing gets the same
_ALSO = re.compile(rf"^[^，,。]{{1,10}}?(?:也|都)(?:帮我|给我)?{_V}(?!了)", re.I)
_MINOR = re.compile(r"^(?:再|往|声音|字)?[^，,。]{0,3}?(?:大声|小声|大|小|快|慢|亮|暗|高|低|粗|细)(?:一?点儿?|一些)$")

# somebody talking to or about another person, on the phone, on television
_PEOPLE = re.compile(
    r"^(?:[他她它]们?|咱们?|我们|你们|大家|人家|别人|老板|经理|老师|同事|客户|妈|爸|老[婆公]|宝贝|亲爱的|喂|哥|姐|[小老阿][\u4e00-\u9fff][,，]|[\u4e00-\u9fff]{1,2}(?:哥|姐|总|老师|经理|师傅)[,，])|"
    r"你等.{0,2}我|[定约找]个时间|你(?:看到|看见|见到?|拿了?)我(?!.*(?:文件|截图|屏幕))|你(?:昨[天晚]|前天|上[次周]|今[天晚]|明天|下午|中午|晚上|早上|周末|吃|喝|睡|妈|爸|家|那[份个边]|的(?!设置|屏幕|界面)|怎么[还不]|什么时候|有空|下班|回来|几点|也|不对|自己|我)|"
    r"^(?:昨[天晚]|前天|上周|去年)|^我(?!要|想|刚|选|点|用|现在|在[干做看]|的(?:电脑|屏幕|文件)|说的|是说|指的|意思)|"
    r"^(?![请麻帮给替你让跟告提叫等])[^，,。]{1,6}(?<![帮给替])我(?:已经|刚|放|发|存|写|做|弄|看|拿|改|删)|^(?![请麻帮给替你再先就能可直现顺还我记别快那嗯也最然接下怎如])[\u4e00-\u9fff]{1,3}把|记得(?:带|来|吃|去|早)|"
    r"[^发给](?:他|她)(?:昨|也|不|是|说|就|还|都|又|没|要|把|明明)|发我(?!的)|跟[他她]说|"
    r"一起(?:去|吃|过|走|回)|挂了啊|信号不好|请问(?:是|你)|各位|欢迎收[看听]|感谢.{0,6}[观收][看听]|请看|本期|下期|为您|播报|baby|let's|did you", re.I)
# a dish is no file, and the recipe for it is one: 菜谱, 租车合同, 灯具报价单, 孩子的照片
_PAPER = r"(?!次|[^，,。]{0,4}?(?:单(?!车)|表|[图谱票]|合同|照片?|相册|文件|文档|报告|记录|计划|方案|海报|视频|录音|笔记|说明|协议|简历|清单|资料|攻略|\.[a-z]{2,4}\b))"
_PHYSICAL = re.compile(r"[开关]门|门(?=[关开打]|口|外)|开窗|关窗|杯水|[倒喝打]水|楼[上下]|搬|拿(?:上|过|下|一下|给)|(?<![制存载记录截抄调拷导打写画])[上过下]来[呗吧]?$|"
                       r"(?:扇[窗门]|窗户|灯|空调|咖啡|奶茶|外卖|快递|[水茶酒]杯|杯子|椅子?|桌子|沙发|钥匙|雨?伞|行李|垃圾|菜|电梯|冰箱|(?<!购物)车|孩子|本子|太阳|月光|地铁|[吃做]饭)" + _PAPER)
# what is only ever done to things on a computer, whatever they are called
_ONLY_HERE = re.compile(r"重命名|改名|另存|保存|存[成为]|复制|拷贝|粘贴|剪切|[双单点]击|右键|新建|创建|截[个张图屏]|删|压缩|解压|下载|上传|加粗|居中|选中|勾选|最[大小]化|导[出入]|\b(?:rename|save|copy|paste|delete)\b", re.I)
_ERRAND = re.compile(r"提醒|闹钟|记[一下]|搜|查|订|预[订约]|日程|告诉|通知|发|说")     # these are about the world outside, and are for us
_OVER = re.compile(r"(?:失败|成功|完成?|好|错)了?$"                      # "发送失败了" reports, it does not order
                   r"|^[^，,]{0,6}?(?:给谁|哪[个些里儿条]|什么)(?:啊|呢|呀)?$")      # "删哪个", "发给谁" ask
# "数学改成12吧", "赵磊的进度设为80%": a thing and the value it is to get. Not "会议改成3点", not "改成12了"
_SETS = re.compile(r"^(?:[呃嗯额那这就是个说]+)?[^，,。？?\d]{1,12}?(?:改[成为]|设[成为]|换成|调[成到]|填)(?!了)\s*(?P<to>[^，,。？?]{1,16}?)(?:吧|啊)?$")
_ASK = re.compile(r"什么|哪|谁|几|多少|怎么|怎样|为什么|为啥|是否|是不是|有没有|要不要|吗|呢$|了没有?$|[?？]|\b(?:what|which|who|when|where|why|how)\b", re.I)


# What something is to be called may be any word: 改名叫菜谱, 标题改成咖啡. Not 叫外卖, 叫车
_CALLED = re.compile(r"(?:(?:应该|分别|名字|标题|名[，,\s]+|[要就都改名件夹表页])叫(?:做|作)?|命名[为成]|(?:文件名|名字|标题)[是为]|改[成为])(?!(?:个|一|两)?(?:外卖|车|快递|[杯份辆]))[^，,。]{1,12}")
# So may what is to be written somewhere: 再加一行，菜谱，张敏，10. (加两行李 is no line)
_LINES = r"[一二两三四五六七八九十几\d]个?空?(?:行(?!李|人)|列(?!车)|段(?!时|路)|格|页(?!纸))"
_WRITTEN = re.compile(rf"(?:加|添|插入?|补|来|写|填|输入?|打|敲|贴)上?[^，,。]{{0,3}}?(?:{_LINES}|[一二两三几\d](?:句|条(?=[，,：:])))"
                      r"|(?i:(?<![a-z\d])[a-z]{1,2}\d{1,3})(?:单元格|格)?(?:里面?)?(?:填|写|输入?|改[成为]|放)"
                      rf"|(?:还|再)有{_LINES}(?=[，,：:])|(?:输入|写[上下成入]|填[上成入写]|写(?=[，,：:]))")
# Lines, columns and pages are there in documents only: 末尾补一行合计, 再来一行，合同，30, 最下面加个合计
_ROWS = re.compile(rf"^(?!每|天天|要是|如果|他|她)(?:{_ASKING}\s*)*(?:[^，,。]{{0,8}}?(?:加|添|插入?|补|写|空出?|删[掉除]?|去掉){_LINES}|(?:再来|还有|再有){_LINES}[，,：:]"
                   r"|(?i:[在把往]?[a-z]{1,2}\d{1,3})(?:单元格|格)?(?:里面?)?(?:填|写|输入?|改[成为])(?!了)"
                   r"|(?:在)?(?:最[上下左右后前][面边]|末尾|结尾|开头)(?:再)?(?:加|添|插入?|补|写)(?:[个上]|一个))")
# "给它改个名，叫图纸"
_NAMING = re.compile(rf"^(?:{_ASKING}\s*)*给(?![我你他她])(?:[^，,。]{{1,14}}?(?:[改换]个?|重新?命)|(?P<what>[^，,。]{{1,14}}?)[起取]个?)名")
_IN_ROW = re.compile(r"第.{1,3}[行列页段]|单元格")                       # 把第二行的外卖改成午饭
_THAT_LINE = re.compile(r"^[^，,。]{0,3}?[那这]一?[行列格段页]")        # 把菜谱那行删掉


# The thing first, then what is to happen to it: 日期那列统一成年月日, 计算器调出来. Half of all orders are said this way, and so is
# much of what people say to each other (衣服收一下, 菜端出来), so the deed has to be one that is done on computers only, or the thing
# one that is found there.
_DEED = (r"(?:重命名|改名|另存|保存|存[成为到]|复制到|拷[贝到]|粘[贴到]|双击|右键|新建|截[图屏个张]|压缩|解压|下载|上传|加粗|居中|左对齐|右对齐|选中|勾选|[最]?[大小]化|导[出入成]|"
         r"标[个成]?[红黄绿蓝橙]|冻结|对调|倒序|升序|降序|筛选|排序|放映|快[进退]|同步|全屏|静音|循环|加密|缩放|卸载|打包|投[屏到]|置顶|调[出到成]|拼成|抄到|统一[成为用改]|"
         r"(?:弄|改|换|设|变)[成为](?:横向|竖向|[^，,。]{0,4}[号磅列行页栏色])|压[到成]一|"
         r"(?<![a-z])(?:rename|merge|copy|paste|save|commit|push|format|export|import|delete|zoom|mute)(?![a-z]))")
_FIRST = re.compile(rf"^(?:{_ASKING}\s*)*(?!.*(?:昨天|前天|上次|刚才|刚刚|已经|正在|要不要|怎么|什么|为什么|谁|哪|的时候))(?P<what>[^，,。]{{1,16}}?)"
                    rf"(?:全部?|都|统一|整[个体]|重新|再|往\S|给我|帮我|自动)?{_DEED}(?!了(?!吧|$)|[过着得]|的(?:时候|人|那)|失败|成功|完)", re.I)


def _thing_first(t: str) -> bool:
    return bool(_FIRST.match(t)) and not t.endswith(("了", "的人", "过", "呢"))


def clauses(text: str) -> list[str]:
    """The parts of a sentence. Whoever types leaves a space where others put a comma."""
    return [c for c in (bare(c) for c in re.split(r"[,，;；。!！?？]|(?<=[\u4e00-\u9fff\ufffc])\s+(?=[\u4e00-\u9fff])", mask(text))) if c]


# A question about how, what, which: an answer is wanted, also where there is a deed in it (怎么冻结表头). 能不能, 可以…吗 with a deed is an order.
_WHICH = re.compile(r"怎么(?!又)|怎样|如何|什么(?!都)|为啥|为何|干嘛|哪|谁|多少|多[久长远大高重快](?=[啊呀呢吗了]?$)|几(?=[个条种件行次页款级点天岁月号块分张年]|$)|是不是|是否|是什么|会不会|对不对|行不行|好不好|"
                    r"区别|意思|\b(?:what|why|how|who|when|which|where)\b", re.I)
_WHETHER = re.compile(r"吗|[呢么不没]$|有没有|了没有|\?|？|\b(?:is|are|does|do)\b", re.I)
_CAN = re.compile(r"能不能|可不可以|能否|可否|能|可以|麻烦|\b(?:can|could)\b", re.I)
_ANY_DEED = re.compile(rf"{_V}|{_DEED}|{_BA_V.pattern}", re.I)


def only_asks(text: str) -> bool:
    """For what was typed, which is always meant for us: does it want an answer and nothing done? Where that is open it is no
    question: whoever does things can answer as well, and whoever only answers can do nothing."""
    asked = False
    for c in clauses(text) or [text]:
        if _WHICH.search(c) and not re.match(r"^(?:帮我|给我|请|把|列|找|查)", c):
            asked = True
        elif _WHETHER.search(c) and not (_CAN.search(c) and _ANY_DEED.search(c)):
            asked = True
        elif is_order(c) or _ANY_DEED.search(c) and not re.match(r"^(?:我|看着|感觉|好像|因为)", c):
            return False
    return asked or bool(re.search(r"[?？]\s*$", text)) and not any(_CAN.search(c) and _ANY_DEED.search(c) for c in clauses(text))


def _outside(t: str) -> bool:
    """Doors, coffee and lifts. In "新建两个文件夹，分别叫合同、菜谱" the dish is only what something is to be called."""
    t = _CALLED.sub("", t)
    text = _WRITTEN.search(t)
    t = t[:text.end()] if text else t
    m = _PHYSICAL.search(t)
    if m and (_LINK.search(t) or (_DO.match(t) or _BA.match(t)) and (_ONLY_HERE.search(t) or _THAT_LINE.match(t[m.end():]) or _IN_ROW.search(t[:m.start()]))):
        return False
    return bool(m) and not _ERRAND.search(t) and not (_DO.match(t) and _COMPUTER.search(t[:m.start()]))


def _names(t: str) -> bool:
    """给它改个名. Somebody may also be thinking about a name for the baby: 起名 and 取名 take a thing on the computer."""
    m = _NAMING.match(t)
    return bool(m) and (m.group("what") is None or bool(re.match(r"[它这那]", m.group("what")) or _COMPUTER.search(m.group("what"))))


def sets_a_value(text: str) -> str:
    """The clause that gives something a value, when the sentence has one, else ""."""
    t = mask(unfill(text))
    for c in re.split(r"[，,]", t):
        m = _SETS.match(c.strip())
        if m and (re.fullmatch(r"\d+(?:\.\d+)?%?", m.group("to").strip()) or _CLOSER.search(t)):
            return c.strip()
    return ""


def people_talk(text: str, things: bool = True) -> bool:
    """Said to or about other people; with `things`, also about doors, coffee and lifts, which have
    nothing to do with the computer."""
    t = mask(text)
    return bool(_PEOPLE.search(t) or things and _outside(t))


def is_order(text: str) -> bool:
    """Does the sentence tell the computer to do something? The verb has to stand where an order has
    it, at the front; "那个报表你昨天发给老王了吗" only has the word in it."""
    t = mask(unfill(text))
    if _PEOPLE.search(t) and not _FOR_ME.match(t) and not (_GIVE.match(t) or re.match(r"^(?:告诉|通知|提醒|回复)", t)):
        return False
    if _outside(t):
        return False
    if _OVER.search(t) and not _FOR_ME.match(t) and "把" not in t:
        return False
    if _DO.match(t) or _GIVE.match(t) or _LINK.search(t) or _FOR_ME.match(t):
        return True
    m = _BA.match(t)
    return bool(m and _BA_V.search(m.group(1)) or _TOPIC.match(t) or _ALSO.match(t) and _COMPUTER.search(t) or _MINOR.match(t) or _thing_first(t) or _names(t) or _ROWS.match(t) or sets_a_value(t))


# ------------------------------------------------------------------ starting a sentence over
_ACT = rf"(?=\s*(?:{_ASKING}\s*)*{_V})"
_AGAIN = r"(?:不对|不是|错了|说错了|弄错了|我是说|我的意思是|算了[吧啊]?(?:[\s,，]*(?:不用|不要|别)(?:弄|做|开|打开)?了)?|no wait|i mean|actually)"
# A restart is set off on both sides, or an order follows at once. "价格含税，不是含运费" and
# "这样做不对，错了要改" are neither: there the words belong to what is being said.
_REPAIR = re.compile(rf"{_SEP}+(?:哦|噢|啊)?{_AGAIN}(?:{_SEP}+|(?=是|应该|改成|换成)|$|{_ACT})"
                     rf"|(?:不对|说错了|错了){_ACT}", re.I)
_VERB_HEAD = re.compile(r"^(.*(?:打开|启动|切到|切换到|搜索|搜一下|输入|写上|写一[行句段条]|写|叫|改成|改为|换成|设成|设为|调到|填上?|保存为|另存为)\s*)(\S.*)$")


def slip(text: str) -> bool:
    """Something in the sentence still sounds like a restart: it stands in the dictated part, or it could
    mean either of two things. It is left as it was said; a model that reads the whole sentence can tell,
    the exact-command path cannot."""
    return bool(_REPAIR.search(text))


def taken_back(text: str) -> str:
    """What a sentence that takes itself back had said first: "打开计算器，算了" -> "打开计算器"."""
    m = _REPAIR.search(mask(text))
    return bare(text[:m.start()]) if m else ""


def repair(text: str) -> str:
    """A sentence restarted half way: keep what was said after the last "no, I mean". Returns ""
    when the restart cancels everything ("打开计算器，算了"). Dictated words are never touched."""
    # a stutter: "打开，打开，打开微信", "打开微，微信"
    said = text[:dictation(text)]
    text = re.sub(rf"^(?:([^\W\d]{{2,4}}){_SEP}+(?=\1))+|(?<=\S)([\u4e00-\u9fff]){_SEP}+(?=\2)", "", said) + text[len(said):]
    whole = text.strip(_TRIM)
    marks = list(_REPAIR.finditer(mask(whole)))
    if not marks:
        return text
    tail = whole[marks[-1].end():].strip(_TRIM)
    # "不对，说错了，是把……": the markers can come in a row, and the new start often opens with 是
    tail = re.sub(r"^(?:(?:不对|不是|错了|说错了|弄错了|我是说|我的意思是|应该是|应该|是)[\s,，。]*)+(?=\S)", "", tail).strip(_TRIM)
    if not tail or STOP.match(tail):
        return ""
    if is_order(tail):
        return tail
    # Only the thing was said again, not the verb: "再写一行 A，不对，是 B" means "再写一行 B".
    ends = [0] + [m.end() for m in marks[:-1]]
    head = next((h for h in (whole[a:m.start()].strip(_TRIM) for a, m in reversed(list(zip(ends, marks)))) if h), "")
    m = _VERB_HEAD.match(head)
    # "把老魏的房号改成95，不对，是小郑的": the value is not what was wrong. A guess would lose half of it.
    if m and re.search(r"[把将给]", head) and (tail.endswith("的") or bool(re.search(r"\d", tail)) != bool(re.search(r"\d", m.group(2)))) or re.search(_SEP, tail):
        return text
    if m and not re.match(r"叫|写|改|换|设", tail):
        return m.group(1) + tail
    if not m and " " in head:
        return head.rsplit(" ", 1)[0] + " " + tail
    return text                                    # no telling which part was meant: let the model read all of it


# ------------------------------------------------------------------ is the sentence over?
_MANY = r"(?<!第)(?:[2-9]|\d{2,}|[两二三四五六七八九十]+)"
_ANNOUNCE = re.compile(rf"(?:新建|创建|建立|建|添加|加上?|打开|写|列出?|做)[^，,。第]*?{_MANY}个[^，,。]{{1,8}}$|(?:分别|依次|如下|以下)$|[:：]$")
_OPEN_LIST = re.compile(r"(?:(?:分别|依次|各自)(?:叫做?|是|为|命名为)|叫做?|名为|命名为|包括)\s*[^。！？!?]*[、,，][^。！？!?]*$"
                        r"|(?:分别|依次|各自)(?:叫做?|是|为|命名为)\s*[^。！？!?、,，]+$")
_NO_CONTENT = re.compile(r"(?:给|跟)[^，,。]{1,10}?(?:发|写|回)(?:一?[条封个])?(?:消息|微信|邮件|短信|信息|信)?$|(?:发|写)一?[条封个]?(?:消息|微信|邮件|短信|信)给[^，,。]{1,10}$|回复(?:他|她|对方)$")
_OPEN_TAIL = re.compile(
    r"(?:打开|启动|点击|双击|右键|切[到换]|切换到|搜索|(?:搜索?|查找?|找|看|算|点|读|念|翻译)一下|输入|键入|(?<![大小填手书缩抄])写[上下]?|发给|发送给|发到|告诉|提醒我?|回复|新建|创建|"
    r"重命名[为成]|改[成为]|换成|设[成为]|[译变]成|调到|[移拖放存]到|复制到|保存[到为成]|另存为|叫做?|命名为|选中|"
    r"帮我|帮忙|请你?|麻烦你?|替我|给我|我想让?你?|我要|我想知道|我想问一?下?|我希望你|你能不能|能不能|"
    r"(?<![回过上下进出除失里面边夹])(?<!里头)(?<!外头)去|(?<![看见碰遇迟找收听达不])到|(?<!不)用|(?<!求)和|[把将给从向往跟与或让]|第一步|百分之|"
    r"然后|接着|并且?|而且|以及|还有|或者|如果|因为|所以|但是|比如说?|关于|就是说?|我说的是|第|"
    r"(?:(?<![第这那每下上另])[一两]|[建写来订开做发])[张份封篇段条个]|"
    r"\b(?:open|click|go to|type|write|search(?: for)?|send(?: to)?|find|and|then|the|an?|to|for|my|with|of|in|on))$", re.I)
# "把微信打开": what it is about came first, so the verb at the end is the whole of it
_BA_DONE = re.compile(r"\S(?:打开|启动|点击|双击|右键|选中|(?:点|搜索?|找|看|算|读|念|翻译)一下|成[一两二三四五六七八九十\d]+[张个份页段行列]|(?:复制|拷贝|打印|备份|[抄印存])一?[份张遍]|[记写]下来?)$")
# the same with a verb that no list has: "帮我把话费交了", "把会议约到三点" are not waiting for their end. (那几个 and 我昨天下了 are)
_BA_WHOLE = re.compile(r"(?:[^\W\d_](?:了|吧|掉|完|好|一下|给我|[下过起出回进上][来去]|(?:[里外边]|里头|里面|外头|外面|夹)去|(?:到|[寄交送还借卖递带捎传][^\W\d_]?给|[存写放留摆贴挂记][^\W\d_]?在)[^，,。]{1,8}(?<![的个份张本些版条次位件]))|[点打加换做发起改弄搞评投][一几]?[个下][^\W\d_的]{1,3})$")
_WHERE_ONLY = re.compile(rf"^(?:{_ASKING}\s*)*(?:在|到|从)[^，,。]*(?:里面?|上面?|下面?|中间?|旁边|盘)$")
_GIVE_ONLY = re.compile(rf"^(?:{_ASKING}\s*)*(?:给|跟|告诉|通知|提醒)[^，,。给跟]{{1,3}}$")
_ENDS_ASKING = re.compile(r"(?:什么|多少|怎么回事|怎么样|哪[里儿个些]|是谁|干嘛|吗|呢|几[行个列点页次]|星期几|对不对|能不能看见|什么意思)$")
_PAYLOAD = re.compile(r"搜索?|搜一下|查一?下|百度|search|google", re.I)


def announces_more(text: str) -> bool:
    """"新建8个文件夹" promises names that have not been said yet. "新建一个文件夹" does not."""
    return bool(_ANNOUNCE.search(bare(text)))


def ending(text: str) -> str:
    """How finished a sentence sounds:
        now      a word that acts at once (停, 等一下)
        done     a whole order or question
        unsure   could be either
        more     could end here, but usually goes on (dictation, a list, a message with no text yet)
        open     cannot end here: "帮我把", "打开记事本写上", "帮我订一张明天去"
    """
    t = bare(text)
    if not t:
        return "unsure"
    if STOP.match(t) and not _STOP_HALF.match(t) or HOLD.match(t):
        return "now"
    if text.rstrip().endswith(("、", "…")):
        return "open"
    t = unfill(t)
    if NOD.match(t) or RESUME.match(t) or re.match(r"^确[认定](?:发送|发布|提交|删除|付款|支付|覆盖|执行)?$", t):
        return "done"
    how = _ending(t)
    if text.rstrip().endswith((",", "，")):          # a recogniser's comma is a hint, not more: it writes some after "确认"
        how = {"done": "unsure", "unsure": "more"}.get(how, how)
    return how


# The last thing somebody says after a list or a message, about what has been said: nothing follows it
_CLOSER = re.compile(r"[,，]\s*(?:(?:然后|最后|都|全部)?(?:填|写|弄|做|改|搞|加)(?:好|完)了?(?:以?后)?[,，]?)?(?:然后|最后|就|再|都|呃|嗯|[,，])*"
                     r"(?:(?:直接|帮我)?(?:提交|保存|存一?下|存盘)|(?:先)?别[发动存交]|(?:让|给)?我先?(?:看一?[眼下看]|检查一?下)|告诉我|念给我听|说给我听)(?:吧|啊|哦|就行)?$")


def _ending(t: str) -> str:
    if _HANGING.search(t) or re.match(r"^就是说?(?:[那这]个)?[^，,。]{1,8}的$", t):      # "呃，就是那个，赵磊的": still looking for the words
        return "open"
    if _CLOSER.search(t):
        return "done"
    if re.search(r"[”」』\"》]$", t):
        return "done"
    last = _BA.match(bare(re.split(r"[,，;；]\s*(?:然后|接着|再)?", mask(t))[-1]))
    if last and _BA_DONE.search(last.group(1)):
        return "done"
    at = dictation(t)
    if at is not None and not t[:at].endswith(("提醒", "告诉", "通知")):
        return "more" if t[at:].strip(_TRIM) else "open"
    m = _BA.match(t)
    if re.search(rf"(?:的话|就|并|后){_V}$|(?:再|换|差|少|多|选|用|留)[^，,]{{0,2}}一[个张条份段]$", t, re.I):
        return "done"                              # "有的话打开", "再加一个": the thing was named before
    if _OPEN_TAIL.search(t) or _WHERE_ONLY.match(t) and not _ASK.search(t) or _GIVE_ONLY.match(t) or m and not _BA_V.search(m.group(1)) and not _BA_WHOLE.search(m.group(1)):
        return "open"
    if re.search(r"(?:里|上|下|边|角|面|中|头)的$", t) or announces_more(t) or _NO_CONTENT.search(t) or _OPEN_LIST.search(t):
        return "more"
    if _PAYLOAD.search(t):
        return "unsure"
    return "done" if is_order(t) or _ENDS_ASKING.search(t) else "unsure"


def patience(text: str, normal: int, p_done: float | None = None) -> int:
    """How many milliseconds of silence end a sentence that so far reads `text`. `normal` is the
    person's own setting. `p_done` is the place for an audio end-of-turn model: how sure it is that the
    voice has finished. It settles the cases the words leave open."""
    kind = ending(text)
    if kind == "unsure" and p_done is not None:
        kind = "done" if p_done > 0.8 else "open" if p_done < 0.2 else kind
    return {"now": 0, "done": min(normal, max(220, normal * 7 // 10)), "unsure": normal,
            "more": max(normal, 900), "open": max(normal, 1400)}[kind]


# ------------------------------------------------------------------ one sentence in several pieces
# A piece that cannot stand by itself belongs to what came before, however finished that sounded.
_LEANS = re.compile(r"^(?:的|里的?|里面的?|上的|上面的|下面的|旁边的|分别|依次|各自|名字|名称|叫做?|命名|其中|以及|和(?![他她你我])|并且|而且|外加|再加|还有(?=[^，,]{1,8}$)|第[一二三四五六七八九十\d]+个?(?=[叫是]))")
_SAYS = re.compile(r"^(?:就?说|告诉[他她]|问[他她]|内容|跟[他她]说|正文|主题)")
_WANTS_VERB = re.compile(rf"(?:帮我|请你?|麻烦你?|能不能|给我|我想让?你?|然后|接着|并且?)$|^(?:{_ASKING}\s*)*(?:把|将|在|到|从)", re.I)
# ... and these have it already. No place is called "打开计算器": an order that follows is one of its own. A name may well be 删除清单 or 新建文件夹,
# so there it has to be a whole sentence
_WANTS_NAME = re.compile(r"(?:叫做?|[名称]为|(?:改|换|设|调|变|译|存|另存|命名)[成为])$")
_OWN_ORDER = re.compile(r"[把将]|帮我|帮忙|麻烦|[一两三四五六七八九十\d]+[个下份张条]|(?:了|吧|一下|一点)$|^(?:打开|启动|关[掉闭]|切换?到|播放)(?!方式|记录|时间|清单|次数|的)[^，,。]{2}")
_HAS_VERB = re.compile(r"(?:(?:移|挪|搬|放|拖|拷|存|贴|写|填|加|发|传|调|设|改|定|移动|复制|保存|粘贴|上传|调整|设置)[到进入给])$")
_CJK = re.compile(r"[\u4e00-\u9fff]")


# what somebody says about the thing being made: no name for a folder, and no text to write
_REMARK = re.compile(r"了$|[写打点弄搞选说听填放删]错|错$|(?:太|不)[大小多少快慢长短好对行]|^(?:太(?![阳空平极])|挺|真(?=[快慢好多行])|好(?=[快慢多])|有点|这么|怎么)")


def listy(s: str) -> bool:
    """A short piece with no verb of its own: names, items of a list."""
    n = bare(s)
    return bool(n) and len(n) <= 16 and not is_order(n) and not _ASK.search(n) and not NOD.match(n) and not people_talk(n)


def continues(prev: str, new: str, gap: float = 0.0) -> bool:
    """Is `new`, begun `gap` seconds after the end of `prev`, the rest of the sentence `prev` began?"""
    p, n = bare(prev), bare(new)
    if not p or not n or gap > 6 or STOP.match(n) or HOLD.match(n) or NOD.match(n) or re.match(rf"^(?:不对|错了|算了|然后|顺便){_SEP}*", n):
        return False
    how = ending(p)
    p = _unhang(p)
    if how == "open" and dictation(p) == len(p):
        return not is_order(n)                     # what is to be written: anything but a new order
    if people_talk(n):
        return False
    if how == "open":
        return not is_order(n) or bool(not _OWN_ORDER.search(n) if _WANTS_NAME.search(p) else _WANTS_VERB.search(p) and not _HAS_VERB.search(p))
    if _REMARK.search(n):
        return False
    if gap > 4 or re.match(r"^(?:撤回|(?:确认|确定|换行)$)", n):      # these mean something by themselves
        return False
    if how == "more" and (listy(n) or _SAYS.match(n)):
        return dictation(p) is None or not _ASK.search(n)
    return bool(_LEANS.match(n)) and gap < 2.6


def join(prev: str, new: str) -> str:
    p, n = bare(prev), bare(new)
    if ending(p) == "open":
        p = _unhang(p)
        glue = "" if _CJK.match(p[-1]) or _CJK.match(n[0]) else " "
    elif re.match(r"^(?:的|里|上|下面|旁边)", n) or p.endswith("的"):
        glue = ""
    else:
        glue = "、" if _OPEN_LIST.search(p) and listy(n) and not _LEANS.match(n) else "，"
        n = re.sub(r"\s*[,，]\s*", "、", n) if listy(n) else n
    return p + glue + n


# ------------------------------------------------------------------ names on the screen
_TARGET = re.compile(r"^(.*?(?:打开|启动|点击|点一?下|点开|双击|右键|切[到回]|切换到|选[中择]|勾选|关[闭掉]|进入|open|click|switch to)\s*)([^，,。]+?)((?:按钮|窗口|文件夹|标签页?|选项|菜单)?[，,。]?)$", re.I)
_NEVER_SWAP = set("不未无非没买卖0123456789一二三四五六七八九十")


def _rank(ch: str) -> int | None:
    """Place of a common character in GB2312, whose first level is sorted by pronunciation. Two
    characters that are close there sound alike: a sound test with no pronunciation table."""
    try:
        b = ch.encode("gb2312")
    except UnicodeEncodeError:
        return None
    return (b[0] - 0xB0) * 94 + b[1] - 0xA1 if len(b) == 2 and 0xB0 <= b[0] <= 0xD7 else None


def _sounds_like(a: str, b: str) -> bool:
    if len(a) != len(b):
        return False
    wrong = [(x, y) for x, y in zip(a, b) if x != y]
    if not wrong or len(wrong) > max(1, len(a) // 2) or any({x, y} & _NEVER_SWAP for x, y in wrong):
        return False
    ranks = [(_rank(x), _rank(y)) for x, y in wrong]
    return all(x is not None and y is not None and abs(x - y) <= 30 for x, y in ranks)


def fix_names(text: str, names) -> str:
    """Put right a misheard target when exactly one name on the screen sounds like it: 点击威信 -> 点击微信
    with 微信 in view. Only what stands after a verb of pointing, never dictated words."""
    m = _TARGET.match(mask(text).replace(_MASK, " ") if dictation(text) is None else "")
    if not m:
        return text
    said = text[m.start(2):m.end(2)]
    squash = lambda s: re.sub(r"[\s\-_.]", "", s).casefold()  # noqa: E731
    names = {n.strip() for n in names if 2 <= len(n.strip()) <= 24}
    if said in names:
        return text
    same = {n for n in names if squash(n) == squash(said)}
    if not same:
        latin = said.isascii() and len(squash(said)) >= 5
        same = {n for n in names if _sounds_like(said, n)
                or latin and n.isascii() and SequenceMatcher(None, squash(said), squash(n)).ratio() >= 0.8}
    return text[:m.start(2)] + same.pop() + text[m.end(2):] if len(same) == 1 else text


# "that was meant for you": run the sentence that was just ignored as small talk
DO_IT = re.compile(r"^(?:照做|就是这句|就这句|执行|执行刚才那句|刚才那句照做|是对你说的|对你说的|就是对你说的|是指令|"
                   r"我是在跟你说|我在[跟对]你说话?|do it|that was for you|i meant you)$", re.I)
