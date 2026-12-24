"""文本分析：中文切词、同义词扩展、查询要素抽取。

刻意不引入分词库——游戏素材的检索词普遍是「短词 + 专有名词」，
CJK 二元组 + 单字兜底的倒排索引就够用，而且零依赖、可预测。
"""
from __future__ import annotations

import re

_CJK = r"\u4e00-\u9fff"
_TOKEN_RE = re.compile(rf"[a-z0-9]+|[{_CJK}]+")

# 同义词表：游戏/动画/影视素材领域的常见说法
SYNONYMS: dict[str, list[str]] = {
    # 环境
    "溶洞": ["洞穴", "山洞", "岩洞", "洞窟", "cave"],
    "洞穴": ["溶洞", "山洞", "岩洞", "cave"],
    "山洞": ["洞穴", "溶洞", "岩洞"],
    "森林": ["树林", "丛林", "林间", "forest"],
    "水下": ["水中", "海底", "underwater"],
    "雨": ["下雨", "降雨", "rain"],
    "风": ["风声", "刮风", "wind"],
    "火": ["火焰", "燃烧", "烈火", "fire"],
    # 人物 / 声音
    "男声": ["男音", "男人声", "男性", "男声配音"],
    "女声": ["女音", "女人声", "女性", "女声配音"],
    "人声": ["语音", "说话", "嗓音", "voice"],
    "台词": ["对白", "念白", "配音", "dialogue"],
    "旁白": ["解说", "画外音", "narration"],
    "喊叫": ["呐喊", "嘶吼", "吼叫", "惨叫", "呼喊"],
    "呼吸": ["喘息", "喘气", "breath"],
    "脚步": ["走路", "步行", "footstep"],
    # 战斗
    "战斗": ["打斗", "搏斗", "激战", "厮杀", "交战", "fight", "combat", "battle"],
    "攻击": ["打击", "挥击", "attack", "hit"],
    "受伤": ["受击", "挨打", "倒地", "hurt"],
    "死亡": ["阵亡", "倒下", "死亡音效", "die"],
    "刀剑": ["刀", "剑", "利刃", "sword", "blade"],
    "魔法": ["法术", "咒语", "magic", "spell"],
    "爆炸": ["爆破", "轰鸣", "explosion", "boom"],
    "枪": ["枪声", "射击", "开火", "gun", "shot"],
    # 生物
    "熊": ["黑熊", "棕熊", "熊叫", "bear"],
    "黑熊": ["棕熊", "熊叫", "bear"],
    "狼": ["狼嚎", "wolf"],
    "怪物": ["怪兽", "魔物", "monster"],
    "龙": ["巨龙", "飞龙", "dragon"],
    "马": ["马蹄", "horse"],
    "鸟": ["鸟叫", "鸟类", "bird"],
    # 界面 / 通用
    "界面": ["UI", "按钮", "菜单", "interface"],
    "按钮": ["点击", "按键", "button", "click"],
    "提示音": ["警告音", "通知音", "alert", "notification"],
    "胜利": ["通关", "成功", "victory", "win"],
    "失败": ["游戏结束", "失败音效", "defeat", "lose"],
    "升级": ["获得", "拾取", "levelup", "pickup"],
    # 音乐
    "音乐": ["配乐", "BGM", "背景音乐", "music"],
    "紧张": ["悬疑", "压抑", "tense", "suspense"],
    "悲伤": ["哀伤", "凄凉", "sad"],
    "史诗": ["宏大", "磅礴", "epic"],
}

# 查询槽位词典：用来把一句话拆成结构化条件
SLOT_WORDS: dict[str, list[str]] = {
    "gender": ["男声", "男音", "男性", "男人的声音", "低沉", "女声", "女音", "女性", "少女", "老妇"],
    "environment": ["溶洞", "洞穴", "山洞", "森林", "水下", "海底", "室内", "室外", "雨", "风", "火", "战场", "城市", "沙漠", "雪地"],
    "action": ["战斗", "打斗", "攻击", "奔跑", "脚步", "开门", "关门", "爆炸", "射击", "施法", "死亡", "受伤", "拾取"],
    "creature": ["熊", "黑熊", "狼", "龙", "怪物", "马", "鸟", "猫", "狗", "蛇", "蜘蛛"],
    "emotion": ["紧张", "悲伤", "欢乐", "恐怖", "史诗", "温柔", "愤怒"],
}

MODALITY_WORDS = {
    "audio": ["声音", "音效", "音频", "配音", "音乐", "bgm", "声"],
    "image": ["图", "图片", "插画", "贴图", "立绘", "纹理"],
    "video": ["视频", "动画", "片段", "video"],
    "model3d": ["模型", "三维", "3d", "模型文件"],
    "motion": ["动作", "动画数据", "动捕", "骨骼"],
}


def tokenize(text: str) -> list[str]:
    """把文本切成检索单元：ASCII 词 + CJK 二元组 + CJK 单字。"""
    text = text.lower()
    out: list[str] = []
    for m in _TOKEN_RE.finditer(text):
        tok = m.group()
        if tok[0].isascii():
            if len(tok) >= 2 or tok.isdigit():
                out.append(tok)
            continue
        if len(tok) == 1:
            out.append(tok)
            continue
        for i in range(len(tok) - 1):
            out.append(tok[i : i + 2])
        for ch in tok:
            out.append(ch)
    return out


def token_weights(text: str) -> dict[str, float]:
    """返回 term -> 权重。二元组权重高于单字。"""
    weights: dict[str, float] = {}
    for tok in tokenize(text):
        w = 1.0 if len(tok) > 1 else 0.35
        if weights.get(tok, 0.0) < w:
            weights[tok] = w
    return weights


def expand(query: str, enabled: bool = True) -> dict[str, float]:
    """查询词 -> {term: 权重}，含同义词扩展。"""
    weights = token_weights(query)
    if not enabled:
        return weights
    lowered = query.lower()
    for key, alts in SYNONYMS.items():
        if key.lower() in lowered:
            for alt in alts:
                for tok, w in token_weights(alt).items():
                    val = w * 0.7
                    if weights.get(tok, 0.0) < val:
                        weights[tok] = val
    return weights


def detect_slots(query: str) -> dict[str, list[str]]:
    """把查询拆成槽位，用于结果解释与后续过滤。"""
    slots: dict[str, list[str]] = {}
    for name, words in SLOT_WORDS.items():
        hits = [w for w in words if w in query]
        if hits:
            slots[name] = hits
    return slots


def detect_modality(query: str) -> str | None:
    lowered = query.lower()
    for modality, words in MODALITY_WORDS.items():
        if any(w in lowered for w in words):
            return modality
    return None
