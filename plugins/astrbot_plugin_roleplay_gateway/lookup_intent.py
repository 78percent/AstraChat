"""Shared, standard-library-only research intent; no I/O or model calls."""
from __future__ import annotations

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class LookupPlan:
    kind: str
    query: str = ""
    city: str = ""
    repo: str = ""
    day_offset: int = 0


_NEGATIVE = re.compile(r"(?:不要|不用|别|无需|不必|不需要|禁止).{0,5}(?:上网|联网|搜|查)|(?:不联网|不上网|离线回答)|\b(?:do not|don['’]t|without|no)\s+(?:web\s+)?(?:search|brows)", re.I)
_FRESH_TIME = re.compile(r"最新|实时|近期|最近|目前|当前|这几天|这周|本周|今天|今日|今晚|明天|明日|本赛季|现在|\b(?:latest|current|today|tonight|recent)\b", re.I)
_FRESH_SUBJECT = re.compile(r"行情|股价|汇率|报价|价格|票价|金价|油价|走势|多少钱|阵容|首发|赛程|赛果|战绩|比分|排名|积分榜|对阵|竞猜|胜率|比赛|版本|公告|新闻|政策|发布|开放时间|营业时间|\b(?:lineups?|prices?|odds|standings|scores?|exchange rates?|releases?|news)\b", re.I)
_FRESH_REQUEST = re.compile(r"[?？]|怎么样|如何|多少|哪些|哪[家队个些]|什么|有没|谁|吗|么|呢|预测|推荐|帮我|想知道|告诉我|说说|看看|介绍|分析|\b(?:what|who|which|how|show|give)\b", re.I)
_CONTINUE = re.compile(
    r"(?:刚才|刚刚|上面|前面|之前|刚说|刚聊|提到|说的是|指的是).{0,16}(?:那|这|说|提|聊|查|资料|比赛|竞猜|问题|话题|结果|呢|怎么|如何)"
    r"|(?:我说的是|我指的是)|(?:基于|根据|接着|继续).{0,6}(?:刚才|这些|上面|前面|资料|回答|分析|说说|讲|说|聊|预测)"
    r"|(?:那|所以|到底|那场|这场|这个|那个|竞猜|预测).{0,8}(?:怎么填|如何填|怎么选|选谁|填谁|押谁|谁赢|如何选|怎么猜|怎么预测|结论呢)"
    r"|(?:可以|开始|帮我|帮忙|接着|继续|来|该)?填(?:写)?(?:竞猜|预测|作业)(?:了|吧|啦|单|表)?"
    r"|(?:第[一二三四五六七八九十\d]+(?:阶段|轮|场)|竞猜作业|预测作业|这份作业).{0,8}(?:怎么填|如何填|填谁|怎么选)"
    r"|(?:再查|更新|补查).{0,8}(?:刚才|那场|这个|那个|它的)|(?:那场|这场|它的|那个).{0,8}(?:最新|再查|更新)"
    r"|(?:那场|这场|这个|那个|刚才的|刚刚的)(?:呢|怎么样)[？?。！!\s]*$"
    r"|^(?:继续|接着说|具体呢|然后呢|怎么填|怎么选|选谁|再说详细点|重试(?:一下)?|再查(?:一次|一下)?|刷新(?:一下)?|重新整理(?:一下)?)[啊呀呢吧？?。！!\s]*$"
    r"|\b(?:based on (?:that|those results)|which (?:one|team) (?:then|should we pick))\b", re.I)


_QUERY = re.compile(r"(?:^|\s)/(?:查|搜索|search)\s*|(?:帮我|请|麻烦)?(?:查一下|查询|搜索|搜一下|查一查|查资料|查查)|(?:先|再)?去(?:看看|了解一下|查查)|帮我查|联网(?:查|搜索)?", re.I)
_TEACH = re.compile(r"教我|讲解|解释(?:一下|下)?|讲讲|什么是|是什么(?:意思|原理|东西)?|\b(?:explain|teach me|what is)\b", re.I)
_CHAT_IDENTITY = re.compile(r"(?:你|我|我们|咱们).{0,20}(?:是什么(?:角色|人|身份|关系)|(?:颜色|爱好|喜好|心情|名字|生日).{0,8}是什么)|今天是什么心情")
_GH = re.compile(r"https?://github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9_.-]{1,100})(?=[/?#\s，。！？、]|$)", re.I)
_GH_FIND = re.compile(r"(?:找|搜索|查).{0,24}(?:开源|github|GitHub).{0,12}(?:项目|仓库)?|(?:github|GitHub).{0,12}(?:项目|仓库).{0,12}(?:推荐|搜索|查找)", re.I)


def _clean(text: str, wake_names=()) -> str:
    value = text.strip()
    # Native @ display text is optional and never supplies identity authority.
    value = re.sub(r"^\s*@[^\s\u2005]+[\s\u2005]+", "", value)
    for name in sorted((n for n in wake_names if isinstance(n, str) and n), key=len, reverse=True):
        if value.startswith(name):
            value = value[len(name):].lstrip(" ，,：:、\u2005")
            break
    return value


def _city(text: str) -> str:
    english = re.search(r"weather\s+(?:in|for)\s+(.+?)(?:\?|$)", text, re.I)
    prefix = english.group(1) if english else re.split(r"天气|weather", text, maxsplit=1, flags=re.I)[0]
    # A leading name/greeting before a comma is not part of a location.
    prefix = re.split(r"[，,：:]", prefix)[-1]
    prefix = re.sub(r"(?:今天|明天|后天|今日|明日|现在|当前|今早|今晚|早上|晚上)|\b(?:today|tomorrow)\b", "", prefix, flags=re.I)
    prefix = re.sub(r"^(?:(?:请|帮我|麻烦|给我|查一下|查查|查一查|查询|看看|搜索|搜一下|查|看一下|想知道|我想知道|了解一下|在)\s*)+", "", prefix)
    prefix = re.sub(r"^/(?:查|搜索|search)\s*", "", prefix, flags=re.I)
    prefix = prefix.strip(" 的地?？。！! \t\n")
    if (not 1 <= len(prefix) <= 40 or re.search(r"这里|那里|我这|本地|附近|所在|位置|本周|周末|下周|几天|未来|哪[里个]|怎么样|如何", prefix)
            or re.search(r"\b(?:here|there|local|my location)\b", prefix, re.I)
            or re.search(r"[<>\[\]{};/\\@]", prefix)):
        return ""
    return prefix


def classify_lookup(text: str, wake_names=()) -> LookupPlan | None:
    """Recognize explicit lookups and time-sensitive fact requests after admission."""
    if not isinstance(text, str) or not text.strip() or len(text) > 2000 or "\0" in text:
        return None
    value = _clean(text, wake_names)
    if forbids_lookup(value):
        return None
    gh = _GH.search(value)
    if gh and not re.search(r"github\.com/[^\s]*[?].*(?:token|key|secret)=", value, re.I):
        repo = f"{gh.group(1)}/{gh.group(2).removesuffix('.git')}"
        return LookupPlan("github_repo", query=value, repo=repo)
    current_value = re.search(
        r"(?:汇率|金价|油价|股价|票价|报价|价格|比分|排名|首发|阵容).{0,12}(?:多少|怎样|如何|谁|哪些|第几|几比几)"
        r"|(?:哪队|谁).{0,6}(?:首发|领跑)|(?:卖|值)多少钱", value)
    fresh = bool(_FRESH_SUBJECT.search(value) and (_FRESH_TIME.search(value) or current_value))
    if _TEACH.search(value) and not fresh and not _QUERY.search(value) and not _CHAT_IDENTITY.search(value) and not re.search(r"(?:今天|明天|后天).{0,20}天气", value):
        return LookupPlan("knowledge", query=value)
    if re.search(r"天气|\bweather\b", value, re.I):
        if re.search(r"(?:喜欢|讨厌|爱这|天气真好|天气不错|天气好好|天气很好|天气好舒服)", value) and not _QUERY.search(value):
            return None
        offset = 2 if "后天" in value else 1 if re.search(r"明天|明日|\btomorrow\b", value, re.I) else 0
        return LookupPlan("weather", query=value, city=_city(value), day_offset=offset)
    if _GH_FIND.search(value):
        match = _QUERY.search(value)
        query = value[match.end():].strip(" ：:，,。") if match else value
        return LookupPlan("github_search", query=query or value)
    match = _QUERY.search(value)
    if match:
        # Strip command syntax, not natural language: the subject may precede
        # the trigger, or the trigger itself may be part of a longer sentence.
        query = value[match.end():].strip(" ：:，,。") if value.startswith('/') else value
        return LookupPlan("search", query=query)
    if fresh and not re.search(r"(?:你|咱们|我们).{0,8}(?:喜欢|讨厌|看了|想看|期待)|我(?:好|很)?(?:喜欢|期待|讨厌)|一起看", value):
        # A question or compact fact request ("今天金价", "今晚首发阵容").
        subject = list(_FRESH_SUBJECT.finditer(value))[-1]
        compact = (len(value) <= 36 and not value[subject.end():].strip(" ？?。！!")
                   and not re.search(r"我|咱们|喜欢|讨厌|期待|看完|看了|正在|一起|真好|错过", value))
        if _FRESH_REQUEST.search(value) or compact:
            return LookupPlan("search", query=value)
    return None


def research_eligible(text: str, wake_names=()) -> bool:
    return classify_lookup(text, wake_names) is not None


def forbids_lookup(text: str) -> bool:
    return bool(_NEGATIVE.search(text))


def continuation_candidate(text: str) -> bool:
    if not isinstance(text, str) or not 0 < len(text) <= 2000:
        return False
    value = _clean(text)
    return bool(_CONTINUE.search(value) or re.search(r"呢[？?。！!\s]*$|^(?:那|所以).{1,60}[？?]$", value))


def refers_to_previous(text: str) -> bool:
    return bool(_CONTINUE.search(_clean(text)))
