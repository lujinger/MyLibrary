from django.db import models

from app.models.book import Book
from app.models.user import User

class BorrowRequest(models.Model):
    """借阅申请：表达“想借”的意图；批准后由事务生成BorrowRecord（事实）"""

    STATUS_PENDING = 'pending'
    STATUS_APPROVED = 'approved'
    STATUS_REJECTED = 'rejected'
    STATUS_CHOICES = [
        (STATUS_PENDING, '待处理'),
        (STATUS_APPROVED, '已批准'),
        (STATUS_REJECTED, '已拒绝'),
    ]

    request_id = models.AutoField(primary_key=True, verbose_name='申请ID')
    book = models.ForeignKey(Book, on_delete=models.CASCADE, related_name='borrow_requests', verbose_name='申请图书')
    requester = models.ForeignKey(User, on_delete=models.CASCADE, related_name='borrow_requests', verbose_name='申请人')
    due_date = models.DateField(null=True, blank=True, verbose_name='期望归还日期')
    message = models.CharField(max_length=200, null=True, blank=True, verbose_name='申请留言')
    # 审批结果无法从任何底层数据派生，故必须落库；一期“可派生状态用 property”的规范不受影响
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_PENDING, verbose_name='申请状态')
    decided_at = models.DateTimeField(null=True, blank=True, verbose_name='处理时间')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    class Meta:
        verbose_name = '借阅申请'
        verbose_name_plural = verbose_name
        db_table = 'borrow_request'
        ordering = ['-created_at']
        constraints = [
            # 同一用户对同一本书最多一条待处理申请；不同用户可同时 pending 同一本书
            models.UniqueConstraint(
                fields=['book', 'requester'],
                condition=models.Q(status='pending'),
                name='unique_pending_request_per_book_requester',
            )
        ]

    @property
    def is_pending(self) -> bool:
        return self.status == self.STATUS_PENDING

    def __str__(self):
        return f"{self.requester.username}申请借阅《{self.book.book_name}》"
