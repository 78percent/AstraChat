"""Recent lookup evidence retained within a live persona and conversation epoch."""
from collections import OrderedDict
from dataclasses import dataclass
import json
import re
import time
from .lookup_intent import refers_to_previous


@dataclass
class Topic:
    goal: str
    plan: object
    result: object
    retrieved: float
    state: str = "retrieved"

    def refresh_query(self, question):
        # Resolve a reference from retrieved material. Keep prior group messages local.
        label = next((s.title for s in self.result.sources if s.title), '')
        if not label:
            try:
                data = json.loads(self.result.data or '{}')
                label = data.get('answer', '') if isinstance(data, dict) else ''
            except ValueError:
                label = ''
        label = re.split(r'[。！？\n]', str(label).strip(), maxsplit=1)[0][:100]
        context = ('\n参考主题：' + label)[:max(0, 2000 - len(question))]
        return question + context if label else question


_FILLER = re.compile(r"我说的是|我指的是|帮我|刚才|刚刚|之前|上面|前面|那个|这个|怎么|如何|一下|根据|所以|到底|查询|搜索|资料|今天|今日|最近|现在|继续|接着")
_PICKS = re.compile(r"填作业|填竞猜|竞猜|选谁|押谁|谁赢|第[一二三四五六七八九十\d]+(?:阶段|轮|场).{0,6}填")
_COMPETITION = re.compile(r"赛|队伍|战队|阵容|首发|对阵|出线|竞猜|填作业|pick.?em|major|cs2|esl", re.I)


def _terms(text):
    terms = set()
    for word in re.findall(r"[a-z0-9][a-z0-9_.-]*|[\u3400-\u9fff]+", _FILLER.sub(" ", text.lower())):
        if word.isascii():
            terms.add(word)
        else:
            terms.update(word[i:i + 2] for i in range(len(word) - 1))
    return terms


class LookupTopics:
    def __init__(self):
        self.entries = OrderedDict()

    def _recent(self, scope):
        cutoff = time.monotonic() - 900
        for key, topic in list(self.entries.items()):
            if topic.retrieved <= cutoff:
                del self.entries[key]
        return [topic for (owner, _), topic in self.entries.items() if owner == scope]

    def remember(self, scope, goal, plan, result):
        recent = self._recent(scope)
        key = (scope, goal)
        if key not in self.entries and len(recent) >= 6:
            del self.entries[(scope, recent[0].goal)]
        topic = Topic(goal, plan, result, time.monotonic())
        self.entries[key] = topic
        self.entries.move_to_end(key)
        if len(self.entries) > 128:
            self.entries.popitem(last=False)
        return topic

    def resolve(self, scope, question):
        recent = self._recent(scope)
        if _PICKS.search(question):
            recent = [topic for topic in recent if _COMPETITION.search(
                " ".join([topic.goal, topic.result.data, *(source.title for source in topic.result.sources)]))]
        if not recent:
            return recent
        query = _terms(question)
        scores = []
        for topic in recent:
            goal = _terms(topic.goal)
            titles = _terms(" ".join(source.title for source in topic.result.sources))
            evidence = _terms(topic.result.data + " " + " ".join(source.excerpt for source in topic.result.sources))
            scores.append(3 * len(query & goal) + 2 * len(query & titles) + len(query & evidence))
        if not max(scores) and not refers_to_previous(question):
            return []
        return [topic for topic, score in zip(recent, scores) if score == max(scores)]

    def discard(self, namespace):
        for key in list(self.entries):
            if key[0][0] == namespace:
                del self.entries[key]
