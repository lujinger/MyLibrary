from django.db import migrations
from django.db.models import OuterRef, Subquery

def backfill_borrower(apps, schema_editor):
    """回填存量审批流记录的 borrower：request 非空 → borrower = request.requester
    否则 scope=incoming 切换为 borrower=me 后查不到二期数据

    注意：不能用 F("request__requester") —— QuerySet.update() 的赋值端不允许
    跨关系 F 引用（编译时 allow_joins=False），会抛 FieldError。
    改用相关子查询 Subquery，内层 SELECT 独立解析，SQLite / MySQL 均通用。"""
    BorrowRecord = apps.get_model("app", "BorrowRecord")
    BorrowRequest = apps.get_model("app", "BorrowRequest")

    BorrowRecord.objects.filter(
        request__isnull=False, borrower__isnull=True
    ).update(
        borrower=Subquery(
            BorrowRequest.objects.filter(
                pk=OuterRef("request_id"),
            ).values("requester_id")[:1]
        )
    )

    remaining = BorrowRecord.objects.filter(
        request__isnull=False, borrower__isnull=True
    ).count()
    if remaining:
        raise RuntimeError(f"borrower 回填不完整，剩余 {remaining} 条审批流记录未回填")

class Migration(migrations.Migration):

    dependencies = [
        ("app", "0008_friend_system"),
    ]

    operations = [
        migrations.RunPython(backfill_borrower, migrations.RunPython.noop),
    ]