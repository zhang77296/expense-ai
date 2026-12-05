# 记账 AI 助手（expense-ai）

2026 GDUF 人工智能工作室二轮考核 · 方向一（AI 应用）· 选题 A：个人记账与消费分析 AI 助手。

一句话记账 → 拍小票识别 → 自动分类统计 → 自然语言查账。

## 做了什么

传统记账软件一笔消费要点五六次，坚持两周就放弃。这个项目把入口换成三种更自然的方式：

- **说一句话**：`昨天中午吃饭花了 36` → 解析成 `{金额 36, 类别 餐饮, 日期 2026-11-29}`
- **拍一张小票**：上传截图，OCR 出文字，再抽成同样的结构，识别不准的字段标出来让人确认
- **直接问**：`今天吃饭花了多少` → 解析出时间范围和类别，走数据库真查，不是让模型自由发挥

大模型只负责「把自然语言变成字段」，SQL 全部在 `database.py` 里写死模板 + 参数占位符，模型碰不到数据库。

## 技术栈

| 层 | 选型 | 说明 |
| --- | --- | --- |
| 后端 | FastAPI + Uvicorn | 自带 `/docs`，评审可以直接在页面上试接口 |
| 存储 | SQLite | 单文件、零部署，`database.py` 是唯一写 SQL 的地方 |
| 校验 | Pydantic | `schemas.py` 定义账单结构，脏数据进不了库 |
| 文本解析 | OpenAI 兼容接口 / 本地规则兜底 | 没配 key 时自动退化成正则，功能不中断 |
| 图像识别 | 百度 OCR（主）/ 智谱 GLM-4V-Flash（备） | 一个都没配时接口返回 503，提示手动填写 |
| 前端 | Streamlit | 单页，四个功能区 |
| 部署 | Docker + Compose | api 和 web 两个服务 |

## 目录结构

```
expense-ai/
├── main.py                 FastAPI 入口，接口都在这里
├── schemas.py              数据契约：Expense / ExpenseDraft / 类别白名单
├── database.py             存储层，所有 SQL 集中在此，参数化查询
├── llm_parser.py           一句话记账：LLM 优先，无 key 时走本地规则
├── query_parser.py         自然语言查账：问句 → 时间范围 + 类别
├── stats_service.py        按类别 / 按月聚合
├── category_service.py     类别归一化
├── budget_service.py       预算使用情况
├── prompts/expense_parse.txt  记账解析的提示词，单独放方便调
├── ocr_service.py          小票识别：百度 / 智谱双 provider，token 缓存
├── image_parser.py         OCR 文本 → 账单结构，带字段级置信度
├── upload.py               图片上传与确认入库的 APIRouter
├── app.py                  Streamlit 前端
├── load_demo.py            导入示例账单
├── demo_bills.csv          39 条示例数据，跨 3 个月、8 个类别
├── test_ocr.py             OCR 链路自检，53 项
├── tests/parse_cases.md    文本解析用例清单（手工核对用）
├── requirements.txt
├── .env.example            环境变量样板，真实 .env 不进仓库
├── Dockerfile
└── docker-compose.yml
```

![前端仪表盘](assets/01_frontend_dashboard.png)

## 快速开始（本地）

需要 Python 3.11。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1        # 报策略错误就先跑 Set-ExecutionPolicy -Scope Process Bypass
python -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

Copy-Item .env.example .env          # 不填任何 key 也能跑
python load_demo.py                  # 导入 39 条示例账单
uvicorn main:app --reload
```

浏览器打开 <http://127.0.0.1:8000/docs> 看接口。

前端另开一个终端：

```powershell
streamlit run app.py
```

打开 <http://127.0.0.1:8501>。

跑 OCR 链路的自检：

```powershell
python test_ocr.py
```

预期最后一行是 `全部通过`。

## Docker 启动

```bash
docker compose up -d --build
docker compose exec api python load_demo.py
```

- 后端 <http://127.0.0.1:8000/docs>
- 前端 <http://127.0.0.1:8501>
- 数据库落在 `expense-data` 卷里（容器内 `/data/expense.db`），容器删掉数据还在
- 两个服务共用同一个镜像，`api` 跑 uvicorn，`web` 跑 streamlit
- 如果项目根目录有 `.env`，会被自动传给 api 容器，OCR 就能直接用；没有 `.env` 也不会报错，`/record/ocr` 返回 503 提示手动填写

已实测：镜像构建通过，`api` 健康检查通过，容器内导入 39 条示例数据、`/expenses` 返回正常，前端 8501 可访问，容器内调用百度 OCR 返回 200 并正确抽出金额、日期、商户。

## 接口清单

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 健康检查 |
| POST | `/record/parse` | 一句话记账，只解析不入库 |
| POST | `/expenses` | 记账入库 |
| GET | `/expenses?month=2026-11` | 账单列表，不传 month 返回全部 |
| POST | `/budget` | 设置某月某类别预算 |
| GET | `/budget?category=餐饮&month=2026-11` | 预算使用情况；不传 category 返回当月总花费 |
| POST | `/query/ask` | 自然语言查账 |
| POST | `/record/ocr` | 上传小票/截图，返回结构化草稿 |
| GET | `/record/ocr/drafts/{id}` | 取回草稿，给确认界面用 |
| POST | `/record/ocr/confirm` | 修正后确认入库 |

## 功能验证

以下命令都能直接粘进 PowerShell，按顺序跑一遍就是完整演示。

**1. 一句话记账**

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/record/parse `
  -ContentType "application/json" -Body '{"text":"昨天中午吃饭花了36"}'
```

期望：`amount=36.0`、`category=餐饮`、`date` 是昨天。没配 LLM key 时走本地规则，结果一致。

**2. 入库**

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/expenses `
  -ContentType "application/json" `
  -Body '{"amount":36,"category":"餐饮","date":"2026-11-30","note":"午饭"}'
```

期望返回 `{"ok":true,"id":...}`。金额为负或类别不在白名单会返回 422。

**3. 预算与超支**

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/budget `
  -ContentType "application/json" -Body '{"category":"餐饮","monthly_limit":300,"month":"2026-11"}'

Invoke-RestMethod -Uri "http://127.0.0.1:8000/budget?category=餐饮&month=2026-11"
```

期望返回里有 `spent`、`remaining`、`over_budget` 三个字段。

**4. 自然语言查账**

```powershell
$body = @{ question = "今天吃饭花了多少" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/query/ask `
  -ContentType "application/json" -Body ([System.Text.Encoding]::UTF8.GetBytes($body))
```

目前支持的问法是「今天 / 昨天 + 餐饮类」。问句里没写时间会提示不支持，不会瞎猜。

**5. 小票识别**

在 `/docs` 里调 `POST /record/ocr`，选一张图片上传。
- 配了 OCR key → 返回 `draft`、`low_confidence`、`raw_text`、`provider`
- 没配 key → 返回 **503** 和「请手动填写这笔账」，不会 500

拿到 `draft_id` 后调 `POST /record/ocr/confirm`，带上 `{"draft_id":"..."}` 以及要改的字段，就会真正写库。

## OCR 配置

小票识别支持两个 provider，配任意一个即可：

| 变量 | 说明 |
| --- | --- |
| `BAIDU_OCR_API_KEY` / `BAIDU_OCR_SECRET_KEY` | 百度智能云文字识别，个人认证每月 1000 次免费 |
| `ZHIPU_API_KEY` | 智谱 GLM-4V-Flash，免费，作备用 |
| `OCR_PROVIDER` | 可选，留空则自动探测（baidu 优先） |

百度 key 的拿法：登录百度智能云 → 产品里搜「文字识别」→ 先领免费资源 → 再进「应用列表」创建应用 → 应用那一行会显示 API Key 和 Secret Key。**注意别去「访问控制 → API 密钥管理」找，那里的 AccessKey 是云账户凭证，调 OCR 会 401。**

所有密钥只写进本机 `.env`，`.env` 已在 `.gitignore` 里。仓库只放 `.env.example`。

## 团队分工

| 成员 | 负责模块 | 主要文件 |
| --- | --- | --- |
| 成员1 | 项目骨架、数据库、接口编排、Docker | `main.py`、`database.py`、`schemas.py`、`Dockerfile`、`docker-compose.yml` |
| 成员2 | 一句话记账、分类体系、预算逻辑 | `llm_parser.py`、`category_service.py`、`budget_service.py`、`prompts/` |
| 成员3 | OCR 与多模态输入 | `ocr_service.py`、`image_parser.py`、`upload.py`、`test_ocr.py` |
| 成员4 | 查账与统计 | `query_parser.py`、`stats_service.py` |
| 成员5 | 前端与交付文档 | `app.py`、示例数据、README、答辩 PPT |

## 已知问题与未完成部分

如实记录，方便评审判断完成度。

1. **镜像体积偏大**：前后端塞进同一个镜像，streamlit + pandas 占了不少空间。要瘦身可以拆成两个 Dockerfile，后端只装 fastapi 那几件。
2. **预算只支持类别维度**：没有实现「总预算」。`GET /budget` 不传 `category` 只返回当月总花费，不做超支判断。
3. **草稿存在内存里**：`upload.py` 的草稿 30 分钟过期，服务重启就丢。要持久化得加一张 `drafts` 表。
4. **OCR 解析规则覆盖有限**：`image_parser.py` 的规则在自造的 5 种小票版式上通过了测试，真实小票的错字、竖排、多栏还没充分覆盖。识别不准的字段会进 `low_confidence` 交给用户确认，这正是设计上留的兜底。
5. **自然语言查账覆盖面窄**：`query_parser.py` 目前只认「今天 / 昨天 + 餐饮类」的问法，`这个月吃饭花了多少`「上个月交通花了多少」这类还不支持，问句不匹配时会明确返回不支持，不会硬编结果。这是下一步要补的重点。
6. **自动化测试只覆盖 OCR 链路**：`test_ocr.py` 53 项断言覆盖图片校验、双 provider、错误码、草稿过期、入库全链路；其余模块靠上面「功能验证」的手工命令核对。
7. **前端功能偏演示**：Streamlit 单页做了统计图表、查账、账单列表；图片上传走 `/docs` 而不是页面上直接传，答辩时会说明。

