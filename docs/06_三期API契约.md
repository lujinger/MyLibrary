# 06 · 三期 API 契约（v0.3.0）

> **文档驱动流程**：本文评审通过后才进入 model 层开发；契约即需求，开发全程以本文为依据。
> 
> 本文只写**增量**：一期契约见 [03_API契约](./03_API契约.md)，二期见 [05_二期API契约](./05_二期API契约.md)，决策档案见 [04_安全与设计决策](./04_安全与设计决策.md)。

## 1. 三期范围回顾

| 能力 | 内容 | 来源 |
|---|---|---|
| 好友体系 | 新增 `FriendRequest`（好友请求）+ `Friendship`（好友事实）两张表，好友请求状态机，好友列表与删除 | 功能演进（一期"明确不做"、二期 docs/05 预留 `friends_only`） |
| `friends_only` 激活 | 行级可见性从二档扩展为 private / friends_only / public 三档 | 二期预留值激活 |
| 撤回借阅申请 | `BorrowRequest` 加 `cancelled` 状态 + `CancelView` | Review 遗留 item 19③ |
| DB 约束加固 | `CheckConstraint` 钉死 `status` ↔ `decided_at` 同步 | Review 遗留 item 4 |
| 查询优化 | `BorrowRecord` 加 `borrower` 外键，简化 `scope=incoming` 查询 | Review 遗留 item 16 |

**明确不做（推到四期）**：
- `Book.borrow_status` 冗余字段治理（Review item 12 / 17③ / 19②）—— 动模型 + 4 个视图 + 一期 89 测试，重构面大，与三期主题无关，单独立项。
- 消息通知 —— 横切多模块，易膨胀范围，四期评估是否引入异步任务。

## 2. 数据结构增量

### 2.1 新表：FriendRequest（好友请求）

**语义**：表达"想加好友"的意图（pending → accepted/rejected/cancelled）。`accepted` 后由事务生成 `Friendship`（事实）—— 与二期 `BorrowRequest` → `BorrowRecord` 的"意图/事实分离"模式完全统一。

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| request_id | AutoField | PK | |
| requester | FK → user | CASCADE | 发起人，`related_name='friend_requests_sent'` |
| addressee | FK → user | CASCADE | 被申请人，`related_name='friend_requests_received'` |
| message | varchar(200) | 空串默认 | 申请留言（空串单态，禁用 null） |
| reject_reason | varchar(200) | 空串默认 | 拒绝原因；被申请人拒绝时传入，与借阅申请对称（统一交互） |
| status | varchar(20) | 默认 pending | `pending / accepted / rejected / cancelled` |
| decided_at | datetime | 可空 | 处理时间 |
| created_at / updated_at | datetime | auto | ordering: `-created_at, -request_id` |

**约束**：

```python
# 防止同一发起人对同一被申请人重复 pending
models.UniqueConstraint(
    fields=["requester", "addressee"],
    condition=models.Q(status="pending"),
    name="unique_pending_friend_request",
)
# CheckConstraint：status != pending 时 decided_at 必须非空；status == pending 时必须为空（纵深防御）
models.CheckConstraint(
    check=~models.Q(status="pending") & models.Q(decided_at__isnull=False),
    name="fr_decided_at_set_when_resolved",
),
models.CheckConstraint(
    check=models.Q(status="pending") & models.Q(decided_at__isnull=True),
    name="fr_decided_at_null_when_pending",
),
```

> ⚠️ **CHECK 在测试里测不出**：SQLite 默认不强制 CHECK 约束，测试无法验证。契约要求上线后**在生产 MySQL 手动验证**（插一条 `status=accepted, decided_at=NULL` 的记录应被拒绝），避免虚假安全感。

> 另：部分唯一约束（`condition=...`）在 MySQL 上 Django 会跳过创建，生产实际不生效，详见 §5.4。

### 2.2 新表：Friendship（好友关系事实）

**语义**：双方互为好友的事实，由 `FriendRequest` 被接受时在事务内创建。无向关系，一条记录代表一对好友。

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| friendship_id | AutoField | PK | |
| user_a | FK → user | CASCADE | `related_name='friendships_a'` |
| user_b | FK → user | CASCADE | `related_name='friendships_b'` |
| created_at | datetime | auto_add | 成为好友的时间 |

**约束**（无向关系去重的核心）：

```python
# 强制 user_a_id < user_b_id：(alice,bob) 与 (bob,alice) 只会存一条，天然去重
models.CheckConstraint(
    check=models.Q(user_a__lt=models.F("user_b")),
    name="friendship_user_a_lt_user_b",
),
models.UniqueConstraint(fields=["user_a", "user_b"], name="unique_friendship_pair"),
```

- **写入规则**：建关系时永远 `a, b = sorted([requester_id, addressee_id])`，小的放 `user_a`，大的放 `user_b`。`get_or_create` 保证幂等。
- **查询规则**："我的好友" = `Q(user_a=me) | Q(user_b=me)`，取对端（我是 a 取 b，我是 b 取 a）。
- **删除规则**：`DELETE /friend/<user_id>` 找到包含我与对方的唯一一条 `Friendship` 删除；`FriendRequest` 不回删（保留历史，其 status 保持 accepted，不影响约束——约束只锁 pending）。
- 不加 `updated_at`：好友关系无"修改"语义，只有建/删。

### 2.3 增量修改：BorrowRequest 加 cancelled 状态 + CheckConstraint

`STATUS_CHOICES` 追加（`max_length=20` 余量由二期 item 3 预留，无需改长度）：

```python
STATUS_CANCELLED = "cancelled"
STATUS_CHOICES = [
    (STATUS_PENDING, "待处理"),
    (STATUS_APPROVED, "已批准"),
    (STATUS_REJECTED, "已拒绝"),
    (STATUS_CANCELLED, "已撤回"),  # 三期新增
]
```

加与 §2.1 对称的 `CheckConstraint`（Review item 4，纵深防御；视图层已用 `update_fields` 一起写保证同步，见 docs/04 §9.6）：

```python
models.CheckConstraint(
    check=~models.Q(status="pending") & models.Q(decided_at__isnull=False),
    name="br_decided_at_set_when_resolved",
),
models.CheckConstraint(
    check=models.Q(status="pending") & models.Q(decided_at__isnull=True),
    name="br_decided_at_null_when_pending",
),
```

### 2.4 增量修改：BorrowRecord 加 borrower 外键（Review item 16）

```python
borrower = models.ForeignKey(
    User, null=True, blank=True, on_delete=models.SET_NULL,
    related_name="borrowed_records", verbose_name="借阅人（系统用户）",
)
```

- **写入规则**：审批流产生的记录，批准时写 `borrower = request.requester`；一期手工登记的记录 `borrower = NULL`（`borrower_name` 保留自由文本）。
- **与 `borrower_name` 并存**：`borrower` 是当前引用（用户注销走 `SET_NULL`），`borrower_name` 是借出时的名字快照（审计不丢）。两者职责不同，不互相替代。
- **迁移必须回填**：存量审批流记录（`request` 非空）的 `borrower` 回填为对应 `request.requester`，否则 `scope=incoming` 切换为 `borrower=me` 后查不到二期数据。用 `RunPython` 回填，迁移内断言回填数 == 存量审批流记录数。
- **纯增量迁移**：可空列 + 无约束变更，对一期手工登记记录零影响（其 `borrower` 保持 NULL）。

## 3. 新增接口

### 3.1 数据结构

**FriendRequestOut 结构**：

```json
{
  "request_id": 1,
  "requester": 2, "requester_name": "alice",
  "addressee": 3, "addressee_name": "bob",
  "message": "想加好友", "reject_reason": "",
  "status": "pending", "decided_at": null, "created_at": "..."
}
```

**FriendOut 结构**（好友列表项）：

```json
{ "user_id": 3, "username": "bob", "avatar_url": "..." }
```

### 3.2 路由总览

| 方法 | 路径 | name | 说明 |
|---|---|---|---|
| POST | /friend-request | friend-request-create | 发起好友请求 |
| GET | /friend-request/sent | friend-request-sent | 我发出的请求（分页） |
| GET | /friend-request/received | friend-request-received | 我收到的请求（分页） |
| POST | /friend-request/\<request_id\>/accept | friend-request-accept | 接受请求（仅被申请人）→ 事务建 Friendship |
| POST | /friend-request/\<request_id\>/reject | friend-request-reject | 拒绝请求（仅被申请人，带 reject_reason） |
| POST | /friend-request/\<request_id\>/cancel | friend-request-cancel | 撤回请求（仅发起人） |
| GET | /friend | friend-list | 我的好友列表（分页 + keyword 搜索） |
| DELETE | /friend/\<user_id\> | friend-delete | 删除好友 |
| POST | /borrow-request/\<request_id\>/cancel | borrow-request-cancel | 撤回借阅申请（仅申请人） |

### 3.3 发起好友请求 `POST /friend-request`

- 请求体：`{ "addressee_id": 3, "message": "想加好友" }`（`message` 可空）
- 校验顺序（字段格式最先，后业务）：
  1. 字段级：`addressee_id` 必填且为整数 → 400 字段级
  2. 被申请人不存在 → `404`（不泄露存在性，沿用 IDOR 原则）
  3. 不能加自己 → `400 {"detail": "不能添加自己为好友"}`
  4. 已是好友（存在包含双方的 `Friendship`）→ `400 {"detail": "你们已经是好友"}`
  5. 已有我→他的 pending 请求 → `400 {"detail": "你已发送过好友请求，请等待处理"}`（应用层友好提示；DB 部分唯一约束兜底并发，`IntegrityError` 转译同一 400）
- 成功：`201` 返回 `FriendRequestOut`（status=pending）

### 3.4 我发出的 `GET /friend-request/sent`

- 过滤：`requester=request.user`；查询参数：`status`（可选，非法值 400）、`page`/`page_size`
- 成功：`200` 分页结构 `{total, page, page_size, items: FriendRequestOut[]}`

### 3.5 我收到的 `GET /friend-request/received`

- 过滤：`addressee=request.user`（IDOR 防护：只看发给我的请求）
- 其余同 3.4

### 3.6 接受 `POST /friend-request/<request_id>/accept`

- 仅 `addressee`（被申请人）可操作
- 事务时序：
  ```text
  1. get_object_or_404(FriendRequest, request_id=…, addressee=me)  → 不是发给我的 404
  2. transaction.atomic:
     2.1  CAS：filter(pk=…, addressee=me, status=pending)
               .update(status=accepted, decided_at=now, updated_at=now)
          updated == 0 → 400 已处理
     2.2  a, b = sorted([requester_id, addressee_id])
          Friendship.objects.get_or_create(user_a_id=a, user_b_id=b)
  ```
- 错误：不是发给我的请求 → `404`；已处理 → `400 {"detail": "该请求已处理，不能重复操作"}`
- 幂等：若对方已先发过一条 accepted（极端并发），`get_or_create` 保证不重复建关系；但 CAS 会让后到的 accept 返回 400，避免重复处理。

### 3.7 拒绝 `POST /friend-request/<request_id>/reject`

- 请求体：`{ "reject_reason": "暂不添加" }`（可选，留空表示不填）—— 与借阅申请拒绝统一交互
- 仅 `addressee`；CAS：`filter(pk=…, addressee=me, status=pending).update(status=rejected, decided_at=now, reject_reason=…, updated_at=now)`，`updated==0` → `400`
- 错误同 3.6 的 404 与"已处理"400

### 3.8 撤回 `POST /friend-request/<request_id>/cancel`

- 仅 `requester`（发起人）可操作
- CAS：`filter(pk=…, requester=me, status=pending).update(status=cancelled, decided_at=now, updated_at=now)`
- 错误：不是我发的请求 → `404`；已处理 → `400`
- 语义：撤回后发起人可重新发起（部分唯一约束只锁 pending，cancelled 不拦）

### 3.9 我的好友列表 `GET /friend`

- 数据源：`Friendship.objects.filter(Q(user_a=me) | Q(user_b=me))`，取对端用户
- 支持 `page`/`page_size`（默认 10，上限 50）；支持 `keyword` 按用户名模糊搜索
- 成功：`200` 分页结构 `{total, page, page_size, items: FriendOut[]}`

### 3.10 删除好友 `DELETE /friend/<user_id>`

- 找到包含我与对方的 `Friendship`：`a, b = sorted([me.pk, user_id])` → `get_object_or_404(Friendship, user_a_id=a, user_b_id=b)`
- 对方不是我的好友（关系不存在）→ `404`（不泄露"这个用户存不存在"，沿用 IDOR 原则）
- 成功：`204`，删除关系；不回删 `FriendRequest`（保留历史，accepted 状态不影响约束）

### 3.11 撤回借阅申请 `POST /borrow-request/<request_id>/cancel`（Review item 19③）

- 仅 `requester`（申请人）可操作
- CAS：`filter(pk=…, requester=me, status=pending).update(status=cancelled, decided_at=now, decided_by=me, updated_at=now)`，`updated==0` → `400`
- 错误：
  - 申请不存在 / 不是我的申请 → `404`
  - 已处理（approved / rejected）→ `400 {"detail": "该申请已处理，不能撤回"}`
- 语义：
  - 不生成借阅记录、不改书状态（撤回是申请人主动放弃，书主无需操作）
  - `decided_by` = 申请人本人（谁处理的：撤回是自己处理自己的申请；与自动批量拒绝的 `decided_by=NULL` 可区分）
  - `cancelled` 不占部分唯一约束（只锁 pending），申请人可重新申请

## 4. 既有接口变更

### 4.1 `GET /book`：新增 `scope=friends`

| scope | 过滤条件 | 说明 |
|---|---|---|
| 不传 | `owner=request.user` | 我的书——一、二期行为不变 |
| `public` | `Q(permission="public") & ~Q(owner=me)` | 所有他人的 public 书（二期已有，不变；**含好友的 public 书**） |
| `friends`（三期新增） | `Q(owner__in=my_friends) & Q(permission__in=["public","friends_only"])` | **好友的所有可借书**（public + friends_only），不含 private |

- **为什么 scope=friends 含 public + friends_only**：借好友的书时，关心的是"好友有哪些书我能借"，而非按权限档位拆分。`scope=friends` 一次返回好友的全部可借书，前端无需合并两次请求。
- **与 scope=public 的重叠**：好友的 public 书同时出现在 `scope=public` 和 `scope=friends`，这是**预期的**——两个 scope 是不同浏览维度（"全网公开书" vs "我好友的可借书"），前端按需取用。
- 非法 scope → `400 {"detail": "scope 参数只支持 public / friends"}`
- `library_id` 过滤仅默认 scope 生效（浏览他人书时不知道他人馆 ID，沿用二期规则）

### 4.2 `GET /book/<book_id>`：读可见性扩展为三档

`_get_visible_book` 从二期的二档扩展为三档（抽公共可见性函数，book.py 与 borrow_request.py 共用）：

```python
Q(owner=me)
| Q(permission="public")
| (Q(permission="friends_only") & Q(owner__in=my_friends))
```

- 自己的书 → `200`（不变）
- 他人的 public 书 → `200`（只读，写操作仍 404，不变）
- 他人的 friends_only 书 **且是我好友** → `200`（三期新增）
- 他人的 private 书 / friends_only 但非好友 → `404`（沿用 IDOR 原则，不泄露存在性）
- 写操作（PUT/PATCH/DELETE）权限不变，仍 `IsOwner`

### 4.3 `POST /borrow-request`：发起申请的可见性同步扩展

发起申请时取书的可见性校验，使用与 4.2 完全相同的三档条件（共用公共函数，避免各写一遍）：
- 好友的 friends_only 书 → 可见，可申请（三期新增）
- 非好友的 friends_only 书 → `404`，不可申请

### 4.4 `GET /borrow?scope=incoming`：查询改写（Review item 16）

- 从二期的 `request__requester=request.user`（跨两层 JOIN）改为 `borrower=request.user`（一层）
- **前提**：§2.4 的迁移已回填存量审批流记录的 `borrower`
- 手工登记记录（`borrower=NULL`）天然不出现，语义与二期完全一致
- 性能：消除一层 JOIN，`borrower` 列建索引

## 5. 关键设计

### 5.1 行级可见性三档的统一表达（my_friends）

"我的好友的 user_id 集合"在多处复用（`GET /book` 列表、`GET /book/<id>` 详情、`POST /borrow-request` 申请）。契约定义语义，实现抽公共函数（如 `app/utils.py:_friend_ids(user)`）：

```python
def _friend_ids(user) -> set:
    qs = Friendship.objects.filter(Q(user_a=user) | Q(user_b=user))
    ids = set()
    for a_id, b_id in qs.values_list("user_a_id", "user_b_id"):
        ids.add(b_id if a_id == user.pk else a_id)
    return ids
```

可见性条件统一为：
`Q(owner=me) | Q(permission="public") | (Q(permission="friends_only") & Q(owner__in=_friend_ids(me)))`

### 5.2 双表设计：FriendRequest（意图）+ Friendship（事实）

- 与二期 `BorrowRequest` / `BorrowRecord` 模式统一：**申请是意图，accepted 即事实**，accepted 时事务内建 `Friendship`。
- **为什么不只用 FriendRequest 查好友**：可以，但每次要解析对端、且好友关系没有独立实体（无法扩展好友分组/备注）。建 `Friendship` 让"好友事实"成为一等公民，查询直接、可扩展。
- **无向关系去重**：`CheckConstraint(user_a < user_b)` + `UniqueConstraint(user_a,user_b)` 保证 (a,b)/(b,a) 只存一条；写入永远 `sorted`，查询取对端。这是无向关系建模的标准技巧。
- **删除好友不回删 FriendRequest**：保留历史记录（审计），accepted 状态不触发部分唯一约束（约束只锁 pending），无副作用。

### 5.3 CAS 在好友请求与借阅撤回上的复用

accept / reject / cancel（好友）+ cancel（借阅）四处均采用与二期批准/拒绝相同的 CAS 模式：`filter(pk, 归属条件, status=pending).update(...)`，`updated==0` → 400。归属条件（`addressee=me` / `requester=me`）与状态判断一起进 WHERE，由数据库仲裁并发，杜绝"先查再改"的 TOCTOU。

### 5.4 约束的跨库兼容性（SQLite vs MySQL）—— 避免虚假安全感

本项目测试用 SQLite、生产用 MySQL，两类约束在两个库上的行为**不对称**，必须如实文档化：

| 约束类型 | SQLite（测试/CI） | MySQL 8.0+（生产） | 说明 |
|---|---|---|---|
| `CheckConstraint` | ❌ 不强制 | ✅ 8.0.16+ 强制 | 测试测不出，靠生产验证 |
| `UniqueConstraint` 带 `condition`（部分唯一） | ✅ 生效 | ❌ **Django 跳过创建** | 测试能过，但生产不存在该索引——最隐蔽 |

**1. CheckConstraint 的"测不出"**：SQLite 默认不强制 CHECK。测试层只能验证视图层 `update_fields` 的同步行为，不能验证约束本身。上线后需在生产 MySQL 手动验证 `FriendRequest` / `BorrowRequest` 的 CHECK 生效（故意插入 `status=accepted, decided_at=NULL` 应被拒绝）。

**2. 部分唯一约束在 MySQL 不生效（关键）**：Django 用数据库能力标志 `supports_partial_indexes` 决定是否生成 `CREATE UNIQUE INDEX ... WHERE ...`；MySQL（含 8.0）返回 `False`，schema editor 遇到带 `condition` 的约束时**直接跳过创建**（不报错、也不退化成无条件唯一索引——万幸不会误伤正常业务）。

   受影响的约束（一/二/三期均有）：
   - 一期 `unique_active_borrow_per_book`（`return_date IS NULL`）
   - 二期 `unique_pending_request_per_book_requester`（`status='pending'`）
   - 三期 `unique_pending_friend_request`（`status='pending'`）

   后果：生产 MySQL 上这些约束**实际不存在**，"应用层 400 + DB 部分唯一约束双保险"（docs/04 §2.1）在生产上**只剩应用层单保险**——并发竞态下应用层 `exists()` 查重可能漏（两个请求同时通过检查 → 都插入成功，出现重复 pending）。

**3. 生产补偿方案（部署时按需执行，不进迁移以避免 SQLite 测试环境语法不兼容报错）**：用 MySQL 8.0 函数索引模拟部分唯一索引，非满足条件的行返回 NULL（MySQL 唯一索引允许多个 NULL，不冲突）：

```sql
-- 模拟：同一用户对同一本书最多一条 pending 申请
CREATE UNIQUE INDEX uq_pending_request_book_requester
ON borrow_request (book_id, requester_id, (CASE WHEN status = 'pending' THEN 1 END));

-- 模拟：同一发起人对同一被申请人最多一条 pending 好友请求
CREATE UNIQUE INDEX uq_pending_friend_request
ON friend_request (requester_id, addressee_id, (CASE WHEN status = 'pending' THEN 1 END));

-- 模拟：一本书同一时刻最多一条未归还记录
CREATE UNIQUE INDEX uq_active_borrow_per_book
ON borrow_record (book_id, (CASE WHEN return_date IS NULL THEN 1 END));
```

   也可在 `RunSQL` 迁移里用 `schema_editor.connection.vendor == 'mysql'` 判断后端后只在 MySQL 执行，避免 SQLite 测试环境失败。

**4. 当前量级的务实决策**：个人藏书管理并发量极低，若不补函数索引，文档化说明"生产环境该约束降级为应用层校验"即可——面试可讲"识别到跨库差异，评估量级后决定不做过度工程"。若要 DB 级兜底，用上面的函数索引补建。

## 6. 错误码速查

| 场景 | 状态码 | 响应 |
|---|---|---|
| 好友请求目标不存在 / 删除非好友 | 404 | `{"detail": ...}` |
| 不能加自己为好友 | 400 | `{"detail": "不能添加自己为好友"}` |
| 已是好友 | 400 | `{"detail": "你们已经是好友"}` |
| 重复发起 pending 好友请求 | 400 | `{"detail": "你已发送过好友请求，请等待处理"}` |
| 好友请求非本人可操作（accept/reject/cancel） | 404 | `{"detail": ...}` |
| 好友请求已处理（重复 accept/reject/cancel） | 400 | `{"detail": "该请求已处理，不能重复操作"}` |
| 撤回已处理的借阅申请 | 400 | `{"detail": "该申请已处理，不能撤回"}` |
| scope 参数非法（含 friends） | 400 | `{"detail": "scope 参数只支持 public / friends"}` |

## 7. 兼容性承诺（对一、二期的零破坏）

1. 不带 `scope` 的所有既有请求，行为与 v0.2.0 完全一致。
2. `Book.permission` 的 `friends_only` 从"按 private 处理"激活为"对好友可见"——这是**预期行为变更**，非回归；非好友看到的仍是 404，与二期一致。
3. `BorrowRequest` 新增 `cancelled` 状态：现有 pending/approved/rejected 行为不变；二期 `_VALID_STATUSES` 从 `STATUS_CHOICES` 派生，加状态后自动同步（列表 `status` 过滤自动支持 cancelled）。
4. `BorrowRecord` 仅新增可空 `borrower` 列：一期手工登记记录 `borrower=NULL` 不受影响；`scope=outgoing`（默认）行为不变；`scope=incoming` 改写前提是迁移已回填，回填失败则迁移本身报错不会上线。
5. 新增表 `FriendRequest` / `Friendship` 不影响既有表结构与数据。
6. 测试：一、二期现有用例零修改应全绿（`scope` 不传时行为不变）；三期新增 `test_friend.py`、`test_borrow_request_cancel.py` 覆盖增量。任何非预期失败即回归。