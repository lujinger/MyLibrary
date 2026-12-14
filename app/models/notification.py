
# D:\project\Python\MyLibrary\app\models\notification.py
from django.db import models

from app.models.user import User

class Notification(models.Model):
    """站内通知：追加式事件流，只增不改（唯一可变字段是 is_read）。

    事件型通知由业务视图在同一事务内经 app/utils.push_notification 写入；
    派生型通知（逾期提醒）由收件箱查询时 sync_overdue_notifications 惰性生成。
    见 docs/09_四期可选功能契约 §2/§5。"""

    TYPE_FRIEND_REQUEST_RECEIVED = 'friend_request_received'
    TYPE_FRIEND_REQUEST_ACCEPTED = 'friend_request_accepted'
    TYPE_FRIEND_REQUEST_REJECTED = 'friend_request_rejected'
    TYPE_BORROW_REQUEST_RECEIVED = 'borrow_request_received'
    TYPE_BORROW_REQUEST_APPROVED = 'borrow_request_approved'
    TYPE_BORROW_REQUEST_REJECTED = 'borrow_request_rejected'
    TYPE_BORROW_OVERDUE = 'borrow_overdue'
    TYPE_CHOICES = [
        (TYPE_FRIEND_REQUEST_RECEIVED, '收到好友申请'),
        (TYPE_FRIEND_REQUEST_ACCEPTED, '好友申请被接受'),
        (TYPE_FRIEND_REQUEST_REJECTED, '好友申请被拒绝'),
        (TYPE_BORROW_REQUEST_RECEIVED, '收到借阅申请'),
        (TYPE_BORROW_REQUEST_APPROVED, '借阅申请被批准'),
        (TYPE_BORROW_REQUEST_REJECTED, '借阅申请被拒绝'),
        (TYPE_BORROW_OVERDUE, '借阅逾期提醒'),
    ]

    notification_id = models.AutoField(primary_key=True, verbose_name='通知ID')
    recipient = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='notifications',
        verbose_name='收件人',
    )
    notification_type = models.CharField(max_length=30, choices=TYPE_CHOICES, verbose_name='通知类型')
    # 生成时的快照文案（含用户名/书名/原因），读时零反查；用户输入部分截断到 200
    content = models.CharField(max_length=200, verbose_name='内容快照')
    # 目标对象指针：不用 FK——对象删除后通知仍有历史价值（SET_NULL 会丢指针语义），
    # 对象不存在时客户端跳转 404 容忍
    target_type = models.CharField(max_length=20, verbose_name='目标对象类型')
    target_id = models.IntegerField(verbose_name='目标对象ID')
    is_read = models.BooleanField(default=False, verbose_name='已读')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')

    class Meta:
        verbose_name = '站内通知'
        verbose_name_plural = verbose_name
        db_table = 'notification'
        # 第二排序键 notification_id 钉死顺序，防止微秒级 created_at 撞车导致分页重复/漏数据
        ordering = ['-created_at', '-notification_id']
        indexes = [
            # 未读数统计与 unread=true 过滤：按收件人+已读精确定位
            models.Index(fields=['recipient', 'is_read'], name='notif_recipient_read_idx'),
        ]

    def __str__(self):
        return f"{self.recipient.username}的{self.get_notification_type_display()}"
