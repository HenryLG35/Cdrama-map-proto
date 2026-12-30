"""Keyword-rule era/tags, used by step 3 for dramas the Ollama pass hasn't covered."""
import re

ERA_RULES = [  # first match wins; tags are checked before the synopsis
    ("Xianxia / Wuxia", r"仙侠|修仙|玄幻|武侠|金庸|古龙|梁羽生|神话|神魔|封神|西游", r"修仙|仙门|仙界|魔族|魔尊|魔君|天界|神族|妖族|妖王|仙尊|上神|江湖|武林|武功|剑客"),
    ("Republican", r"民国|抗日|抗战|谍战", r"民国|抗日|抗战|军阀|日军|国民党|地下党|上海滩|日寇|19[1-4]\d年|二十世纪[二三四]十年代"),
    ("Costume", r"古装|古代|宫廷|宫斗|古偶|历史|三国|唐朝|明朝|清朝|秦汉|春秋战国", r"皇帝|皇上|皇后|皇子|太子|公主|王爷|将军府|朝廷|朝堂|后宫|丞相|大唐|大宋|大明|大清|康熙|雍正|乾隆|战国|京城|隋|唐朝|宋朝|明朝|清朝|宰相|江山|宫中|王朝|登基"),
    ("Other", r"特摄|铠甲勇士|子供向", r"铠甲勇士|召唤人"),
]
TAG_RULES = {
    "Xianxia": r"仙侠|修仙|仙门|仙界|仙尊|上神|魔尊|魔君|魔神|神族|妖族|三界",
    "Wuxia": r"武侠|金庸|古龙|梁羽生|江湖|武林",
    "Palace Intrigue": r"宫斗|宫廷|后宫|嫔妃|妃子|贵妃|皇后|宫女|入宫",
    "Political Scheming": r"权谋|朝堂|朝廷|夺嫡|政治|反腐|官场|皇位|政敌|朝政",
    "Contract Marriage": r"契约|先婚后爱|假结婚|假扮夫妻|替嫁|赐婚|联姻|和亲",
    "Enemies to Lovers": r"欢喜冤家|冤家|不打不相识|相爱相杀",
    "Revenge": r"复仇|报仇|雪冤|血海深仇|昭雪|洗清冤",
    "Transmigration / Rebirth": r"穿越|重生|时空|前世|转世|灵魂互换",
    "Mystery / Detective": r"悬疑|推理|侦探|探案|破案|谜团|真相|命案|奇案",
    "Crime / Thriller": r"犯罪|刑侦|惊悚|警察|刑警|凶手|罪犯|卧底|黑帮|贩毒|扫黑",
    "Youth / Campus": r"校园|青春|高中|大学|同学|学生|学院",
    "Workplace": r"职场|(?<!有限)公司|律师|医生|医院|创业|总裁|商战|记者",
    "Slice of Life": r"日常|生活剧|温情|治愈|邻居",
    "Family Drama": r"家庭|家族|父亲|母亲|婆媳|姐妹|兄弟|儿女",
    "Comedy": r"喜剧|搞笑|情景剧|吐槽|爆笑|幽默",
    "Action / Martial Arts": r"动作|功夫|武功|武术|战斗|特摄",
    "Military / War": r"战争|军旅|抗日|抗战|谍战|战场|军队|将军|特种兵|部队",
    "Sci-Fi": r"科幻|机器人|外星|人工智能|未来世界",
    "Fantasy": r"奇幻|玄幻|魔幻|神话|妖|魔法|超能力|鬼|僵尸|盗墓",
    "E-Sports / Gaming": r"电竞|电子竞技|职业联赛|网游|游戏改",
    "Melodrama": r"琼瑶|虐恋|绝症|生离死别|悲剧|命运弄人",
}
ROMANCE = r"爱情|恋爱|言情|相爱|爱上|情愫|相恋"


def infer(d):
    marks = " ".join(d["bgm_tags"] + d["meta_tags"])
    text = d["zh_title"] + d["summary"]
    era = next((e for e, m, _ in ERA_RULES if re.search(m, marks)), None)
    era = era or next((e for e, _, t in ERA_RULES if len(re.findall(t, text)) >= 2), "Modern")
    scores = {}
    for tag, pat in TAG_RULES.items():
        n = 3 * len(re.findall(pat, marks)) + len(re.findall(pat, text))
        if n:
            scores[tag] = n
    if era in ("Costume", "Xianxia / Wuxia") and re.search(ROMANCE, marks + text):
        scores["Historical Romance"] = 3 + bool(re.search(ROMANCE, marks))
    if era in ("Costume", "Xianxia / Wuxia"):
        for t in ("Workplace", "Youth / Campus"):
            scores.pop(t, None)
    if era == "Modern":
        for t in ("Xianxia", "Wuxia", "Palace Intrigue"):
            scores.pop(t, None)
    tags = sorted(scores, key=lambda t: -scores[t])[:5]
    return era, tags
