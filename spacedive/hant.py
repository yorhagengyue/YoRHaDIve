"""Traditional Chinese read as the simplified one that the rules are written in: 刪除 is 删除, and 資源回收筒 the same as 回收站.

Only the characters that some rule asks for are in the table (they come from Windows itself: LCMapStringEx). `letters` keeps the length of a
text, so what is found in it stands at the same place in the text as it was written.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from functools import wraps

_FROM = (
    "丟並亂佈佔併來侷係個們側偺傘備傢傳傾價儅儘優儲兒內兩冊凈凍別刪則剋剛創劃動務勞勣匯區協厲呎員唄唸問啟喫單嗎噹嚮國圍園圓圖執報塊塗壓壞夠夾妳媽學實"
    "寫寶將對導層崗師帳帶幀幣幫幹幾廠廢弔張強彆彈彊彙從復徬徹愛態憑憶應懸戶扺挶捨掛換揮揹搶擇擊據擺敗數斷時暘暫暸曆書會東條棄業極榦槃樂樓標樣機橫檔檢"
    "檯欄權歐歡歲歷歸氣沒沖況浬淨減準滾滿瀏為無煩熱燈燒爾牴狀獲現環畫當疊痲痳發盡監盤瞭確碼祇禮稅種稱穀積穫筆箇節範篩簍簡簽籤約紅納紙級細紹終結給統綁"
    "經綠網緊線編緩縮縯總繆繫繳繼續纔罰義耑聲聽脩腦臉臨臺與舉舊萬蓋藍處號衝衹裏補裝裡製複襬覈見規視親覺覽觀訂計訊記訪設許訴診註証評詞試話該詳誌認誒語"
    "說誰課調請論謂講謝謬證識譜譯議護讀變讓讚豎貝貨貴買貸費貼資賞賣賬購贈贊贖趕趙跼踫車軟較載輛輪輯輸轉辦迴這連週進運過達遞遠遲選還邊郃郵鄭釋釘針釦鈕"
    "銀銷錄錢錯錶鍊鍵鎊鎖鏈鐘鐵鑑鑰長門閉開閑閒間閤閱闆關阯陽階際隨隱隻雙離電靜韆頁頂項順須預頭頻題額顏類顯風颱飛飯餘餵馬駕騰驗體髮鬚鬧麥麵黃點齊齣後"
    "於啓眞説紀"
)
_TO = (
    "丢并乱布占并来局系个们侧咱伞备家传倾价当尽优储儿内两册净冻别删则克刚创划动务劳积汇区协厉尺员呗念问启吃单吗当向国围园圆图执报块涂压坏够夹你妈学实"
    "写宝将对导层岗师帐带帧币帮干几厂废吊张强别弹强汇从复旁彻爱态凭忆应悬户抵局舍挂换挥背抢择击据摆败数断时阳暂了历书会东条弃业极干盘乐楼标样机横档检"
    "台栏权欧欢岁历归气没冲况里净减准滚满浏为无烦热灯烧尔抵状获现环画当叠麻麻发尽监盘了确码只礼税种称谷积获笔个节范筛篓简签签约红纳纸级细绍终结给统绑"
    "经绿网紧线编缓缩演总缪系缴继续才罚义端声听修脑脸临台与举旧万盖蓝处号冲只里补装里制复摆核见规视亲觉览观订计讯记访设许诉诊注证评词试话该详志认诶语"
    "说谁课调请论谓讲谢谬证识谱译议护读变让赞竖贝货贵买贷费贴资赏卖账购赠赞赎赶赵局碰车软较载辆轮辑输转办回这连周进运过达递远迟选还边合邮郑释钉针扣钮"
    "银销录钱错表链键镑锁链钟铁监钥长门闭开闲闲间合阅板关址阳阶际随隐只双离电静千页顶项顺须预头频题额颜类显风台飞饭余喂马驾腾验体发须闹麦面黄点齐出后"
    "于启真说纪"
)
_LETTERS = str.maketrans(_FROM, _TO) | {0xFF10 + i: 0x30 + i for i in range(10)} | {0xFF21 + i: 0x41 + i for i in range(26)} | {0xFF41 + i: 0x61 + i for i in range(26)}
# what the same thing is called in Taiwan and Hong Kong
_WORDS = {"资源回收筒": "回收站", "回收筒": "回收站", "解除安装": "卸载", "取代": "替换", "储存": "保存", "帐": "账", "储值": "充值", "身分证": "身份证", "金钥": "密钥", "权杖": "令牌",
          "通行码": "密码", "复原": "恢复", "重设电脑": "重置电脑", "传送": "发送", "送出": "提交", "纪录": "记录"}
_WORD = re.compile("|".join(_WORDS))


def letters(text: str) -> str:
    """The same text in simplified characters, and digits and letters of full width as plain ones. As long as before."""
    return text if text.isascii() else text.translate(_LETTERS)


def plain(text: str) -> str:
    """What a rule is to read."""
    return text if text.isascii() else _WORD.sub(lambda m: _WORDS[m[0]], text.translate(_LETTERS))


def _all(x):
    return plain(x) if isinstance(x, str) else type(x)(map(_all, x)) if type(x) in (list, tuple, set) else x


def read(rule: Callable) -> Callable:
    """For a rule about words: whatever it is given is read as above."""
    @wraps(rule)
    def reads(*args, **more):
        return rule(*map(_all, args), **{k: _all(v) for k, v in more.items()})
    return reads
