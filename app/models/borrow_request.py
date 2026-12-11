from django.db import models

from app.models.book import Book
from app.models.user import User

class BorrowRequest(models.Model):
    """借阅申请：表达"想借"的意图；批准后由事务生成 BorrowRecord（事实）"""

    STATUS_PENDING = 'pending'
    STATUS_APPROVED = 'approved'
    STATUS_REJECTED = 'rejected'
    STATUS_CANCELLED = 'cancelled'
    STATUS_CHOICES = [
        (STATUS_PENDING, '待处理'),
        (STATUS_APPROVED, '已批准'),
        (STATUS_REJECTED, '已拒绝'),
        (STATUS_CANCELLED, '已撤回'),
    ]

    request_id = models.AutoField(primary_key=True, verbose_name='申请ID')
    book = models.ForeignKey(Book, on_delete=models.CASCADE, related_name='borrow_requests', verbose_name='申请图书')
    requester = models.ForeignKey(User, on_delete=models.CASCADE, related_name='borrow_requests', verbose_name='申请人')
    due_date = models.DateField(null=True, blank=True, verbose_name='期望归还日期')
    # 字符串字段用空串表示"无"，统一单态（禁止 null，避免 NULL / '' 三态查询）
    message = models.CharField(max_length=200, blank=True, default='', verbose_name='申请留言')
    # 审批结果无法从任何底层数据派生，故必须落库；max_length 留 20 余量给未来状态（cancelled/auto_expired）
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING, verbose_name='申请状态')
    decided_at = models.DateTimeField(null=True, blank=True, verbose_name='处理时间')
    # 谁处理的：非空=书主手动批准/拒绝 或 申请人撤回；空=批准时被系统自动拒绝（区分三种来源）
    decided_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='decided_borrow_requests', verbose_name='处理人',
    )
    # 拒绝原因：手动拒绝时由请求体传入；自动拒绝留空
    reject_reason = models.CharField(max_length=200, blank=True, default='', verbose_name='拒绝原因')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    class Meta:
        verbose_name = '借阅申请'
        verbose_name_plural = verbose_name
        db_table = 'borrow_request'
        # 第二排序键 request_id 钉死顺序，防止微秒级 created_at 撞车导致 OFFSET 分页重复/漏数据
        ordering = ['-created_at', '-request_id']
        constraints = [
            # 同一用户对同一本书最多一条待处理申请；不同用户可同时 pending 同一本书
            models.UniqueConstraint(
                fields=['book', 'requester'],
                condition=models.Q(status='pending'),
                name='unique_pending_request_per_book_requester',
            ),
            # 纵深防御（正确蕴含式：P→Q ≡ ¬P∨Q）
            # 非 pending → decided_at 必非空：pending 行豁免（Q(pending) 为真即放行）
            models.CheckConstraint(
                check=models.Q(status='pending') | models.Q(decided_at__isnull=False),
                name='br_decided_at_set_when_resolved',
            ),
            # pending → decided_at 必为空：非 pending 行豁免
            models.CheckConstraint(
                check=~models.Q(status='pending') | models.Q(decided_at__isnull=True),
                name='br_decided_at_null_when_pending',
            ),
        ]

    @property
    def is_pending(self) -> bool:
        return self.status == self.STATUS_PENDING

    def __str__(self):
        return f"{self.requester.username}申请借阅《{self.book.book_name}》"