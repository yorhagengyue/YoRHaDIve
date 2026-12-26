"""What a sentence rules out and what it puts at stake: leave it unsent, show and do not touch, do something
that cannot be taken back. Only what is ordered counts. "给小李发消息说不用回复了" is to be sent, and a folder that
is to be called 已付款 has nothing to do with paying.

And when the person is asked before something is done (`weighty`). What they ordered needs no second yes: they are asked about
secrets, about money, before something is gone for good, and before something goes that they did not speak of.
"""
from __future__ import annotations

import re

from . import system, written
from .answers import guide_only
from .dialogue import dictation, mask
from .hant import read

_NOT = r"(?:别|不要|不许|不用|禁止|不准|先不)"
_SENDING = r"(?:点[击开]?|直接|真的|再|急着)?(?:发(?![票烧货呆火现生言]|快递)[送布出]?|提交|回复)"
_DRAFT = re.compile(rf"{_NOT}{_SENDING}|只(?:保留|存|保存|写|起草).{{0,3}}草稿|\b(?:(?:do not|don.t) send|draft only)\b", re.I)
# the same said after the message: it has to be all of a clause, or it may be part of what is to be written
_NOT_YET = re.compile(rf"(?:但是?|不过|可是?|记得|千万|先|你)*{_NOT}{_SENDING}(?:出?去|给(?:他|她|对方|人家))?(?:了|啊|哦|哈|掉)*|"
                      r"只?(?:存|保存|留)(?:成|为|个|一?份)?草稿(?:就行|就好)?|(?:but )?(?:do not|don.t) send(?: it)?(?: yet)?", re.I)
# "别点取消，点保存", "别发给张三，发给李四": this one not, but that one
_INSTEAD = re.compile(r"[\s,，。;；](?:而?是|改成?|要|直接|去|再)*(?:点|按|单击|双击|选|勾|发(?=[送给到])|click|press|send)", re.I)
_CALLED = re.compile(r"((?:叫做?|名为|命名为?|名字(?:是|写)?|标题(?:是|写)?|改成|改为|called|named)\s*)[^，,。;；]+", re.I)
_THING = r"(?!日期|时间|日|记录|状态|方式|情况|页|表(?![单格])|单(?!元)|列|栏|文件夹|人(?![员物们])|金额|账户|成功|失败|的|键|按钮)"
_STAKE = re.compile(
    r"(?<![已未待被刚])(?:发送|发布|发表|提交|删除|删[掉了]|删(?=[这那第所全选旧])|移除|清空|清除|清掉|卸载|格式化|支付|付款|购买|下单|转账|"
    rf"确认订单|永久|[扔丢](?:掉|了|[进到])){_THING}|"
    r"(?:^|\b(?:please|and|then|to|now|it)\s+)(?:send|post|publish|submit|buy|purchase|order|pay|transfer)\b(?!\s+(?:date|number|by))|"
    r"\b(?:delete|remove|erase|uninstall|empty|discard|sign out|log out)\b|\bformat (?:the |my )?(?:disk|drive|usb|card|[a-z]:)" + (f"|{system.STAKES}" if system.STAKES else ""), re.I)


@read
def draft_only(text: str) -> bool:
    """Is what gets written to stay unsent?"""
    at, shown = dictation(text), mask(text)
    m = _DRAFT.search(shown)
    if m and not _INSTEAD.search(shown, m.end()):
        return True
    said = re.split(r"[,，。;；！!]|(?=\bbut\b)", text[at:])[1:] if at is not None else ()
    return any(_NOT_YET.fullmatch(s.strip()) for s in said)


@read
def show_only(text: str) -> bool:
    """Is it to point at something and press nothing?"""
    shown = mask(text)
    m = re.search(r"别|不要|don.t|do not", shown, re.I)
    return guide_only(shown) and not (m and _INSTEAD.search(shown, m.end()))


@read
def at_stake(text: str) -> str:
    """The word for what cannot be taken back, or ""."""
    said = _CALLED.sub(r"\1", mask(text))
    m = _STAKE.search(said)
    return m.group(0).strip() if m else "付款" if pays(said) else ""


# ------------------------------------------------------------------ what is worth a question
# What they ordered needs no second yes. A question is for a secret, for money, for what is gone for good, and for what goes away
# although nobody spoke of it. `what` is the name of a button, a question of ours ("永久删除「a.txt」"), or the planner's own words.
_NAMES = re.compile(r"「[^」]*」|“[^”]*”|\"[^\"]*\"")
_CONTENT = re.compile(r"^((?:发送|发出|发布|发表|提交|输入|回复|send|post|submit|type|reply)[^:：]{0,12})[:：].*$", re.I | re.S)       # what is sent is not what is done
_NO_DEED = re.compile(r"支付宝|(?:支付|付款|购买|下单|转账|汇款|充值|续费|打赏|订阅|消费|交易|订单|红包)(?:记录|历史|日期|时间|方式|码|设置|明细|须知|说明|帮助|管理|凭证|中心|成功|完成|详情|指南|榜单?)|恢复(?:购买|内购|已购)|\brestore (?:my )?purchases?\b|"
                      # (how it stands with one, and what there is to know of it)
                      r"[待已未](?:支付|付款?|购买?|下单|充值|续费|订阅|转账|汇款|打赏)|(?:支付|付款|购买|下单|充值|转账|汇款|打赏)(?:金额|数量|状态|人|日|流程|方法|教程|过的)(?=$|\W|\d)|"
                      r"收付款|永久(?:链接|居民|居留|地址|有效|免费)|"
                      r"(?:payment|order|purchase)s? (?:methods?|history|settings|details?|options?)|(?:重新|再次)?(?:发送|获取|重发)(?:短信|手机|邮箱)?验证码(?!.*给)|"
                      # (these lead to a page. What is filled in there is asked about when it is)
                      r"(?:忘记|忘了|修改|更改|重置|找回|更换)了?(?:登录|支付|账[户号]|旧|原)*密码|密码(?:登录|设置|管理)|\b(?:forgot|change|reset) (?:your |my |the )?password|"
                      r"send (?:me )?(?:the |a )?(?:verification )?code|format (?:painter|cells?|document|selection|code|text|shape|picture|options?)|"
                      # (to end one takes no money, though its price stands beside it)
                      r"(?:取消|关闭|停止|暂停|终止|撤销|放弃)(?:我的|当前|本次|自动|连续|免密|包[月年]|会员|套餐|服务)*(?:续费|续订|订阅|支付|付款|购买|下单|转账|汇款|充值|打赏|申购|认购|买入|卖出|捐款|捐赠|提现|[缴交]费|还款|代扣|扣费|借款|赎回)(?:[\s(（]*[¥￥$]?\s*\d[\d.,]*\s*元?(?:/[月年])?)?|"
                      r"\b(?:cancel|stop|pause|end) (?:(?!and )[\w-]+ ){0,3}(?:subscription|renewal|payment|purchase|transfer|donation|membership|trial)\b(?:[\s(]*[$€£]\s*\d[\d.,]*(?: ?/ ?[a-z]+)?)?|"
                      r"删除线|(?:清除|移除|去除)(?:所有|全部)?(?:格式|筛选|搜索)|格式化?(?:刷|文档|代码|选|单元格|文本|段落|数字|日期|程序|sql|json|html)|注销登录|(?:clear|remove) (?:all )?(?:formatting|filters?|search)|strikethrough", re.I)
_CASH = (r"(?:[¥￥$€£]\s*\d|(?<![a-z])(?:usd|cny|sgd|rmb|hkd|eur|gbp|jpy|myr|(?-i:RM))\s?\d|"
         r"\d(?:[\d.,]*\d)?\s*万?\s*(?:元|块|人民币|美元|美金|[新港日欧]元|[新港]币|英镑|usd|cny|sgd|rmb|hkd|eur|gbp|dollars?)(?![a-z]))")
_MONEY = re.compile(r"支付|付款|付钱|购买|下单|提交订单|确认订单|转账|汇款|充值|打款|(?<!手)续费|打赏|塞钱|发[^，。]{0,8}红包|开通(?:会员|套餐|服务|vip)|立即(?:开通|订阅)|订阅(?:会员|套餐)|"
                    r"\b(?:pay(?:ment)?|buy|purchase|checkout|check out|(?:place|submit) (?:your |the |my |an? )?order|order now|(?:transfer|send) (?:the )?(?:money|funds))\b|" + _CASH, re.I)
# The same as names of buttons. In a sentence, and in the name of a tab or a column (还款记录, 结算单, File Transfer), these words take nothing
_TAKES = re.compile(r"(?:^|[^\w/]|立即|确[认定]|马上|现在|我要|一键|提前|全[额部]|继续|快速|申请|同意|开通|并)"
                    r"(?:还款|还清|[补代]?[缴交]纳?(?![际通互流易换接待付给代])[^\W\d_]{0,5}?(?:费|税款?|罚[款单]|房租|租金|保证金|[押定]金|社保|公积金)|缴纳|[补代]缴|"
                    r"买入|卖出|申购|认购|出价|捐款|捐赠|结算|结账|结清(?:[账欠余尾货][单款])?|[买埋]单|抢购|[买购]票|投保|充(?:话|电)费|[加给付]小费|付[^\W\d_]{1,4}?费|付给[^\W\d_]{0,8}|扣费|代扣|借款|赎回|续订|提现)(?=$|[^\w/]|\d|到(?!账)|[给至]|全部|会员|套餐)|"
                    r"(?:确[认定]|立即|马上|同意)付费(?=$|[^\w/])|"
                    r"^\W*(?:confirm |make (?:a )?)?(?:transfer(?! \d+ (?:files?|photos?|items?)\b)|subscribe|donate)(?: (?:now|today|once|monthly|money|funds|\d.*))?\W*$|\b(?:send|leave|give|add) (?:(?:an?|the|custom|another) )*tip(?=\W*$|\s*[$\d]| (?:to|now|for (?:the|your|my))\b)|"
                    r"^\W*tip (?:your |the |my )?(?:driver|courier|dasher|shopper|rider|creator|streamer|artist|author|barista|server|staff|waiter|host|us|me)\W*$|"
                    r"^\W*(?:top up|repay|settle up|settle (?:the |your |my )?(?:bill|debt|balance)|place (?:a |your )?bid|(?:add|withdraw) (?:funds|money|cash)|renew (?:now|(?:your |my )?(?:membership|subscription|plan)))(?: (?:now|today|\d.*))?\W*$|"
                    r"\bstart (?:(?!clinical)[\w'’-]+ ){0,4}trial\b(?! balance)", re.I)
_SECRETS = {"password": r"密码|口令|\b(?:passwords?|passcode|passphrase|credentials?)\b|(?-i:\bPIN\b)(?! to )|\b(?:your|my|enter|confirm|current) pin\b(?! to )|(?<![a-z])pin ?(?:code|number|码)", "code": r"验证码|\bverification code\b|\botp\b",
            "key": r"密钥|私钥|助记词|令牌|\b(?:api[ -]?keys?|tokens?|private keys?|seed phrase)\b", "card": r"银行卡|信用卡|\b(?:cvv|card number)\b", "id": r"身份证|护照号"}
_ACCOUNT = r"[账帐帳][号户號戶]"
_WIPES = r"(?:清空|清除|清掉|清倒|倾倒|倒掉|抹掉|抹除|删[除掉光]?|移除)"
_GOOD = {"bin": rf"{_WIPES}[^，,。到进入往]{{0,6}}(?:回收站|废纸篓|垃圾桶)|(?<![到进入往])(?:回收站|废纸篓|垃圾桶)[^，,。]{{0,3}}{_WIPES}|\bempty (?:the )?(?:recycle |trash )?(?:bin|trash)\b",
         "disk": r"格式化|抹掉|恢复出厂|重置(?:此|这台|这个)?电脑|(?:^\W*|\b(?:and|quick|full|confirm|start|begin|yes),? )format(?: now)?\s*$|\bformat (?:the |this |a )?(?:disk|drive|volume|usb|sd|[c-z]:?)\s*$|\bformat [c-z]:|\b(?:erase all|factory reset|reset this pc)\b",
         "account": rf"注销|(?:删[除掉]?|关闭|停用)[^，,。]{{0,4}}{_ACCOUNT}|{_ACCOUNT}[^，,。]{{0,3}}(?:删|注销)|\b(?:delete|close|deactivate) (?:my |your |the |this )?(?:account|repository)\b",
         "history": r"(?:清空|清除|清掉|抹掉|清理)[^，,。]{0,8}(?:聊天(?!缓存|垃圾)|记录|历史|(?<!缓存|垃圾|临时|未读)(?:数据|消息)|相册)|删[除掉]?[^，,。]{0,6}(?:聊天记录|历史记录|浏览(?:记录|数据)|相册)|\bclear (?:all )?(?:browsing |chat )?(?:history|data)\b",
         "items": r"永久|彻底(?=[删清抹])|立即删除|(?:不可|不能|无法|没法)(?:被)?(?:恢复|撤[销消回]|还原|找回|逆)|\b(?:permanent(?:ly)?|delete (?:forever|immediately)|for good|can(?:no|['’]?)t (?:be )?(?:undo(?:ne)?|recover(?:ed)?|reversed))\b",
         "unsaved": r"不(?:要)?(?:保存|存储)|(?:放弃|丢弃|舍弃)(?:更改|修改|改动|编辑|草稿)|\bdon.?t save\b|\bdiscard (?:changes|draft|edits)\b|\bwithout saving\b"}
_ALL = r"(?:全部|所有|整个|统统)"
_EVERY = re.compile(rf"{_ALL}(?:删|清|移除)|(?:删除?|清空|清除|移除)[掉了]*{_ALL}|\b(?:delete|remove|clear|erase) (?:all|everything)\b", re.I)
_OVER = re.compile(r"覆盖|盖掉|替换[^，,。]{0,8}(?:文件|已有|原有|原来|同名)|\boverwrit|\breplace (?:the |an? )?(?:existing|old|file)", re.I)
_UNINSTALLS = re.compile(r"卸载|载卸|卸[掉了]|uninstall", re.I)
_GOES = re.compile(r"删|移除|清[空除掉倒]|倾倒|抹[掉除]|[扔丢][掉了进到]|回收站|废纸篓|\b(?:delete|remove|erase|empty|discard|trash|get rid|clear)\b", re.I)
_TOLD = re.compile(r"^\W*(?:如何|怎[么样]|为什么|how (?:to|do i)\b)|"          # (删除流程 and "¥19.9 购买教程" are orders)
                   rf"^(?!.*(?:同意|确[认定]|并|删|清空|移除|永久|{_CASH})|\W*(?:立即)?(?:{_STAKE.pattern})).*(?:流程|说明|教程|指南|攻略|须知|图标)\W*$", re.I)
_TELLS = re.compile(r"显示|查看|复制|拷贝|导出|发[送给]|提交|分享|填|粘贴|上传|下载|生成|创建|重置|吊销|[停禁]用|轮换|解绑|绑定|挂失|激活|"
                    r"\b(?:reveal|show|view|copy|export|send|share|submit|paste|auto-?fill|fill|upload|download|create|(?:re)?generate|reset|revoke|rotate|roll|disable)\b", re.I)
_DOES_TO_IT = re.compile(r"冻结|解冻|更换(?!.*(?:登录|方式))|替换|换绑|解除|补办|删|移除|\b(?:freeze|unfreeze|replace|unlink|unbind|rotate|roll|renew|regenerate)\b", re.I)
_ABOUT_ONE = re.compile(r"(?:密码|口令|验证码|密钥|令牌|银行卡|信用卡|身份证|护照)(?:的)?(?:提示|名称|类型|有效期|到期|开户[行名地]|账单|地址|学|签发|问题|强度|照片|正面|反面)[^\s，,]*|"
                        r"\b(?:token|key|password|passcode|pin|card)s? (?:name|hint|type|label|limit|description|strength)\b|\b(?:max(?:imum)?|total|output|input) tokens?\b|\btokens\b", re.I)
_GOOD = {k: re.compile(v, re.I) for k, v in _GOOD.items()}
_SECRETS = {k: re.compile(v, re.I) for k, v in _SECRETS.items()}


@read
def _deeds(what: str) -> set[str]:
    """What it is that would be done: "money", "secret:…", "good:…" (gone for good, and what), "all", "over", "uninstall", "goes"."""
    bare = _NO_DEED.sub(" ", _NAMES.sub(" ", _CONTENT.sub(r"\1", what))) if _NAMES.sub("", what).strip() else _NO_DEED.sub(" ", what)
    out = {"money"} if _MONEY.search(bare) or _TAKES.search(bare) else set()
    out |= {"secret:" + k for k, r in _SECRETS.items() if r.search(bare)} | {"good:" + k for k, r in _GOOD.items() if r.search(bare)}
    if _UNINSTALLS.search(bare):
        return out | {"uninstall"}
    if _EVERY.search(bare):
        out.add("all")
    elif _GOES.search(bare):
        out.add("goes")
    return out | ({"over"} if _OVER.search(bare) else set())


@read
def pays(words: str) -> bool:
    """Is money to change hands in this task? People do not say 付款 for it: "把单买了", "账结一下", "给他转两百"."""
    plain = _TAKES.sub(" ", re.sub(r"支付|付款|购买|下单|转账|汇款", " ", words))         # (those are in _STAKE, which knows "付款日期" from "付款")
    return "money" in _deeds(plain) or bool(re.search(_CASH, _NO_DEED.sub(" ", words), re.I) or re.search(          # ("repay 500 dollars" is all name of a button)
        r"买单|[单账帐](?:给我|帮我)?(?:买|结|付)(?:了|掉|一下)|结(?:一下|个|掉|了)?[账帐](?!单)|(?<![支交对应])付(?:了|掉|完|一下|个款|[账帐]|费|钱)|[转充]\s*[\d一二两三四五六七八九十]+(?:元|块|百|千|万)|[给向].{1,6}[转充]\s*[\d一二两三四五六七八九十]+(?![度圈页下个张份次])(?=$|[\s，,。吧了])|转钱|充(?:个|点)?话费|提现|"
        r"\b(?:settle (?:the|my) bill|top up)\b", words, re.I))


@read
def answered(yes: str, what: str, words: str, files: tuple[list[str], list[str]] | None = None) -> bool:
    """They were asked `yes` right before `what` is done, and agreed: was it that? The question may have put it in other words, without a name
    or a sum; it may not have been about another thing ("把「旧稿」移到回收站", and then a box says that it is gone for good). `files`: see `weighty`."""
    named = all(_alike(n[1:-1], words) for n in _NAMES.findall(what))         # (if not, the yes decides, and no rule about "把旧的删了")
    left = {d for d in _deeds(what) if not _ordered(d, what, words) or not named and d != "good:unsaved"}
    if left and files and files[0] and (_another_file(re.sub("永久|彻底", "", yes), *files) or _other_kind(yes, files[0])):
        return False                               # "永久删除 合同": that lies there, and it is not what goes
    return not left or _covers(yes, what, left, near=True)


_DELETE = re.compile(r"(?:(?:是的?|yes)[，, ]*)?(?:确[定认]|仍[然要]|直接|继续|全部)*(?:删除|移除)(?![线行列])[^\s，,。(（]{0,8}(?: [^\s，,。(（]{1,8}){0,2}(?:\s*[(（]&?(?:[a-z]|\d+)[)）])?|(?:yes,? )?(?:delete|remove)(?: \w+){0,3}(?:\s*\(&?(?:[a-z]|\d+)\))?", re.I)
_AGREE = re.compile(r"(?:是的?|确[定认]|ok|yes|confirm)", re.I)
# (said of a shared link or a member, and of nothing that goes)
_STAYS = re.compile(r"永久(?:性的?)?(?:有效|链接|会员|免费|居[民留]|地址|保[存留修]|使用|生效|授权)|\bpermanent (?:links?|address|residen|member)\w*", re.I)


@read
def for_good(name: str, says: str) -> bool:
    """Is this the 删除 of a box, or its 确定, that says itself that there is no way back: "此操作无法撤销"?"""
    name = name.strip()
    says = re.sub(r"(?<=[\u3400-\u9fff]) (?=[\u3400-\u9fff])", "", re.sub(r"\s+", " ", says))         # ("此" "操作" "无法" "撤销")
    says = _STAYS.sub(" ", says)                  # (a word in bold comes as a text of its own: "This action" "cannot" "be undone")
    return bool(_GOOD["items"].search(says)) and (
        bool(_DELETE.fullmatch(name)) or bool(_AGREE.fullmatch(name) and re.search(r"删除|移除|\b(?:delete|remove)", says, re.I) and re.search(r"吗|是否|确[定认]要|[?？]", says))) and not re.search("卸载|uninstall", says, re.I)


@read
def only_a_price(name: str) -> bool:
    """Of a thing in a shop that is looked at: "iPhone 15 ¥4,999". (On a button a price is what it takes.)"""
    return bool(re.search(_CASH, name, re.I)) and not _deeds(re.sub(_CASH, " ", name, flags=re.I))


_WHEN = re.compile(r"\d{1,2}[:：]\d\d|\d\s*月\s*\d|\d{4}[-/.年]\d|[昨前今]天|[上下]午|星期|周[一二三四五六日]|-\s*[¥￥$€£]?\s*\d|\byesterday\b|\b(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\b", re.I)


@read
def only_told(name: str) -> bool:
    """Of a chat, a mail or an entry of a bill: "老妈 交学费 12:03", "还款 -2,300.00 12月20日". What is there to be pressed is called 交学费, and at most a sum beside it."""
    m = _TAKES.search(name)
    first = m and re.search(r"[^\W\d]", name[:m.start()])           # somebody or something stands before it. "确认买入 贵州茅台 100 股" begins with what is done
    return bool(m and (first or _WHEN.search(name)) and not _deeds(_TAKES.sub(" ", re.sub(_CASH, " ", name, flags=re.I)))) and not re.search(
        r"同意|确[认定]|并|^\W*(?:立即|马上|一键|全部|我要|现在|快速|start|confirm)", name, re.I)


@read
def only_shows(name: str, button: bool = False) -> bool:
    """What is told of money and secrets, or where they are kept, is opened and read: 如何清空回收站, 信用卡, API keys. (To type one is asked about.)
    A button may do more to it (冻结信用卡, 更换密钥); 使用密码登录 and 招商银行信用卡 are ways to choose."""
    deeds = _deeds(name)
    does = _TELLS.search(name) or button and _DOES_TO_IT.search(name)
    return bool(_TOLD.search(_NAMES.sub("", name)) or deeds and all(d.startswith("secret:") for d in deeds) and not does)


# (the same words on a button only send for one, so these count for boxes alone)
_BOX_FOR_ONE = re.compile(r"(?<![a-z])(?:cv[cv]2?|csc)(?![a-z])|\b(?:security|one[ -]time|authentication|login|recovery|backup|sms|2fa|mfa) (?:pass)?code\b|\brecovery phrase\b|"
                          r"\b\d+[ -]digit (?:(?!post|zip|area|product)\w+ )?(?:code|number|pin)\b|\bcode (?:we|that (?:we|was)|you were) \w*\s?(?:sent|texted|emailed)|"
                          r"(?<![员生园工禁诊者书分])卡号|安全码|校验码|动态(?:密?码|口令)|短信码|\d+\s*位(?:数字|动态|验证|校验)", re.I)


def as_a_secret(name: str) -> str:
    """The name of such a box as it goes into a question: with what it is, where only a box is called so."""
    return name if any(d.startswith("secret:") for d in _deeds(name)) else f"{name}（卡号或验证码）"


@read
def of_a_member(name: str, title: str) -> bool:
    """A box that is only called 卡号, in a window about members or readers: that is no card that pays."""
    return bool(re.fullmatch(r"[\s*]*卡号[\s:：*]*", name) and re.search("[会学社成]员|读者|图书|门禁|考勤|工牌", title))


@read
def for_a_secret(name: str, strict: bool = True) -> bool:
    """Is a box of this name for one? `strict`: also by names that only a box has (someone who is at the computer and dictates it knows what it is for). (An editor is called after its file: "token.py, Editor Group 1", "密码学笔记 - Obsidian".)"""
    name = re.sub(r"^.* - (?!必填|选填|可选|required|optional|.*(?:号|码|\b(?:number|code|cvv|pin)\b))\w{2}.*$", " ", _ABOUT_ONE.sub(" ", _FILE.sub(" ", name)), flags=re.I)
    return any(d.startswith("secret:") for d in _deeds(name)) or strict and bool(_BOX_FOR_ONE.search(name))


_WORDS_OF_A_COMMAND = re.compile(r"删除|移除|清空|清除|清倒|抹[掉除]|卸载|格式化|注销|支付|付款|购买|下单|转账|汇款|充值|不保存|\b(?:delete|remove|erase|empty|clear|uninstall|discard|pay|buy|purchase|check ?out|transfer|(?:place|submit) (?:the |my |your )?order)\b", re.I)
_GOES_WITH_IT = re.compile(r"确[认定]|立即|马上|现在|直接|永久|彻底|全部|所有|一键|仍[然要]?|并|回收站|废纸篓|垃圾桶|订单|\b(?:yes|ok|confirm|now|all|everything|permanently|forever|immediately|for good|anyway|the|my|your|this|and|recycle|bin|trash|account|order)\b", re.I)


@read
def a_command(name: str) -> bool:
    """Does it say what is done, and nothing else? 永久删除, Empty Recycle Bin. A chat called 付款群, a mail about an invoice and a song called "Buy Me a Rose" have a word more."""
    rest = _WORDS_OF_A_COMMAND.sub(" ", re.sub(_CASH, " ", re.sub(r"[(（]&?\w[)）]", " ", name), flags=re.I))
    return bool(_WORDS_OF_A_COMMAND.search(name)) and not re.search(r"[^\W\d_]", _GOES_WITH_IT.sub(" ", rest))


# What a box holds that one has to have seen before one says yes: how much, to whom, what for. All of its name has to be made of such words: in "Mother's maiden
# name", "Recipient key" and "Passwort" is one that is not, and it may be for a secret
_TO_BE_SEEN = re.compile(r"金额|总[计额价]|合计|单价|价格|费用|运费|手续费|数量|件数|份数|币种|收款|收件|收货|付给|转给|对方|户名|姓名|名[字称]|地址|电话|手机|邮箱|邮件|备注|附言|留言|用途|摘要|商品|订单|发票|日期|时间|元|开户行?|银行|城市|账[号户]|用户|"
                         r"信息|号码?(?=\W*$)|人|方|的|"
                         r"\b(?:amount|total|subtotal|sum|price|cost|fee|tax|tip|quantity|qty|currency|payee|payer|recipient|beneficiary|receiver|name|address|street|city|country|state|zip|post(?:al)?|e-?mail|phone|mobile|telephone|notes?|"
                         r"memo|remarks?|reference|message|comments?|description|details|purpose|invoice|order|item|product|date|time|bank|iban|bic|swift|account|user(?:name)?|usd|eur|gbp|cny|rmb|hkd|sgd|jpy|"
                         r"pay|send|transfer|deliver(?:y)?|ship(?:ping)?|billing|first|last|full|company|to|of|for|the|your|in|number|no|optional|required|"
                         r"betrag|summe|menge|anzahl|preis|empfänger|verwendungszweck|anschrift|adresse|datum|montant|destinataire|bénéficiaire|quantité|prix|importe|cantidad|destinatario|beneficiario|precio)\b", re.I)


@read
def to_be_seen(box: str, value: str) -> bool:
    """Is what stands in this box shown when they are asked about the button beside it? A sum is, whatever the box is called."""
    if for_a_secret(box):
        return False
    return priced(value) or bool(re.fullmatch(r"\W{0,3}\d{1,3}(?:[., ]?\d{3}){0,4}[.,]\d\d\W{0,3}", value)) or bool(box.strip()) and not re.search(r"[^\W\d_]", _TO_BE_SEEN.sub(" ", box))


@read
def gone_for_good(what: str) -> bool:
    """Of a thing that is on the disk, and nothing else that would have to be asked about."""
    return not any(d == "money" or d.startswith("secret:") or d == "good:unsaved" for d in _deeds(what)) and any(d.startswith("good:") for d in _deeds(what))


@read
def each_time(what: str) -> bool:
    """Money, a secret, or something that is gone for good and is not named: the words are the same for the next one, so a yes to them
    says nothing about that."""
    deeds = _deeds(what)
    return "money" in deeds or any(d.startswith("secret:") for d in deeds) or (
        any(d.startswith("good:") and d != "good:unsaved" for d in deeds) and not (_NAMES.search(what) or _unmarked(what)))


@read
def serious(name: str) -> bool:
    """Could a button of this name do something that they would have to be asked about?"""
    return bool(_deeds(name))


@read
def loses_unsaved(name: str) -> bool:
    """Does a button of this name let go of what was not saved?"""
    return "good:unsaved" in _deeds(name)


@read
def pays_or_deletes(text: str) -> bool:
    return any(d in ("money", "goes", "all") or d.startswith("good:") and d != "good:unsaved" for d in _deeds(text))


@read
def weighty(what: str, words: str, agreed: list[str] | tuple = (), files: tuple[list[str], list[str]] | None = None) -> bool:
    """Is `what` worth a question? `words`: all that was asked for in this task. `agreed`: what they have said yes to in it. One yes
    is for the whole deed, whatever the program asks after it, and for no other. `files`: those that would go, and what lies in that folder."""
    left = {d for d in _deeds_here(what, words) if not _ordered(d, what, words) or files and d in ("goes", "all") and _another_file(words, *files)}
    return bool(left) and not any(_covers(yes, what, left) and not (files and _other_kind(yes, files[0])) for yes in agreed)


def _deeds_here(what: str, words: str) -> set[str]:
    deeds = _deeds(what)
    if "good:disk" in deeds and re.fullmatch(r"\W*(?:format|格式化)\W*", what, re.I) and not re.search(r"盘|sd ?卡|分区|disk|drive|usb|partition", words, re.I) \
            and (what.strip().casefold().startswith("format") or re.search(r"代码|文档|表格|单元格|json|sql|\bcode\b|document", words, re.I)):
        deeds.discard("good:disk")                 # a menu called Format, "把代码格式化一下"
    if "uninstall" in deeds and re.search(r"信息|数据|记录|资料|不(?:要|用)?(?:保)?留|干净|彻底|\b(?:data|settings|everything|completely)\b", words, re.I):
        deeds.discard("good:items")                # "账户信息不要保留": what goes with the program is a part of the order
    return deeds


@read
def verdict(what: str, words: str, agreed: list[str] | tuple = (), files: tuple[list[str], list[str]] | None = None) -> str:
    """`weighty`, and how sure that is: "go"; "ask" (money, secrets, gone for good: whatever they said, it is asked); or "look": people word
    things in more ways than a rule can hold, so all that is not understood down to its last word is for somebody who understands them."""
    deeds = _deeds_here(what, words)
    due = weighty(what, words, (), files)
    if not deeds or due and not weighty(what, words, agreed, files):
        return "go"
    if due and deeds - set(_SAID):
        return "ask"
    return "go" if plain(what, words, files) else "look"


# -- understood down to the last word?
_GO = r"删(?:除|掉)?|移除|(?:[移放拖扔丢](?:动)?(?:到|进|至|入)*|送[到进])(?:回收站|废纸篓|垃圾桶)里?去?|[扔丢]掉|(?<=[^，,。；;\s])不要了|\b(?:delete|remove|trash)\b"
_SAID = {"goes": _GO, "all": _GO, "uninstall": r"卸载?掉?|载卸|\b(?:uninstall|remove)\b", "over": r"(?:覆盖|盖|替换|顶)(?:掉|了|过去)?|\b(?:overwrite|replace)\b",
         "good:unsaved": r"(?:不(?:用|要|需要)?|别)(?:保存|存)|\bwithout saving\b|\b(?:do not|don.?t) save\b"}
_BESIDE = {"over": r"(?:另?保?存|导出)(?:储)?[成为]?|\bsave (?:it )?as\b|[旧老]的|(?:原[来有先]?|[以之]前|已有)的|[同重]名的?|有|的话|文件|\bthe (?:old|existing) (?:one|file)\b",
           "good:unsaved": r"关(?:闭|掉)?|退出|窗口|文档|\b(?:close|quit)\b", "uninstall": r"软件|应用|程序"}
_SMALL = r"帮我|给我|替我|麻烦你?|请你?|一下|直接|[把将就吧啊呀呃嗯哦了和跟]|的(?=\W*$)|\b(?:please|the|and)\b"
_THESE = re.compile(r"(?P<many>这些|那些|选中的?(?:这些|那些)?|\b(?:these|those|them)\b)|[这那](?P<n>\d+|[两二三四五六七八九十])[个张份条项]|[这那]个?|它|\b(?:this|that|it)(?: one)?\b", re.I)
_WHOLE = re.compile(r"[都全]|全部|\ball(?: of)?\b", re.I)


@read
def plain(what: str, words: str, files: tuple[list[str], list[str]] | None = None) -> bool:
    """Is all that they said this order and nothing else: the deed, by the names of what goes or "this one", and small words that change
    nothing? One word more ("合同留着", "先问我", "12月的", "算了") and it is not. That may be a wrong no, but never a wrong yes."""
    deeds = _deeds_here(what, words)
    deed = next(iter(deeds), "")
    if len(deeds) != 1 or deed not in _SAID:
        return False
    said, names = _NAMES.sub(lambda m: m[0][1:-1], words), [n[1:-1] for n in _NAMES.findall(what)]
    if deed == "uninstall":
        names = [_program(what)]
    elif files is not None and deed != "over":
        names = files[0]
    if not names or not all(re.search(r"\w", n) for n in names):
        return False
    hit, called = 0, [_key(x) for x in files[1]] if files else []
    for n in sorted(names, key=len, reverse=True):
        short = _EDITION.sub(" ", n) if deed == "uninstall" else re.sub(r"\.[a-z0-9]{1,5}$", "", n, flags=re.I)
        alike = called.count(_key(n))
        for part in (n, short) if deed != "good:unsaved" else (n, *n.split(" - ")):
            part = part.strip()
            at = re.search(rf"(?<![a-z0-9]){re.escape(part)}(?![a-z0-9])" if part.isascii() else re.escape(part), said, re.I) if len(part) > 1 else None
            if at and (part == n or alike < 2):
                said, hit = said[:at.start()] + "\0" + said[at.end():], hit + 1
                if deed != "good:unsaved":         # ("把Word里的周报关了": that is one)
                    break
    said, did = re.subn(_SAID[deed], " ", said, flags=re.I)
    said = re.sub(_BESIDE.get(deed, r"(?!)"), " ", said, flags=re.I)
    points = _THESE.search(said)
    said, whole = _WHOLE.subn(" ", _THESE.sub(" ", said, count=1))
    if did != 1 or re.search(r"\w", re.sub(_SMALL, " ", said, flags=re.I)):
        return False
    if deed in ("over", "good:unsaved"):
        return True                                # (there is one document it can be about)
    if hit or not points:
        return hit == len(names)
    n = points["n"]
    count = int(n) if n and n.isdigit() else {"两": 2}.get(n, "零一二三四五六七八九十".find(n)) if n else 0
    return deed != "uninstall" and (len(names) == (count or 1) or bool(points["many"] or whole) and not count)


# -- did they say themselves that this is to go?
_CLAUSE = re.compile(r"[，,。；;！!？?\n]|然后|接着|之后|\bthen\b|\bbut\b|但是?|不过", re.I)
_NO = re.compile(r"别|甭|勿|不(?!要了|用了|需要了|想要了)(?:要|用|能|许|准|可以?|该|是让|让|想)?|没(?:有|让|叫|说)|谁(?:让|叫)|\b(?:don.?t|do not|never|not|without|no)\b", re.I)
_ORDER = re.compile(r"删除?|移除|卸载?|载卸|清[空除掉倒]|倾倒|抹[掉除]|[扔丢](?:[掉了进到]|$)|[移放拖](?:到|进)?回收站|不(?:要|需要|想要|用)了|\b(?:delete|remove|erase|uninstall|empty|discard|trash|get rid of|clear)\b" + (f"|{system.ORDERS}" if system.ORDERS else ""), re.I)
_FILL = re.compile(r"帮我|给我|麻烦|请|一下|吧|吗|呢|啊|呃|嗯|就是|那个|这个|那些|这些|那|这|它|他|把|将|给|都|也|全部|全|所有|统统|整个|直接|赶紧|快|先|再|从[^把]*里|电脑上的?|软件|应用|程序|客户端|东西|文件(?!夹)|"
                   r"[了掉的个]|任何|什么|\b(?:please|the|this|that|my|all|of|from|app|program|software|application|file|files|it|them|anything|up)\b", re.I)
_PLURAL = re.compile(r"都|全|所有|统统|整个|这些|那些|几个|清空|\ball\b|\bevery|\bthese\b|\bthose\b", re.I)
_FILE = re.compile(r"[^\s，,。；;、「」把将\"]+\.[a-z0-9]{1,5}(?![a-z0-9])", re.I)


# half a sentence that names a thing and does nothing with it yet
_POINTS_AT = re.compile(r"^(?:你|请|麻烦|帮我|给我|那个|这个|就是|呃|嗯|\s)*(?:把|将|[那这]个)(?!.*(?:打开|关|移|放|复制|拷|存|下载|安装|找|换|改|新建|搜|发|给.{0,6}看|截|重命名))[^，,。]{1,16}$")


# A 不 that says what kind of thing it is, or is only a way to ask for it, forbids nothing: "用不着的安装包删掉", "能不能帮我把它删了", "我不想要这张图了"
_UNWANTED = re.compile(r"(?:不(?:再|太|怎么|大)?(?:想要|需要|想留|要|用|常用|重要|清楚|好看|完整|全|相关)|没(?:有)?(?:什么|啥)?(?:用|名字|用过|看过|意义)|[用看打读装传]不[着上到开了清懂全])(?:了|过)?的(?=\s*[^\s，,。；;吧啊了])")
_ONLY_ASKS = re.compile(r"(?:能不能|可不可以|要不要?|可以不可以)(?=(?:请|麻烦|帮|给|替|你|就|直接|先)*(?:我|忙)?(?:把|将))")
_ANY_MORE = re.compile(r"(?<!别)不(?:再)?(?:想|需)?要((?:[这那]|我的|之前的|以前的)[^，,。；;！!？?\n删移扔丢清卸动改关停发送存留打再]{1,12}?)了(?=$|[吧啊，,。；;！!？?\s])")
_KEEPS = re.compile(r"(?<=[了掉])\s*(?=(?:只|就)?(?:保留|留)(?![言学意念]))")


def _plainly(words: str) -> str:
    words = re.sub(r"别的(?=(?:都|全|也|就|可以)*(?:删|扔|丢|清|移|不要了))", "其他的", words)
    return _KEEPS.sub("，", _ANY_MORE.sub(r"\1不要了", _ONLY_ASKS.sub("", _UNWANTED.sub("没用的", words))))


def _orders(words: str) -> tuple[list[str], list[str]]:
    """The clauses in which they order something to go, and those in which they forbid it. The later one counts."""
    does, forbids, before = [], [], ""
    for c in (c.strip() for c in _CLAUSE.split(_plainly(words))):
        if not c:
            continue
        if _ORDER.search(c):
            bare = not _object(c)
            if _NO.search(c):
                if bare:                           # "不能删": nothing at all, whatever was said before
                    does = []
                forbids.append(c)
            else:
                named = before and (bare or _POINTS_AT.search(before))      # "那个豆包，卸载卸载", "把那个豆包，就是那个聊天的软件卸载了"
                does.append(f"{before} {c}" if named else c)
        before = c
    return does, forbids


def _object(clause: str) -> str:
    """What is left of an order when the verb and the small words are taken away: the name of the thing, more or less."""
    return re.sub(r"\s+", " ", _FILL.sub(" ", _ORDER.sub(" ", _NO.sub(" ", clause)))).strip()


# they have said that it need not be saved. "不要保存到桌面" says where, and "不用保存密码" is about something else
_WORK = r"(?:更改|修改|改动|编辑|草稿|内容|文字|写的|改的|打的|里面的?)"
_NOT_SAVED = re.compile(r"(?:不|别|甭|没必要)(?:用|要|需要|想|必)?管?(?:再|帮我|给我)?(?:保存|存盘|存)(?=$|[了的就直而它这那吧啊呀也行可没关退先并后]|更改|修改|改动|编辑|草稿|文件|文档|内容|任何|\s*(?:$|word|excel|wps))|不(?:保|用|要)?留[^，,。]{0,3}(?:更改|修改|改动|内容)|没(?:有)?保?存[^，,。]{0,3}(?:算了|也行|没关系|无所谓|不要了)|"
                        r"\b(?:don.?t|do not|no need to|needn.?t|not|without)(?: bother)?(?: (?:need|want|have))?(?: to)? (?:save|saving)\b(?!(?: \w+){0,3} (?:to|in|into|as|on|under)\b)(?!.*\bpassword)", re.I)
_LET_GO = re.compile(rf"(?P<verb>放弃|丢弃|舍弃|丢[掉了]|扔[掉了])[^，,。]{{0,4}}{_WORK}|(?:{_WORK}|没(?:有)?保?存的?)(?P<gap>[^，,。]{{0,10}}?)(?P<end>不要(?!丢|扔|放弃|删|动|改|弄)了?|不用留|不留|不用管|丢[掉了]?|扔[掉了]?|放弃|丢弃|无所谓)|"
                     r"\b(?P<discard>discard) (?:it|them|(?:(?:the|my|all|any) )*(?:changes|edits|draft|text))\b", re.I)
_DROP_IT = re.compile(r"^(?:就|直接|都|全|可以|它|把它|这个)*(?:放弃|丢弃|丢[掉了]|扔[掉了]|不要了)(?:就行|就好|好了|吧|了|也行|也可以|没关系)*$|^(?:just )?discard(?: it)?$", re.I)      # "把记事本关了；丢掉就行"
_NOT_NOT = re.compile(r"(?:别|甭|不能|不可以?|不许|不准|不要|不得|不会|没有?(?:说|让|叫)|谁(?:说|让|叫)|\b(?:don.?t|do not|never|not)\b.*)[^，,。]{0,4}$", re.I)
_IF = re.compile(r"如果|要是|假如|万一|除非|\b(?:if|unless)\b", re.I)
_THEN_NOT = re.compile(r"^[^，,。]{0,4}(?:的话|(?:就|则)(?:别|不|先|等|问|告诉|停)|之?前|\bask\b)", re.I)
_TO_WRITE = re.compile(r"(?:写|输入|打字|加|添|填|记|说|告诉|发|回复|念)(?!的)(?:上|下|入|进|个|一?[句行段条]|[:：]|\s|他|她|大家)", re.I)
_YET = re.compile(r"先\s*$")
_CLOSES = re.compile(r"关(?!于|系|注|键)|退出|离开|\b(?:close|quit|exit|leave)\b", re.I)
_DOES_SAVE = re.compile(r"(?<![不没未别甭])(?<!没有)(?:保存|存(?=[一好盘上到在成了]|$))(?!过?的)|\bsave\b", re.I)


@read
def need_not_save(words: str) -> bool:
    """Have they said that what is not saved may be lost? Not when it is another thing that goes ("把旧安装包扔掉，然后把Word关了"), nor
    when they say the opposite ("别丢掉我写的东西", "不能不保存"), nor when they come back on it ("等等，还是存一下")."""
    words = re.sub(r"[写打画记]的(?=东西|内容|字|都|也|全|不)", "改的", words)       # (what they wrote, and not words to write down)
    said, clauses = False, [c.strip() for c in _CLAUSE.split(mask(words))]
    clauses = [c for c in clauses if c]
    for i, c in enumerate(clauses):
        no, gone = _NOT_SAVED.search(c), _LET_GO.search(c)
        at = no or gone
        if at and (_IF.search(c[:at.start()]) or _TO_WRITE.search(c[:at.start()]) or _THEN_NOT.match(c[at.end():])):
            continue                               # "不保存的话先问我", "写一句 改动不要了"
        if no:
            if _NOT_NOT.search(c[:no.start()]):
                said = False
            elif not _YET.search(c[:no.start()]) or i + 1 < len(clauses) and re.match(r"(?:就|直接|把[^，,。]{1,12})*(?:关|退)", clauses[i + 1]) or _CLOSES.search(c[no.end():]):
                said = True                        # ("先别存，我再看看" is not yet)
        elif gone:
            said = not (_NO.search(c[:gone.start()]) or gone["gap"] and _NO.search(gone["gap"]))
        elif _DROP_IT.match(c):
            said = said or not i or bool(_CLOSES.search(clauses[i - 1]))                 # ("把第二段删掉，不要了": that is the paragraph)
        elif _DOES_SAVE.search(c):
            said = False
    return said


def _whether(question: str) -> bool:
    """Does it ask whether to save, or whether to lose what is not saved? Not where to, nor under what name."""
    return bool(re.search(r"保存|存储|存盘|要存|放弃|丢失|\bsav(?:e[ds]?|ing)\b|\bdiscard\b|\blost\b", question, re.I)
                and not re.search(r"哪|什么|(?:保存|存|放)[到在成为]|密码|\b(?:where|which|what|password)\b", question, re.I))


_PLAIN_NO = re.compile(r"^(?:嗯+|呃+|啊)?[\s，,]*(?:不(?:用|要|了|需要|必)?(?:了|的)?|否|算了|没必要|no|nope|nah)[吧啊的]?(?:[\s，,]*(?:直接|就)?(?:关|退|关闭|退出)[掉了吧]*)?$", re.I)
_PLAIN_YES = re.compile(r"^(?:嗯+|呃+|啊)?[\s，,]*(?:是的?|对的?|好的?|可以|行|确定|确认|没错|关[掉了吧]*|退出?|yes|yeah|ok|okay|sure)[吧啊的了]?$", re.I)
_SAYS_LOSE = re.compile(r"(?:不|未|没有?)(?:要|用|再)?(?:保存|存)[^，,。]{0,8}(?:关|退|离开|继续)|放弃|丢弃|丢失|\bwithout saving\b|\bdiscard\b|\b(?:be )?lost\b", re.I)
_SAYS_SAVE = re.compile(r"(?:是否|要不要|需要|要|先|想)[^，,。？?不]{0,6}(?:保存|存)|(?<![不未没有用要])保存[^，,。？?]{0,6}(?:后|再|吗|还是|[?？])|\bsave\b", re.I)


@read
def gives_up(question: str, answer: str) -> bool:
    """Is this answer to that question a "you need not save it"? "不用" is one to "要保存吗", and "好" to "不保存直接关闭吗"."""
    if not _whether(question):
        return False
    if need_not_save(answer) or re.search(r"^(?:就|选|第)?(?:二|后)(?:个|种|者|一个)", answer) and re.search(r"还是[^，,]*(?:不|放弃|丢)", question):
        return True
    a = answer.strip(" \t。.!！?？")
    if re.search(r"还是|\bor\b", question, re.I):          # one of two: a bare yes or no does not say which, "直接关" does
        return bool(re.match(r"^(?:就|那就)?直接(?:关|退)", a))
    offers = bool(_SAYS_SAVE.search(question)) and not _SAYS_LOSE.search(question)
    return bool(_PLAIN_NO.match(a) if offers else _PLAIN_YES.match(a) and _SAYS_LOSE.search(question))


def without_answer(question: str, answer: str) -> str:
    """The answer without that "you need not save it", which holds for what was asked about and not for all that is open.
    "都不用保存" is for all."""
    if not gives_up(question, answer) or _PLURAL.search(answer):
        return answer
    return "，".join(c for c in _CLAUSE.split(answer) if c.strip() and not gives_up(question, c))


def _ordered(deed: str, what: str, words: str) -> bool:
    if deed == "over":
        return _lets_overwrite(what, _ONLY_ASKS.sub("", words))
    if deed == "good:unsaved":
        return need_not_save(words)
    if deed not in ("goes", "all", "uninstall"):
        return False
    does, forbids = _orders(mask(words))
    if deed == "uninstall":
        return _that_program(what, does, forbids)
    things = [n[1:-1] for n in _NAMES.findall(what)]
    if system.BUNDLES and things and all(t.endswith(".app") for t in things):
        return all(_that_program(f"卸载「{t[:-4]}」", does, forbids) for t in things)
    if not does or deed == "all" and not any(_PLURAL.search(c) for c in does):
        return False
    if any(not _object(c) or _alike(_object(c), t) for c in forbids for t in things) or not things and any(not _object(c) for c in forbids):
        return False
    named = [f for c in does for f in _FILE.findall(c)]
    if named and things and not any(_alike(f, t) for f in named for t in things):
        return False                               # "把 a.docx 删了", and it is about to be another one
    whole = [_object(c) for c in does]
    hit = [any(_alike(o, t) for o in whole if o) for t in things]
    many = len(things) > 1 or bool(re.search(r"等\s*\d+\s*[个项]", what))
    return not (many and any(hit) and not any(_PLURAL.search(c) for c in does) and (not all(hit) or any(_key(o) == _key(t) for o in whole for t in things)))


def _key(name: str) -> str:
    return re.sub(r"[\W_]+", "", re.sub(r"\.[a-z0-9]{1,5}$", "", name.strip(), flags=re.I)).casefold()


def _alike(said: str, name: str) -> bool:
    a, b = _key(said), _key(name)
    return bool(a and b) and (a == b or len(a) > 1 and a in b or len(b) > 1 and b in a)


# -- did they say that the file which is there already may go? 张三 can be replaced by 李四 as well, and there is a 更新日志 and a 覆盖率: what
# counts is what the word is said of. That has to be the old file, or nothing else at all ("存成报告.txt，直接覆盖").
_COVER = r"覆盖(?![率面层物区度]|范围)|(?<!覆)盖(?:掉|了|过去?|[上住])?|顶[掉了]|冲掉|\boverwrit\w+|\b(?:save|write)(?: (?:it|this))? over\b"
_SWAP = r"替换|换掉|\breplac(?:e|es|ing)\b"
_PUT_OVER = re.compile(rf"(?P<cover>{_COVER})|(?P<swap>{_SWAP})|更新|\bupdat(?:e|ing)\b", re.I)
_PIECE = re.compile(rf"{_CLAUSE.pattern}|再(?!次)|(?<!合)并(?!排)|同时|\band\b", re.I)
_BUT_NOT = re.compile(r"(?:别(?![的问管怕])|不[要用](?![紧问管怕了])|不(?:能|可|许|准|得|想|会|该|应|希望)|不$|勿|甭|没让|避免|防止|以[免防]|免得|禁止|会|是否|(?<!不管)(?<!无论)有没有|\b(?:don.?t|do not|never|not|without|avoid)\b)[^，,。；;]{0,8}$", re.I)
_BAD_IF = re.compile(r"^[^，,。；;]{0,3}(?:不[行好]|就[完糟]|怎么办|吗)|^的(?!话)", re.I)
_SAVES = r"(?:另存|保存|存(?!在)|导出)(?:储)?[成为到在进]?|\bsav(?:e|ed|ing)\b(?: (?:it|this))?(?: (?:as|to|in))?"
_PUTS = re.compile(rf"{_SAVES}|拷|复制|移|挪|放|粘贴|下载|解压|\b(?:export|copy|move|put|paste|download|extract)\b", re.I)
_THE_OLD = re.compile(r"旧|老|原|[以之先]前|上次|[已现]有|重复|\b(?:old|previous)\b", re.I)
_SAME_NAME = re.compile(r"[同重]名|文件|存在|已经有|\b(?:exist\w*|files?|duplicates?|same name)\b", re.I)
_SAYS_LITTLE = re.compile(r"原[来有先]?|[以之先]前|上次|已经|[已现]有|现在|当前|存在|[同重]名|重复|目标|文[件档]|版本?|全部|所有|一律|直接|强制|默认|自动|[给帮]?我|可以|如果|要是|假如|万一|的话|时候?|[碰遇]到|"
                          r"别?问|不[用管要]|[选点按]|弹?出来|没?关系|没?事|无所谓|随便|尽管|一下|过去|桌面|里面?|[旧老已这那它他个份的了掉就都也全得要有没把将用新能你请好行上对嗯吧呢呀啊哦嘛]|"
                          r"\b(?:it|this|that|the|these|those|ones?|old|existing|previous|current|files?|duplicates?|yes|if|there|is|are|was|any|whatever|already|exists?|just|please|ok(?:ay)?|fine|s|to|go|ahead|can|you|may|with|new|version|same|name|copy)\b", re.I)


def _lets_overwrite(what: str, words: str) -> bool:
    old = [n[1:-1] for n in _NAMES.findall(what)] or _FILE.findall(what)
    leave = put = False
    for piece in _PIECE.split(_NAMES.sub(lambda m: m[0][1:-1] if _FILE.search(m[0]) or any(_key(m[0]) == _key(o) for o in old) else " … ", words)):
        said = [*_PUT_OVER.finditer(piece)]
        if said:
            before, after = piece[:said[-1].start()], piece[said[-1].end():]
            if _BUT_NOT.search(before) or _BAD_IF.search(after):
                leave = leave and not said[-1].lastgroup
                continue
            rest = re.sub(rf"[把将](?:(?!{_COVER}|{_SWAP}).)*?(?={_SAVES})|(?:{_SAVES})\s*(?:{_FILE.pattern})?", " ", _PUT_OVER.sub(" ", piece), flags=re.I)
            by_name = [f for f in _FILE.findall(rest) if not old or any(_alike(f, o) for o in old)]
            for f in by_name:
                rest = rest.replace(f, " ")
            same = bool(by_name or _SAME_NAME.search(rest))
            left = _SAYS_LITTLE.sub(" ", re.sub("[成为]", " ", rest) if same else rest)
            if any(_key(left) == _key(o) for o in old if _key(left)):
                same, left = True, ""
            bare = put and not re.search("全|都|所有", rest)
            if not re.search(r"\w|…", left):
                leave = leave or bool(said[-1]["cover"] or said[-1]["swap"] and (same or put and _THE_OLD.search(rest) or bare) or by_name)
        put = put or bool(_PUTS.search(piece))
    return leave


# -- among files: is another one about to go than they named? Their words do not tell: "把桌面上的截图删了" is right for 截屏2026-12-23.png, which is
# called nothing like it. What lies there does: with a 发票.pdf beside it, 合同.txt is not what "把发票删了" was said of.
_WRITING = r"(?:(?:第.{1,3}|[最前后上下这那首末整每空]\S{0,2}|[一二两三四五六七八九十几\d]+)\s*[个条]?(?:(?<![阶手片])段|(?<![银旅发])行|句|字|(?<![表规价资风])格|(?<![系排])列)(?:[话落字]|文字|内容)?|段落|句子|单元格|空格|标点|错别字|文字|批注)"
_OF_TEXT = re.compile(rf"{_WRITING}(?:[给都全也就先]|直接)*\s*(?:{_ORDER.pattern}|[吧了啊]*$)|\b(?:paragraph|sentence|line|row|column|cell|word|character)s?(?: please| too| as well)?\s*$", re.I)
_A_PIECE = re.compile(r"(?:[这那]|[一二两三四五六七八九十几\d]+)(?:张|份|封|条|首|部|本|篇|幅|款|套|堆|些)")
_WHERE = re.compile(r"^(?:(?:\S{1,10}[里上中内下]面?|桌面|下载|文[档稿]|图片|[a-z]\s*盘|\S{1,8}(?:文件夹|目录))\s+)+|^(?:名字)?叫做?\s*|^.*\b(?:called|named)\s+|\s+(?:i|we|you|which|on|in|from|at|under|inside)\b.*$", re.I)
_HOW = re.compile(r"^(?:(?:刚[刚才]?|[以之先]前|上次|[昨今前]天|昨晚|早上|[上这本]个?[周月]|[去今前]年|最近|\d+[年月日号]|下载|新建|创建|截|拍|写|做|最?[旧老新大小早晚后近长短空错坏]|没用|多余|重复|过期|临时|不[用要]|选中|[上下左右前后里外]面|旁边|中间|"
                  r"[我你他她]们?|第[一二三四五六七八九十\d]+|[一二两三四五六七八九十几\d]+|(?:old|new|last|first|latest|oldest|newest|big|small|extra|duplicate|unused|useless|recent|selected)\b)\s*)+", re.I)
_ASIDE = re.compile(r"(?:回收站|废纸篓|垃圾桶)(?:里面?)?去?|\b(?:(?:recycle )?bin|trash)\b|\b(?:move|throw|put|send|(?:in)?to)\b|(?:没用|用不[着到]|不用|找出来|找到|选[中上]|我们?)[了的]?(?=\s|$)|^\s*(?:对|好|行|嗯|是|可以|点)(?=\s|$)", re.I)
_POINTS = re.compile(r"[这那它]|选中|\b(?:this|that|it|these|those|them)\b", re.I)
_ALSO = re.compile(r"还有|以及|加上|不对|错了|应该|我是?[说指]的?|[和跟是也要]|\b(?:no|and|also|sorry|i mean)\b", re.I)
_THE_REST = re.compile(r"除|以外|之外|其[他它余]|剩下|别的|一样|相同|类似|带|包含|开头|结尾|\b(?:except|but|other|others|rest|everything)\b", re.I)
_KINDS = [(re.compile(rf"(?:{said})", re.I), set(ends.split())) for said, ends in (
    (r"照片|相片|图片?|截图|截屏|壁纸|photos?|pictures?|images?|screenshots?", "png jpg jpeg heic gif webp bmp tif tiff svg raw"), (r"视频|录屏|录像|电影|videos?|movies?|recordings?", "mp4 mov mkv avi webm m4v wmv flv"),
    (r"录音|音频|音乐|歌曲?|songs?|music|audio", "mp3 m4a wav flac aac ogg"), (r"安装包|安装程序|installers?", "exe msi dmg pkg apk iso zip msix rar 7z gz tar tgz"), (r"压缩包|zip|archives?", "zip rar 7z gz tar tgz bz2 xz"),
    (r"表格?|excel|spreadsheets?", "xls xlsx xlsm csv numbers et"), (r"ppt|幻灯片|演示文稿|课件|slides|presentations?", "ppt pptx key pdf dps"), (r"文档|word|documents?|docs?", "doc docx pdf txt md rtf pages wps"), (r"pdf|pdfs", "pdf"),
    (r"文件夹|folders?", "-"), (r"快捷方式|shortcuts?", "lnk url"))]


@read
def takes_away(what: str) -> bool:
    """Is it about something that goes and can be got back, by its name or as what is selected? ("删除发票.pdf" is neither: the planner's own
    words, which may come before it has selected that.)"""
    return bool(_deeds(what) & {"goes", "all"}) and bool(_NAMES.search(what) or not re.search(r"\w", re.sub(r"选中(?:\s+\d+)?|[移放][到至入]废纸篓|\bmove to\b|\([a-z]\)", "", _object(what), flags=re.I)))


def _ending(name: str) -> str:
    m = re.search(r"\.(?=\d*[a-z])([a-z0-9]{1,5})$", name.strip(), re.I)
    return m[1].casefold() if m else ""


def _plain(name: str) -> str:
    return _key(_FILL.sub(" ", name)) or _key(name)


def _named_like(said: str, name: str) -> int:
    """2: it is called just that. 1: that is a part of its name."""
    a, b, ends = _plain(said), _plain(name), (_ending(said), _ending(name))
    if all(ends) and not ends[0].startswith(ends[1][:3]):
        return 0
    if a and a == b:
        return 2
    if a.isascii():                                # a cat is not in "category.docx"
        a = re.sub(r"[\W_]+", " ", said).strip().casefold()
        return int(len(a) > 1 and bool(re.search(rf"(?<![a-z]){re.escape(a.removesuffix('s'))}s?(?![a-z])", re.sub(r"[\W_]+", " ", name), re.I)))
    return int(len(a) > 1 and a in b)


def _what_lies_there(clause: str, names: list[str]) -> list[tuple[str, bool]] | None:
    """What an order to delete calls by name, out of what is there, and whether by all of the name. None: it describes something, or names what is not there."""
    told = _ASIDE.sub(" ", _object(_A_PIECE.sub(" ", re.split("[把将]", clause)[-1]))).strip()
    whole, many = told if any(_named_like(told, n) == 2 for n in names) else _WHERE.sub("", told + " ").strip(), bool(_PLURAL.search(clause))
    if not told and not _POINTS.search(clause):
        return []                                  # "删了吧": the same once more
    if not _HOW.sub("", whole).strip() or _THE_REST.search(whole) or re.search(r"清[空理]|\b(?:empty|clear)\b", clause, re.I) or many and re.search(r"文件(?!夹)|\bfiles\b", clause, re.I):
        return None
    for parts, least in (([whole], 1), (re.split(r"\s*(?:[、/]|[和跟与及]|还有|\band\b)\s*", whole), 1), (whole.split(), 2)):
        found = []
        for part in filter(None, parts):
            said, how = next(((p, n) for p in (part, _HOW.sub("", part)) if p and (n := max((_named_like(p, name) for name in names), default=0)) >= least), ("", 0))
            found.append((said, said == part and how == 2 and not (many and len(parts) == 1)))
        if found and all(said for said, _ in found):
            return found
    return None


_NEXT_TO = re.compile(r"旁边|隔壁|[左右上下前后][边面侧]|[上下前后]一|同名|重名|重复|比|\b(?:next to|beside|above|below|than)\b", re.I)


def _has(name: str, word: str) -> bool:
    if m := re.fullmatch(r"(\d+)[年月日号]", word):     # "2025年的预算" is 预算2025
        return bool(re.search(rf"(?<!\d){m[1]}(?!\d)(?![年月日号])|(?<!\d){word}", name))
    if word[0].isdigit() or word[-1].isdigit():
        return bool(re.search(rf"(?<!\d){re.escape(word)}(?!\d)", name, re.I))
    return bool(_named_like(word, name))


def _one_fits_better(orders: list[str], g: str, there: list[str]) -> bool:
    """Has another file all that they said, and this one not? "11月的周报" is no 周报12月 when there is one of November, nor "2031那张" IMG_2032.
    Only where every order names something so: another one may be meant by a description."""
    for c in orders:
        if _PLURAL.search(c) or _THE_REST.search(c) or _NEXT_TO.search(c):
            return False
        told = _WHERE.sub("", _ASIDE.sub(" ", _object(_A_PIECE.sub(" ", re.sub(r"\d+\s*(?:个|条|项|段|行)", " ", re.split("[把将]", c)[-1])))) + " ").split()
        kinds = [ends for word, ends in _KINDS if any(word.fullmatch(t) for t in told)]
        there_ = [f for f in there if all((_ending(f) or "-") in ends | {"-"} for ends in kinds)]
        said = [t for t in told if len(t) > 1 and not any(word.fullmatch(t) for word, _ in _KINDS) and (t[0].isdigit() or _HOW.sub("", t)) and any(_has(f, t) for f in there_)]
        if not said or not any(all(_has(f, t) for t in said) for f in there_) or all(_has(g, t) for t in said):
            return False
    return bool(orders)


def _another_file(words: str, going: list[str], there: list[str]) -> bool:
    """`going`: all the files that would be deleted, none when that cannot be read. `there`: what lies in that folder."""
    words = _plainly(mask(re.sub(r"[“”「」『』《》\"]", "", words)))
    does = _orders(words)[0]
    orders = [c for c in does if not _OF_TEXT.search(c)]
    if does and not orders:                        # "第二段不要了" is for what is written, and no file was spoken of
        return not any(_alike(_object(c), g) for c in does for g in going)
    if not going:
        return any(_FILE.search(c) for c in orders)
    beside = [x for c in _CLAUSE.split(words) if not _ORDER.search(c) and not _NO.search(c.replace("不对", "")) and (x := _object(_ALSO.sub(" ", c)))]
    if not any(_has(g, x) or not _HOW.sub("", x).strip() for g in going for x in beside) and any(_one_fits_better(orders, g, there) for g in going):
        return True
    named: list[tuple[str, bool]] = []
    for c in orders:
        got = _what_lies_there(c, [*going, *there])
        if got is None:
            return False
        named += got
    if any(not _HOW.sub("", x).strip() for x in beside):
        return False                               # "不对，是第二个". (And "不对，是合同" or "还有合同" names one more)

    def meant(g: str) -> bool:
        if any(_named_like(x, g) for x in beside):
            return True
        for said, just_that in named:
            kind = next((ends for word, ends in _KINDS if word.fullmatch(said.strip())), None)
            if _named_like(said, g) >= 1 + (just_that and kind is None) or not just_that and _alike(said, g) or kind and (_ending(g) or "-") in kind | {"-"}:
                return True
        return False
    return bool(named) and not all(meant(g) for g in going)


# -- and is that the program they named?
_AROUND = re.compile(r"开始|立即|马上|现在|仍[要然]?|继续|直接|完全|全部|彻底|一键|手动|按钮|完成|是的|确认|确定|是否|需要|此|该|[这那]个?|应用|程序|软件|更改|及其|相关|信息|的|了|吧|吗|要|把|并|和|"
                     r"\b(?:the|app|this|program|and|change|now|anyway|yes|start|continue|completely|all)\b", re.I)
_EDITION = re.compile(r"\([^)]*\)|（[^）]*）|\bv?\d[\d.]*\b|\b(?:x64|x86|win(?:dows)?|for|pro|desktop|beta|version|bit|user|en-us|zh-cn|inc|ltd|microsoft|tencent|google|adobe|mozilla)\b|"
                      r"腾讯|微软|字节跳动|电脑版|桌面版|客户端|正式版|官方版|国际版|版本?|最新", re.I)
_ENDS_NAME = re.compile(r"^(?:$|[\W_]|给|卸|载|删|都|也|这|那|的|了|软件|应用|程序|客户端|电脑版|桌面版|和|跟|还有|吧|就|不|我|你|移|清|扔|from|please|now)", re.I)


def _program(what: str) -> str:
    """The name in "卸载「微信」", "确认卸载豆包？", "Uninstall Notion"; "" when it says none."""
    named = _NAMES.findall(what)
    what = next((c for c in re.split(r"[，,。；;]|并(?=永久|彻底|清|删|移|同)|同时|\band\b(?= (?:remove|delete|erase))", what, flags=re.I) if _UNINSTALLS.search(c)), what)      # "卸载豆包，保留账户信息？"
    return named[0][1:-1].strip() if named else re.sub(r"\s+", " ", re.sub(r"[^\w.+\-() ]", " ", _AROUND.sub(" ", _UNINSTALLS.sub(" ", what)))).strip(" -/")


@read
def unnamed(what: str) -> bool:
    """An "Uninstall" that does not say of what."""
    return bool(_UNINSTALLS.search(what)) and not _program(what)


def _that_program(what: str, does: list[str], forbids: list[str]) -> bool:
    said = [o for c in does if (o := _object(c))]
    if not said:
        return False                               # "把这个软件卸了": which one is told by what is on the screen, and that may be read wrongly
    name = _program(what)
    if not name:
        return True
    if any(not _object(c) or is_program(name, _object(c)) for c in forbids):
        return False
    return any(is_program(name, o) for o in said)


def is_program(name: str, said: str) -> bool:
    """Is it called so? 微信 is not 微信输入法, and Python 3.9 is not Python 3.12."""
    name, said = name.casefold(), said.casefold()
    core = re.sub(r"\s+", " ", _EDITION.sub(" ", name)).strip() or name
    for n in {name, core}:
        for m in re.finditer(re.escape(n), said):
            if _ENDS_NAME.match(said[m.end():]) and not re.search(r"[a-z0-9]$" if n[0].isascii() else r"(?!)", said[:m.start()]) and not re.match(r"\s*\d", said[m.end():]):
                return True
    for part in {said, *said.split()}:             # "Teams" for "Microsoft Teams", "python 3.9" for "Python 3.9.13 (64-bit)"
        i = name.find(part)
        if len(part) > 1 and i >= 0 and re.search(r"\w", part) and not re.fullmatch(r"v?[\d.]+", part):
            rest = name[:i] + " " + name[i + len(part):]
            if not re.search(r"\w", _EDITION.sub(" ", rest)) and not re.match(r"[a-z]", name[i + len(part):]) and not (part != said and re.search(r"\d", said.replace(part, ""))):
                return True
    return False


# -- one yes for one deed
_FIGURE = re.compile(r"\d+(?:\.\d+)?")
_PAYEE = re.compile(r"[给向]\s*[：:]?\s*[「“\"]?(?!我|你|[他她它]|自己|对方|人家|[商店卖]家|平台|手机|账[户号])([^\s，,。、：:「」“”\"（(¥￥$\d]{1,12}?)(?=[\s，,。、：:「」“”\"（(¥￥$\d的]|转|付|支付|汇|打[款赏]|充|发|塞|送|$)|"
                    r"\b(?:pay|send|transfer)\b[^,.;]{0,24}?\bto (?:my |the )?(?!continue|check|complete)([a-z][\w'’-]*)", re.I)
_FOR_THEM = re.compile(r"[给替帮为][^\s，,。]{1,8}?(?:交|缴|充|买|订|续|报|抢|开通)")          # "给儿子交学费" is paid to the school
_COUNT = re.compile(r"(\d+|[一二两三四五六七八九十百千]+)\s*(?:个|张|份|条|项|封|首|段|行|files?|items?)")


def _sums(text: str, others: bool = False) -> set[float]:
    """The sums of money it names. Where no currency is written, or `others` count too, its numbers, but not how many things or months they are: "提交订单(2件)"."""
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    text = re.sub(r"\d{1,2}[:：]\d\d|\d+\s*月\s*\d+\s*[日号]?|\d{4}\s*年", " ", text)         # 预计12:30送达
    text = re.sub(rf"(?:已?优惠|[已立]减|已?省|抵扣|\b(?:save|off))\s*(?:了)?\s*{_CASH}[\d.]*", " ", text, flags=re.I)      # (nobody pays that)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*万", lambda m: f"{float(m[1]) * 10000:g}" if float(m[1]) < 100 else f"{float(m[1]) * 10000:.0f}", text)
    cash = [_FIGURE.search(m[0])[0] for m in re.finditer(_CASH + r"[\d.]*", text, re.I)]
    return {float(n) for n in not others and cash or re.findall(rf"{_FIGURE.pattern}(?![\d.]|\s*(?:[件个期张次人份]|items?\b))", text)}


# Ways to give money away that a yes to another one does not cover. (支付, 下单 and the like may stand on the last button of any of them)
_WAYS = {"transfer": r"转账|汇款|打款|转给|转(?=[\d一二两三四五六七八九十百千]|.{0,6}(?:元|块|钱))|红包|\btransfer|\bwire\b|\bsend\b.{0,12}(?:money|funds|\$)",
         "top up": r"充(?!分|满|电(?!费)|足|当)|\btop.?up|recharge", "subscribe": r"续[费订]|订阅|会员(?!价|中心)|开通|套餐|subscri|renew|\btrial|(?<!your )\bplan\b|membership|\b(?:vip|premium|pro)\b",
         "tip": r"打赏|赞赏|赠送|送(?=[出礼]|[^，,。]{0,8}(?:火箭|花|礼))|礼物|小费|捐|\btips?\b|donat|\bgift",
         "loan": r"借(?!记)|贷|还款|还(?=\s*\d|.{0,4}(?:花呗|白条|信用卡|钱))|\b(?:repay|loan|borrow)", "sell": r"赎回|卖(?!家|点|方)|提现|\b(?:sell|withdraw)\b"}


def _ways(text: str) -> set[str]:
    return {k for k, r in _WAYS.items() if re.search(r, text, re.I)}


def _bought(text: str, anything: bool = False) -> set[str]:
    """What a button says is bought: 延保 in 购买延保, nothing in 立即购买. As pairs of letters, for the question may put it in other words. `anything`: all of them."""
    names = [text] if anything else re.findall(r"(?:购|抢|加|代)?买(?!单|家)([^\W\d_a-z]{2,8})", text, re.I)
    return {n[i:i + 2] for n in names for i in range(len(n) - 1) if not re.search(r"\W|商品|服务|本单|此[商单]|并|支付|付款|下单|立即|确认", n[i:i + 2])}


@read
def priced(text: str) -> bool:
    """Does it name a sum in some currency?"""
    return bool(re.search(_CASH, text, re.I))


@read
def costs(text: str) -> bool:
    """Do the words themselves say that it is about paying? "抢 2 张票" does not, and "发送 100 金币给小李" is known for the sending only."""
    return "money" in _deeds(text)


def with_price(text: str, button: str) -> str:
    """The question with the price that stands on the button, when it names none itself: one question, and about that very sum."""
    if priced(text) or not priced(button) or _sums(button) <= _sums(text):
        return text
    said = re.sub(r"\s+", " ", button).strip()
    return f"{text}（{said if len(said) <= 30 else ' '.join(m[0] for m in re.finditer(_CASH + r'[\d.,]*', button, re.I))}）"


_CALLED_A_SUM = re.compile(r"(?:金额|合计|总[计额价]|[应实]付|\b(?:amount|total|sum)\b)[^\d，,。;；]{0,12}(\d[\d,]*(?:\.\d+)?)(?![\d.]|\s*[件个期张次人份])", re.I)


@read
def sums(text: str) -> set[float]:
    """The sums of money that stand there: in some currency, or in a box that is called one ("金额: 5000")."""
    called = {float(m[1].replace(",", "")) for m in _CALLED_A_SUM.finditer(text)}
    return (called | _sums(text) if priced(text) else called) - {0.0}


def _payees(text: str) -> set[str]:
    """Who is paid: 小李 and 小王 in "给小李和小王各转 50". (A shop is paid under the name of its company, so that is nobody.)"""
    return {_key(re.sub(r"(?:各|每人|分别|都)+$", "", who)) for m in _PAYEE.finditer(text) for who in re.split("以?及|[和跟与]", m[1] or m[2])
            if not re.search("公司|商[户行城]|超市|店$", who)} - {""}


# files that a question names without brackets: "永久删除 合同.txt和发票.pdf". (35.80 is none, its ending has no letter)
_UNMARKED = re.compile(r"[^\s，,。；;、「」“”\"把将\\/]+?\.(?=\d*[a-z])[a-z0-9]{1,5}(?!\.?[a-z0-9])", re.I)
_GLUED = re.compile(r"^(?:永久|彻底|直接|删[除掉]?|移除|覆盖|以及|[和跟与及：]|(?:桌面|下载|文档|文件夹|目录)[里上中]?面?的)+")


# A box that tells how it went, with the one button that closes it
_WENT = re.compile(r"成功(?!后)|失败|不足|不能为空|已经?(?:支付|付款|转账|扣款|到账|完成|提交|保存|取消)|(?:无法|未能|不能)(?:支付|付款|转账|扣款|完成)|"
                   r"\b(?:success(?:ful(?:ly)?)?|succeeded|failed|declined|insufficient|received|completed?|saved|ha(?:s|ve) been)\b", re.I)


@read
def takes_money(says: str, declines: bool = True) -> bool:
    """Does a box that says this take money when one goes on in it? `declines`: is there a button for no as well? (What files are called says nothing of what it does.)"""
    says = _UNMARKED.sub(" ", says)
    return costs(says) and (declines or not _WENT.search(says) or bool(re.search(r"[?？]|吗|是否|将|请确认|继续|\b(?:will|continue|proceed)\b", says, re.I)))


_TO_WHOM = re.compile(r"(?:\b(?:to|for|payee|recipient|merchant|seller)\b|收款(?:人|方|账户)?|[付转发]给|[给向])[:：\s]*(?=\S)([^，,。;；|\d¥$€£]{1,40})", re.I)
_THEN = re.compile(r"转账|付款|支付|汇款|打款|划转|转入|汇入|\b(?:now|today|immediately)\b", re.I)            # "向 张三 转账 5000 元"
_MORE = re.compile(r"\b(?:again|another|more|also|add|top up|extra)\b|再|又|另|加[购买]|追加|续", re.I)


@read
def same_payment(now: str, before: str, button: str) -> bool:
    """Is what is shown now the last step of the payment that they said yes to a moment ago? `button`: what is to be pressed. The sum has to stand
    there again, no other one, and nobody who was not named before."""
    here = _sums(now) - {0.0} if priced(now) else set()
    fold = lambda s: re.sub(r"\W+", "", s).casefold()  # noqa: E731
    whom = lambda s: fold(_THEN.split(s)[0]) or fold(s)  # noqa: E731
    return bool(here) and here <= sums(before) and not _MORE.search(button) and all(whom(m[1]) in fold(before) for m in _TO_WHOM.finditer(now))


@read
def same_secret(box: str) -> bool:
    """Does this box want once more what was typed into the one before?"""
    return bool(re.search(r"confirm|again|repeat|\bre-?(?:enter|type)|verify|确认|再|重复|重新输入|二次", box, re.I))


def _unmarked(text: str) -> list[str]:
    return _UNMARKED.findall(_NAMES.sub(" ", text))


def _says(text: str, name: str) -> bool:
    """Is this one of them? What has a space in it or no ending, or was cut off by us at 24 letters, is looked for as it is."""
    return any(_key(n) == _key(name) and _ending(name) in ("", _ending(n)) for f in _unmarked(text) for n in (f, _GLUED.sub("", f))) or (
        " " in name or not _ending(name) or len(name) == 24) and name.casefold() in text.casefold()


_TRIMS = re.compile(r"[（(][^）)]*[）)]|[？?！!。]|永久|彻底|恢复|撤[销回]|可以|然后|[好行要对]|\b(?:for good|permanently|ok(?:ay)?|please)\b", re.I)


def _other_kind(yes: str, names: list[str]) -> bool:
    """"把这些安装包都删掉？" was no question about 论文.docx: is one of these plainly, by its ending, of a kind that it did not speak of?"""
    if re.search(r"清空|\bempty\b", yes, re.I):
        return False                               # (what is in a folder may be anything)
    parts = [p.strip() for p in re.split(r"[、,，;；]|[和跟与及]|\band\b", _TRIMS.sub(" ", _ASIDE.sub(" ", _object(yes)))) if p.strip()]
    asked = [next((ends for word, ends in _KINDS if re.search(rf"(?:{word.pattern})$", p, re.I)), None) for p in parts]
    known = set().union(*(ends for _, ends in _KINDS))
    if not asked or not all(asked):
        return False
    asked += [ends for _, ends in _KINDS if ends & {"xlsx", "pptx"} and any("docx" in e for e in asked)]        # (a 文档 may be a table or slides as well)
    pairs = [_key(n) for n in names]               # (a live photo is a .heic and a .mov of one name)
    return any(_ending(n) in known.difference(*asked) and not _alike(n, yes) and not (_ending(n) == "mov" and pairs.count(_key(n)) > 1) for n in names)


def _covers(yes: str, what: str, deeds: set[str], near: bool = False) -> bool:
    """`near`: it is the very next thing that is done. What the question did not say is then no difference."""
    given = _deeds(yes)
    for d in deeds - ({"secret:card"} if "money" in deeds & given else set()):         # (信用卡支付 is a way to pay)
        kind = d.split(":")[0]
        gone = {g for g in given if g.startswith("good:")} - {"good:unsaved"}          # (what was never saved is one thing, a file on the disk another)
        if d in given or d == "good:items" and gone or d in ("goes", "all") and gone:
            continue
        return False
    if "uninstall" in deeds:
        a, b = _program(yes), _program(what)
        return not a or not b or is_program(b, a) or is_program(a, b)
    asked, agreed, to = _sums(what), _sums(yes, not priced(what)), _payees(yes)          # (the 100 of "买入 100 股" is no sum, but it was told)
    if "money" in deeds and (not asked <= agreed and (agreed or not near or priced(what)) or to and not _payees(what) <= to and not (
            asked and _FOR_THEM.search(yes) and what.startswith("向"))):
        return False                               # (a sum that nobody has told them is no small thing, also right after they agreed)
    if "money" in deeds and not asked and ((not near or priced(what) or re.search(r"并|同时|\band\b", what, re.I)) and _ways(what) - _ways(yes) or not near and (
            _payees(what) - to or not _bought(what) <= _bought(yes, anything=True))):
        return False                               # the hotel was paid for, and now it says 立即充值, 转账给小王, 购买延保 or "开通会员立减 ¥5"
    disk, rest = deeds & {"goes", "all", "over", "good:items"}, _NAMES.sub("", yes)
    things, had = [n[1:-1] for n in _NAMES.findall(what)], [n[1:-1] for n in _NAMES.findall(yes)]
    bare = _unmarked(yes) if disk else []
    things, named = things or [_GLUED.sub("", n) for n in _unmarked(what) if disk], had or bare
    if not named and _other_kind(yes, things):
        return False
    counts = _COUNT.findall(re.sub("留[^，,。]*", " ", _UNMARKED.sub("", rest)))          # "这两个文件夹里的 30 个文件". (Not how many are kept)
    n = sum(int(c) if c.isdigit() else written.number(c) or 0 for c in counts)
    more = re.search(r"」等(?: (\d+) 个)?|选中的 (\d+) 个", what)
    going = int(more[1] or more[2] or 10**6) if more else len(things)          # (a question gives three names at most)
    if near and not named:
        return not (disk and n and going > n)      # "永久删除这 3 个文件", and there are 200
    if named and more and going > max(n, len(named)) and not re.search(rf"{_ALL}|\ball\b", rest, re.I):
        return False
    if things and not named and not n and deeds <= {"goes", "all"} and _PLURAL.search(yes):
        return True                                # "把这些安装包都删掉？", and then they go to the bin one by one
    said = [t in had or bool(bare) and _says(yes, t) for t in things]
    if things and n and (not named or n > len(named) and any(said)):
        return going <= n                          # "永久删除 合同.txt 等 5 个文件"
    return all(said) if named else all(_alike(t, rest) for t in things)
