# 客户研究方法（Claude 执行规范）

## 一、研究流程（先缓存，后网络）
1. `python scripts/crm.py find "<公司名或域名片段>"` 查历史记录。
2. 有记录且 `research_expires_at` 未过期 → 直接复用，只补缺的字段。
3. 无记录/已过期 → `python scripts/research_website.py fetch <url>` 抓取并缓存，然后 `read <url>` 读取文本。
4. 判断匹配 → 停止或继续。**够了就停**，禁止无目的爬全站。

## 二、页面优先级（默认抓取首页 + 至多 5 页）
Homepage → About Us → Products → Brands → Projects → Contact Us（脚本按多语言 slug 自动识别）。
判断已足够时立即停止，不再抓更多页。

## 三、必须回答的问题（用于匹配判断）
1. 主营什么？（是新能源公司吗）
2. 是否销售：太阳能板 / 储能电池 / 逆变器 / 其他？
3. 销售哪些品牌？（电池品牌、逆变器品牌）
4. 有自有品牌吗？→ OEM/ODM 机会
5. 批发/分销还是零售/安装？（渠道属性）
6. 服务哪些市场/国家？
7. 有无储能产品扩展空间？（只卖逆变器→可推电池配套）
8. 哪类产品与我们互补？

## 四、证据等级（每条判断必须带等级，存 info_sources）
- CONFIRMED：官网/可靠公开资料明确证实（保留 URL）
- INFERRED：合理推断
- UNCLEAR：无法确认
- NOT_FOUND：未找到
**禁止把推断写成事实。**

## 五、停止条件（满足任一即停）
- 主营完全不匹配 → 停止深入研究，记 NOT_INTERESTED 或保持 NEW+veto
- 纯零售/个人消费者网站 → 停止
- CRM 已有有效研究记录 → 不重复研究
- 信息已足够生成个性化邮件 → 停止搜索
- 邮箱不存在或来源不可靠 → 不发送

## 六、联系人查找（限时，不烧 Token）
优先级角色：Purchasing/Procurement Manager → Sales Director → General Manager/CEO → Business Development → Import Manager → Product Manager。
来源优先级：官网 Contact 页 → 官网公开邮箱 → 公开商务资料 → 官方社媒。
每个客户最多记录 2–3 个联系人；没有就用官网销售邮箱。找不到就跳过，不硬找。
邮箱来源标记：VERIFIED（官网明确展示）/ PUBLIC（公开来源）/ INFERRED（推测格式，禁止发送）/ USER_LIST（用户名单导入）/ UNKNOWN。
**INFERRED 邮箱不允许发送。**

## 七、研究产出（存入 CRM）
业务摘要、销售产品列表、品牌列表、自有品牌、渠道类型、目标市场、匹配分析、合作方向（见下）、评分、语言。
合作方向取值：
- add_battery_line：客户无电池 → 增加储能电池产品线
- battery_inverter_bundle：卖逆变器 → 电池配套销售
- new_supplier：已卖电池 → 新供应商机会
- oem_odm：自有品牌 → OEM/ODM
- project_supply：EPC/集成商 → 项目配套
- expand_models：电池零售商 → 补充型号

## 八、评分（100 分制）
子项与上限见 config/sales_rules.yaml。Claude 给各子项打分（依据 CONFIRMED 信息），
`python scripts/score_leads.py --lead-id N --json '{"product_match":20,"dealer_attr":15,...}' [--veto "理由"]`
脚本计算总分与等级 S/A/B/C/D。一票否决时 grade 强制 D。
C、D 级不投入邮件资源。
