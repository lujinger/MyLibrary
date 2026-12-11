from django.db import models

from app.models.book import Book
from app.models.borrow_request import BorrowRequest
from app.models.user import User

class BorrowRecord(models.Model):
    """借阅记录：一次借出 = 一条记录，归还只更新 return_date"""

    record_id = models.AutoField(primary_key=True, verbose_name="借阅记录ID")
    book = models.ForeignKey(Book, on_delete=models.CASCADE, related_name="borrow_records", verbose_name="借阅图书")
    # 来源申请：手工登记的记录没有申请（NULL）；申请行被清理时借阅事实保留
    request = models.OneToOneField(
        BorrowRequest,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="borrow_record",
        verbose_name="来源申请",
    )
    borrower_name = models.CharField(max_length=50, verbose_name="借阅人")
    # 借阅人（系统用户引用）：审批流产生的记录写入；手工登记留 NULL。
    # 与 borrower_name 并存：borrower 是当前引用（注销走 SET_NULL），borrower_name 是借出时名字快照（审计不丢）
    borrower = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="borrowed_records",
        verbose_name="借阅人（系统用户）",
    )
    borrow_date = models.DateField(auto_now_add=True, verbose_name="借出日期")
    due_date = models.DateField(null=True, blank=True, verbose_name="约定归还日期")
    return_date = models.DateField(null=True, blank=True, verbose_name="实际归还日期")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        verbose_name = "借阅记录"
        verbose_name_plural = verbose_name
        db_table = "borrow_record"
        ordering = ["-created_at"]
        constraints = [
            # 数据库级兜底：一本书同一时刻最多只有一条“未归还”记录（部分唯一约束）
            models.UniqueConstraint(
                fields=["book"],
                condition=models.Q(return_date__isnull=True),
                name="unique_active_borrow_per_book"
            ),
        ]
        indexes = [
            # 支撑 Book 列表 Exists 子查询与 /stats 条件聚合：某书是否存在未归还记录
            models.Index(fields=["book", "return_date"], name="br_book_return_idx"),
        ]

    @property
    def status(self) -> str:
        """状态由 return_date 派生：单一数据源，杜绝状态字段与日期不一致"""
        return "returned" if self.return_date else "borrowing"

    def __str__(self) -> str:
        return f"{self.book.book_name}借给{self.borrower_name}"