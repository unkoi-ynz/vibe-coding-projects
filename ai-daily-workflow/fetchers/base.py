"""统一的内容条目数据模型。所有信源抓取后都转成 Item。"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


@dataclass
class Item:
    title: str
    url: str
    source: str                          # 展示用来源名，如「机器之心」「Fireship」「B站·Claude Code」
    published: Optional[datetime] = None # UTC 时间
    summary: str = ""                    # 已去除 HTML 标签的摘要
    kind: str = "rss"                    # rss | youtube | bilibili | hn
    lang: str = "zh"
    tier: float = 1.0                    # 来源权威/口碑权重（1.0 普通，1.5 权威口碑）
    author: str = ""                     # UP主/作者名（B站等视频源，用于核对视频）

    # 互动数据（作为「评论区积极反馈」的代理指标）
    views: int = 0
    likes: int = 0
    comments: int = 0
    points: int = 0                      # Hacker News 的点赞分

    # 以下由 curate 计算填充
    keyword_score: float = 0.0
    category: str = ""
    new_terms: list = field(default_factory=list)
    score: float = 0.0

    # 以下由 llm 增强时填充（AI 产品经理视角点评）
    why: str = ""
