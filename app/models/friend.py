from django.db import models

from app.models.user import User

class FriendRequest(models.Model):
    """好友请求：表达"想加好友"的意图；接受后由事务生成 Friendship（事实）"""

    STATUS_PENDING = 'pending'
    STATUS_ACCEPTED = 'accepted'
    STATUS_REJECTED = 'rejected'
    STATUS_CANCELLED = 'cancelled'
    STATUS_CHOICES = [
        (STATUS_PENDING, '待处理'),
        (STATUS_ACCEPTED, '已接受'),
        (STATUS_REJECTED, '已拒绝'),
        (STATUS_CANCELLED, '已撤回'),
    ]

    request_id = models.AutoField(primary_key=True, verbose_name='请求ID')
    requester = models.ForeignKey(User, on_delete=models.CASCADE, related_name='friend_requests_sent', verbose_name='发起人')
    addressee = models.ForeignKey(User, on_delete=models.CASCADE, related_name='friend_requests_received', verbose_name='被申请人')
    # 字符串字段用空串表示"无"，统一单态（禁止 null，避免 NULL / '' 三态查询）
    message = models.CharField(max_length=200, blank=True, default='', verbose_name='申请留言')
    # 拒绝原因：被申请人拒绝时传入；接受/撤回留空（与借阅申请拒绝统一交互）
    reject_reason = models.CharField(max_length=200, blank=True, default='', verbose_name='拒绝原因')
    # 审批结果无法从任何底层数据派生，故必须落库；max_length=20 与 BorrowRequest 保持一致余量
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING, verbose_name='请求状态')
    decided_at = models.DateTimeField(null=True, blank=True, verbose_name='处理时间')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    class Meta:
        verbose_name = '好友请求'
        verbose_name_plural = verbose_name
        db_table = 'friend_request'
        # 第二排序键 request_id 钉死顺序，防止微秒级 created_at 撞车导致 OFFSET 分页重复/漏数据
        ordering = ['-created_at', '-request_id']
        constraints = [
            # 同一发起人对同一被申请人最多一条待处理请求；DB 层兜底并发，应用层先查重返回友好 400
            models.UniqueConstraint(
                fields=['requester', 'addressee'],
                condition=models.Q(status='pending'),
                name='unique_pending_friend_request',
            ),
            # 纵深防御（正确蕴含式：P→Q ≡ ¬P∨Q）
            # 非 pending → decided_at 必非空：pending 行豁免（Q(pending) 为真即放行）
            models.CheckConstraint(
                check=models.Q(status='pending') | models.Q(decided_at__isnull=False),
                name='fr_decided_at_set_when_resolved',
            ),
            # pending → decided_at 必为空：非 pending 行豁免
            models.CheckConstraint(
                check=~models.Q(status='pending') | models.Q(decided_at__isnull=True),
                name='fr_decided_at_null_when_pending',
            ),
        ]

    @property
    def is_pending(self) -> bool:
        return self.status == self.STATUS_PENDING

    def __str__(self):
        return f"{self.requester.username}请求添加{self.addressee.username}为好友"

class Friendship(models.Model):
    """好友关系事实：无向关系，一条记录代表一对好友；由 FriendRequest 被接受时在事务内创建"""

    friendship_id = models.AutoField(primary_key=True, verbose_name='关系ID')
    # 无向关系去重：写入时强制 user_a_id < user_b_id（CheckConstraint 兜底），
    # (alice,bob) 与 (bob,alice) 只会存一条，UniqueConstraint 天然防重
    user_a = models.ForeignKey(User, on_delete=models.CASCADE, related_name='friendships_a', verbose_name='用户A')
    user_b = models.ForeignKey(User, on_delete=models.CASCADE, related_name='friendships_b', verbose_name='用户B')
    # 好友关系无"修改"语义（只有建/删），不加 updated_at
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='成为好友时间')

    class Meta:
        verbose_name = '好友关系'
        verbose_name_plural = verbose_name
        db_table = 'friendship'
        ordering = ['-created_at', '-friendship_id']
        constraints = [
            # 强制 user_a_id < user_b_id，配合唯一约束实现无向关系去重（写入永远 sorted）
            models.CheckConstraint(
                check=models.Q(user_a__lt=models.F('user_b')),
                name='friendship_user_a_lt_user_b',
            ),
            models.UniqueConstraint(fields=['user_a', 'user_b'], name='unique_friendship_pair'),
        ]

    def __str__(self):
        return f"{self.user_a.username} ↔ {self.user_b.username}"