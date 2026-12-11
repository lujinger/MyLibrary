# 08 · 四期 API 契约（v0.4.0）—— 借阅状态单一事实源

> **文档驱动流程**：本文评审通过后才进入 model 层开发；契约即需求。
> 本文只写**增量**：一期见 [03_API契约](./03_API契约.md)，二期见 [05_二期API契约](./05_二期API契约.md)，三期见 [06_三期API契约](./06_三期API契约.md) / [07_三期可选功能契约](./07_三期可选功能契约.md)，决策档案见 [04_安全与设计决策](./04_安全与设计决策.md)。
> **契约覆盖声明**：docs/03 中 `PUT/PATCH /book/<book_id>` 的 `borrow_status` 可写约定，自 v0.4.0 起被本文 §5 覆盖，其余字段不变。

## 1. 范围与目标

| 项 | 内容 |
|---|---|
| 唯一目标 | 删除冗余字段 `Book.borrow_status`，借阅状态由 `BorrowRecord` 派生，消除"字段与记录不一致"的根因 |
| 来源 | docs/06 明确推到四期的 Review item 12 / 17③ / 19② |
| 接口增量 | **无新增接口、无新增查询参数** |
| 出参变化 | **无**（`borrow_status` 字段保留，值域不变） |
| 契约变更 | 仅 1 处：`borrow_status` 由**可写**变**只读** |
| 版本 | v0.4.0 |

**明确不做（后续版本）**：
- 站内消息通知 —— v0.4.1
- 藏书导出 Excel/CSV —— v0.4.2（可选）
- 不引入 Celery / 异步任务

## 2. 现状问题（为什么要动）

`Book.borrow_status` 是对"是否存在未归还的 `BorrowRecord`"的冗余缓存，存在三个写入口：

| 位置 | 行为 |
|---|---|
| `views/borrow.py` 借出 | 建记录后 `book.borrow_status='borrowed'` |
| `views/borrow.py` 归还 | 写 `return_date` 后 `book.borrow_status='available'` |
| `views/borrow_request.py` 批准 | 建记录后 `book.borrow_status='borrowed'` |

风险：
1. **漂移**：任何绕过上述入口的写入（Admin、修数脚本、并发穿透、异常中断）都会让字段与记录矛盾；v0.3.1 测试中 `test_data_isolation_switch_to_bob` 的 FAIL 就是这种矛盾的缩影。
2. **写放大**：借出/归还额外产生一条 `Book` 的 UPDATE，且需手工刷新 `updated_at`（`update_fields` 跳过 `auto_now`）。
3. **测试耦合**：8 处测试断言直接读 `book.borrow_status`，把冗余当成事实。

## 3. 数据结构增量

### 3.1 删除字段

`Book` 删除 `borrow_status`（varchar(10)）及 `BORROW_STATUS_CHOICES` 常量。
`book` 表不再有该列。

### 3.2 新增索引

| 表 | 索引 | 目的 |
|---|---|---|
| `borrow_record` | `(book_id, return_date)`，名 `br_book_return_idx` | 支撑"某书是否有未归还记录"的 `Exists` 子查询与统计聚合 |

> 现有部分唯一约束 `unique_active_borrow_per_book` **保留**，作为 SQLite 测试环境的额外兜底；MySQL 会跳过该约束（见 §6）。

## 4. 派生规则与查询实现

### 4.1 语义定义

- `borrowed` ⇔ 存在 `BorrowRecord(book=该书, return_date IS NULL)`
- `available` ⇔ 不存在上述记录

### 4.2 出参映射（序列化层）

`BookOutSerializer.borrow_status` 改为 `SerializerMethodField`：

```python
borrow_status = serializers.SerializerMethodField()

def get_borrow_status(self, obj):
    value = getattr(obj, "active_borrow_exists", None)
    if value is None:
        value = obj.borrow_records.filter(return_date__isnull=True).exists()
    return "borrowed" if value else "available"
```

- 列表接口通过注解预取，**零 N+1**；
- 单对象接口（详情/新增/更新）无注解，回退一次 `exists()`，可接受。

### 4.3 列表注解（app/utils.py 新增助手）

```python
def with_active_borrow(queryset):
    return queryset.annotate(
        active_borrow_exists=Exists(
            BorrowRecord.objects.filter(book=OuterRef("pk"), return_date__isnull=True)
        )
    )
```

`GET /book` 三个 scope 的 queryset 统一过一遍该助手。

### 4.4 统计聚合（GET /stats/overview）

`book_borrowed` 改为按记录统计，单条 SQL：

```python
Book.objects.filter(owner=me).aggregate(
    total=Count("pk", distinct=True),
    borrowed=Count(
        "borrow_records",
        filter=Q(borrow_records__return_date__isnull=True),
        distinct=True,
    ),
)
```

> `distinct=True` 防止一本多历史记录导致 JOIN 行放大。

## 5. 接口契约变更

| 接口 | 变更 |
|---|---|
| `GET /book`、`GET /book/<id>` | 出参不变，`borrow_status` 仍为 `available/borrowed` |
| `POST /book` | 不变（本就不接受 `borrow_status`） |
| `PUT/PATCH /book/<id>` | **`borrow_status` 变为只读**：传入被静默忽略，返回 200 且值由记录派生。旧行为（非法值 400 / 合法值可改）取消 |
| `POST /borrow`、`POST /borrow/<id>/return`、`POST /borrow-request/<id>/approve` | 请求/响应结构不变 |
| `updated_at` 语义 | 借出/归还不再生效于 `Book.updated_at`，该字段仅反映**书目信息**变更 |

> 理由：改 `borrow_status` 本就是错误入口（应走借出/归还/批准），本次把"错误的可写"收回，属于契约收紧，不新增兼容分支。

## 6. 并发控制（换代）

| 版本 | 防线 | 问题 |
|---|---|---|
| v0.3.x | 应用层读 `borrow_status` + 部分唯一约束 | 读改写非原子；部分唯一约束在 MySQL 上 Django 直接跳过，生产实际无兜底 |
| v0.4.0 | `select_for_update` 锁书行 → 事务内复查 `Exists` → 建记录；部分唯一约束保留兜底 | 行锁在 MySQL InnoDB 生效；SQLite 后端不支持 `FOR UPDATE`，Django 自动忽略（测试单线程，不受影响） |

借出 / 批准统一范式：

```python
with transaction.atomic():
    book = Book.objects.select_for_update().get(book_id=book_id, owner=request.user)
    if BorrowRecord.objects.filter(book=book, return_date__isnull=True).exists():
        return Response({"detail": "该书已借出，不能重复借出"}, status=400)
    record = BorrowRecord.objects.create(...)
```

归还在事务内 `select_for_update()` 锁记录行后复查 `return_date`，防止重复归还。
锁顺序固定为 **先书后记录**，避免死锁。

## 7. 迁移与上线

### 7.1 迁移文件

| 文件 | 操作 |
|---|---|
| `0011_remove_book_borrow_status.py` | `RemoveField(book, borrow_status)` |
| `0012_add_borrowrecord_book_return_index.py` | `AddIndex(borrow_record, (book, return_date))` |

> 先删字段再加索引：删列会重建表，索引建在删列之后可避免被一并重建。

### 7.2 上线前漂移校验（只读，期望 0 行）

```sql
SELECT b.book_id
FROM book b
LEFT JOIN borrow_record r
  ON r.book_id = b.book_id AND r.return_date IS NULL
WHERE (b.borrow_status = 'borrowed') <> (r.record_id IS NOT NULL);
```

### 7.3 生产环境两版策略（文档化，本项目单环境一步到位）

1. 第一版：保留字段但**只写不读**，所有读取改派生，观察一个周期；
2. 第二版：确认无读取方后删字段。
   本项目为单环境 + 全量回归，合并为一步执行，降低维护成本。

### 7.4 回滚

- `0012` 逆向删除索引，无损；
- `0011` 逆向会重建 `borrow_status` 列（默认 `available`），**历史借出状态不可恢复**——回滚后须按记录重算一次回填。回滚仅用于应急，不作为常规路径。

## 8. 影响面清单

| 文件 | 改动 |
|---|---|
| `app/models/book.py` | 删字段与 `BORROW_STATUS_CHOICES` |
| `app/serializers/book.py` | `BookOutSerializer` 加方法字段；`BookUpdateSerializer` 删 `borrow_status` |
| `app/utils.py` | 新增 `with_active_borrow` |
| `app/views/book.py` | 列表 queryset 加注解 |
| `app/views/borrow.py` | 借出/归还改锁 + 派生校验，去掉 Book 写入 |
| `app/views/borrow_request.py` | 创建/批准改派生校验，去掉 Book 写入 |
| `app/views/stats.py` | `book_borrowed` 改按记录聚合 |
| `app/migrations/0011`、`0012` | 删列 + 加索引 |

测试改动（现有断言读字段的 8 处）：

| 文件 | 位置 |
|---|---|
| `test_books.py` | 新建默认值断言、`test_patch_invalid_borrow_status_returns_400`（改为"被忽略"） |
| `test_borrow.py` | 借出后 / 归还后状态断言 |
| `test_borrow_request.py` | 批准后 / 归还后状态断言 |
| `test_borrow_request_cancel.py` | 初始状态断言 |
| `test_stats.py` | 构造数据时不再传 `borrow_status` |

## 9. 测试计划

新增 `app/tests/test_borrow_status_derived.py`：

| 用例 | 断言 |
|---|---|
| 新建图书 | 出参 `available` |
| 借出后 | 出参 `borrowed`，且 `BorrowRecord` 有 1 条未归还 |
| 归还后 | 出参 `available` |
| 直接建未归还记录（绕过接口） | 出参即为 `borrowed`（证明无字段可漂移） |
| 列表页查询数 | `assertNumQueries` 固定，条数增加不增长（防 N+1） |
| PATCH 传 `borrow_status` | 200 且值不变（只读生效） |
| 统计一致性 | `book_borrowed` 等于未归还记录对应的书数 |
| 重复借出 | 400（并发兜底不回退） |

验收：现有 196 全绿 + 新增约 8 个，累计 ≥ 204 全绿；`makemigrations --check` 无差异。

## 10. 风险与对策

| 风险 | 对策 |
|---|---|
| 列表多一条 `Exists` 子查询 | `(book_id, return_date)` 索引；实测分页 50 条内开销可忽略 |
| 单对象出参多一次 `exists()` | 仅详情/写回场景，可接受 |
| 客户端仍 PATCH `borrow_status` | 静默忽略 + 文档标注；不返回 400，避免破坏前端 |
| MySQL 部分唯一约束缺失 | 以 `select_for_update` 作为主防线，约束仅作纵深 |
| `updated_at` 语义变化 | 文档明示；排序用例不依赖借阅动作刷新 |

## 11. 后续版本

| 版本 | 内容 |
|---|---|
| v0.4.1 | 站内消息通知：`Notification` 表 + 收件箱 + 未读数，事件接入好友/借阅/审批 |
| v0.4.2（可选） | 导出 CSV；逾期提醒（依赖 v0.4.1） |