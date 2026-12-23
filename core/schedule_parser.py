"""会议通知 / 日程文本 -> 结构化日程草稿（纯规则，零依赖，可 headless 测试）。

设计原则
--------
1. 只做「受限信息抽取」，不做自然语言理解：中文会议通知的句式高度集中
   （"定于X月X日在Y召开Z会议"/"时间：… 地点：…"），正则 + 中文数字 +
   相对日期已能覆盖绝大多数；每条结果都带 `evidence`（命中的原文片段），
   误识别时用户能立刻看出原因。
2. **绝不直接落库**：输出 ParsedSchedule 草稿 + confidence，由 UI 预览确认后
   才创建 Event。误建闹钟（半夜响、错日期）的代价远高于多点一次"确认"。
3. 可扩展：`recognize()` 是唯一入口。将来接本地小模型（ONNX NER / llama.cpp）
   只需补一层"span 召回"，归一化仍复用本模块——模型解决不了中文时间归一化。

已知限制（V2.0 原型）
--------------------
- 同一句里用"、"并列多个不同日期（如"15日、16日开会"）只识别第一个日期。
- 不含任何日期/时间的纯文本返回空列表（不猜）。
- 不做农历、不做时区（全部按本机本地时间）。
"""
from __future__ import annotations

import datetime
import re
from dataclasses import dataclass

# ---------------- 基础字典 ----------------
_WEEKDAY_CN = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}

_TRANS = str.maketrans({
    "：": ":", "　": " ", "（": "(", "）": ")", "／": "/", "－": "-",
    "—": "-", "～": "~", "，": ",", "；": ";", "、": ",",
})

_DATE_YMD = re.compile(r"(20\d{2})\s*[年\-/.]\s*(\d{1,2})\s*[月\-/.]\s*(\d{1,2})\s*日?")
_DATE_CN = re.compile(r"([一二三四五六七八九十]{1,3})\s*月\s*([一二三四五六七八九十]{1,3})\s*日")
_DATE_MD = re.compile(r"(?<![\d年])(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_DATE_REL = re.compile(r"(今天|今日|明天|明日|后天|大后天)")
_DATE_WEEK = re.compile(r"(下|本|这)?\s*(?:周|星期)\s*([一二三四五六日天])")

_TIME_HM = re.compile(r"(?<!\d)([01]?\d|2[0-3])\s*[:]\s*([0-5]\d)(?!\d)")
_TIME_CN = re.compile(
    r"(上午|早上|早晨|凌晨|中午|下午|傍晚|晚上|夜里)?\s*"
    r"([0-9]{1,2}|[一二三四五六七八九十两]{1,3})\s*(?:点|时)\s*"
    r"(半|一刻|三刻|[0-9]{1,2}\s*分|[一二三四五六七八九十]{1,2}\s*分)?"
)
_RANGE_SEP = re.compile(r"^\s*[-~至到]\s*$")

_EVENT_WORD = (
    r"(?:会议|大会|例会|评审会|交底会|调度会|分析会|座谈会|动员会|专题会|"
    r"策划会|推进会|总结会|部署会|宣贯会|观摩会|"
    r"视频会|培训|检查|演练|验收|交底|汇报|答辩)"
)
_DEADLINE_VERB = re.compile(r"(报送|提交|上报|反馈|报备|完成|交回|缴纳|报名)")
# 2.1.1：签到 / 入场 / 集合等准备时间（如"16:20前签到完毕"）不是会议开始时间；
# 同一日期还有正式时间时不应单独生成一条日程。
_PREP_TIME_TAIL = re.compile(r"^\s*(?:之前|以前|前)?\s*(?:开始)?\s*(?:签到|入场|集合|报到|到场)")
_LOC_AFTER = re.compile(r"(?:地点|地址|会议室)\s*:\s*([^,;\n]{2,30})")
_LOC_IN = re.compile(r"在\s*([^,;\n]{2,25}?(?:会议室|大厅|办公室|项目部|工地|现场|中心|厅|室|楼))")


@dataclass
class ParsedSchedule:
    """一条识别出的日程草稿（未落库）。"""

    title: str
    date: datetime.date
    time: datetime.time
    duration_minutes: int = 0
    location: str = ""
    confidence: str = "high"      # high / medium / low
    evidence: str = ""            # 命中的原文片段，供 UI 高亮与用户核对
    is_deadline: bool = False     # "请于X日前报送"类截止，不是会议
    note: str = ""                # 2.1.2：用户在改稿时补充的备注（创建时再拼上原通知）

    def fingerprint(self) -> tuple:
        return (self.date.isoformat(), self.time.strftime("%H:%M"), self.title.strip())


@dataclass
class _DateHit:
    span: tuple
    value: datetime.date
    raw: str
    grade: str      # high=绝对日期 / medium=相对或星期


@dataclass
class _TimeHit:
    span: tuple
    value: datetime.time
    raw: str
    duration: int = 0


def _cn2num(text: str) -> int | None:
    """中文数字 -> int：十五=15 / 二十=20 / 二十五=25 / 两=2。"""
    if not text:
        return None
    text = text.strip()
    if text.isdigit():
        return int(text)
    if "十" in text:
        left, _, right = text.partition("十")
        tens = _CN_DIGITS.get(left, 1) if left else 1
        ones = _CN_DIGITS.get(right, 0) if right else 0
        if left and left not in _CN_DIGITS:
            return None
        if right and right not in _CN_DIGITS:
            return None
        return tens * 10 + ones
    if len(text) == 1:
        return _CN_DIGITS.get(text)
    value = 0
    for ch in text:
        if ch not in _CN_DIGITS:
            return None
        value = value * 10 + _CN_DIGITS[ch]
    return value


def _normalize(text: str) -> str:
    s = text.translate(_TRANS)
    s = re.sub(r"[ \t]+", " ", s)
    return s


def _overlaps(span: tuple, used: list) -> bool:
    return any(not (span[1] <= a or span[0] >= b) for a, b in used)


def _apply_ampm(hour: int, ctx: str) -> int:
    if ("下午" in ctx or "晚上" in ctx or "傍晚" in ctx or "夜里" in ctx):
        return hour + 12 if hour < 12 else hour
    if "中午" in ctx:
        return 12 if hour == 12 else hour
    if "凌晨" in ctx:
        return hour if hour < 12 else hour - 12
    return hour


def _find_dates(text: str, base: datetime.date) -> list:
    hits: list[_DateHit] = []
    used: list = []

    for m in _DATE_YMD.finditer(text):
        try:
            d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
        hits.append(_DateHit(m.span(), d, m.group(0), "high"))
        used.append(m.span())

    for m in _DATE_CN.finditer(text):
        if _overlaps(m.span(), used):
            continue
        month, day = _cn2num(m.group(1)), _cn2num(m.group(2))
        if not month or not day:
            continue
        try:
            d = datetime.date(base.year, month, day)
        except ValueError:
            continue
        if (base - d).days > 30:  # 已过去较久：视为明年
            try:
                d = datetime.date(base.year + 1, month, day)
            except ValueError:
                continue
        hits.append(_DateHit(m.span(), d, m.group(0), "high"))
        used.append(m.span())

    for m in _DATE_MD.finditer(text):
        if _overlaps(m.span(), used):
            continue
        month, day = int(m.group(1)), int(m.group(2))
        try:
            d = datetime.date(base.year, month, day)
        except ValueError:
            continue
        if (base - d).days > 30:
            try:
                d = datetime.date(base.year + 1, month, day)
            except ValueError:
                continue
        hits.append(_DateHit(m.span(), d, m.group(0), "high"))
        used.append(m.span())

    for m in _DATE_REL.finditer(text):
        if _overlaps(m.span(), used):
            continue
        delta = {"今天": 0, "今日": 0, "明天": 1, "明日": 1, "后天": 2, "大后天": 3}[m.group(1)]
        hits.append(_DateHit(m.span(), base + datetime.timedelta(days=delta), m.group(0), "medium"))
        used.append(m.span())

    for m in _DATE_WEEK.finditer(text):
        if _overlaps(m.span(), used):
            continue
        target = _WEEKDAY_CN[m.group(2)]
        prefix = m.group(1) or ""
        if prefix == "下":
            delta = 7 - base.weekday() + target
        else:
            delta = (target - base.weekday()) % 7
        d = base + datetime.timedelta(days=delta)
        # "2026年12月15日（星期一）"里的星期是补充说明，不是第二个日程。
        # 2.1.1：按“紧贴在前面日期括号里的周几”直接判为注释，不再依赖它与
        # 前面日期是否差 ≤1 天（通知日期不在本周时，旧逻辑会多生成一个日期）。
        annotation = False
        for h in hits:
            if h.span[1] <= m.start():
                gap = text[h.span[1]:m.start()]
                if len(gap) <= 3 and gap.strip(" \t()") == "":
                    annotation = True
                    break
        if annotation or any(abs((d - h.value).days) <= 1 for h in hits):
            used.append(m.span())
            continue
        hits.append(_DateHit(m.span(), d, m.group(0), "medium"))
        used.append(m.span())

    hits.sort(key=lambda h: h.span[0])
    return hits


def _find_times(text: str) -> list:
    hits: list[_TimeHit] = []
    used: list = []

    for m in _TIME_HM.finditer(text):
        hour, minute = int(m.group(1)), int(m.group(2))
        ctx = text[max(0, m.start() - 6):m.start()]
        hits.append(_TimeHit(m.span(), datetime.time(_apply_ampm(hour, ctx), minute), m.group(0)))
        used.append(m.span())

    for m in _TIME_CN.finditer(text):
        if _overlaps(m.span(), used):
            continue
        hour = _cn2num(m.group(2))
        if hour is None or hour > 24:
            continue
        tail = (m.group(3) or "").strip()
        minute = 0
        if tail == "半":
            minute = 30
        elif tail == "一刻":
            minute = 15
        elif tail == "三刻":
            minute = 45
        elif tail.endswith("分"):
            minute = _cn2num(tail[:-1]) or 0
        ctx = m.group(1) or ""
        hour = _apply_ampm(hour, ctx)
        if hour == 24:
            hour = 0
        try:
            hits.append(_TimeHit(m.span(), datetime.time(hour, minute), m.group(0)))
        except ValueError:
            continue
        used.append(m.span())

    hits.sort(key=lambda h: h.span[0])

    # 范围里的第二个时间继承前一个的上午/下午语义：
    # "下午2点至4点" 的 "4点" 前文没有"下午"，会被算成 04:00，必须补正。
    for j in range(1, len(hits)):
        between = text[hits[j - 1].span[1]:hits[j].span[0]]
        if _RANGE_SEP.match(between) and hits[j].value <= hits[j - 1].value \
                and hits[j].value.hour < 12:
            hits[j] = _TimeHit(
                hits[j].span,
                datetime.time(hits[j].value.hour + 12, hits[j].value.minute),
                hits[j].raw,
            )

    # 合并 "14:00-16:00" / "9点至11点" 为一条并计算时长
    merged: list[_TimeHit] = []
    i = 0
    while i < len(hits):
        if i + 1 < len(hits):
            between = text[hits[i].span[1]:hits[i + 1].span[0]]
            if _RANGE_SEP.match(between) and hits[i + 1].value > hits[i].value:
                a = hits[i].value.hour * 60 + hits[i].value.minute
                b = hits[i + 1].value.hour * 60 + hits[i + 1].value.minute
                merged.append(_TimeHit(hits[i].span, hits[i].value,
                                       hits[i].raw + between + hits[i + 1].raw, b - a))
                i += 2
                continue
        merged.append(hits[i])
        i += 1
    return merged


def _extract_title(text: str) -> str:
    m = re.search(r"关于(?:召开|举办|组织|开展)([^,;\n]{2,40}?)的(?:通知|函|公告)", text)
    if m:
        return m.group(1).strip("《》 ")
    m = re.search(r"(?:召开|举办|组织|开展|进行)([^,;:\n]{0,30}?" + _EVENT_WORD + r")", text)
    if m:
        return m.group(1).strip()
    m = re.search(r"[^,;:\n]{2,40}?" + _EVENT_WORD, text)
    if m:
        return m.group(0).strip()
    first = text.strip().split("\n")[0]
    return (first[:30] or "日程提醒")


def _extract_location(text: str) -> str:
    m = _LOC_AFTER.search(text)
    if m:
        return m.group(1).strip().rstrip("。；;，, ")
    m = _LOC_IN.search(text)
    if m:
        return m.group(1).strip().rstrip("。；;，, ")
    return ""


def _is_prep_time(text: str, th) -> bool:
    """2.1.1：时间后紧跟「前/之前 + 签到/入场/集合…」的属于准备/签到时间。"""
    tail = text[th.span[1]:th.span[1] + 12]
    return bool(_PREP_TIME_TAIL.match(tail))


def _looks_like_deadline(text: str, date_hit: _DateHit) -> bool:
    tail = text[date_hit.span[1]:date_hit.span[1] + 4]
    return bool(re.match(r"\s*(前|之前|以前)", tail)) and bool(_DEADLINE_VERB.search(text))


def recognize(text: str, base: datetime.date | None = None) -> list[ParsedSchedule]:
    """把一段通知/会议记录解析成若干日程草稿（按时间升序）。"""
    if not text or not text.strip():
        return []
    base = base or datetime.date.today()
    text = _normalize(text)

    dates = _find_dates(text, base)
    times = _find_times(text)
    title = _extract_title(text)
    location = _extract_location(text)

    if not dates:
        if not times:
            return []
        # 只有时间没有日期：用基准日，置信度最低（可能指的不是今天）
        return [
            ParsedSchedule(
                title=title, date=base, time=t.value,
                duration_minutes=t.duration, location=location,
                confidence="low", evidence=t.raw,
            )
            for t in times
        ]

    # 没有时间、没有事件词、也不是截止：多半只是句子里提了个日期（如"今天天气不错"），
    # 不生成日程，避免"随便粘一段话就蹦出闹钟"。
    if not times and not re.search(_EVENT_WORD, text) \
            and not any(_looks_like_deadline(text, dh) for dh in dates):
        return []

    # 2.1.1：先按日期把「日期 + 该日期之后的时间」分组，再清理重复/准备时间：
    # - 同一日期在通知里出现多次时，只要有一处给了具体时刻，就不再为其他
    #   “只提到日期”的片段生成默认 09:00 的 medium 草稿；
    # - 同一天存在正式时间时，忽略“16:20前签到完毕”这类准备时间；
    # - 同日期多处都只有日期时只保留第一条，避免重复默认 09:00。
    groups = []
    for i, dh in enumerate(dates):
        seg_end = dates[i + 1].span[0] if i + 1 < len(dates) else len(text)
        seg = [t for t in times if dh.span[1] - 2 <= t.span[0] < seg_end]
        if seg:
            main_times = [t for t in seg if not _is_prep_time(text, t)]
            if main_times:
                seg = main_times
        groups.append((dh, seg))

    dates_with_time = {dh.value for dh, seg in groups if seg}
    kept = []
    seen_dateless = set()
    for dh, seg in groups:
        if not seg:
            if dh.value in dates_with_time or dh.value in seen_dateless:
                continue
            seen_dateless.add(dh.value)
        kept.append((dh, seg))

    result: list[ParsedSchedule] = []
    for dh, seg in kept:
        deadline = _looks_like_deadline(text, dh)

        if not seg:
            # 只有日期没有时间：默认 09:00，标 medium 让用户确认
            result.append(ParsedSchedule(
                title=("截止：" + title) if deadline else title,
                date=dh.value, time=datetime.time(9, 0),
                location=location,
                confidence="medium",
                evidence=dh.raw,
                is_deadline=deadline,
            ))
            continue

        for th in seg:
            result.append(ParsedSchedule(
                title=("截止：" + title) if deadline else title,
                date=dh.value, time=th.value,
                duration_minutes=th.duration, location=location,
                confidence="high" if dh.grade == "high" else "medium",
                evidence=(dh.raw + " … " + th.raw),
                is_deadline=deadline,
            ))

    result.sort(key=lambda p: (p.date, p.time))
    return result


def existing_flags(items: list[ParsedSchedule], events) -> list:
    """逐条判断是否与库中已有事件「同日期 + 同时间 + 同标题」。

    用于预览时把"已经建过的"默认设成不勾选，避免同一条通知粘贴两次
    生成两条一模一样的闹钟。
    """
    keys = {
        (e.date.isoformat(), e.time.strftime("%H:%M"), (e.title or "").strip())
        for e in events
    }
    return [item.fingerprint() in keys for item in items]


def dedupe(items: list[ParsedSchedule]) -> list[ParsedSchedule]:
    """按指纹去重（同一通知反复粘贴不应生成重复日程）。"""
    seen = set()
    out = []
    for item in items:
        key = item.fingerprint()
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out
