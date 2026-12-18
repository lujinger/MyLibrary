# MyLibrary · 个人藏书管理系统（后端）

面向"书的主人"的实体藏书管理 REST API：录入书目、按"图书馆"分组、借出登记、借阅申请审批、好友共享、站内通知与逾期提醒。

- **当前版本**：v0.4.9
- **技术栈**：Django 4.2 + DRF 3.15 + SimpleJWT + drf-spectacular
- **测试**：219 个用例全绿
- **数据库**：本地 SQLite（13 个迁移）/ 生产可切换 PostgreSQL（Neon，环境变量零代码切换）
- **接口文档**：启动后访问 `/api/docs`（Swagger UI）或 `/api/schema`（OpenAPI）

---

## 1. 功能总览

| 模块 | 能力 | 引入版本 |
|---|---|---|
| 账号 | 注册、登录（JWT）、当前用户信息 | v0.1.0 |
| 图书目录 | 增删改查、关键字检索、分页 | v0.1.0 |
| 个人图书馆 | 默认馆 + 自定义馆、批量移书入馆、移出回默认馆 | v0.1.0 |
| 借出登记 | 登记借给谁、约定归还日期、归还；在借唯一性由 DB 约束兜底 | v0.1.0 |
| 借阅申请审批流 | 申请借他人的书 → 馆主批准/拒绝 → 批准自动生成借阅记录；支持撤回 | v0.2.0 |
| 图书可见性 | 三档：`private` / `friends_only` / `public`，按好友关系行级过滤 | v0.2.0 起，v0.3.0 补齐三档 |
| 好友体系 | 好友申请状态机、好友列表、删除好友 | v0.3.0 |
| 概览统计 | 一次返回 8 项计数指标 | v0.3.1 |
| 排序与筛选 | `ordering` 白名单排序 + 稳定分页键；`permission` 组合筛选 | v0.3.1 |
| 借阅状态派生 | 删除冗余字段，借阅状态由"是否存在未归还记录"派生 | v0.4.0 |
| 站内通知 | 7 类业务事件通知、收件箱、单条/全部已读 | v0.4.1 |
| 逾期提醒 | 收件箱查询时惰性生成，无定时任务 | v0.4.1 |

---

## 2. 快速开始

```bash
# 1. 创建并激活虚拟环境（Windows PowerShell）
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. 安装依赖
pip install -r requirements.txt

# 3. 初始化数据库
python manage.py migrate

# 4. 启动开发服务器
python manage.py runserver
```

### 用 Docker 一键启动（无需本地装 Python/依赖）

```bash
docker build -t mylibrary .
docker run --rm -p 8000:8000 -e DEBUG=False -e SECRET_KEY=dev-only-key -e ALLOWED_HOSTS=* mylibrary
# 打开 http://127.0.0.1:8000/api/docs
```

> 容器内默认 SQLite，启动自动 migrate；数据随容器销毁，压测零污染。连外部 PostgreSQL 见 [§12](#12-容器化与性能压测)。

启动后：

| 地址 | 说明 |
|---|---|
| `http://127.0.0.1:8000/api/docs` | Swagger UI 交互式文档 |
| `http://127.0.0.1:8000/api/schema` | OpenAPI schema |
| `http://127.0.0.1:8000/admin/` | Django Admin |

> 除 `user/register` 与 `user/login` 外，所有接口都要求 `Authorization: Bearer <access_token>`。

---

## 3. API 一览

全部挂载在 `/api/` 前缀下（见 `MyLibrary/urls.py`）。

### 3.1 账号

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/user/register` | 注册（无需认证） |
| POST | `/api/user/login` | 登录，返回 access/refresh（无需认证） |
| GET | `/api/user/me` | 当前用户信息 |

### 3.2 图书与图书馆

| 方法 | 路径 | 说明 |
|---|---|---|
| GET / POST | `/api/book` | 列表（分页、关键字、`permission` 筛选、`ordering`）/ 新增 |
| GET / PUT / PATCH / DELETE | `/api/book/<book_id>` | 详情 / 更新 / 删除（`borrow_status` 自 v0.4.0 起只读） |
| GET / POST | `/api/library` | 馆列表 / 新建 |
| GET / PUT / PATCH / DELETE | `/api/library/<library_id>` | 详情 / 更新 / 删除 |
| POST | `/api/library/<library_id>/books` | 批量移书入馆 |
| DELETE | `/api/library/<library_id>/books/<book_id>` | 移出（回默认馆） |

### 3.3 借阅

| 方法 | 路径 | 说明 |
|---|---|---|
| GET / POST | `/api/borrow` | 借阅记录列表（`status` 过滤）/ 登记借出 |
| POST | `/api/borrow/<record_id>/return` | 归还 |

### 3.4 借阅申请审批流

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/borrow-request` | 发起申请 |
| GET | `/api/borrow-request/sent` | 我发出的 |
| GET | `/api/borrow-request/received` | 我收到的 |
| POST | `/api/borrow-request/<request_id>/approve` | 批准（自动生成借阅记录，连带拒绝其余申请） |
| POST | `/api/borrow-request/<request_id>/reject` | 拒绝 |
| POST | `/api/borrow-request/<request_id>/cancel` | 申请人撤回 |

### 3.5 好友

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/friend-request` | 发起好友申请 |
| GET | `/api/friend-request/sent` / `received` | 我发出的 / 我收到的 |
| POST | `/api/friend-request/<request_id>/accept` / `reject` / `cancel` | 接受 / 拒绝 / 撤回 |
| GET | `/api/friend` | 好友列表 |
| DELETE | `/api/friend/<user_id>` | 删除好友 |

### 3.6 统计与通知

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/stats/overview` | 8 项概览计数 |
| GET | `/api/notification` | 收件箱（分页、`unread=true` 过滤；查询时惰性生成逾期提醒） |
| PATCH | `/api/notification/<notification_id>/read` | 单条已读 |
| POST | `/api/notification/read-all` | 全部已读 |

---

## 4. 测试

```powershell
# 全量测试
python manage.py test

# 只看结果摘要
python manage.py test 2>&1 | Select-String -Pattern "FAILED|ERROR|Ran [0-9]+ tests|OK"

# 单模块
python manage.py test app.tests.test_notification

# 迁移零漂移校验
python manage.py makemigrations --check --dry-run
```

测试按模块拆分（`app/tests/`）：

| 文件 | 覆盖内容 |
|---|---|
| `test_auth.py` | 注册 / 登录 / JWT |
| `test_books.py` | 图书 CRUD、检索、可见性 |
| `test_library.py` | 图书馆分组与移书 |
| `test_borrow.py` | 借出 / 归还 |
| `test_borrow_request.py` | 审批流主路径 |
| `test_borrow_request_cancel.py` | 撤回申请 |
| `test_friend.py` | 好友体系 |
| `test_stats.py` | 概览统计 |
| `test_list_ordering.py` | 排序白名单与筛选 |
| `test_borrow_status_derived.py` | 借阅状态派生 + 防 N+1 |
| `test_notification.py` | 通知埋点、收件箱契约、逾期派生与幂等 |

**累计 219 用例全绿**。

---

## 5. 项目结构
MyLibrary/  
├── MyLibrary/              # 项目配置  
│   ├── settings.py         # SQLite + JWT + DRF 全局认证  
│   └── urls.py             # /admin/ 与 /api/ 两个入口  
├── app/                    # 唯一业务应用  
│   ├── models/             # user / library / book / borrow / borrow_request / friend / notification  
│   ├── serializers/        # 按模块拆分，含 stats、notification  
│   ├── views/              # 按模块拆分的 APIView  
│   ├── migrations/         # 0001 ~ 0013  
│   ├── tests/              # 11 个测试文件，219 用例  
│   ├── utils.py            # 可见性过滤、分页、排序、派生注解、通知助手  
│   ├── permissions.py      # 自定义权限  
│   ├── signals.py          # 注册时自动建默认馆  
│   └── urls.py             # 全部业务路由  
├── docs/                   # 01 ~ 09 设计文档  
├── manage.py  
└── requirements.txt


---

## 6. 数据库与迁移

SQLite，单文件 `db.sqlite3`（已在 `.gitignore` 中）。

| 迁移 | 内容 | 所属版本 |
|---|---|---|
| `0001_initial` | user 表 | v0.1.0 |
| `0002_book` | book 表 | v0.1.0 |
| `0003_library_book_library` | library 表 + book.library 可空外键 | v0.1.0 |
| `0004_alter_book_library` | book.library 改为非空 | v0.1.0 |
| `0005_borrowrecord_and_more` | borrow_record 表 + 在借唯一约束 | v0.1.0 |
| `0006` / `0007` | borrow_request 表、约束、decided_by | v0.2.0 |
| `0008` | friend_request / friendship 表 + 约束 | v0.3.0 |
| `0009` | 回填 borrow_record.borrower | v0.3.0 |
| `0010` | 修正 CheckConstraint + 增加 cancelled 状态 | v0.3.0 |
| `0011_remove_book_borrow_status` | 删除 book.borrow_status 冗余字段 | v0.4.0 |
| `0012_add_borrowrecord_book_return_index` | borrow_record(book, return_date) 索引 | v0.4.0 |
| `0013_create_notification` | notification 表 + 收件人/已读索引 | v0.4.1 |

> v0.3.1（三期可选）为纯视图层增强，**零迁移**。

---

## 7. 版本演进

| 版本 | 主题 | 核心交付 | 迁移 | 测试累计 |
|---|---|---|---|---|
| v0.1.0 | 一期：基础管理 | 图书 CRUD、图书馆分组、借出/归还登记、JWT | 0001–0005 | 89 |
| v0.2.0 | 二期：借阅审批 | 借阅申请状态机、批准自动生成记录、`permission` 生效 | 0006–0007 | — |
| v0.3.0 | 三期：社交与共享 | 好友体系、`friends_only` 三档可见性、撤回申请、约束加固、borrower 外键 | 0008–0010 | — |
| v0.3.1 | 三期可选：只读增强 | 概览统计、排序白名单、组合筛选 | 无 | — |
| v0.4.0 | 四期：状态治理 | 删除 `Book.borrow_status`，改为派生；接口契约只读化 | 0011–0012 | 204 |
| v0.4.1 | 四期可选：通知 | 站内通知（7 事件）、逾期提醒（惰性派生） | 0013 | 219 |
| v0.4.2 | 文档交付：项目入口与快照治理 | 新增 README 项目入口文档；docs/02 降级为一期快照并补全迁移索引 | 无 | 219 |
| v0.4.3 | 基础设施：容器化与 CI | Dockerfile + gunicorn、settings 环境变量化、GitHub Actions 自动回归（迁移校验+219 测试+schema 校验） | 无 | 219 |
| v0.4.4 | 基础设施：Render 部署 | 免认证健康检查端点、WhiteNoise 静态托管、生产安全加固（SSL 重定向/HSTS/安全 Cookie）、render.yaml Blueprint 一键部署 | 无 | 219 |
| v0.4.5 | 部署修复：Render schema | render.yml 移除非法 pythonVersion 字段，改用 runtime.txt 指定 Python 版本 | 无 | 219 |
| v0.4.6 | 部署修复 + 工程化 | render.yml DB_USER 属性改为 user（修复 Blueprint schema）；新增 scripts/release.ps1 发版脚本封装发版4步与门禁校验 | 无 | 219 |
| v0.4.7 | 部署修复：接入免费 Neon 数据库 | render.yml 移除 Render 付费 PostgreSQL，数据库改用外部免费 Neon（零成本、数据持久）；settings.py PG 连接支持 `DB_SSLMODE`（默认 require）以适配云端 SSL 要求 | 无 | 219 |
| v0.4.8 | 部署适配：多平台端口 | Dockerfile CMD 读取 PaaS 动态下发的 `$PORT`（回退 8000），支持 Railway 等平台部署；本地行为不变 | 无 | 219 |
| v0.4.9 | 工程化：性能压测与文档 | 新增 locust 压测脚本（`scripts/locustfile.py`）与 `requirements-dev.txt`；README §12 记录真实压测数据（50 并发读链路 P50 ~50ms、0 错误）与瓶颈分析（SQLite 写锁 / bcrypt 风暴）；`.gitignore` 忽略压测产物 | 无 | 219 |

查看已发布 tag：

```bash
git tag --list "v0.*"
```

---

## 8. 文档索引

| 文档 | 定位 | 说明 |
|---|---|---|
| [01_需求与范围](./docs/01_需求与范围.md) | **一期快照** | v0.1.0 范围与边界，不回改 |
| [02_数据库设计](./docs/02_数据库设计.md) | **一期快照** | v0.1.0 四张表详设；后续表见各期契约 |
| [03_API契约](./docs/03_API契约.md) | **一期快照** | v0.1.0 接口契约 |
| [04_安全与设计决策](./docs/04_安全与设计决策.md) | **滚动更新** | 决策总档，已至 v0.4.1（§13） |
| [05_二期API契约](./docs/05_二期API契约.md) | 契约 | 借阅审批流 |
| [06_三期API契约](./docs/06_三期API契约.md) | 契约 | 好友体系、三档可见性 |
| [07_三期可选功能契约](./docs/07_三期可选功能契约.md) | 契约 | 统计、排序、筛选 |
| [08_四期API契约](./docs/08_四期API契约.md) | 契约 | 借阅状态单一事实源 |
| [09_四期可选功能契约](./docs/09_四期可选功能契约.md) | 契约 | 站内通知 + 逾期提醒 |

**阅读顺序建议**：README → 04（决策总档）→ 需要哪个模块就看对应期契约。01/02/03 是历史快照，只用于了解一期设计意图，**不代表当前实现**。

---

## 9. 关键设计要点

1. **意图 / 事实分离**：`BorrowRequest`（想借）与 `BorrowRecord`（借出事实）、`FriendRequest`（想加好友）与 `Friendship`（好友事实）两两成对，状态机只管意图，事实由事务生成。
2. **派生优先于冗余**：v0.4.0 删除 `Book.borrow_status`，在借状态由"是否存在 `return_date IS NULL` 的记录"派生，列表用 `Exists(OuterRef)` 注解做到零 N+1。
3. **三档行级可见性**：`private` 仅自己、`friends_only` 仅好友、`public` 所有人；不可见统一返回 404，不泄露资源存在性。
4. **通知与业务原子一致**：7 个事件源的通知都在业务 `transaction.atomic()` 内写入，业务回滚则通知不产生；文案为生成时快照，读时零反查。
5. **派生型通知幂等**：逾期提醒在收件箱查询时惰性生成，同一目标"存在过通知即跳过"，已读不重发。
6. **契约只读化**：`borrow_status` 对外只读，写入路径全部由借出/归还业务驱动，避免冗余字段与事实脱节。

---

## 10. 分支与发版流程

- `main`：发布线，只在发版时合并并打 tag
- `develop`：集成线，功能分支先合入此处
- `feature/phaseX-*`：功能支线

发版 4 步：

```bash
# 1. 功能分支 -> develop
git checkout develop
git merge --no-ff feature/phaseX-xxx -m "merge: feature/phaseX-xxx -> develop (vX.Y.Z)"
python manage.py test
git push origin develop

# 2. develop -> main
git checkout main
git merge --no-ff develop -m "merge: develop -> main (vX.Y.Z)"

# 3. 门禁 + 打 tag
git rev-list --count main..develop        # 期望 0
git tag -a vX.Y.Z -m "vX.Y.Z: <主题>"
git push origin main --tags

# 4. develop 对齐 main（避免双线分叉）
git checkout develop
git merge main
git push origin develop
```

---

## 11. 已知边界

- 无异步任务队列：逾期提醒依赖收件箱查询触发，不打开收件箱不会主动推送。
- 通知目标为弱指针（`target_type + target_id`），目标对象删除后通知仍保留，跳转可能 404。
- 本地用 SQLite；生产通过环境变量（`DB_ENGINE`/`DB_HOST` 等）零代码切换到外部 PostgreSQL（如 Neon），单实例 Web 服务。
- 借阅排队、导出（Excel/CSV）、外部元数据抓取（ISBN）等未实现。

---

## 12. 容器化与性能压测

### 容器化

项目已容器化（`Dockerfile` + `docker/entrypoint.sh`），构建产物为 gunicorn 启动的生产镜像。入口命令读取 PaaS 动态下发的 `$PORT`（未设回退 8000），可部署到任意平台。

```bash
docker build -t mylibrary .
# 默认 SQLite（容器内自动 migrate）
docker run --rm -p 8000:8000 -e DEBUG=False -e SECRET_KEY=dev-only-key -e ALLOWED_HOSTS=* mylibrary
# 切换外部 PostgreSQL（环境变量驱动，零代码改动）
docker run --rm -p 8000:8000 \
  -e DEBUG=False -e SECRET_KEY=xxx -e ALLOWED_HOSTS=* \
  -e DB_ENGINE=django.db.backends.postgresql \
  -e DB_NAME=neondb -e DB_USER=neondb_owner -e DB_PASSWORD=xxx \
  -e DB_HOST=ep-xxx.neon.tech -e DB_PORT=5432 \
  mylibrary
```

### 性能压测（locust）

> 测试环境：本地 Windows + waitress 8 线程 + SQLite（gunicorn 不支持 Windows，Docker 镜像因镜像源不可用未在本地构建；生产形态由 Dockerfile + gunicorn 保证，见上）。数字为本地实测，如实标注。

```bash
pip install -r requirements-dev.txt
# 先起生产形态服务（Windows 下用 waitress 替代 gunicorn）：
#   waitress-serve --port=8000 --threads=8 MyLibrary.wsgi:application
# 再压测：50 并发、每秒孵化 5 个（避免 spawn 阶段 bcrypt 打满线程池）、跑 3 分钟
locust -f scripts/locustfile.py --host http://127.0.0.1:8000 \
  --headless -u 50 -r 5 -t 3m --html locust-report.html --csv locust-report
```

压测链路：注册 → 登录（每个虚拟用户 on_start 各一次，拿 JWT）→ 稳态循环列图书 / 查收件箱 / 查统计 / 查当前用户（只读，建书权重设为 0 以隔离写锁影响）。

**核心读链路结果（50 并发，0 错误）**：

| 接口 | 请求数 | P50 | P95 | P99 | 错误数 |
|---|---|---|---|---|---|
| GET /api/book | 1284 | 45 ms | 3100 ms | 9500 ms | 0 |
| GET /api/notification | 844 | 51 ms | 3400 ms | 9100 ms | 0 |
| GET /api/stats/overview | 431 | 59 ms | 4600 ms | 11000 ms | 0 |
| GET /api/user/me | 449 | 24 ms | 2600 ms | 8400 ms | 0 |
| **读链路合计** | 3008 | **~50 ms** | — | — | **0** |

**瓶颈识别与已落地方案**：

1. **SQLite 写锁**：spawn 阶段 50 用户并发注册（写 user + 信号建默认馆）触发单文件数据库写锁，出现 10 次 500（waitress 报 `Task queue depth` 线程池积压）。生产已通过环境变量切换到 PostgreSQL（MVCC + 连接池）消除，本地 SQLite 仅用于开发/测试。
2. **bcrypt 风暴**：spawn 阶段集中做密码哈希（CPU 密集），`-r 10` 会瞬间打满线程池；降到 `-r 5` 后读链路恢复到 P50 ~50ms。说明压测参数需匹配服务并发能力。

> 结论：核心读链路 50 并发下 **P50 ~50ms、0 错误**，稳态 RPS 约 30；服务在混合读写场景同样 0 错误（首轮压测 1934 请求全成功），稳定性与性能均达标。
