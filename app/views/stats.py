from django.db.models import Count, Q
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from app.models import Book, BorrowRecord, BorrowRequest, FriendRequest
from app.serializers.stats import StatsOverviewOutSerializer
from app.utils import friend_ids

class StatsOverviewView(APIView):
    """藏书/借阅/好友/待办概览统计（只读聚合，按当前用户隔离）"""

    permission_classes = [IsAuthenticated]

    @extend_schema(summary="概览统计", responses=StatsOverviewOutSerializer)
    def get(self, request):
        me = request.user
        # v0.4.0：book_borrowed 改由未归还借阅记录派生（单一事实源），
        # 不再读已删除的 Book.borrow_status 字段；
        # distinct=True 防止一本多历史记录导致 JOIN 行放大（total 与 borrowed 都加）。
        book_agg = Book.objects.filter(owner=me).aggregate(
            total=Count("pk", distinct=True),
            borrowed=Count(
                "borrow_records",
                filter=Q(borrow_records__return_date__isnull=True),
                distinct=True,
            ),
        )
        lending_agg = BorrowRecord.objects.filter(book__owner=me).aggregate(
            active=Count("pk", filter=Q(return_date__isnull=True)),
            returned=Count("pk", filter=Q(return_date__isnull=False)),
        )
        data = {
            "book_total": book_agg["total"],
            "book_borrowed": book_agg["borrowed"],
            "lending_active": lending_agg["active"],
            "lending_returned": lending_agg["returned"],
            "borrowing_active": BorrowRecord.objects.filter(
                borrower=me, return_date__isnull=True
            ).count(),
            # friend_ids 是好友列表与三档可见性的单一数据源，统计复用不另写查询
            "friend_count": len(friend_ids(me)),
            "pending_friend_request": FriendRequest.objects.filter(
                addressee=me, status=FriendRequest.STATUS_PENDING
            ).count(),
            "pending_borrow_request": BorrowRequest.objects.filter(
                book__owner=me, status=BorrowRequest.STATUS_PENDING
            ).count(),
        }
        return Response(StatsOverviewOutSerializer(data).data, status=status.HTTP_200_OK)