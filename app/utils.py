# D:\project\Python\MyLibrary\app\utils.py
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone

from app.models import Book, BorrowRecord, Friendship, Notification

def friend_ids(user) -> set:
    """返回当前用户的好友 user_id 集合（用于行级可见性过滤）

    Friendship 是无向关系（user_a < user_b 去重），取对端：
    我是 a 取 b，我是 b 取 a。"""
    qs = Friendship.objects.filter(Q(user_a=user) | Q(user_b=user))
    ids = set()
    for a_id, b_id in qs.values_list("user_a_id", "user_b_id"):
        ids.add(b_id if a_id == user.pk else a_id)
    return ids

def visible_books_q(user) -> Q:
    """图书三档可见性条件：
    - 自己的书
    - 他人的 public 书
    - 好友的 friends_only 书（private 一律不可见）

    非好友的 friends_only 不满足第三个分支，自然被排除（404，不泄露存在性）。"""
    return (
        Q(owner=user)
        | Q(permission="public")
        | (Q(permission="friends_only") & Q(owner__in=friend_ids(user)))
    )

def get_visible_book(user, book_id: int) -> Book:
    """按三档可见性取书；不可见/不存在统一 404（IDOR 信息泄露防护）。
    book.py 详情读、borrow_request.py 发起申请共用此函数。"""
    return get_object_or_404(Book, visible_books_q(user), book_id=book_id)

def parse_page(request):
    """统一分页解析；非法返回 (None, None)。"""
    try:
        page = max(int(request.query_params.get("page", 1)), 1)
        page_size = min(max(int(request.query_params.get("page_size", 10)), 1), 50)
    except ValueError:
        return None, None
    return page, page_size

def order_with_tiebreaker(queryset, ordering, allowed, default_field, pk_field):
    """白名单排序 + 主键稳定分页键。

    - ordering 为 None/空：用 default_field，保持接口默认排序行为不变
    - ordering 在白名单内：映射到预定义 ORM 字段（绝不能把用户输入直接拼进 order_by，防注入）
    - ordering 非法：返回 None，调用方转 400
    - 无论哪种情况，末尾追加 pk_field 升序作为 tiebreaker，
      避免微秒级时间戳撞车导致 OFFSET 分页重复/漏数据
    """
    if ordering:
        field = allowed.get(ordering)
        if field is None:
            return None
        return queryset.order_by(field, pk_field)
    return queryset.order_by(default_field, pk_field)

def with_active_borrow(queryset):
    """为 Book queryset 注解 active_borrow_exists：该书是否存在未归还的借阅记录。

    借阅状态的唯一事实源是 BorrowRecord.return_date（v0.4.0 起 Book 不再存 borrow_status）。
    列表接口统一调用本函数，BookOutSerializer.borrow_status 直接读注解，零 N+1；
    单对象接口未注解时由序列化器回退一次 exists() 查询。"""
    return queryset.annotate(
        active_borrow_exists=Exists(
            BorrowRecord.objects.filter(book=OuterRef("pk"), return_date__isnull=True)
        )
    )

def push_notification(recipient, notification_type, content, target_type, target_id):
    """写入一条站内通知：必须在业务事务内调用，通知与业务事实原子一致（docs/09 §2）。

    content 为生成时的快照文案（含用户名/书名/原因），超长截断到 200；
    recipient 传 User 实例或主键均可：Django 不接受对 FK 属性直接赋主键，
    实例取 pk、主键走 recipient_id 赋值通道；
    target 指针不用 FK，对象删除后通知保留历史价值。"""
    return Notification.objects.create(
        recipient_id=recipient.pk if hasattr(recipient, "pk") else recipient,
        notification_type=notification_type,
        content=content[:200],
        target_type=target_type,
        target_id=target_id,
    )

def sync_overdue_notifications(user):
    """收件箱查询时惰性生成逾期提醒（docs/09 §5）。

    逾期 ⇔ 未归还 且 due_date 非空 且 due_date < 今天；
    幂等规则：同 target_id 已有未读 borrow_overdue 通知则跳过，
    已读后不再重新生成（不打扰已读过的提醒），归还后自然不再新增。"""
    today = timezone.localdate()
    overdue_records = BorrowRecord.objects.filter(
        book__owner=user,
        return_date__isnull=True,
        due_date__lt=today,
    ).select_related("book")
    for record in overdue_records:
        has_unread = Notification.objects.filter(
            recipient=user,
            notification_type=Notification.TYPE_BORROW_OVERDUE,
            target_id=record.record_id,
            is_read=False,
        ).exists()
        if has_unread:
            continue
        overdue_days = (today - record.due_date).days
        push_notification(
            recipient=user,
            notification_type=Notification.TYPE_BORROW_OVERDUE,
            content=f"《{record.book.book_name}》借给{record.borrower_name}已逾期{overdue_days}天未归还",
            target_type="borrow_record",
            target_id=record.record_id,
        )