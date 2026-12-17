"""集中配置：信源清单、关键词权重、分类词、精选数量。

所有信源、权重都集中在这里，想增删信源或调优只改这个文件即可。
"""

# ---------- 时区与时间窗口 ----------
TZ_NAME = "Asia/Shanghai"          # 中国时区 UTC+8，仅用于展示日期
TZ_OFFSET_HOURS = 8
RECENCY_HOURS = 24                 # 只保留过去 24 小时的内容

# ---------- 精选数量 ----------
TOP_N = 15                         # 日报最多收录条数
TOP_HIGHLIGHT = 3                  # 「今日必读」条数
MIN_KEYWORD_SCORE = 1.0            # 低于此分视为非 AI 内容，直接丢弃

# 来源多样性上限：避免单一信源（尤其 B站）霸榜，保证新闻/视频/干货都有
KIND_CAPS = {"bilibili": 6, "youtube": 4, "hn": 4}

# ---------- RSS 新闻媒体信源 ----------
# tier：1.5 = 权威媒体/口碑博主，1.0 = 普通
RSS_SOURCES = [
    {"name": "机器之心", "url": "https://www.jiqizhixin.com/rss", "lang": "zh", "tier": 1.5},
    {"name": "量子位",   "url": "https://www.qbitai.com/feed",  "lang": "zh", "tier": 1.5},
    {"name": "36氪",     "url": "https://36kr.com/feed",        "lang": "zh", "tier": 1.0},
    {"name": "少数派",   "url": "https://sspai.com/feed",       "lang": "zh", "tier": 1.0},
    {"name": "虎嗅",     "url": "https://www.huxiu.com/rss/0.xml", "lang": "zh", "tier": 1.0},
    {"name": "TechCrunch AI", "url": "https://techcrunch.com/category/artificial-intelligence/feed/", "lang": "en", "tier": 1.5},
    {"name": "The Verge AI",  "url": "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml", "lang": "en", "tier": 1.5},
    {"name": "VentureBeat AI", "url": "https://venturebeat.com/category/ai/feed/", "lang": "en", "tier": 1.0},
    {"name": "Simon Willison", "url": "https://simonwillison.net/atom/everything/", "lang": "en", "tier": 1.5},
]

# ---------- Hacker News（高赞 = 评论区积极反馈代理）----------
HN_API = "https://hn.algolia.com/api/v1/search"
HN_QUERY = "AI"
HN_HITS = 30

# ---------- YouTube 口碑频道（走频道 RSS，免 API key）----------
YOUTUBE_CHANNELS = [
    {"name": "Fireship",          "channel_id": "UC2Xd-TjJByJyK2w1zNwY0zQ", "lang": "en", "tier": 1.5},
    {"name": "Andrej Karpathy",   "channel_id": "UCYO_jab_esuFRV4b17AJtAw", "lang": "en", "tier": 1.5},
    {"name": "Matt Wolfe",        "channel_id": "UChpleBmo18P08aKCIgti38g", "lang": "en", "tier": 1.5},
    {"name": "OpenAI",            "channel_id": "UCXZCJLdBC09xxGZ6gcdrc6A", "lang": "en", "tier": 1.5},
    {"name": "Anthropic",         "channel_id": "UCOIji0UklfggVrY7Ym-IfDQ", "lang": "en", "tier": 1.5},
    {"name": "ThePrimeagen",      "channel_id": "UCUyeluBRhGPCW4rPe_UvBZQ", "lang": "en", "tier": 1.0},
    {"name": "AI Jason",          "channel_id": "UCPsOEI7VUdlJ1k8LtyUQ51Q", "lang": "en", "tier": 1.0},
    {"name": "Two Minute Papers", "channel_id": "UCbfYPyITQ-7l4upoX8nvctg", "lang": "en", "tier": 1.0},
    {"name": "Wes Roth",          "channel_id": "UCqcbQf6yw5KzRoDDcZ_wBSw", "lang": "en", "tier": 1.0},
]
YOUTUBE_RSS = "https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"

# ---------- B站搜索关键词 ----------
BILIBILI_KEYWORDS = ["Claude Code", "Codex", "AI产品经理", "大模型", "AI Agent", "智能体", "AI工具"]
BILIBILI_API = "https://api.bilibili.com/x/web-interface/search/type"

# ---------- DeepSeek（LLM 精选与摘要，可选） ----------
# 配置了 DEEPSEEK_API_KEY 时，规则粗筛出候选池后交给 DeepSeek 做最终精选、
# 中文一句话摘要、AI 产品经理视角点评与新词解释；未配置或调用失败则回退纯规则。
LLM_CANDIDATE_POOL = 40             # 送给 LLM 的候选条数（规则粗筛后取前 N）
LLM_TOP_N = 10                      # LLM 最终精选条数上限
CATEGORY_NAMES = ["行业动态", "新名词概念", "工具干货", "AI 产品经理视角"]

# ---------- 邮件发送（Resend 事务邮件服务，免 Gmail 应用密码）----------
# 在 resend.com 验证你的收件邮箱后，即可用测试模式发给自己，无需域名、无需信用卡。
RESEND_API = "https://api.resend.com/emails"
RESEND_FROM = "AI 信息差日报 <onboarding@resend.dev>"

# ---------- 关键词打分（标题 + 摘要命中即加分，不区分大小写）----------
KEYWORDS = {
    "tool": {
        "claude code": 3, "codex": 3, "cursor": 3, "copilot": 3, "mcp": 3,
        "agent": 3, "智能体": 3, "工作流": 3, "workflow": 3, "automation": 2,
        "教程": 2, "tutorial": 2, "指南": 2, "guide": 2, "prompt": 2,
        "编程助手": 2, "开发工具": 2, "自动化": 2,
    },
    "pm": {
        "product manager": 3, "产品经理": 3, "pricing": 3, "定价": 3,
        "商业化": 3, "订阅": 2, "subscription": 2, "用户体验": 2, "ux": 2,
        "product-market fit": 3, "landing": 2, "增长": 2, "growth": 2, "用户": 2,
    },
    "model": {
        "gpt": 2, "gemini": 2, "llama": 2, "大模型": 2, "llm": 2, "rag": 2,
        "多模态": 2, "multimodal": 2, "fine-tune": 2, "微调": 2, "reasoning": 2,
        "推理": 2, "蒸馏": 2, "distillation": 2, "embedding": 2, "向量": 2,
        "deepseek": 2, "claude": 2, "openai": 2, "anthropic": 2,
    },
    "industry": {
        "发布": 2, "launch": 2, "融资": 2, "funding": 2, "收购": 2, "acquire": 2,
        "开源": 2, "open source": 2, "release": 2, "上线": 2, "announce": 2,
        "宣布": 2, "财报": 2, "earnings": 2,
    },
    "generic": {
        "ai": 1, "人工智能": 1, "生成式": 1, "generative": 1, "chatgpt": 1,
    },
}

# ---------- 分类规则（命中词最多的类别胜出）----------
CATEGORY_KEYWORDS = {
    "工具干货": ["claude code", "codex", "cursor", "copilot", "mcp", "工作流", "workflow",
                 "教程", "tutorial", "指南", "guide", "prompt", "自动化", "automation",
                 "编程助手", "开发工具", "computer use", "agent", "智能体"],
    "新名词概念": ["什么是", "入门", "解释", "解读", "科普", "概念", "新手", "新手教程",
                 "what is", "explain", "explained", "理解", "原理"],
    "行业动态": ["发布", "launch", "融资", "funding", "收购", "acquire", "开源", "open source",
                 "release", "上线", "announce", "宣布", "财报", "earnings", "股价"],
    "AI 产品经理视角": ["product manager", "产品经理", "pricing", "定价", "商业化", "订阅",
                 "subscription", "增长", "growth", "用户体验", "用户", "ux", "product-market fit"],
}

# ---------- 每日行动建议（按日期轮换）----------
ACTIONS = [
    "今天用 Claude Code 或 Codex 跑通一个小任务（比如让它帮你整理一份周报/写个脚本）。",
    "把日报里的 1 个新名词查清楚，用自己的话写 50 字解释——能讲清楚才算懂。",
    "挑一篇「工具干货」动手复现一遍，只看不动手，干货永远不是你的。",
    "思考：今天看到的产品/功能，它的目标用户是谁、核心价值是什么、怎么赚钱？",
    "把 1 条「行业动态」记进你的 AI 产品经理知识库（Notion/飞书都行），附一句你的判断。",
]
