# 📬 每日 AI 信息差日报（7:30 AM → Gmail）

每天早上 **7:30（北京时间）** 自动把一份「以成为顶尖 AI 产品经理为目标」的 AI 信息差日报发到你的 Gmail。

覆盖内容：🔥 行业动态/信息差 · 🧠 新名词概念 · 🛠️ 工具干货（Claude Code / Codex 等）· 👔 AI 产品经理视角。
信源：机器之心 / 量子位 / 36氪 / 少数派 / 虎嗅 / TechCrunch AI / The Verge AI / VentureBeat AI / Hacker News / Simon Willison / YouTube 口碑频道 / B站。

---

## 一、工作原理

```
GitHub Actions 每天 23:30 UTC（= 北京 07:30）自动运行
   → main.py 抓取信源（RSS + YouTube + B站 + HN）
   → curate.py 规则粗筛（打分/去重/分类，产生候选池）
   → llm.py 用 DeepSeek 精选 + 中文一句话摘要 + AI PM 视角点评 + 新词解释（未配置 key 则跳过）
   → emailer.py 生成手机友好的 HTML 邮件
   → 通过 Resend 事务邮件服务发到你的 Gmail
```

全程在云端运行，**电脑关机也能按时发**。Resend 免费额度即可覆盖；DeepSeek 每天一次调用约 <1 分钱（不配 key 也照常发，只是回到纯规则模式）。

---

## 二、准备步骤（约 15 分钟，只需做一次）

### 1. 注册 Resend 并拿到 API Key

> 不用 Gmail 应用密码。我们用 **Resend**（事务邮件服务，免费额度 100 封/天，我们每天只发 1 封）把日报投递到你的 Gmail，无需域名、无需信用卡。

1. 浏览器打开 https://resend.com ，点 **Sign up** 注册（可用邮箱或 GitHub 账号）。
2. 注册后进入 **API Keys** 页面（https://resend.com/api-keys），点 **Create API Key**，名称随便填（如 `ai-digest`）。
3. 复制生成的那串 `re_...` 开头的密钥，保存好——**只显示这一次**。
4. Resend 会让你验证一个域名或邮箱。因为我们只发给你自己，用它的**测试模式**即可：
   - 到 **Domains** 或首页测试提示里，添加/验证你的收件邮箱 `your-mail@gmail.com`（Resend 会发一封验证邮件到该邮箱，点邮件里的链接确认即可）。
   - 验证后，即可用 `onboarding@resend.dev` 作为发件人，往你自己的邮箱发（这正是本项目的默认配置）。

### 2. 创建 GitHub 仓库

1. 登录/注册 https://github.com
2. 右上角 `+` → `New repository`，仓库名填 `ai-daily-digest`，选 **Private（私有）**，其它默认。
3. 创建后**先不要**点「快速初始化」，保持空仓库（本机代码会推上去）。

### 3. 把代码推上去（本机已装 git）

在项目目录下执行（首次推送会弹出浏览器让你授权登录 GitHub）：

```bash
cd "C:\path\to\ai-daily-workflow"
git init
git add .
git commit -m "init: AI 信息差日报"
git branch -M main
git remote add origin https://github.com/<你的用户名>/ai-daily-digest.git
git push -u origin main
```

> 把 `<你的用户名>` 换成你的 GitHub 用户名。

### 4. 准备 DeepSeek API Key（可选，强烈推荐）

> 接入 DeepSeek 后，日报会由 AI 做**最终精选**，并为每条生成**中文一句话摘要 + AI 产品经理视角点评 + 新词解释**，质量明显提升。不配也照常发（回到纯规则模式）。

1. 浏览器打开 https://platform.deepseek.com ，注册/登录。
2. 进入 **API Keys**（左侧「API keys」），点 **创建 API Key**，复制那串 `sk-...` 密钥（只显示一次，保存好）。
3. 余额里充一点钱即可（几块钱能用很久，每天一次调用约 <1 分钱）。

### 5. 配置密钥（Secrets）

1. 打开仓库页面 → **Settings** → **Secrets and variables** → **Actions**。
2. 点 **New repository secret**，依次添加：
   | Name | Value |
   |---|---|
   | `RESEND_API_KEY` | 第 1 步的 `re_...` 密钥 |
   | `TO_ADDRESS` | `your-mail@gmail.com`（可选，不设也默认发这里） |
   | `BILIBILI_COOKIE` | 可选，先留空或跳过 |
   | `DEEPSEEK_API_KEY` | 第 4 步的 `sk-...` 密钥（可选，不配则走纯规则） |

### 6. 手动触发一次测试

1. 仓库页面 → **Actions** → 左侧 `daily-ai-digest` → **Run workflow** → **Run workflow**（绿色按钮）。
2. 等 1~2 分钟跑完，打开 Gmail 检查是否收到日报。

收到邮件即完成！之后每天 7:30 自动发。

---

## 三、本地测试（可选）

```bash
pip install -r requirements.txt
python main.py --dry-run      # 生成 preview.html，可浏览器打开看效果
```

真发邮件需临时设置环境变量后 `python main.py`。

---

## 四、常见问题

- **7:30 没收到？** GitHub 定时任务可能有几分钟延迟；若仓库 60 天无任何提交，GitHub 可能暂停定时任务，进 Actions 页面手动启用一次即可。
- **邮件进垃圾箱？** 第一次收到后，把发件人加入通讯录/标记「非垃圾邮件」，之后一般就正常了。
- **B站内容为空？** B站接口偶有反爬，不影响其它信源；可登录 B站复制 Cookie 填入 `BILIBILI_COOKIE` 提高成功率。
- **B站链接打开被风控拦截？** Gmail 里点 B站视频直链有时会被 B站风控拦截。日报里 B站条目已附带「🔍 用标题搜 B站观看」的绿色链接，点它用标题直达 B站搜索；UP 主名也会标在来源后面，方便你核对是不是同一个视频。
- **想加/换信源？** 直接改 `config.py` 里的 `RSS_SOURCES` / `YOUTUBE_CHANNELS` / `BILIBILI_KEYWORDS`。

## 五、后续可升级（可选，找我即可）

- 换用 **DeepSeek-R1（deepseek-reasoner）**：点评更有推理深度，但更慢更贵（改 `llm.py` 里的 `DEEPSEEK_MODEL` 即可）。
- 增加 **抖音/小宇宙** 信源（需浏览器自动化，维护成本略高）。
