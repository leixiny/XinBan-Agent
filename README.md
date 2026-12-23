# 晓办 XinBan-Agent

> 一个能听、能排、能协商、能记住你的中文个人事务协同智能体

「晓办」面向大学生的高频事务场景（作业截止、论文投稿、报销、会议、邮件），把"自然语言 → 结构化任务 → 冲突排程 → 工具执行 → 结果反思"打通成闭环。它不是只会聊天的助手：说的每一句话都会真正落到本地数据库里。

---

## 核心能力

| 能力 | 说明 |
|---|---|
| 自然语言入口 | 一句话下达多条任务，自动拆解截止时间、优先级、类别与依赖 |
| 约束排程 | 区间重叠判定 + 滑动窗口搜索，冲突时给出可行时段 |
| 工具执行 | 11 个可被大模型调用的工具（日程 / 待办 / 邮件草稿 / 报销账单） |
| 附件理解 | 支持 pdf / docx / xlsx / csv / txt / 图片，解析后进入上下文 |
| 三级降级 | 大模型函数调用 → 规则 NLU → 安全拦截，断网也能完整演示 |

## 三项创新机制

1. **多方案冲突协商** —— 冲突时不只报错，而是给出 2–3 个方案，每个方案带四维打分（时间偏好 / 截止匹配 / 冲突风险 / 依赖满足）与"推荐理由 / 需要权衡"两条人话说明，可一键采纳。
2. **临期主动提醒与延期链识别** —— 扫描逾期与三日内到期任务；同一任务延期 ≥2 次时判定为"颗粒度问题"，给出按类别定制的拆解建议，≥4 次时强制用户选择"拆解"或"正式放弃"。
3. **基于采纳行为的偏好学习** —— 每次采纳方案都会记录时间窗，按占比偏离基线自动算出 `-20 ~ +40` 的排程权重，系统越用越贴合你的作息。

## 多模型自动路由

三档模型按请求特征自动选择，任一档失败自动降级，全部失败回落到规则模式：

| 档位 | 触发条件 | 默认模型 |
|---|---|---|
| `fast` 快速档 | 日常短指令 | `deepseek-chat` |
| `strong` 复杂档 | 输入 > 120 字或带文档正文 | `qwen-plus` |
| `vision` 看图档 | 消息含图片 | `glm-4v-flash` |

选路结果会写进界面的「执行追踪」面板，可看到本次由哪个模型响应、是否发生过降级。

## 系统架构

```mermaid
flowchart TB
    subgraph UI[交互层 · Streamlit 五页]
        A1[智能助手] --- A2[事务看板] --- A3[冲突协商] --- A4[实验评估] --- A5[运行状态]
    end
    subgraph ORCH[编排层]
        B[XinBanAgent.chat<br/>安全红线 → 选路 → 排程 → 工具 → 反思 → 落库]
    end
    subgraph CAP[能力层]
        C1[NLU 解析] --- C2[约束排程] --- C3[工具路由]
        C4[记忆反思] --- C5[附件解析] --- C6[偏好学习] --- C7[临期提醒]
    end
    subgraph TOOL[工具层 · 11 个函数]
        D1[calendar ×3] --- D2[todo ×3] --- D3[email ×2] --- D4[expense ×3]
    end
    subgraph DATA[数据层 · SQLite 六表]
        E[calendar_tasks / todos / email_drafts / expenses / interactions / preference_events]
    end
    subgraph LLM[模型层]
        F[ModelRouter<br/>fast / strong / vision + 失败降级]
    end
    UI --> ORCH --> CAP --> TOOL --> DATA
    ORCH -.可选.-> LLM
```

## 快速开始

```bash
git clone https://github.com/leixiny/XinBan-Agent.git
cd XinBan-Agent

# 建议使用 Python 3.10+
pip install -r requirements.txt

# 启动（Windows 下如 python 不可用，用 py 代替）
PYTHONPATH=. python -m streamlit run src/ui/app.py --server.port 8601
```

打开 `http://localhost:8601`。首次启动会自动建表并创建 `data/xinban.db`。

**不填任何 Key 也能用**：系统会以规则模式运行，排程、冲突检测、协商、提醒全部可用。

## 配置大模型

在左侧「🎛️ 运行模式」里切到「大模型模式」，展开「快速档配置」填入 Key 并点「应用并自检」。
配置会保存到本机 `data/llm_state.json`（已加入 `.gitignore`），下次启动自动加载，无需重复填写。

支持任何 OpenAI 兼容服务，改 `Base URL` 与模型名即可：

| 服务商 | Base URL | 文本模型 | 视觉模型 |
|---|---|---|---|
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat` | — |
| 通义千问 | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` | `qwen-vl-plus` |
| 智谱 GLM | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-flash` | `glm-4v-flash` |
| OpenAI | `https://api.openai.com/v1` | `gpt-4o-mini` | `gpt-4o-mini` |
| 本地 Ollama | `http://localhost:11434/v1` | `qwen2.5:7b` | `llava:13b` |

需要识别图片时，必须在「三档模型配置 → 看图档」里单独配一个视觉模型的 Key。

## 部署到公网

推荐 Streamlit Community Cloud（免费、固定网址、改了代码自动重新部署）：

1. 用 GitHub 账号登录 https://share.streamlit.io ，New app 选择本仓库
2. Main file path 填 `src/ui/app.py`
3. **Python version 选 3.12**（不建议 3.14，部分依赖尚无预编译包）
4. 在 Advanced settings → Secrets 里填模型配置，部署后自动生效，无需在界面手填：

```toml
LLM_API_KEY = "sk-xxx"
LLM_BASE_URL = "https://api.deepseek.com/v1"
LLM_MODEL = "deepseek-chat"

# 可选：看图档
VISION_API_KEY = "sk-yyy"
VISION_BASE_URL = "https://open.bigmodel.cn/api/paas/v4"
VISION_MODEL = "glm-4v-flash"
```

之后每次 `git push`，平台都会自动重新部署，改动次数不限。

## 数据持久化（Supabase）

默认使用本地 SQLite，云端重启/休眠/重新部署会丢失数据。把数据库换成 Supabase 免费 PostgreSQL 即可持久化：

1. 注册 https://supabase.com ，新建一个 Project（区域选 Singapore，密码自己设一个）
2. 进入 Project → 左下 `Project Settings` → `Database` → 找到 **Connection string** → 选 **Session pooler**
3. 复制形如 `postgresql://postgres.xxxx:密码@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres` 的连接串
4. 把它加进 Streamlit Secrets：

```toml
DATABASE_URL = "postgresql://postgres.xxxx:密码@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres"
ADMIN_PASSWORD = "你自己设的管理口令"
```

5. Reboot app。启动时会自动在 Supabase 建表；侧边栏「🔐 管理后台」页顶部会显示 **PostgreSQL（云端持久化）**

> 连接串里如果密码含 `@` `#` 等特殊字符，需要做 URL 编码（`@` → `%40`）。
> 未配置 `DATABASE_URL` 时自动回退 SQLite，本地开发无需任何数据库服务。

## 管理后台

左侧导航第六项「🔐 管理后台」，口令来自 Secrets 的 `ADMIN_PASSWORD`（本地默认 `xinban-admin`）：

- **交互历史**：按关键词搜索用户输入与回复、只看失败、查看单条详情（含工具调用 JSON 与反思）
- **业务数据**：浏览待办 / 日程 / 账单 / 邮件草稿 / 偏好事件
- **数据维护**：导出全库快照（JSON 备份）、从快照恢复、按表清空（需输入确认词）

## 目录结构

```
XinBan-Agent/
├── src/
│   ├── agent/
│   │   ├── xinban_agent.py    # 编排层主类
│   │   ├── nlu.py             # 规则 NLU：意图/时间/优先级/拆解/澄清
│   │   ├── scheduler.py       # 冲突检测、候选搜索、多方案协商
│   │   ├── tool_router.py     # 工具注册、参数派发、规则路由
│   │   ├── llm_agent.py       # 多轮函数调用循环 + 参数守卫
│   │   ├── model_router.py    # 三档模型自动路由与降级
│   │   ├── memory.py          # 交互记录与反思
│   │   ├── attachment.py      # 多格式附件解析
│   │   ├── reminder.py        # 临期扫描、延期链识别
│   │   └── preference.py      # 偏好学习
│   ├── tools/                 # 日程/待办/邮件/账单 四组共 11 个工具
│   ├── db/database.py         # 六张表的建表、迁移与 DAO
│   ├── llm/client.py          # OpenAI 兼容客户端
│   ├── ui/app.py              # Streamlit 五页界面
│   └── config.py              # 全局配置与本地持久化
├── tests/test_cases.py        # 8 条端到端用例
├── docs/设计说明书.html        # 1.27 万字设计说明书（含 9 幅矢量图）
└── requirements.txt
```

## 测试

```bash
PYTHONPATH=. python tests/test_cases.py
```

覆盖批量下达、查询、排程、延期、账单核对、模糊澄清、危险指令拦截、单任务创建 8 条路径；
界面层使用 `streamlit.testing.v1.AppTest` 做五个页面的无头回归。

## 数据与隐私

- 所有事务数据保存在本地 `data/xinban.db`，不上传第三方
- 调用模型时只发送必要的事务摘要，不发送账单金额明细与收件人地址
- API Key 仅存本机 `data/llm_state.json`，界面全程掩码显示
- 仓库不包含任何密钥、数据库文件与本地配置

## 文档

完整设计说明书见 [docs/设计说明书.html](docs/设计说明书.html)，包含需求分析、架构设计、核心算法、
三项创新机制推导、数据模型、界面设计、测试评估与安全设计，可直接浏览器打开或 `Ctrl+P` 导出 PDF。

## License

本项目为课程作业，仅用于学习与交流。
